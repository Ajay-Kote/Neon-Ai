"""Exercise the production provider manager offline, or run a confirmed live smoke test."""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, time
from unittest.mock import patch
from uuid import uuid4

import httpx

from neon.core.agent import NeonAgent
from neon.core.config import GEMINI_PRIORITY, QuotaProfile, Settings, load_settings
from neon.llm import provider_diagnostics as diagnostics
from neon.llm.base import LLMRequest, Message, ProviderError
from neon.llm.gemini import GeminiProvider
from neon.llm.groq import FREE_TOOL_MODELS, GroqProvider
from neon.llm.openrouter import OpenRouterProvider
from neon.llm.quota import Limits, QuotaLedger, estimate_tokens
from neon.llm.router import LLMRouter
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry

GEMINI = "gemini-3.1-flash-lite"
GROQ = "qwen/qwen3.8-27b"
OPENROUTER = "nvidia/nemotron-3.5-lightning:free"
NAMES = ("gemini", "groq", "openrouter")
PROMPT = "Say hello in one short sentence."
CHAT_USAGE = {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}


class StressFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise StressFailure(message)


def short_request():
    return LLMRequest(messages=(Message(role="user", text=PROMPT),), allow_tool_calls=False,
                      output_token_limit=32, turn_id=uuid4().hex)


def report(number, now, routed, provider, events, *, failure=None):
    stamp = datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds")
    usage = " ".join(
        f"{entry.name}={entry.capacity.used[0]}/{entry.capacity.used[1]}/{entry.capacity.used[2]}"
        for entry in routed.providers() if entry.capacity is not None
    )
    reasons = [event["reason"] for event in events if event["event"] in {"provider_switch", "automatic_failback"}]
    blocked = [f"{event['provider']}: {event['reason']}" for event in events if event["event"] == "quota_blocked"]
    reason = failure or (reasons[-1] if reasons else "; ".join(blocked) or "preferred eligible route")
    outcome = "FAIL" if failure else "PASS"
    print(f"{outcome} #{number:02} {stamp} provider={provider} local RPM/TPM/RPD {usage} | {reason}")


