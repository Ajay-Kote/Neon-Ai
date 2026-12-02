"""Offline benchmark for provider attempts, fallback and tool continuation."""

import json
from statistics import median
from time import perf_counter
from unittest.mock import Mock

import httpx

from neon.core.agent import NeonAgent, ToolSequenceError
from neon.core.config import Settings
from neon.llm.base import LLMProvider, LLMRequest, LLMResponse, Message, ProviderError
from neon.llm.gemini import GeminiProvider
from neon.llm.router import LLMRouter
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry
from scripts.gemini_diagnostic import mocked_response

REQUEST = LLMRequest(messages=(Message(role="user", text="Battery ke baare mein batao."),))


def sample(scenario):
    counts = {"primary_generation": 0, "validation": 0, "alternate_generation": 0, "executions": 0}

    def handle(request):
        if request.method == "GET":
            counts["validation"] += 1
            return mocked_response(request)
        counts["primary_generation"] += 1
        attempt = counts["primary_generation"]
        if scenario == "network_retry" and attempt == 1 or scenario == "after_action" and attempt > 1:
            raise httpx.ConnectError("Synthetic connection failure.", request=request)
        if scenario == "timeout_retry" and attempt == 1:
            raise httpx.ReadTimeout("Synthetic timeout.", request=request)
        if scenario == "quota":
            return httpx.Response(429, json={"error": {"message": "Synthetic limit.", "details": [{
                "@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": "RequestsPerDay"}],
            }]}})
        if scenario == "rate_limit":
            return httpx.Response(429, json={"error": {"message": "Synthetic limit."}}, headers={"Retry-After": "2"})
        if scenario in {"fallback", "fallback_failed"}:
            return httpx.Response(503, json={"error": {"message": "Synthetic overload."}})
        if scenario == "after_action":
            return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{
                "functionCall": {"name": "synthetic_action", "id": "action-1", "args": {}},
            }]}, "finishReason": "STOP"}]})
        return mocked_response(request)

    def alternate_response(_):
        counts["alternate_generation"] += 1
        if scenario == "fallback_failed":
            raise ProviderError("Synthetic alternate unavailable.", "network")
        return LLMResponse(text="Synthetic alternate response.")

    fallback = scenario in {"fallback", "fallback_failed", "after_action"}
    settings = Settings(
        GEMINI_API_KEY="synthetic-gemini-key", GEMINI_MODEL="gemini-offline-baseline",
        GROQ_API_KEY="synthetic-groq-key", GROQ_MODEL="openai/gpt-oss-20b", GROQ_FREE_TIER_CONFIRMED=True,
        LLM_FALLBACK_ENABLED=fallback, LLM_FALLBACK_ORDER=("groq",),
    )
    alternate = Mock(spec=LLMProvider)
    alternate.generate.side_effect = alternate_response
    alternate.model = settings.GROQ_MODEL
    router = LLMRouter()
    router.register("gemini", lambda config: GeminiProvider(config, transport=httpx.MockTransport(handle)))
    router.register("groq", lambda _: alternate)
    provider = router.create(settings, routed=True)
    try:
        provider.validate_model()
        outcome = "ok"
        if scenario == "after_action":
            registry = ToolRegistry()

            @registry.tool("synthetic_action", "Record a test action.", NoArguments, category="test", capabilities=frozenset({"system"}),
                           permission=PermissionLevel.CONFIRM)
            def execute():
                counts["executions"] += 1
                return {"verified": True}

            agent = NeonAgent(provider, executor=ToolExecutor(registry, PermissionPolicy(lambda *_: True), Mock()))
            run = lambda: agent.respond("Perform the synthetic action.")
        else:
            run = lambda: provider.generate(REQUEST)
        start = perf_counter()
        try:
            durations = []
            for _ in range(31 if scenario == "success" else 1):
                request_start = perf_counter()
                run()
                durations.append((perf_counter() - request_start) * 1000)
        except ToolSequenceError as exc:
            outcome = "verified_tool_result_retained" if exc.results[0].ok else "tool_failed"
        except ProviderError as exc:
            outcome = exc.category
        elapsed = (perf_counter() - start) * 1000
        return counts | {"outcome": outcome, "total_ms": round(elapsed, 2),
                         "median_success_ms": round(median(durations[1:]), 3) if scenario == "success" else None}
    finally:
        provider.close()


if __name__ == "__main__":
    cases = ("success", "network_retry", "timeout_retry", "rate_limit", "quota",
             "fallback", "fallback_failed", "after_action")
    print(json.dumps({scenario: sample(scenario) for scenario in cases}, indent=2))
