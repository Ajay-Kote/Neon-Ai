"""Offline context benchmark over synthetic conversations and tool continuations."""

import json
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

from google.genai import types
import httpx

from neon.core.agent import NeonAgent
from neon.core.config import Settings
from neon.llm.base import LLMResponse, Message, ToolCall, ToolExchange, ToolResult
from neon.llm.gemini import GeminiProvider
from neon.llm.groq import GroqProvider
from neon.llm.provider_diagnostics import json_size, request_sizes
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor
from neon.utils import timing
from scripts.gemini_diagnostic import mocked_response

TURNS = (1, 5, 10, 20, 50)
SCENARIOS = {
    "general_en": ("Explain topic {i} for my local science club.", "Explain it using an outdoor example."),
    "desktop_hinglish": ("Notepad ki window ko minimize karo, test number {i}.", "Chrome ki window bhi minimize karo."),
    "multi_action_hi": ("नोटपैड खोलो और आवाज़ कम करो। परीक्षण {i}।", "कैलकुलेटर खोलो और आवाज़ कम करो।"),
    "contextual_en": ("Explain the document workflow, example {i}.", "Continue the previous task."),
    "large_tool_en": ("Explain Windows desktop support, test {i}.", "What desktop features currently work?"),
    "confirmation_hinglish": ("Report {i} ko recycle bin me bhejne ka workflow samjhao.", "Move the report to the Recycle Bin."),
}


def transcript(name, prior_count):
    prompt, _ = SCENARIOS[name]
    answer = {
        "general_en": "The example uses observations collected outdoors and compares the results with a indoor control. "
                      "Temperature, timing and location are important variables to track. ",
        "desktop_hinglish": "Notepad minimize ho gaya. ",
        "multi_action_hi": "नोटपैड खुल गया और आवाज़ कम हुई। ",
        "contextual_en": "I outlined the draft and listed the checkpoints for verifying and preparing the final delivery. ",
        "large_tool_en": "I checked the capabilities and explained which desktop features have verified prerequisites. ",
        "confirmation_hinglish": "Maine process samjhaya aur bataya ki confirmation kaise kaam karta hai. ",
    }[name]
    for index in range(prior_count):
        marker = f"Checkpoint {index}."
        request = ("My preference is to use the term Northstar." if index == 0 else
                   prompt.format(i=index))
        repeats = 4 if name in {"general_en", "contextual_en", "large_tool_en"} else 1
        yield Message(role="user", text=request)
        yield Message(role="assistant", text=marker + " " + (answer * repeats).strip())


def synthetic_result(name):
    if name == "large_tool_en":
        reason = "The current Windows session has no verified interactive desktop for this feature."
        return ToolResult(id="synthetic-call", name="get_desktop_capabilities", ok=True, value={
            "target": "local_host", "verification": "partial",
            "capabilities": {f"synthetic_feature_{i:02}": {"status": "unverified", "reason": reason}
                             for i in range(32)},
        })
    if name == "confirmation_hinglish":
        return ToolResult(id="synthetic-call", name="delete_item", ok=False, status="confirmation_required",
                          error="Confirmation is required.", value={"path": r"C:\Synthetic\report.txt"})
    return None


def serialize(request, result, gemini, chat, sent):
    if result is not None:
        arguments = {"selection": 1} if result.name == "delete_item" else {}
        call = ToolCall(name=result.name, id=result.id, arguments=arguments)
        response = LLMResponse(tool_calls=(call,))
        gemini_state = types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(
            name=call.name, id=call.id, args=call.arguments,
        ))])
        chat_state = {"owner": chat, "message": {"role": "assistant", "tool_calls": [{
            "id": call.id, "type": "function", "function": {"name": call.name, "arguments": json.dumps(arguments)},
        }]}}
        def with_state(state):
            return request.model_copy(update={"tool_exchanges": (ToolExchange(
                response=response.model_copy(update={"provider_state": state}), results=(result,),
            ),)})
    else:
        def with_state(_):
            return request
        gemini_state = chat_state = None
    gemini.generate(with_state(gemini_state))
    chat_body = httpx.Request("POST", "https://benchmark.invalid", json=chat._payload(with_state(chat_state))).content
    return sent[-1], chat_body