def offline(path, *, five=False):
    now = 1_800_000_000.0

    def clock():
        return now

    profiles = {
        name: QuotaProfile(model=model, scope="offline-test", free_tier_verified=True, tool_calling_verified=True,
                           rpm=rpm, tpm=20_000, rpd=100, daily_reset="rolling")
        for name, model, rpm in zip(NAMES, (GEMINI, GROQ, OPENROUTER), (13, 4, 20), strict=True)
    }
    if five:
        for model in GEMINI_PRIORITY[1:]:
            profiles[model] = profiles["gemini"].model_copy(update={"model": model})
        profiles["openrouter"] = profiles["openrouter"].model_copy(update={"rpm": 1})
    else:
        profiles["gemini"] = profiles["gemini"].model_copy(update={"model": "gemini-offline"})
    settings = Settings(
        GEMINI_API_KEY="offline-gemini-key", GEMINI_MODEL=profiles["gemini"].model,
        GROQ_API_KEY="offline-groq-key", GROQ_MODEL=GROQ, GROQ_FREE_TIER_CONFIRMED=True,
        OPENROUTER_API_KEY="offline-openrouter-key", OPENROUTER_MODEL=OPENROUTER,
        LLM_FALLBACK_ENABLED=True, LLM_FALLBACK_ORDER=NAMES, LLM_QUOTA_PROFILES=profiles,
        LLM_QUOTA_DB=path, LLM_MAX_RETRIES=1, LLM_RETRY_BACKOFF_SECONDS=0.01,
    )
    requests = Counter()
    selections = Counter()
    actions = Counter()
    events = []
    http_timeouts = []
    gemini_wire = []
    transitions = []

    def mock_http(request):
        host = request.url.host
        provider = {"generativelanguage.googleapis.com": "gemini", "api.groq.com": "groq",
                    "openrouter.ai": "openrouter"}.get(host)
        require(provider in NAMES, "Unexpected mock endpoint.")
        kind = "validate" if request.method == "GET" else "generate"
        requests[provider, kind] += 1
        if five and provider == "gemini":
            gemini_wire.append((request.method, request.url.path.rsplit("/", 1)[-1].split(":")[0]))
        if five and provider == "gemini" and kind == "generate":
            http_timeouts.append(request.extensions["timeout"]["read"])
        if kind == "validate":
            if provider == "gemini":
                return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
            if provider == "groq":
                return httpx.Response(200, json={"data": [{"id": GROQ}]})
            if request.url.path.endswith("/key"):
                return httpx.Response(200, json={"data": {"is_free_tier": True}})
            return httpx.Response(200, json={"data": {
                "id": OPENROUTER, "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                "endpoints": [{"tag": "offline", "context_length": 131072, "model_id": OPENROUTER,
                               "pricing": {"prompt": "0", "completion": "0"},
                               "supported_parameters": ["tools", "tool_choice", "max_tokens"]}],
            }})
        if provider == "gemini":
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": "Hello."}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 2, "totalTokenCount": 10},
            })
        if not five and provider == "groq" and requests[provider, kind] == 1:
            return httpx.Response(503, json={"error": {"code": "overloaded"}})
        message = {"content": "Hello."}
        if not five and provider == "groq" and requests[provider, kind] == 3:
            message = {"tool_calls": [
                {"id": name, "type": "function", "function": {"name": name, "arguments": "{}"}}
                for name in ("approved_action", "denied_action")
            ]}
        if not five and provider == "groq" and requests[provider, kind] == 4:
            messages = json.loads(request.content)["messages"]
            require([item["tool_call_id"] for item in messages if item["role"] == "tool"]
                    == ["approved_action", "denied_action"], "Continuation lost its original tool results.")
        return httpx.Response(200, json={"choices": [{"message": message}], "usage": CHAT_USAGE})

    registry = ToolRegistry()
    for name in ("approved_action", "denied_action"):
        def execute(name=name):
            actions[name] += 1
            return {"verified": True}

        registry.tool(name, "Synthetic action.", NoArguments, category="test", capabilities=frozenset({"system"}),
                      permission=PermissionLevel.CONFIRM)(execute)

    def authorize(tool, _):
        actions[f"confirm:{tool.name}"] += 1
        return tool.name == "approved_action"

    next_number = 1

    def turn(routed, expected, operation):
        nonlocal next_number
        events.clear()
        try:
            with diagnostics.capture(events.append):
                answer = operation()
        except ProviderError as exc:
            report(next_number, now, routed, "none", events, failure=exc.category)
            raise StressFailure("Offline generation failed.") from None
        if answer.provider_name != expected or routed.active_name != expected:
            report(next_number, now, routed, answer.provider_name, events, failure=f"expected {expected}")
            raise StressFailure("Offline provider selection differed.")
        selections[expected] += 1
        attempt_events.extend(event for event in events if event["event"] == "http_attempt")
        report(next_number, now, routed, expected, events)
        next_number += 1

    attempt_events = []
    real_client = httpx.Client
    with patch.object(httpx, "Client", side_effect=lambda **kwargs: real_client(
        **{"transport": httpx.MockTransport(mock_http), **kwargs}
    )):
        router = LLMRouter()
        router.register("gemini", lambda config: GeminiProvider(config, transport=httpx.MockTransport(mock_http)))
        routed = router.create(settings, routed=True, quota_clock=clock,
                               on_transition=lambda *change: transitions.append(change))
        if five:
            expected = [GEMINI] * 13 + [GEMINI_PRIORITY[1]] * 13 + [GEMINI_PRIORITY[2]] * 4 + [OPENROUTER, GROQ]
            durations = []
            try:
                routed.validate_model()
                require(not requests, "Startup probed a quota-managed route.")
                for model in expected:
                    started = perf_counter()
                    answer = routed.generate(short_request())
                    durations.append((perf_counter() - started) * 1000)
                    require(answer.model_name == model, f"Unexpected route, expected {model}.")
                counts = (13, 13, 4)
                for model, count in zip(GEMINI_PRIORITY, counts, strict=True):
                    status = next(entry for entry in routed.providers() if entry.model == model)
                    require(status.capacity.used == (count, count * 8, count),
                            f"Incorrect model-specific ledger usage for {model}.")
                now += 60
                require(routed.generate(short_request()).model_name == GEMINI, "Primary failed to recover.")
                require(sum(requests[name, "generate"] for name in NAMES) == 33, "Unexpected generation count.")
                expected_wire = []
                for model, count in zip(GEMINI_PRIORITY, counts, strict=True):
                    expected_wire.extend([("GET", model), *([("POST", model)] * count)])
                expected_wire.append(("POST", GEMINI))
                require(gemini_wire == expected_wire, "Gemini first-use validation or dispatch sequence differs.")
                require(transitions == [
                    ("Gemini 3.1 Flash Lite", "Gemini 3.5 Flash Lite", "RPM safety threshold"),
                    ("Gemini 3.5 Flash Lite", "Gemini 3.8 Flash", "RPM safety threshold"),
                    ("Gemini 3.8 Flash", "openrouter", "RPM safety threshold"),
                    ("openrouter", "groq", "RPM safety threshold"),
                    ("groq", "Gemini 3.1 Flash Lite", "Primary recovered"),
                ], f"Unexpected route notifications: {transitions}")
            finally:
                routed.close()
            print("PASS five routes | 13 primary, 13 secondary, 4 backup, OpenRouter, Groq, primary recovered")
            print(f"Gemini primary warm median {median(durations[1:13]):.2f} ms | "
                  f"HTTP timeout cold {http_timeouts[0]:.1f} s, warm {http_timeouts[12]:.1f} s")
            return
        agent = NeonAgent(routed, executor=ToolExecutor(registry, PermissionPolicy(authorize), lambda *_args, **_kw: None))
        generate = lambda: routed.generate(short_request())
        try:
            for _ in range(13):
                turn(routed, "gemini", generate)
            ledger = QuotaLedger(path, clock=clock)
            gemini = Limits.from_profile("gemini", profiles["gemini"])
            groq = Limits.from_profile("groq", profiles["groq"])
            require(ledger.capacity(gemini).used == (13, 104, 13), "Gemini quota accounting differs.")
            turn(routed, "groq", generate)
            require(requests["gemini", "generate"] == 13, "An exhausted Gemini route dispatched.")
            turn(routed, "groq", lambda: agent.respond("Run approved_action and denied_action."))
            groq_usage = ledger.capacity(groq).used
            require(groq_usage[0] == groq_usage[2] == 4 and groq_usage[1] > 30,
                    "Groq did not charge one retry and one continuation.")
            turn(routed, "openrouter", generate)
            ledger.cooldown(gemini, "rate_limit", 90)
            now += 60
            require(ledger.capacity(gemini).reasons == ("cooldown",), "Gemini RPM did not recover before cooldown.")
            turn(routed, "groq", generate)
            now += 30
            turn(routed, "gemini", generate)
            require(any(event["event"] == "automatic_failback" for event in events), "Failback was not reported.")
        finally:
            routed.close()

    expected_attempts = {"gemini": 14, "groq": 5, "openrouter": 1}
    expected_validation = {"gemini": 1, "groq": 1, "openrouter": 2}
    require({name: requests[name, "generate"] for name in NAMES} == expected_attempts, "Extra generation dispatch.")
    require({name: requests[name, "validate"] for name in NAMES} == expected_validation, "Extra validation or probe.")
    require(actions == {"confirm:approved_action": 1, "confirm:denied_action": 1, "approved_action": 1},
            "Tool authorization was bypassed or an approved tool was replayed.")
    generation = [event for event in attempt_events if event["operation"] == "generate"]
    retries = Counter(event["provider"] for event in generation if event["attempt"] > 1)
    continuations = Counter(event["provider"] for event in generation if event["continuation_rounds"] > 0)
    tokens = Counter()
    for event in generation:
        tokens[event["provider"]] += (event.get("token_usage") or {}).get("total_tokens", 0)
    require(retries == {"groq": 1} and continuations == {"groq": 1}, "Unexpected retry or continuation count.")
    require(tokens == {"gemini": 140, "groq": 40, "openrouter": 10}, "Reported token counts differ.")
    print(f"PASS offline | selections={dict(selections)} dispatches={expected_attempts} validations={expected_validation}")
    print(f"PASS offline | retries={dict(retries)} continuations={dict(continuations)} reported_tokens={dict(tokens)} "
          "| one approved action executed, one denied")


