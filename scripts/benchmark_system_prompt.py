"""Measure synthetic agent requests offline. Run from the repository root."""

import json
import math
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

import httpx

from neon.core.agent import NeonAgent
from neon.core.config import Settings
from neon.core.prompts import NEON_SYSTEM_PROMPT
from neon.llm.base import LLMResponse, Message, ToolCall
from neon.llm.gemini import GeminiProvider
from neon.llm.groq import GroqProvider
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor
from scripts.gemini_diagnostic import mocked_response


def prompt_size(text):
    size = len(text.encode("utf-8"))
    return {"characters": len(text), "bytes": size, "estimated_tokens_bytes_div_4": math.ceil(size / 4)}


def run():
    settings = Settings(GEMINI_API_KEY="benchmark-placeholder", GEMINI_MODEL="gemini-3.1-flash-lite",
                        GROQ_API_KEY="benchmark-placeholder", GROQ_MODEL="openai/gpt-oss-20b", GROQ_FREE_TIER_CONFIRMED=True)
    payload_bytes = []

    def gemini_http(request):
        payload_bytes.append(len(request.content))
        return mocked_response(request)

    gemini = GeminiProvider(settings, transport=httpx.MockTransport(gemini_http))
    chat = GroqProvider(settings)
    executor = ToolExecutor(create_tool_registry(), PermissionPolicy(), lambda *args, **kwargs: None)
    durations = []
    captured = None

    class CaptureProvider:
        def generate(self, request):
            nonlocal captured
            durations.append((perf_counter_ns() - started) / 1000)
            captured = request
            return LLMResponse(text="Synthetic reply.")

    agent = NeonAgent(CaptureProvider(), executor=executor)
    no_tools = NeonAgent(CaptureProvider())
    cases = (
        ("conversation", agent, "Why do leaves change color?", (), {}),
        ("conversation_without_executor", no_tools, "Why do leaves change color?", (), {}),
        ("desktop", agent, "Minimize the Notepad window.", (), {}),
        ("multi_action", agent, "Open Notepad and lower the volume by ten points.", (), {}),
        ("contextual", agent, "Put it back.", (
            Message(role="user", text="Lower the volume by ten points."),
            Message(role="assistant", text="I lowered the playback volume."),
        ), {"contextual_output": "volume", "restore_call": ToolCall(name="set_volume", arguments={"percent": 50})}),
    )
    results = {}
    try:
        with patch("neon.core.agent.InputTurn.capture", return_value=None):
            for name, runner, text, history, context in cases:
                messages = (*history, Message(role="user", text=text))
                durations.clear()
                for _ in range(121):
                    started = perf_counter_ns()
                    runner._generate(messages, [], "benchmark-turn", (), NEON_SYSTEM_PROMPT, **context)
                gemini.generate(captured)
                chat_request = httpx.Request("POST", "https://benchmark.invalid", json=chat._payload(captured))
                results[name] = {
                    **prompt_size(captured.system_instruction),
                    "tools": len(captured.tools),
                    "gemini_request_bytes": payload_bytes[-1],
                    "chat_request_bytes": len(chat_request.content),
                    "median_pre_provider_assembly_us": round(median(durations[1:]), 2),
                }
    finally:
        gemini.close()
        chat.close()
    return {"base_prompt": prompt_size(NEON_SYSTEM_PROMPT), "cases": results, "provider_reported_tokens": None}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