def run():
    settings = Settings(GEMINI_API_KEY="benchmark-placeholder", GEMINI_MODEL="gemini-3.1-flash-lite",
                        GROQ_API_KEY="benchmark-placeholder", GROQ_MODEL="openai/gpt-oss-20b", GROQ_FREE_TIER_CONFIRMED=True)
    sent = []

    def local_http(request):
        sent.append(request.content)
        return mocked_response(request)

    gemini = GeminiProvider(settings, transport=httpx.MockTransport(local_http))
    chat = GroqProvider(settings)
    executor = ToolExecutor(create_tool_registry(), PermissionPolicy(), lambda *args, **kwargs: None)

    class Capture:
        def generate(self, request):
            self.request = request
            self.elapsed_us = (perf_counter_ns() - started) / 1000
            return LLMResponse(text="Synthetic reply.")

    rows = []
    try:
        with patch("neon.core.agent.InputTurn.capture", return_value=None):
            for name, (_, current) in SCENARIOS.items():
                result = synthetic_result(name)
                for count in TURNS:
                    capture = Capture()
                    agent = NeonAgent(capture, executor=executor)
                    history = tuple(transcript(name, count - 1))
                    times, selection_times = [], []
                    for _ in range(6):
                        agent.clear()
                        for user, reply in zip(history[::2], history[1::2], strict=True):
                            agent._remember_turn(user, reply)
                        trace = timing.Trace()
                        token = timing.active_trace.set(trace)
                        try:
                            started = perf_counter_ns()
                            agent.respond(current)
                        finally:
                            timing.active_trace.reset(token)
                        times.append(capture.elapsed_us)
                        selection_times.append(sum((event.seconds or 0) * 1_000_000 for event in trace.events
                                                   if event.stage == "Conversation context"))
                    request = capture.request
                    gemini_body, chat_body = serialize(request, result, gemini, chat, sent)
                    history_text = "\n".join(message.text for message in request.messages[:-1])
                    sizes = request_sizes(request)
                    sizes["continuation_rounds"] = int(result is not None)
                    history_bytes = sizes["history_bytes"]
                    rows.append({
                        "scenario": name, "turns_including_current": count, **sizes,
                        "history_estimated_tokens": (history_bytes + 3) // 4,
                        "gemini_request_bytes": len(gemini_body), "chat_request_bytes": len(chat_body),
                        "tool_call_bytes": json_size({"name": result.name, "id": result.id,
                                                     "arguments": {"selection": 1} if result.name == "delete_item" else {}})
                                           if result else 0,
                        "gemini_tool_result_bytes": json_size(json.loads(gemini_body)["contents"][-1]["parts"][0]
                                                             ["functionResponse"]["response"]) if result else 0,
                        "chat_tool_result_bytes": len(json.loads(chat_body)["messages"][-1]["content"].encode("utf-8"))
                                                  if result else 0,
                        "median_context_us": round(median(selection_times[1:]), 2),
                        "median_pre_provider_us": round(median(times[1:]), 2),
                        "retained_checkpoints": sum(f"Checkpoint {i}." in history_text for i in range(count - 1)),
                        "retained_first_preference": "Northstar" in history_text,
                        "retained_latest_checkpoint": count == 1 or f"Checkpoint {count - 2}." in history_text,
                        "current_request_preserved": request.messages[-1].text == current,
                        "confirmation_pair_preserved": result is None or result.name != "delete_item" or
                        all(marker in chat_body for marker in (b"synthetic-call", b"confirmation_required", b"report.txt")),
                    })
    finally:
        gemini.close()
        chat.close()
    return {"rows": rows, "provider_reported_tokens": None}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