def live(settings):
    profiles = settings.LLM_QUOTA_PROFILES
    for name in NAMES[:2]:
        profile = profiles.get(name)
        model = getattr(settings, f"{name.upper()}_MODEL") or ""
        key = getattr(settings, f"{name.upper()}_API_KEY")
        require(profile is not None and profile.free_tier_verified and profile.tool_calling_verified
                and model.removeprefix("models/") == profile.model.removeprefix("models/")
                and key is not None and bool(key.get_secret_value().strip())
                and profile.rpm and profile.tpm and profile.rpd and Limits.from_profile(name, profile),
                f"{name} needs credentials and a model-specific verified free quota profile with explicit limits.")
    require(settings.GROQ_FREE_TIER_CONFIRMED and settings.GROQ_MODEL in FREE_TOOL_MODELS,
            "Groq requires a confirmed Free plan and an eligible model.")
    require(profiles["gemini"].rpm >= 2, "Gemini's actual verified limit must allow two requests per minute.")

    print("Live smoke test sends two short Gemini requests and one Groq request, plus first-use model validation.")
    print("Verify both accounts are on the Free plan and have sufficient account-wide quota now, "
          "including use by other clients. Pause other traffic sharing these limits for the test.")
    if input("Type FREE QUOTA VERIFIED to authorize these requests: ").strip() != "FREE QUOTA VERIFIED":
        raise StressFailure("Live test cancelled before network access.")

    temporary = settings.model_copy(update={
        "LLM_PROVIDER": "gemini", "LLM_FALLBACK_ENABLED": True, "LLM_FALLBACK_ORDER": NAMES[:2],
        "OPENROUTER_MODEL_FALLBACK_ENABLED": False, "LLM_MAX_RETRIES": 0,
        "LLM_QUOTA_PROFILES": {
            "gemini": profiles["gemini"].model_copy(update={"rpm": 2}), "groq": profiles["groq"],
        },
    })
    # Keep the normal ledger so this run sees and charges against existing usage.
    ledger = QuotaLedger(temporary.LLM_QUOTA_DB)
    request = short_request()
    estimates = estimate_tokens(request)
    for name, turns in (("gemini", 2), ("groq", 1)):
        limits = Limits.from_profile(name, temporary.LLM_QUOTA_PROFILES[name])
        estimate = estimates[name == "groq"]
        available = ledger.capacity(limits, turns * estimate)
        rpm, tpm, rpd = available.remaining
        require(not available.reasons and rpm >= turns and tpm >= turns * estimate and rpd >= turns,
                f"{name} has insufficient local headroom. No network requests were made.")

    expected = "gemini"

    def guarded(name, adapter, config):
        provider = adapter(config)

        def guard(operation):
            def checked(*args):
                require(name == expected, f"Unexpected selection of {name}; dispatch stopped.")
                try:
                    return operation(*args)
                except ProviderError as exc:
                    raise StressFailure(f"{name} returned {exc.category}; live dispatch stopped.") from None

            return checked

        provider.validate_model = guard(provider.validate_model)
        provider.generate = guard(provider.generate)
        return provider

    router = LLMRouter()
    router.register("gemini", lambda config: guarded("gemini", GeminiProvider, config))
    router.register("groq", lambda config: guarded("groq", GroqProvider, config))
    routed = router.create(temporary, routed=True)
    try:
        for number, expected in enumerate(("gemini", "gemini", "groq"), 1):
            events = []
            with diagnostics.capture(events.append):
                result = routed.generate(short_request())
            require(result.provider_name == expected and bool(result.text.strip()) and not result.tool_calls,
                    f"Request {number} returned an unexpected response.")
            report(number, time(), routed, expected, events)
    finally:
        routed.close()
    print("PASS live | Gemini → Gemini → Groq | temporary limit was process-local")


