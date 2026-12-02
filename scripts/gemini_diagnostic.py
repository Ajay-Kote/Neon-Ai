"""Compare Gemini request shapes using synthetic input and a mutation-free executor.

Run from the repository root with python -m scripts.gemini_diagnostic.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median
from time import monotonic, perf_counter, sleep
from unittest.mock import patch

import httpx

from neon.core.agent import DESKTOP_PLAN, MANAGE_WINDOW, OPEN_APPLICATION, NeonAgent
from neon.core.config import ConfigurationError, load_settings
from neon.core.prompts import DETAILED_STYLE, NEON_SYSTEM_PROMPT, tool_instructions
from neon.desktop.input.controls import InputTurn
from neon.llm import provider_diagnostics as diagnostics
from neon.llm.base import LLMRequest, Message, ProviderError
from neon.llm.gemini import GeminiProvider
from neon.llm.router import LLMRouter
from neon.llm.voice_budget import voice_request_budget
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor

PROMPT = "Reply with DIAGNOSTIC OK."
HISTORY = tuple(
    Message(role=role, text=text)
    for index in range(12)
    for role, text in (
        ("user", f"Synthetic turn {index + 1}. Explain the difference between a file and a folder in two short sentences."),
        ("assistant", "A file stores data such as text or images. A folder organizes files and other folders."),
    )
)

MAX_HTTP_REQUESTS = 8
MIN_SPACING_SECONDS = 15


class ProbeStopped(Exception):
    pass


class PlanningOnlyExecutor(ToolExecutor):
    def execute(self, *args, **kwargs):
        raise ProbeStopped("tool_dispatch_blocked")


class LiveBudget:
    def __init__(self):
        self.attempts = 0
        self.consecutive_errors = 0
        self.last_request = None
        self.stop_reason = None

    def wait_for_slot(self):
        if self.last_request is not None:
            sleep(max(0, MIN_SPACING_SECONDS - (monotonic() - self.last_request)))

    def request(self, request):
        if request.url.host != "generativelanguage.googleapis.com" or request.url.scheme != "https":
            raise ProbeStopped("unexpected_endpoint")
        if self.stop_reason or self.attempts >= MAX_HTTP_REQUESTS:
            raise ProbeStopped(self.stop_reason or "http_budget_exhausted")
        self.wait_for_slot()
        self.last_request = monotonic()
        self.attempts += 1

    def observe_attempt(self, row):
        if row["event"] == "http_attempt" and row.get("http_status") is None and row.get("transport_failure"):
            self.consecutive_errors += 1
            if self.consecutive_errors >= 2:
                self.stop_reason = "repeated_transport_errors"

    def response(self, response):
        self.consecutive_errors = self.consecutive_errors + 1 if response.is_error else 0
        if response.status_code == 429:
            self.stop_reason = "rate_limit"
        elif self.consecutive_errors >= 2:
            self.stop_reason = "repeated_http_errors"
        elif response.status_code in {400, 401, 402, 403, 404}:
            self.stop_reason = "permanent_http_error"


def mocked_response(request):
    if request.method == "GET":
        return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
    return httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": "DIAGNOSTIC OK"}]}, "finishReason": "STOP"}],
    })


def history_summary(path):
    generation = []
    events = Counter()
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            event = row.get("event")
            if event in {"fallback", "model_fallback"}:
                events[event] += 1
            if row.get("provider") == "gemini" and event == "generate":
                generation.append(row)
    categories = Counter(row.get("error_category") for row in generation if row["outcome"] == "failed")
    latencies = [row["duration_ms"] for row in generation if row["outcome"] == "ok"]
    inputs = [row["token_usage"]["input_tokens"] for row in generation if row.get("token_usage")
              and isinstance(row["token_usage"].get("input_tokens"), int)]
    return {
        "gemini_generation_rows": len(generation), "failed": sum(categories.values()),
        "failures_by_category": dict(categories), "fallback_events": dict(events),
        "first_timestamp": generation[0]["timestamp"] if generation else None,
        "last_timestamp": generation[-1]["timestamp"] if generation else None,
        "recent_25_failures": dict(Counter(row.get("error_category")
                                          for row in generation[-25:] if row["outcome"] == "failed")),
        "median_success_ms": median(latencies) if latencies else None,
        "timeout_rows_10300_to_10700_ms": sum(
            row.get("error_category") == "timeout" and 10_300 <= row["duration_ms"] <= 10_700 for row in generation
        ),
        "successful_rows_over_5000_ms": sum(ms > 5000 for ms in latencies),
        "observed_input_tokens": {"min": min(inputs), "median": median(inputs), "max": max(inputs)} if inputs else None,
    }


def safe_configuration(settings, router):
    return {
        "active_provider": router.active_name, "model": router.model,
        "fallback_enabled": router.fallback_enabled, "fallback_order": router.fallback_order,
        "openrouter_model_fallback_enabled": router.model_fallback_enabled,
        "paid_models_allowed": settings.LLM_ALLOW_PAID_MODELS,
        "groq_free_plan_attested_locally": settings.GROQ_FREE_TIER_CONFIRMED,
        "openrouter_explicit_free_model": bool(settings.OPENROUTER_MODEL and settings.OPENROUTER_MODEL.endswith(":free")),
        "voice_attempt_seconds": settings.NEON_VOICE_AI_ATTEMPT_SECONDS,
        "voice_budget_seconds": settings.NEON_VOICE_AI_BUDGET_SECONDS,
        "voice_max_retries": settings.NEON_VOICE_AI_MAX_RETRIES,
        "providers": [{"name": row.name, "status": row.status} for row in router.providers()],
    }


def run(settings, *, live=False):
    factory = LLMRouter()
    config_router = factory.create(settings, routed=True)
    configuration = safe_configuration(settings, config_router)
    # Compare the same Gemini model/key under every probe; do not send to fallback providers.
    isolated = settings.model_copy(update={"LLM_PROVIDER": "gemini", "LLM_FALLBACK_ENABLED": False})
    budget = LiveBudget() if live else None
    provider = GeminiProvider(isolated, transport=None if live else httpx.MockTransport(mocked_response))
    if budget is not None:
        provider._http.event_hooks["request"].insert(0, budget.request)
        provider._http.event_hooks["response"].insert(0, budget.response)
    factory.register("gemini", lambda _: provider)
    routed = factory.create(isolated, routed=True)
    registry = create_tool_registry()
    executor = PlanningOnlyExecutor(registry, PermissionPolicy(), lambda *args, **kwargs: None)
    declarations = (*registry.definitions(), OPEN_APPLICATION, MANAGE_WINDOW, DESKTOP_PLAN)
    system = NEON_SYSTEM_PROMPT + (DETAILED_STYLE if settings.NEON_RESPONSE_STYLE == "detailed" else "")
    system += tool_instructions({tool.name for tool in declarations})
    user = Message(role="user", text=PROMPT)

    def agent_turn(voice):
        agent = NeonAgent(routed, executor=executor, response_style=settings.NEON_RESPONSE_STYLE)
        agent._history.extend(HISTORY)
        with patch.object(InputTurn, "capture", return_value=InputTurn(None)):
            if not voice:
                return agent.respond(PROMPT)
            with voice_request_budget(settings.NEON_VOICE_AI_ATTEMPT_SECONDS, settings.NEON_VOICE_AI_BUDGET_SECONDS,
                                      settings.NEON_VOICE_AI_MAX_RETRIES):
                return agent.respond(PROMPT, voice_turn=True, concise_voice=settings.NEON_VOICE_CONCISE_REPLIES,
                                     recover_tool_results=True)

    cases = {
        "A": lambda: provider.generate(LLMRequest(messages=(user,))),
        "B": lambda: provider.generate(LLMRequest(messages=(user,), system_instruction=system)),
        "C": lambda: provider.generate(LLMRequest(messages=(user,), system_instruction=system, tools=declarations)),
        "D": lambda: provider.generate(LLMRequest(messages=(*HISTORY, user), system_instruction=system, tools=declarations)),
        "E": lambda: agent_turn(False),
        "F": lambda: agent_turn(True),
    }
    results = []
    stopped = None
    consecutive_failures = 0
    try:
        for name, operation in cases.items():
            if stopped is not None:
                results.append({"case": name, "outcome": "skipped", "reason": stopped})
                continue
            events = []
            # Wait before the timed voice budget begins. Only intra-case HTTP
            # retries can spend budget on rate-limit pacing.
            if budget is not None:
                budget.wait_for_slot()
            started = perf_counter()
            def record(row):
                events.append(row)
                if budget is not None:
                    budget.observe_attempt(row)

            with diagnostics.capture(record):
                try:
                    operation()
                except ProviderError as exc:
                    category = exc.category
                    outcome = "failed"
                except ProbeStopped as exc:
                    stopped = str(exc)
                    category = stopped
                    outcome = "stopped"
                else:
                    category = None
                    outcome = "ok"
            consecutive_failures = consecutive_failures + 1 if outcome == "failed" else 0
            if consecutive_failures >= 2:
                stopped = "repeated_provider_failures"
            if budget is not None and budget.stop_reason:
                stopped = budget.stop_reason
            results.append({"case": name, "outcome": outcome, "error_category": category,
                            "elapsed_ms": round((perf_counter() - started) * 1000, 2), "events": events})
    finally:
        provider.close()
    return {"transport": "live_free_tier_attested" if live else "mock_http_no_network",
            "configuration": configuration, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-free-tier-confirmed", action="store_true",
                        help="Send synthetic requests only after verifying the configured project/model are on Gemini's free tier.")
    parser.add_argument("--audit", type=Path, default=Path("logs/provider-requests.jsonl"))
    args = parser.parse_args()
    try:
        settings = load_settings()
        if settings.GEMINI_API_KEY is None or not settings.GEMINI_MODEL:
            raise ConfigurationError("Gemini credentials and model are required.")
        if args.live_free_tier_confirmed and settings.LLM_ALLOW_PAID_MODELS:
            raise ConfigurationError("The diagnostic runner requires paid models to be disabled.")
        result = run(settings, live=args.live_free_tier_confirmed)
        if args.audit.is_file():
            result["historical_audit"] = history_summary(args.audit)
        print(json.dumps(result, ensure_ascii=True, indent=2))
    except (ConfigurationError, ProviderError):
        parser.exit(2, "Diagnostic setup failed. Verify the local Gemini configuration.\n")


if __name__ == "__main__":
    main()
