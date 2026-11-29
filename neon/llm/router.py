"""Select an LLM provider from a registry of factories."""

from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import TypeVar
from uuid import uuid4

from pydantic import BaseModel

from neon.core.config import Settings
from neon.llm.base import COOLDOWN_ERRORS, FALLBACK_ERRORS, LLMProvider, LLMRequest, LLMResponse, ProviderError
from neon.utils.provider_audit import ProviderAudit
from neon.utils.timing import measure, note
from neon.llm.voice_budget import VoiceDeadlineExceeded, voice_budget
from neon.llm.base import StreamInterrupted

ProviderFactory = Callable[[Settings], LLMProvider]
T = TypeVar("T")
MAX_PROVIDER_ATTEMPTS = 3
COOLDOWN_SECONDS = 30


def _gemini(settings: Settings) -> LLMProvider:
    from neon.llm.gemini import GeminiProvider

    return GeminiProvider(settings)


def _groq(settings: Settings) -> LLMProvider:
    from neon.llm.groq import GroqProvider

    return GroqProvider(settings)


def _openrouter(settings: Settings) -> LLMProvider:
    from neon.llm.openrouter import OpenRouterProvider

    return OpenRouterProvider(settings)


class LLMRouter:
    def __init__(self) -> None:
        self._factories: dict[str, ProviderFactory] = {
            "gemini": _gemini, "groq": _groq, "openrouter": _openrouter,
        }

    def register(self, name: str, factory: ProviderFactory) -> None:
        self._factories[name] = factory

    def create(
        self, settings: Settings, *, routed: bool = False, audit: ProviderAudit | None = None,
    ) -> LLMProvider:
        factory = self._factories.get(settings.LLM_PROVIDER)
        if factory is None:
            supported = ", ".join(sorted(self._factories))
            raise ProviderError(f"Unsupported LLM_PROVIDER. Supported providers: {supported}.")
        if routed:
            return RoutedProvider(settings, self._factories, audit)
        return factory(settings)


@dataclass(frozen=True)
class ProviderStatus:
    name: str
    model: str | None
    status: str
    cooldown_remaining: float = 0.0


@dataclass(frozen=True)
class Route:
    provider: str
    model_override: str | None = None