def live_gemini_fallback(settings, *, retest=False):
    keys = ("gemini", *GEMINI_PRIORITY[1:])
    profiles = {}
    require((settings.GEMINI_MODEL or "").removeprefix("models/") == GEMINI
            and settings.GEMINI_API_KEY is not None and settings.GEMINI_API_KEY.get_secret_value().strip(),
            "Configure the verified Gemini primary model and credentials first.")
    for key, model in zip(keys, GEMINI_PRIORITY, strict=True):
        profile = settings.LLM_QUOTA_PROFILES.get(key)
        require(profile is not None and profile.model.removeprefix("models/") == model
                and profile.free_tier_verified and profile.tool_calling_verified
                and profile.rpm and profile.tpm and profile.rpd,
                f"{model} needs its verified free-tier quota profile with explicit account limits.")
        if not retest or model == GEMINI_PRIORITY[-1]:
            profiles[key] = profile if retest else profile.model_copy(update={"rpm_threshold": 1})
    require(len({profile.scope for profile in profiles.values()}) == 1,
            "Gemini profiles must identify the same project.")
    temporary = settings.model_copy(update={
        "LLM_PROVIDER": "gemini", "LLM_FALLBACK_ENABLED": False, "LLM_FALLBACK_ORDER": ("gemini",),
        "LLM_QUOTA_PROFILES": profiles, "LLM_MAX_RETRIES": 0,
    })

    sequence = GEMINI_PRIORITY[-1:] if retest else GEMINI_PRIORITY
    print(f"This test sends up to {len(sequence)} short, tool-free Gemini generation requests and catalog checks.")
    print("Confirm this is a Free project with sufficient quota and pause other traffic sharing it.")
    if input("Type FREE QUOTA VERIFIED to authorize these requests: ").strip() != "FREE QUOTA VERIFIED":
        raise StressFailure("Live test cancelled before network access.")

    ledger = QuotaLedger(temporary.LLM_QUOTA_DB)
    estimate = estimate_tokens(short_request())[0]
    for profile in profiles.values():
        limits = Limits.from_profile("gemini", profile, headroom=temporary.LLM_QUOTA_HEADROOM,
                                     project=temporary.LLM_GEMINI_PROJECT_QUOTA)
        require(not ledger.capacity(limits, estimate).reasons,
                f"{profile.model} lacks local headroom. No network requests were made.")

    class GuardedGemini(GeminiProvider):
        def _check_expected(self, operation, *args):
            require(self.model.removeprefix("models/") == expected,
                    f"Unexpected selection of {self.model}; dispatch stopped.")
            try:
                return operation(*args)
            except ProviderError as exc:
                raise StressFailure(f"{expected} returned {exc.category}; live dispatch stopped.") from None

        def validate_model(self):
            return self._check_expected(super().validate_model)

        def generate(self, request):
            return self._check_expected(super().generate, request)

    router = LLMRouter()
    router.register("gemini", GuardedGemini)
    routed = router.create(temporary, routed=True,
                           on_transition=lambda previous, current, reason: print(f"{previous} -> {current} | {reason}"))
    try:
        for number, expected in enumerate(sequence, 1):
            events = []
            try:
                with diagnostics.capture(events.append):
                    result = routed.generate(short_request())
            finally:
                for event in events:
                    if event["event"] != "http_attempt":
                        continue
                    limits = event.get("http_timeout_seconds") or {}
                    outcome = event.get("transport_failure") or event.get("error_category") or event.get("outcome")
                    print(f"{event['model']} {event['operation']} | {event['duration_ms']:.2f} ms"
                          f" | attempt budget {event['configured_timeout_seconds']:.3g} s"
                          f" | connect {limits.get('connect')} s, read {limits.get('read')} s"
                          f" | HTTP {event.get('http_status')}, headers {event.get('first_response_headers_ms')} ms"
                          f" | {outcome}")
            require(result.provider_name == "gemini"
                    and (result.model_name or "").removeprefix("models/") == expected
                    and bool(result.text.strip()) and not result.tool_calls,
                    f"Request {number} returned an unexpected response.")
            print(f"PASS #{number:02} | Gemini selected {expected}")
    finally:
        routed.close()
    print("PASS Gemini 3.8 live retest" if retest else "PASS Gemini-only live fallback")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="opt into a confirmed, three-request free-tier smoke test")
    mode.add_argument("--live-catalogs", action="store_true", help="read model and key metadata only for all five routes")
    mode.add_argument("--live-gemini-fallback", action="store_true", help="run a confirmed, three-request Gemini-only smoke test")
    mode.add_argument("--live-gemini-38", action="store_true", help="run one confirmed, tool-free Gemini 3.8 request")
    args = parser.parse_args(argv)
    try:
        if args.live_catalogs:
            settings = load_settings().model_copy(update={"LLM_MAX_RETRIES": 0})
            failures = 0
            for name, model, adapter in [
                *(("gemini", m, GeminiProvider) for m in GEMINI_PRIORITY),
                ("openrouter", settings.OPENROUTER_MODEL, OpenRouterProvider),
                ("groq", settings.GROQ_MODEL, GroqProvider),
            ]:
                client = None
                try:
                    client = adapter(settings.model_copy(update={f"{name.upper()}_MODEL": model}))
                    client.validate_model()
                    print(f"PASS {name} {model} | catalog validation")
                except ProviderError as exc:
                    failures += 1
                    print(f"SKIP {name} {model} | {exc.category}")
                finally:
                    if client is not None:
                        client.close()
            return int(bool(failures))
        elif args.live:
            live(load_settings())
        elif args.live_gemini_fallback:
            live_gemini_fallback(load_settings())
        elif args.live_gemini_38:
            live_gemini_fallback(load_settings(), retest=True)
        else:
            with TemporaryDirectory(prefix="neon-provider-stress-") as directory:
                offline(Path(directory) / "quota.sqlite3")
                offline(Path(directory) / "five.sqlite3", five=True)
    except StressFailure as exc:
        print(f"FAIL | {exc}")
        return 1
    except (EOFError, KeyboardInterrupt):
        print("FAIL | Test cancelled.")
        return 1
    except (ProviderError, ValueError, OSError) as exc:
        print(f"FAIL | {getattr(exc, 'category', type(exc).__name__)}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
