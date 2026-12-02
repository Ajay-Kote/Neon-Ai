"""Select an LLM provider from a registry of factories."""

from collections.abc import Callable
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from threading import Lock
from time import monotonic, time
from typing import TypeVar
from uuid import uuid4

from pydantic import BaseModel

from neon.core.config import GEMINI_PRIORITY, Settings
from neon.llm import provider_diagnostics as diagnostics
from neon.llm.chat_api import ChatAPIProvider
from neon.llm.base import COOLDOWN_ERRORS, FALLBACK_ERRORS, LLMProvider, LLMRequest, LLMResponse, ProviderError
from neon.utils.provider_audit import ProviderAudit
from neon.utils.timing import measure, note
from neon.llm.voice_budget import VoiceDeadlineExceeded, voice_budget
from neon.llm.base import StreamInterrupted, prefer_provider_fallback
from neon.llm.request_budget import ProviderDeadlineExceeded, ProviderPolicy, check_provider_request, provider_request
from neon.llm.quota import (
    Capacity, Limits, QuotaBlocked, QuotaLedger, actual_tokens, charge_generation, estimate_tokens,
    observe_generation_dispatch,
)

ProviderFactory = Callable[[Settings], LLMProvider]
TransitionObserver = Callable[[str, str, str], None]
T = TypeVar("T")
MAX_PROVIDER_ATTEMPTS = 3
COOLDOWN_SECONDS = 30
TRANSITION_REASONS = {
    "project_rpm": "project RPM threshold", "project_rpd": "project daily quota",
    "project_tpm": "project token threshold", "request_size": "request exceeds verified capacity",
    "rate_limit": "rate limit", "personal_rate_limit": "rate limit", "upstream_rate_limit": "upstream rate limit",
    "quota": "quota exhausted", "daily_quota": "daily quota exhausted", "rpd": "daily quota exhausted",
    "rpm": "local request rate limit", "tpm": "local token rate limit", "cooldown": "provider cooldown",
    "timeout": "timeout", "overload": "temporary overload", "transient": "temporary provider error",
    "network": "connection failure", "model_unavailable": "model unavailable",
    "unsupported_capability": "request capability unavailable", "authentication": "access denied",
    "configuration": "provider unavailable", "billing": "billing restriction",
    "continuation_reservations": "capacity reserved for tool continuations",
}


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
        quota_clock: Callable[[], float] = time,
        on_transition: TransitionObserver | None = None,
    ) -> LLMProvider:
        factory = self._factories.get(settings.LLM_PROVIDER)
        if factory is None:
            supported = ", ".join(sorted(self._factories))
            raise ProviderError(f"Unsupported LLM_PROVIDER. Supported providers: {supported}.")
        if routed:
            return RoutedProvider(settings, self._factories, audit, quota_clock=quota_clock,
                                  on_transition=on_transition)
        return factory(settings)


@dataclass(frozen=True)
class ProviderStatus:
    name: str
    model: str | None
    status: str
    cooldown_remaining: float = 0.0
    capacity: Capacity | None = None


@dataclass(frozen=True)
class Route:
    provider: str
    model_override: str | None = None


class TurnTransitions:
    def __init__(self, primary: str, initial: str, observer: TransitionObserver) -> None:
        self.primary = primary
        self.initial = initial
        self.observer = observer
        self.dispatched: str | None = None
        self.recovery_from: str | None = None
        self.reasons: dict[str, str] = {}

    def dispatch(self, provider: str) -> None:
        previous = self.dispatched or self.initial
        if provider != self.primary and provider != previous:
            reason = self.reasons.get(previous)
            detail = TRANSITION_REASONS.get(reason, reason or "provider unavailable")
            self.observer(previous, provider, detail)
        self.dispatched = provider
        self.reasons.pop(provider, None)

    def recovered(self, provider: str) -> None:
        if provider == self.primary and self.initial != provider and self.dispatched == provider:
            self.observer(self.initial, provider, "Primary provider recovered")