class RoutedProvider(LLMProvider):
    """Route complete turns while keeping tool continuations on their owner."""

    def __init__(
        self, settings: Settings, factories: dict[str, ProviderFactory], audit: ProviderAudit | None,
    ) -> None:
        self._settings = settings
        self._factories = dict(factories)
        if any(name not in factories for name in settings.LLM_FALLBACK_ORDER):
            raise ProviderError("LLM_FALLBACK_ORDER includes an unregistered provider.", "configuration")
        self._audit = audit
        self._instances: dict[Route, LLMProvider] = {}
        self._validated: set[Route] = set()
        self._cooldowns: dict[Route, float] = {}
        self._errors: dict[Route, str] = {}
        self._openrouter_account_until = 0.0
        self.model_fallback_enabled = settings.OPENROUTER_MODEL_FALLBACK_ENABLED
        self.openrouter_fallback_order = tuple(
            model for model in settings.OPENROUTER_MODEL_FALLBACK_ORDER if model != settings.OPENROUTER_MODEL
        )
        self._secrets = tuple(
            key.get_secret_value()
            for key in (settings.GEMINI_API_KEY, settings.GROQ_API_KEY, settings.OPENROUTER_API_KEY)
            if key is not None and key.get_secret_value().strip()
        )
        self._active = Route(settings.LLM_PROVIDER)
        self.fallback_order = settings.LLM_FALLBACK_ORDER
        self.fallback_enabled = settings.LLM_FALLBACK_ENABLED

    @property
    def active_name(self) -> str:
        return self._active.provider

    @property
    def model(self) -> str:
        return self._model(self._active) or "(unset)"

    def _model(self, route: Route) -> str | None:
        provider = self._instances.get(route)
        model = provider.model if provider is not None else (
            route.model_override or getattr(self._settings, f"{route.provider.upper()}_MODEL", None)
        )
        if isinstance(model, str) and any(secret in model for secret in self._secrets):
            return "(redacted)"
        return model

    def _configuration_issue(self, name: str) -> str | None:
        if name not in {"gemini", "groq", "openrouter"}:
            return None
        prefix = name.upper()
        credential = getattr(self._settings, f"{prefix}_API_KEY")
        if credential is None or not credential.get_secret_value().strip():
            return f"Set {prefix}_API_KEY."
        if not getattr(self._settings, f"{prefix}_MODEL"):
            return f"Set {prefix}_MODEL."
        if name == "groq" and not self._settings.GROQ_FREE_TIER_CONFIRMED:
            return "Confirm the Groq Free plan with GROQ_FREE_TIER_CONFIRMED."
        return None

    def providers(self) -> tuple[ProviderStatus, ...]:
        result = []
        now = monotonic()
        for name in self._factories:
            route = self._active if name == self.active_name else Route(name)
            issue = self._configuration_issue(name)
            remaining = max(0.0, self._cooldown_until(route) - now)
            if issue:
                status = issue
            elif remaining:
                status = "cooldown"
            elif route in self._errors:
                status = self._errors[route]
            else:
                status = "ready" if route in self._validated else "configured, unchecked"
            result.append(ProviderStatus(name, self._model(route), status, remaining if not issue else 0.0))
        return tuple(result)

    def _cooldown_until(self, route: Route) -> float:
        account = self._openrouter_account_until if route.provider == "openrouter" else 0.0
        return max(account, self._cooldowns.get(route, 0.0))

    def _attempt(
        self, route: Route, event: str, operation: Callable[[], T], turn_id: str | None = None,
        request_id: str | None = None,
    ) -> T:
        start = monotonic()
        request_id = request_id or (uuid4().hex if event == "validate" else None)
        try:
            with measure(f"Route {event}", f"{route.provider} / {self._model(route)}"):
                result = operation()
        except ProviderError as exc:
            note("Route failure", f"{route.provider} · {exc.category}", failed=True)
            if exc.retry_attempts:
                note("Route retries", f"{route.provider}: {exc.retry_attempts}")
            if not isinstance(exc, VoiceDeadlineExceeded):
                self._errors[route] = exc.category
            local_voice_timeout = voice_budget.get() is not None and exc.category == "timeout" and exc.retry_after is None
            if not local_voice_timeout and not isinstance(exc, VoiceDeadlineExceeded) and (exc.category in COOLDOWN_ERRORS or (
                route.provider == "openrouter" and exc.category == "model_unavailable"
            )):
                delay = exc.retry_after if exc.retry_after is not None else (
                    86400 if exc.category == "daily_quota" else COOLDOWN_SECONDS
                )
                until = monotonic() + max(1, delay)
                self._cooldowns[route] = until
                if route.provider == "openrouter" and exc.category in {
                    "rate_limit", "personal_rate_limit", "daily_quota", "quota",
                }:
                    self._openrouter_account_until = max(self._openrouter_account_until, until)
            if exc.category in {"authentication", "model_unavailable"}:
                self._validated.discard(route)
            if self._audit is not None:
                self._audit(
                    event=event, provider=route.provider, model=self._model(route), outcome="failed",
                    duration_ms=round((monotonic() - start) * 1000), error=exc.category,
                    retries=exc.retry_attempts, turn_id=turn_id, request_id=request_id,
                    retry_after=exc.retry_after,
                )
            raise
        self._errors.pop(route, None)
        if isinstance(result, LLMResponse) and result.retry_attempts:
            note("Route retries", f"{route.provider}: {result.retry_attempts}")
        self._cooldowns.pop(route, None)
        if self._audit is not None:
            completion = result if isinstance(result, LLMResponse) else None
            self._audit(
                event=event, provider=route.provider, model=self._model(route), outcome="ok",
                duration_ms=round((monotonic() - start) * 1000),
                retries=completion.retry_attempts if completion else (result if isinstance(result, int) else 0),
                usage=completion.usage if completion else None,
                turn_id=turn_id, request_id=request_id,
            )
        return result

    def _get(self, route: Route, turn_id: str | None = None) -> LLMProvider:
        name = route.provider
        issue = self._configuration_issue(name)
        if issue:
            raise ProviderError(issue, "configuration")
        if route not in self._instances:
            settings = self._settings if route.model_override is None else self._settings.model_copy(
                update={"OPENROUTER_MODEL": route.model_override},
            )
            self._instances[route] = self._attempt(
                route, "configure", lambda: self._factories[name](settings), turn_id,
            )
        provider = self._instances[route]
        if route not in self._validated:
            self._attempt(route, "validate", provider.validate_model, turn_id)
            self._validated.add(route)
        return provider

    def switch(self, name: str) -> None:
        if name not in self._factories:
            raise ProviderError("Unknown provider. Use /providers to see registered providers.")
        route = Route(name)
        if self._cooldown_until(route) > monotonic():
            raise ProviderError("This provider is temporarily on cooldown.", "transient")
        self._get(route)
        self._active = route

    def set_fallback(self, enabled: bool) -> None:
        self.fallback_enabled = enabled

    def _try_models(
        self, name: str, operation: Callable[[Route], T], turn_id: str | None,
    ) -> tuple[T, Route]:
        primary = Route(name)
        candidates = [primary]
        if name == "openrouter" and self.model_fallback_enabled:
            candidates.extend(Route(name, model) for model in self.openrouter_fallback_order)
        failure = None
        previous = primary
        model_failures = {"upstream_rate_limit", "overload", "model_unavailable"}
        for route in candidates:
            now = monotonic()
            remaining = self._cooldown_until(route) - now
            if remaining > 0:
                if name == "openrouter" and self._openrouter_account_until > now:
                    raise ProviderError("OpenRouter account is on cooldown. Wait before retrying.", "rate_limit",
                                        retry_after=remaining)
                category = self._errors.get(route)
                if category not in model_failures:
                    raise ProviderError(f"{name} is temporarily on cooldown.", "transient", retry_after=remaining)
                failure = ProviderError(f"{name} model is temporarily on cooldown.", category, retry_after=remaining)
                previous = route
                continue
            if route != primary:
                note("Model fallback", f"{name} / {self._model(route)}")
            if route != primary and self._audit is not None:
                self._audit(
                    event="model_fallback", provider=name, model=self._model(route), outcome="attempted",
                    turn_id=turn_id, from_model=self._model(previous), error=failure.category if failure else None,
                )
            try:
                return operation(route), route
            except StreamInterrupted:
                raise
            except ProviderError as exc:
                if exc.category not in model_failures or len(candidates) == 1:
                    raise
                failure, previous = exc, route
        if failure is not None:
            raise failure
        raise ProviderError("No eligible model is available.", "model_unavailable")

    def _route(self, operation: Callable[[Route], T], turn_id: str | None = None) -> T:
        active = self.active_name
        # An existing Gemini project is user-selected and may use account
        # billing. It is never an implicit target of a cross-provider fallback.
        alternatives = [
            name for name in self.fallback_order
            if name not in {active, "gemini"} and self._configuration_issue(name) is None
        ]
        candidates = ([active, *alternatives] if self.fallback_enabled else [active])[:MAX_PROVIDER_ATTEMPTS]
        last_failure = None
        previous_name = active
        budget = voice_budget.get()
        for index, name in enumerate(candidates):
            if budget is not None:
                budget.check()
            if name != active:
                note("Provider fallback", f"{name} / {self._model(Route(name))}")
            if name != active and self._audit is not None:
                self._audit(
                    event="fallback", provider=name, model=self._model(Route(name)), turn_id=turn_id,
                    outcome="attempted", from_provider=previous_name,
                    error=last_failure.category if last_failure else None,
                )
            previous_preference = budget.prefer_fallback if budget is not None else False
            if budget is not None:
                budget.prefer_fallback = any(
                    self._cooldown_until(Route(candidate)) <= monotonic() for candidate in candidates[index + 1:]
                )
            try:
                result, route = self._try_models(name, operation, turn_id)
            except (VoiceDeadlineExceeded, StreamInterrupted):
                raise
            except ProviderError as exc:
                if not self.fallback_enabled or exc.category not in FALLBACK_ERRORS:
                    if name != active and exc.category in {"configuration", "authentication"}:
                        last_failure = exc
                        previous_name = name
                        continue
                    raise
                last_failure = exc
                previous_name = name
                continue
            finally:
                if budget is not None:
                    budget.prefer_fallback = previous_preference
            self._active = route
            return result
        if len(candidates) == 1 and last_failure is not None:
            raise last_failure
        raise ProviderError(
            "All eligible providers are unavailable. Use /providers to check their status.", "unavailable"
        )

    def validate_model(self) -> None:
        def validate(route: Route) -> None:
            self._get(route)

        self._route(validate)

    def _has_credential(self, payload: LLMRequest | LLMResponse) -> bool:
        if not self._secrets:
            return False

        def contains(value: object) -> bool:
            if isinstance(value, str):
                return any(secret in value for secret in self._secrets)
            if isinstance(value, bytes):
                return any(secret.encode() in value for secret in self._secrets)
            if isinstance(value, dict):
                return any(contains(key) or contains(item) for key, item in value.items())
            if isinstance(value, (tuple, list)):
                return any(contains(item) for item in value)
            if isinstance(value, BaseModel):
                return contains(value.model_dump(mode="python"))
            return False

        states = (payload.provider_state,) if isinstance(payload, LLMResponse) else tuple(
            exchange.response.provider_state for exchange in payload.tool_exchanges
        )
        return contains(payload) or contains(states)

    def _generate(self, route: Route, request: LLMRequest, on_text=None) -> LLMResponse:
        budget = voice_budget.get()
        if budget is not None:
            budget.check()
        provider = self._get(route, request.turn_id)
        request_id = uuid4().hex

        def generate() -> LLMResponse:
            if budget is not None:
                budget.check()
            pending = ""
            exposed = False
            hold = max(map(len, self._secrets), default=1) - 1

            def emit(delta: str):
                nonlocal pending, exposed
                pending += delta
                if any(secret in pending for secret in self._secrets):
                    raise ProviderError("The stream was stopped because it contained a configured credential.", "safety")
                count = len(pending) - hold
                if count > 0:
                    visible, pending = pending[:count], pending[count:]
                    exposed = True
                    on_text(visible)

            try:
                result = provider.generate(request) if on_text is None else provider.generate_stream(request, emit)
                if budget is not None:
                    budget.check()
                if self._has_credential(result):
                    raise ProviderError(
                        "The provider response contained a configured credential and was discarded.",
                        "safety", retry_attempts=result.retry_attempts,
                    )
                if pending:
                    exposed = True
                    on_text(pending)
                return result
            except ProviderError as exc:
                if exposed:
                    raise StreamInterrupted(str(exc), exc.category, retry_attempts=exc.retry_attempts,
                                            retry_after=exc.retry_after) from None
                raise

        result = self._attempt(route, "generate", generate, request.turn_id, request_id)
        return result.model_copy(update={
            "provider_name": route.provider, "model_name": self._model(route), "request_id": request_id,
        })

    def generate(self, request: LLMRequest) -> LLMResponse:
        return self._respond(request)

    def generate_stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        return self._respond(request, on_text)

    def _respond(self, request: LLMRequest, on_text=None) -> LLMResponse:
        if self._has_credential(request):
            raise ProviderError("Remove API credentials from the conversation before sending it.")
        if request.tool_exchanges:
            first = request.tool_exchanges[0].response
            route = next((route for route in self._instances
                          if route.provider == first.provider_name and self._model(route) == first.model_name), None)
            if route is None or any(
                exchange.response.provider_name != route.provider or exchange.response.model_name != first.model_name
                for exchange in request.tool_exchanges
            ):
                raise ProviderError("Tool continuation has an invalid provider or model.")
            return self._generate(route, request, on_text)
        return self._route(lambda route: self._generate(route, request, on_text), request.turn_id)

    def close(self) -> None:
        for provider in self._instances.values():
            provider.close()
