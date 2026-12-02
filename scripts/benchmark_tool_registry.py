"""Measure offline registry and provider payload construction with fixed inputs."""

import json
import tracemalloc
from gc import collect
from hashlib import sha256
from statistics import median
from time import perf_counter
from unittest.mock import patch

import httpx
from pydantic import BaseModel, Field

from neon.core.agent import DESKTOP_PLAN, MANAGE_WINDOW, OPEN_APPLICATION, RESTORE_PREVIOUS, NeonAgent
from neon.core.config import Settings
from neon.desktop.input.controls import InputTurn
from neon.llm.base import LLMRequest, LLMResponse, Message
from neon.llm.openrouter import OpenRouterProvider
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry


class SyntheticArguments(BaseModel):
    target: str = Field(min_length=1, max_length=100, description="Local benchmark target.")
    values: list[int] = Field(default_factory=list, max_length=8)


def synthetic_registry(count):
    registry = ToolRegistry()
    for index in range(count):
        registry.tool(
            f"synthetic_{index:03}", "Synthetic benchmark declaration.", SyntheticArguments,
            category="benchmark", permission=PermissionLevel.READ_ONLY, capabilities=frozenset({"system"}),
        )(lambda **_: None)
    return registry


def milliseconds(operation, samples):
    elapsed = []
    for _ in range(samples):
        start = perf_counter()
        operation()
        elapsed.append((perf_counter() - start) * 1000)
    return round(median(elapsed), 3)


def cache_memory(factory):
    """Trace cache fill separately from timing. Exclude the registry and discarded copies."""
    registry = factory()
    collect()
    tracemalloc.start()
    try:
        registry.definitions()
        _, cold_peak = tracemalloc.get_traced_memory()
        collect()
        retained, _ = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        registry.definitions()
        _, warm_peak = tracemalloc.get_traced_memory()
        return {
            "cache_retained_bytes": retained,
            "cold_peak_extra_bytes": cold_peak,
            "warm_copy_peak_extra_bytes": warm_peak - retained,
        }
    finally:
        tracemalloc.stop()


def measure(factory, provider, samples=21):
    registry = factory()
    names = [tool.name for tool in registry.discover()]
    messages = (Message(role="user", text="Offline registry benchmark."),)
    fixtures = [factory() for _ in range(samples)]
    cold = milliseconds(lambda: fixtures.pop().definitions(), samples)
    registry.definitions()

    def toggle():
        registry.set_enabled(names[-1], False)
        registry.definitions()
        registry.set_enabled(names[-1], True)
        registry.definitions()

    def payload(definitions):
        request = LLMRequest(messages=messages, tools=definitions)
        return json.dumps(provider._payload(request), ensure_ascii=False, separators=(",", ":")).encode()

    workflow_definitions = OPEN_APPLICATION, MANAGE_WINDOW, DESKTOP_PLAN, RESTORE_PREVIOUS
    serialized = payload(registry.definitions())
    report = {
        "tools": len(names),
        "cold_ms": cold,
        "warm_ms": milliseconds(registry.definitions, samples),
        "disable_then_enable_ms": milliseconds(toggle, samples),
        "request_ms": milliseconds(lambda: payload(registry.definitions()), samples),
        "payload_bytes": len(serialized),
        "payload_sha256": sha256(serialized).hexdigest(),
        "all_declarations_sha256": sha256(payload((*registry.definitions(), *workflow_definitions))).hexdigest(),
    }
    executor = ToolExecutor(registry, PermissionPolicy(), lambda *_: None)
    agent = NeonAgent(provider, executor=executor, max_history_turns=0)

    def mock_generate(request):
        json.dumps(provider._payload(request), ensure_ascii=False, separators=(",", ":"))
        return LLMResponse(text="Offline benchmark response.")

    with patch.object(provider, "generate", mock_generate), patch.object(InputTurn, "capture", return_value=None):
        agent.respond(messages[0].text)
        report["mock_turn_ms"] = milliseconds(lambda: agent.respond(messages[0].text), samples)
    return report | cache_memory(factory)


def main():
    def reject_network(_):
        raise AssertionError("The offline benchmark must not send an HTTP request.")

    provider = OpenRouterProvider(
        Settings(LLM_PROVIDER="openrouter", OPENROUTER_API_KEY="benchmark-placeholder",
                 OPENROUTER_MODEL="example/free-model:free"),
    )
    provider._client.close()
    provider._client = httpx.Client(transport=httpx.MockTransport(reject_network))
    provider._endpoint = "benchmark-endpoint"
    try:
        reports = [measure(factory, provider) for factory in (
            create_tool_registry, lambda: synthetic_registry(208), lambda: synthetic_registry(500),
        )]
        print(json.dumps(reports, indent=2))
    finally:
        provider.close()


if __name__ == "__main__":
    main()