class RoutedProvider(LLMProvider):
    """Route complete turns while keeping tool continuations on their owner."""

    def __init__(
        self, settings: Settings, factories: dict[str, ProviderFactory], audit: ProviderAudit | None,
        *, quota_clock: Callable[[], float] = time,
        on_transition: TransitionObserver | None = None,
    ) -> None:
        self._settings = settings
        self._policy = ProviderPolicy.from_settings(settings)
        self._factories = dict(factories)
        if any(name not in factories for name in settings.LLM_FALLBACK_ORDER):
            raise ProviderError("LLM_FALLBACK_ORDER includes an unregistered provider.", "configuration")
        self._audit = audit
        self._on_transition = on_transition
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
        self._primary = settings.LLM_PROVIDER
        self.fallback_order = settings.LLM_FALLBACK_ORDER
        self.fallback_enabled = settings.LLM_FALLBACK_ENABLED
        self._multi = (settings.GEMINI_MODEL or "").removeprefix("models/") == GEMINI_PRIORITY[0]
        if self._multi:
            self.fallback_order = tuple(name for name in ("gemini", "openrouter", "groq") if name in self.fallback_order)
        self._latencies = defaultdict(lambda: deque(maxlen=32))
        self._last_dispatch: str | None = None
        self._quota = None
        if settings.LLM_QUOTA_PROFILES or self._multi:
            self._quota = QuotaLedger(settings.LLM_QUOTA_DB, clock=quota_clock)
        self._limits = {
            name: Limits.from_profile("gemini" if name in GEMINI_PRIORITY else name, profile,
                                      headroom=settings.LLM_QUOTA_HEADROOM, project=settings.LLM_GEMINI_PROJECT_QUOTA)
            for name, profile in settings.LLM_QUOTA_PROFILES.items()
        }
        self._validation_locks = {name: Lock() for name in factories}
        self._selection_lock = Lock()
        self.last_switch_reason: str | None = None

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
        routes = [Route(name) for name in self._factories]
        if self._multi:
            routes = [Route("gemini"), *(Route("gemini", m) for m in GEMINI_PRIORITY[1:]),
                      Route("openrouter"), Route("groq")]
        for route in routes:
            name = route.provider
            if not self._multi and name == self.active_name:
                route = self._active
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
            capacity = None
            if self._quota is not None:
                issue = issue or self._quota_issue(route)
                if issue:
                    status = issue
                else:
                    try:
                        capacity = self._quota.capacity(self._limits[route.model_override or name])
                        remaining = capacity.cooldown_seconds
                        if remaining:
                            status = "cooldown"
                    except ProviderError as exc:
                        status = str(exc)
            result.append(ProviderStatus(name, self._model(route), status, remaining if not issue else 0.0, capacity))
        return tuple(result)

    def _quota_issue(self, route: Route) -> str | None:
        key = route.model_override or route.provider
        profile = self._settings.LLM_QUOTA_PROFILES.get(key)
        model = self._model(route) or ""
        if (profile is None or not profile.free_tier_verified or self._limits.get(key) is None
                or profile.model.removeprefix("models/") != model.removeprefix("models/")):
            return "Requires a verified, model-specific free-tier quota profile."
        if route.provider == "openrouter" and self._multi and not model.endswith(":free"):
            return "OpenRouter requires an explicit free model."
        if not profile.tool_calling_verified:
            return "Tool calling has not been verified for this model."
        return None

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
            check_provider_request()
            with measure(f"Route {event}", f"{route.provider} / {self._model(route)}"):
                result = operation()
            check_provider_request()
        except ProviderError as exc:
            note("Route failure", f"{route.provider} · {exc.category}", failed=True)
            if exc.retry_attempts:
                note("Route retries", f"{route.provider}: {exc.retry_attempts}")
            deadline = isinstance(exc, (ProviderDeadlineExceeded, VoiceDeadlineExceeded))
            if not deadline and not isinstance(exc, QuotaBlocked):
                self._errors[route] = exc.category
            local_voice_timeout = voice_budget.get() is not None and exc.category == "timeout" and exc.retry_after is None
            cooldown_seconds = None
            if self._quota is not None and not isinstance(exc, QuotaBlocked) and not deadline and not local_voice_timeout and (
                exc.category in COOLDOWN_ERRORS | {"model_unavailable"}
            ):
                cooldown_seconds = self._quota.cooldown(self._limits[route.model_override or route.provider], exc.category, exc.retry_after)
            elif self._quota is None and not local_voice_timeout and not deadline and (exc.category in COOLDOWN_ERRORS or (
                route.provider == "openrouter" and exc.category == "model_unavailable"
            )):
                delay = exc.retry_after if exc.retry_after is not None else (
                    86400 if exc.category == "daily_quota" else 300 if exc.category == "quota" else COOLDOWN_SECONDS
                )
                cooldown_seconds = max(1, delay)
                until = monotonic() + cooldown_seconds
                self._cooldowns[route] = until
                if route.provider == "openrouter" and exc.category in {
                    "rate_limit", "personal_rate_limit", "daily_quota", "quota",
                }:
                    self._openrouter_account_until = max(self._openrouter_account_until, until)
            diagnostics.emit("route_failure", provider=route.provider, model=self._model(route),
                             turn_id=turn_id, operation=event, error_category=exc.category,
                             cooldown_seconds=cooldown_seconds,
                             decision="cooldown_set" if cooldown_seconds is not None else
                             "local_voice_timeout_no_cooldown" if local_voice_timeout else "no_cooldown")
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
        if self._quota is not None:
            with self._validation_locks[route.provider]:
                check_provider_request()
                return self._get_or_validate(route, turn_id)
        return self._get_or_validate(route, turn_id)

    def _get_or_validate(self, route: Route, turn_id: str | None) -> LLMProvider:
        name = route.provider
        issue = self._configuration_issue(name)
        if issue:
            raise ProviderError(issue, "configuration")
        if route not in self._instances:
            settings = self._settings if route.model_override is None else self._settings.model_copy(
                update={f"{name.upper()}_MODEL": route.model_override},
            )
            self._instances[route] = self._attempt(
                route, "configure", lambda: self._factories[name](settings), turn_id,
            )
        provider = self._instances[route]
        if route not in self._validated:
            observed = self._quota.clock() if self._quota is not None else None
            with diagnostics.capture(None, uuid4().hex):
                self._attempt(route, "validate", provider.validate_model, turn_id, diagnostics.request_id.get())
            daily = getattr(provider, "daily_remaining", None)
            if name == "openrouter" and observed is not None and type(daily) is int:
                self._quota.observe_daily_remaining(self._limits[name], observed, daily)
            self._validated.add(route)
        return provider

    def switch(self, name: str) -> None:
        if name not in self._factories:
            raise ProviderError("Unknown provider. Use /providers to see registered providers.")
        route = Route(name)
        if self._quota is not None:
            issue = self._configuration_issue(name) or self._quota_issue(route)
            if issue:
                raise ProviderError(issue, "configuration")
            capacity = self._quota.capacity(self._limits[route.model_override or name])
            if "cooldown" in capacity.reasons:
                raise QuotaBlocked(capacity)
        if self._cooldown_until(route) > monotonic():
            raise ProviderError("This provider is temporarily on cooldown.", "transient")
        with provider_request(self._policy):
            self._get(route)
        self._active = route
        self._primary = name

    def set_fallback(self, enabled: bool) -> None:
        self.fallback_enabled = enabled

    def _try_models(
        self, name: str, operation: Callable[[Route], T], turn_id: str | None,
        transitions: TurnTransitions | None = None,
    ) -> tuple[T, Route]:
        primary = Route(name)
        candidates = [primary]
        if name == "openrouter" and self.model_fallback_enabled:
            candidates.extend(Route(name, model) for model in self.openrouter_fallback_order)
        failure = None
        previous = primary
        model_failures = {"upstream_rate_limit", "overload", "model_unavailable", "unsupported_capability"}
        for route in candidates:
            check_provider_request()
            now = monotonic()
            remaining = self._cooldown_until(route) - now
            if remaining > 0:
                if transitions is not None:
                    transitions.reasons.setdefault(name, "cooldown")
                diagnostics.emit("cooldown_rejection", provider=name, model=self._model(route), turn_id=turn_id,
                                 http_sent=False, cooldown_remaining_seconds=round(remaining, 3),
                                 error_category=self._errors.get(route))
                if name == "openrouter" and self._openrouter_account_until > now:
                    raise ProviderError("OpenRouter account is on cooldown. Wait before retrying.", "rate_limit",
                                        retry_after=remaining)
                category = self._errors.get(route)
                if category not in model_failures:
                    raise ProviderError(f"{name} is temporarily on cooldown.", category or "transient",
                                        retry_after=remaining)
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

    def _route(self, operation: Callable[[Route], T], turn_id: str | None = None,
               transitions: TurnTransitions | None = None) -> T:
        active = self._primary
        # An existing Gemini project is user-selected and may use account
        # billing. It is never an implicit target of a cross-provider fallback.
        alternatives = [
            name for name in self.fallback_order
            if name not in {active, "gemini"} and self._configuration_issue(name) is None
        ]
        candidates = ([active, *alternatives] if self.fallback_enabled else [active])[:MAX_PROVIDER_ATTEMPTS]
        if diagnostics.sink.get() is not None:
            for name in self._factories:
                issue = self._configuration_issue(name)
                reason = ("active" if name == active else "disabled" if not self.fallback_enabled
                          else "gemini_not_automatic_target" if name == "gemini"
                          else "outside_fallback_order" if name not in self.fallback_order
                          else "configuration" if issue else "attempt_limit" if name not in candidates
                          else "cooldown" if self._cooldown_until(Route(name)) > monotonic() else "eligible")
                diagnostics.emit("fallback_eligibility", provider=name, model=self._model(Route(name)),
                                 turn_id=turn_id, reason=reason, configuration_issue=issue,
                                 fallback_enabled=self.fallback_enabled)
        last_failure = None
        previous_name = active
        budget = voice_budget.get()
        for index, name in enumerate(candidates):
            check_provider_request()
            if name != active:
                note("Provider fallback", f"{name} / {self._model(Route(name))}")
            if name != active and self._audit is not None:
                self._audit(
                    event="fallback", provider=name, model=self._model(Route(name)), turn_id=turn_id,
                    outcome="attempted", from_provider=previous_name,
                    error=last_failure.category if last_failure else None,
                )
            previous_preference = budget.prefer_fallback if budget is not None else False
            alternate_ready = any(
                self._cooldown_until(Route(candidate)) <= monotonic() for candidate in candidates[index + 1:]
            )
            fallback_token = prefer_provider_fallback.set(alternate_ready)
            if budget is not None:
                budget.prefer_fallback = alternate_ready
            try:
                result, route = self._try_models(name, operation, turn_id, transitions)
            except (ProviderDeadlineExceeded, VoiceDeadlineExceeded, StreamInterrupted) as exc:
                diagnostics.emit("fallback_decision", provider=name, turn_id=turn_id, decision="stop",
                                 reason="stream_exposed" if isinstance(exc, StreamInterrupted) else
                                 "voice_deadline" if isinstance(exc, VoiceDeadlineExceeded) else "request_deadline")
                raise
            except ProviderError as exc:
                if transitions is not None:
                    transitions.reasons.setdefault(name, exc.category)
                diagnostics.emit("fallback_decision", provider=name, turn_id=turn_id, error_category=exc.category,
                                 decision="next_candidate" if self.fallback_enabled and index + 1 < len(candidates)
                                 and (exc.category in FALLBACK_ERRORS or name != active
                                      and exc.category in {"configuration", "authentication"}) else "stop")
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
                prefer_provider_fallback.reset(fallback_token)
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
        if self._quota is not None:
            # Quota-mode validation is lazy. Startup and recovery do not probe providers.
            return
        def validate(route: Route) -> None:
            self._get(route)

        with provider_request(self._policy), diagnostics.capture(getattr(self._audit, "diagnostic", None)):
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

    def _generate(self, route: Route, request: LLMRequest, on_text=None, *, estimated_tokens=None,
                  transitions: TurnTransitions | None = None) -> LLMResponse:
        budget = voice_budget.get()
        if budget is not None:
            budget.check()
        provider = self._get(route, request.turn_id)
        if self._multi and route.provider == "gemini":
            window = getattr(provider, "input_tokens_limit", None)
            if isinstance(window, int) and estimated_tokens > window:
                raise ProviderError("Request exceeds the Gemini input window.", "request_size")
        if self._multi and isinstance(provider, ChatAPIProvider) and estimated_tokens is not None:
            profile = self._settings.LLM_QUOTA_PROFILES[route.provider]
            size, wire_tokens = provider.request_size(request, streaming=on_text is not None)
            estimated_tokens = max(estimated_tokens, wire_tokens)
            windows = [n for n in (getattr(provider, "context_tokens", None), profile.context_tokens)
                       if isinstance(n, int) and n > 0]
            if not windows or estimated_tokens > min(windows):
                raise ProviderError("Context window unverified or too small for this request.", "request_size")
            if profile.payload_bytes and size > profile.payload_bytes:
                raise ProviderError("Request exceeds the verified payload limit.", "request_size")
        request_id = diagnostics.request_id.get() or uuid4().hex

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

            attempt_id = None

            def charge(payload=None):
                nonlocal attempt_id
                check_provider_request()
                reservation = estimated_tokens
                if self._multi and payload is not None:
                    profile = self._settings.LLM_QUOTA_PROFILES[route.model_override or route.provider]
                    if profile.payload_bytes and len(payload) > profile.payload_bytes:
                        raise ProviderError("Serialized request exceeds the verified payload limit.", "request_size")
                    # Include native continuation state which the neutral request omits.
                    if route.provider == "gemini":
                        wire_tokens = (len(payload) + 3 * sum(b >= 128 for b in payload) + 3) // 4
                        reservation = max(reservation, wire_tokens)
                        window = getattr(provider, "input_tokens_limit", None)
                        if isinstance(window, int) and reservation > window:
                            raise ProviderError("Serialized request exceeds the Gemini input window.", "request_size")
                try:
                    attempt_id = self._quota.charge(
                        self._limits[route.model_override or route.provider], reservation,
                        continuation=request.turn_id if request.tool_exchanges else None,
                    )
                except QuotaBlocked as exc:
                    self._record_block(route, request, exc.capacity)
                    raise

            dispatch = None
            if self._multi:
                def dispatch():
                    label = self._label(route)
                    with self._selection_lock:
                        previous = self._last_dispatch
                        self._last_dispatch = label
                        if transitions and previous and previous != label:
                            reason = transitions.reasons.get(previous)
                            detail = TRANSITION_REASONS.get(reason, reason or "preferred route available")
                            if reason == "rpm":
                                detail = "RPM safety threshold"
                            if label == transitions.primary:
                                transitions.recovery_from = previous
                            else:
                                transitions.observer(previous, label, detail)
            elif transitions:
                dispatch = lambda: transitions.dispatch(self._label(route))
            quota_token = charge_generation.set(charge if estimated_tokens is not None else None)
            dispatch_token = observe_generation_dispatch.set(dispatch)
            try:
                if (estimated_tokens is not None or dispatch is not None) and provider.accounts_generation_attempts is not True:
                    if estimated_tokens is not None:
                        charge()
                    if dispatch is not None:
                        dispatch()
                result = provider.generate(request) if on_text is None else provider.generate_stream(request, emit)
                if attempt_id is not None:
                    actual = actual_tokens(route.provider, result.usage)
                    if actual is not None:
                        self._quota.reconcile(attempt_id, actual)
                check_provider_request()
                if self._has_credential(result):
                    raise ProviderError(
                        "The provider response contained a configured credential and was discarded.",
                        "safety", retry_attempts=result.retry_attempts,
                    )
                if pending:
                    exposed = True
                    on_text(pending)
                if attempt_id is not None and result.tool_calls and request.turn_id:
                    self._quota.reserve_continuation(self._limits[route.model_override or route.provider], request.turn_id, estimated_tokens)
                return result
            except ProviderError as exc:
                if exposed:
                    raise StreamInterrupted(str(exc), exc.category, retry_attempts=exc.retry_attempts,
                                            retry_after=exc.retry_after) from None
                raise
            finally:
                observe_generation_dispatch.reset(dispatch_token)
                charge_generation.reset(quota_token)

        if route.provider != "gemini" and diagnostics.sink.get() is not None:
            fields = {"provider": route.provider, "model": self._model(route), "turn_id": request.turn_id,
                      "operation": "generate" if on_text is None else "stream"}
            diagnostics.emit("request_shape", **fields, **diagnostics.request_sizes(request),
                             mode="voice" if budget is not None else "typed")
            started = monotonic()
            try:
                result = self._attempt(route, "generate", generate, request.turn_id, request_id)
            except ProviderError as exc:
                diagnostics.emit("request_outcome", **fields, outcome="failed", error_category=exc.category,
                                 duration_ms=round((monotonic() - started) * 1000, 2))
                raise
            diagnostics.emit("request_outcome", **fields, outcome="ok",
                             token_usage=result.usage.model_dump() if result.usage else None,
                             duration_ms=round((monotonic() - started) * 1000, 2))
        else:
            result = self._attempt(route, "generate", generate, request.turn_id, request_id)
        return result.model_copy(update={
            "provider_name": route.provider, "model_name": self._model(route), "request_id": request_id,
        })

    def generate(self, request: LLMRequest) -> LLMResponse:
        return self._respond(request)

    def generate_stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        return self._respond(request, on_text)

    def _label(self, route: Route) -> str:
        if self._multi and route.provider == "gemini":
            return (self._model(route) or "").removeprefix("models/").replace("-", " ").title()
        return route.provider

    def _respond(self, request: LLMRequest, on_text=None) -> LLMResponse:
        policy = self._policy
        if self._multi:
            with self._selection_lock:
                samples = sorted(self._latencies[request.workload])
            floor = min(policy.attempt_seconds, self._settings.LLM_SIMPLE_TIMEOUT_FLOOR_SECONDS)
            if request.workload == "desktop":
                floor = policy.attempt_seconds
            observed = samples[int(.9 * (len(samples) - 1))] * 2 if len(samples) >= 5 else policy.attempt_seconds
            policy = replace(policy, attempt_seconds=min(policy.total_seconds, 120, max(floor, observed)))
        with (provider_request(policy, continuation=bool(request.tool_exchanges)),
              diagnostics.capture(getattr(self._audit, "diagnostic", None), uuid4().hex, request=request)):
            return self._route_request(request, on_text)

    def _route_request(self, request: LLMRequest, on_text=None) -> LLMResponse:
        if self._has_credential(request):
            diagnostics.emit("local_rejection", reason="configured_credential_in_request", http_sent=False,
                             turn_id=request.turn_id)
            raise ProviderError("Remove API credentials from the conversation before sending it.")
        if request.tool_exchanges:
            diagnostics.emit("fallback_decision", turn_id=request.turn_id, decision="continuation_pinned")
            first = request.tool_exchanges[0].response
            route = next((route for route in self._instances
                          if route.provider == first.provider_name and self._model(route) == first.model_name), None)
            if route is None or any(
                exchange.response.provider_name != route.provider or exchange.response.model_name != first.model_name
                for exchange in request.tool_exchanges
            ):
                raise ProviderError("Tool continuation has an invalid provider or model.")
            estimate = estimate_tokens(request)[route.provider != "gemini"] if self._quota is not None else None
            return self._generate(route, request, on_text, estimated_tokens=estimate)
        transitions = None
        if (self.fallback_enabled or self._multi) and self._on_transition is not None:
            transitions = TurnTransitions(self._label(Route(self._primary)), self._label(self._active), self._on_transition)
        if self._quota is not None:
            result = self._route_quota(request, on_text, transitions)
        else:
            result = self._route(lambda route: self._generate(route, request, on_text, transitions=transitions),
                                 request.turn_id, transitions)
        if transitions is not None and not self._multi:
            transitions.recovered(transitions.dispatched)
        return result

    def _record_block(self, route: Route, request: LLMRequest, capacity: Capacity) -> None:
        fields = dict(provider=route.provider, model=self._model(route), turn_id=request.turn_id,
                      reason=",".join(capacity.reasons), recovery_seconds=round(capacity.recovery_seconds, 3),
                      usage_source="local", rpm=capacity.used[0], tpm=capacity.used[1], rpd=capacity.used[2])
        diagnostics.emit("quota_blocked", **fields, http_sent=False)
        if self._audit is not None:
            self._audit(event="quota_blocked", outcome="blocked", **fields)

    def _route_quota(self, request: LLMRequest, on_text=None, transitions: TurnTransitions | None = None) -> LLMResponse:
        candidates = (self._primary,)
        if self.fallback_enabled:
            candidates += tuple(name for name in self.fallback_order if name != self._primary)
        routes = []
        for name in candidates:
            routes.append(Route(name))
            if self._multi and name == "gemini":
                routes.extend(Route(name, model) for model in GEMINI_PRIORITY[1:])
        estimates = estimate_tokens(request)
        reasons = []
        last_failure = None
        for index, route in enumerate(routes):
            name = route.provider
            label = self._label(route)
            check_provider_request()
            if (budget := voice_budget.get()) is not None:
                budget.check()
            estimate = estimates[name != "gemini"]
            issue = self._configuration_issue(name) or self._quota_issue(route)
            if not issue and self._multi:
                if name == "groq" and (request.workload == "desktop" or any(t.name == "desktop_plan" for t in request.tools)):
                    issue = "Groq is restricted to conversation and small read-only requests."
                profile = self._settings.LLM_QUOTA_PROFILES[route.model_override or name]
                if profile.context_tokens and estimates[1] > profile.context_tokens:
                    issue = "Request exceeds verified context window."
            if issue:
                if transitions is not None:
                    transitions.reasons[label] = issue
                reasons.append(f"{label}: {issue}")
                diagnostics.emit("fallback_eligibility", provider=name, model=self._model(route), turn_id=request.turn_id, reason=issue)
                continue
            capacity = self._quota.capacity(self._limits[route.model_override or name], estimate)
            if capacity.reasons:
                if transitions is not None:
                    transitions.reasons[label] = "cooldown" if "cooldown" in capacity.reasons else capacity.reasons[0]
                self._record_block(route, request, capacity)
                reasons.append(f"{label}: {', '.join(capacity.reasons)}")
                last_failure = QuotaBlocked(capacity)
                continue
            alternatives_configured = self._multi and any(
                not (self._configuration_issue(other.provider) or self._quota_issue(other))
                for other in routes[index + 1:]
            )
            preference = prefer_provider_fallback.set(alternatives_configured)
            started = monotonic()
            try:
                result = self._generate(route, request, on_text, estimated_tokens=estimate, transitions=transitions)
            except (ProviderDeadlineExceeded, VoiceDeadlineExceeded, StreamInterrupted):
                raise
            except ProviderError as exc:
                if transitions is not None:
                    if isinstance(exc, QuotaBlocked):
                        causes = exc.capacity.reasons
                        transitions.reasons[label] = "cooldown" if "cooldown" in causes else causes[0]
                    else:
                        transitions.reasons[label] = exc.category
                if exc.category not in (COOLDOWN_ERRORS | {"model_unavailable", "request_size"}):
                    raise
                reasons.append(f"{label}: {exc.category}")
                last_failure = exc
                continue
            finally:
                prefer_provider_fallback.reset(preference)
            with self._selection_lock:
                if self._multi:
                    self._latencies[request.workload].append(monotonic() - started)
                previous = self._label(self._active)
                prior_route = self._active
                self._active = route
                if transitions and transitions.recovery_from and label == transitions.primary and self._last_dispatch == label:
                    transitions.observer(transitions.recovery_from, label, "Primary recovered")
                if previous != label:
                    recovered = route == routes[0] and self.fallback_enabled
                    event = "automatic_failback" if recovered else "provider_switch"
                    reason = "primary capacity and health recovered" if recovered else "; ".join(reasons) or "provider priority"
                    self.last_switch_reason = reason
                    fields = dict(provider=name, model=self._model(route), from_provider=prior_route.provider, from_model=self._model(prior_route),
                                  turn_id=request.turn_id, reason=reason)
                    diagnostics.emit(event, **fields)
                    if self._audit is not None:
                        self._audit(event=event, outcome="ok", **fields)
            return result
        if len(candidates) == 1 and last_failure is not None:
            raise last_failure
        raise ProviderError("All eligible providers are unavailable. Use /providers to check local capacity.",
                            "unavailable")

    def close(self) -> None:
        for provider in self._instances.values():
            provider.close()

    def release_turn(self, turn_id: str) -> None:
        if self._quota is not None:
            try:
                self._quota.release_turn(turn_id)
            except ProviderError:
                # The short-lived reservation expires even when cleanup cannot reach the ledger.
                note("Provider quota", "Continuation reservation cleanup unavailable", failed=True)
