"""Approval-gated generation benchmark with synthetic prompts and desktop receipts."""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from math import ceil
from pathlib import Path
from statistics import median
from struct import pack
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx

from neon.core.agent import NeonAgent, ToolSequenceError
from neon.core.config import ConfigurationError, Settings, load_settings
from neon.intent.router import IntentRouter, expand_groups
from neon.llm.base import Message, ProviderError, ToolResult
from neon.llm.gemini import GeminiProvider
from neon.llm.router import LLMRouter
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor
from neon.utils.timing import Trace, active_trace, measure, trace_record
from neon.voice.models import Recording, SpeechDetection
from neon.voice.pipeline import VoicePipeline
from neon.voice.stt.base import TranscriptionResult
from neon.voice.tts.base import PlaybackResult, SpeechResult, Voice
from scripts.provider_usage_report import generation, report

OUTPUT_LIMIT = 256
HOSTS = {"groq": "api.groq.com", "openrouter": "openrouter.ai"}


@dataclass(frozen=True)
class Scenario:
    name: str
    language: str
    prompt: str
    tools: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    voice: bool = False
    context: str = "short"


SCENARIOS = (
    Scenario("conversation", "en", "Explain tides in one sentence."),
    Scenario("status", "hi", "अभी बैटरी कितनी है और कितनी रैम इस्तेमाल हो रही है?",
             ("get_battery_status", "get_memory_usage"), ("system",), True),
    Scenario("launch", "hinglish", "Notepad khol do.", ("launch_application",), ("applications",)),
    Scenario("window", "en", "Maximize Notepad.", ("maximize_window",), ("windows",)),
    Scenario("contextual_restore", "en", "Restore that window.", ("restore_window",), ("windows",)),
    Scenario("multi_action", "hinglish", "Notepad kholo aur volume 35 percent kar do.",
             ("launch_application", "set_volume"), ("applications", "audio"), True),
    Scenario("long_budgeted", "en", "Explain tides in one sentence.", context="budgeted"),
    Scenario("long_unbudgeted", "en", "Explain tides in one sentence.", context="unbudgeted"),
)


class LimitReached(RuntimeError):
    pass


class Meter:
    def __init__(self, host, request_limit, token_limit, *, live):
        self.host, self.request_limit, self.token_limit = host, request_limit, token_limit
        self.live = live
        self.requests = self.tokens = 0
        self.stop = None

    def before_send(self, request):
        if request.url.host != self.host or request.url.scheme != "https":
            self.stop = "unexpected_endpoint"
        if self.stop:
            raise LimitReached(self.stop)
        if request.method != "POST":
            return
        if not (request.url.path.endswith("/chat/completions") if self.live else
                request.url.path.endswith(":generateContent")):
            self.stop = "unexpected_generation_endpoint"
        if self.requests >= self.request_limit:
            self.stop = self.stop or "generation_request_limit"
        # This is a deliberately conservative reservation, not a provider
        # tokenizer or a guarantee about provider-added input and thinking.
        if self.tokens + len(request.content) + OUTPUT_LIMIT > self.token_limit:
            self.stop = self.stop or "token_budget_reservation"
        if self.stop:
            raise LimitReached(self.stop)
        self.requests += 1

    def observe(self, row):
        if row.get("event") != "http_attempt":
            return
        if row.get("http_status") == 429 or row.get("error_category") in {
            "rate_limit", "quota", "daily_quota", "personal_rate_limit", "upstream_rate_limit", "billing",
        }:
            self.stop = "quota_or_rate_limit"
        elif row.get("error_category") in {"authentication", "configuration"}:
            self.stop = "provider_configuration"
        if generation(row) and row.get("http_requests_built"):
            total = (row.get("token_usage") or {}).get("total_tokens")
            if type(total) is int and total >= 0:
                self.tokens += total
                if self.tokens >= self.token_limit:
                    self.stop = self.stop or "reported_token_limit"
            elif self.live and row.get("http_sent") is not False:
                self.stop = self.stop or "reported_token_total_unavailable"


class Audit:
    """Keep metadata in memory and stamp it for the shared usage reporter."""

    def __init__(self, meter):
        self.meter, self.events = meter, []
        self.session_id = uuid4().hex

    def diagnostic(self, row):
        record = {"timestamp": datetime.now(timezone.utc).isoformat(), "session_id": self.session_id, **row}
        self.events.append(record)
        self.meter.observe(record)

    def __call__(self, **row):
        self.diagnostic(row)


class CappedProvider:
    def __init__(self, provider):
        self.provider = provider

    def generate(self, request):
        return self.provider.generate(request.model_copy(update={"output_token_limit": OUTPUT_LIMIT}))


APP = {"app_id": "synthetic-notepad", "name": "Notepad", "kind": "win32", "source": "Start Menu"}
WINDOW = "win_" + "1" * 32


class SimulatedDesktop(ToolExecutor):
    def execute(self, call, **kwargs):
        del kwargs
        with measure("Tool handler"):
            return self._receipt(call)

    @staticmethod
    def _receipt(call):
        window = {"window_id": WINDOW, "application": "Notepad", "state": "normal", "foreground": True}
        values = {
            "get_battery_status": {"percent": 73, "charging": False, "ac_connected": False},
            "get_memory_usage": {"percent": 50, "used_bytes": 4 * 2**30, "total_bytes": 8 * 2**30,
                                 "available_bytes": 4 * 2**30},
            "find_application": {"match_status": "found", "match_quality": "exact", "applications": [APP]},
            "launch_application": {"application": APP, "verification": "window_seen"},
            "list_open_windows": {"windows": [window], "more_windows": False, "complete": True, "next_offset": None},
            "maximize_window": {"application": APP, "window_id": WINDOW, "action": "maximize", "verification": "maximized"},
            "restore_window": {"application": APP, "window_id": WINDOW, "action": "restore", "verification": "restored"},
            "set_volume": {"percent": 35, "previous_percent": 45, "endpoint_id": "synthetic", "verification": "verified"},
        }
        value = values.get(call.name)
        return (ToolResult(name=call.name, id=call.id, ok=True, status="success", value=value) if value is not None else
                ToolResult(name=call.name, id=call.id, ok=False, status="permission_denied", error="Outside simulation."))


class MockSpeech:
    service = SimpleNamespace(check_credentials=lambda _: None)

    @staticmethod
    def start_speech(_text, *, phase_changed, finished, **_options):
        phase_changed("playing")
        playback = PlaybackResult(Voice("fixture", "Fixture", ()), 0, 0, 0, first_pcm_at=perf_counter())
        finished(SpeechResult("simulated", playback, 0, 0, False), None)


MOCK_CALLS = {
    "status": (("get_battery_status", {}), ("get_memory_usage", {})),
    "launch": (("open_application", {"query": "Notepad"}),),
    "window": (("manage_window", {"action": "maximize", "target": "Notepad"}),),
    "contextual_restore": (("restore_previous", {}),),
    "multi_action": (("desktop_plan", {"actions": [
        {"name": "open_application", "arguments": {"query": "Notepad"}, "evidence": "Notepad kholo"},
        {"name": "set_volume", "arguments": {"percent": 35}, "evidence": "volume 35 percent kar do"},
    ]}),),
}


def fixture_response(request, scenario):
    if request.method == "GET":
        return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
    body = json.loads(request.content)
    continuation = any("functionResponse" in part for part in body["contents"][-1]["parts"])
    calls = () if continuation else MOCK_CALLS.get(scenario.name, ())
    parts = [{"functionCall": {"name": name, "args": args, "id": f"synthetic-{index}"}}
             for index, (name, args) in enumerate(calls)] or [{"text": "Synthetic answer."}]
    return httpx.Response(200, json={
        "candidates": [{"content": {"parts": parts, "role": "model"}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 14, "cachedContentTokenCount": 25,
                          "thoughtsTokenCount": 4, "totalTokenCount": 138},
    })


def make_agent(provider, intent, *, unbudgeted=False):
    registry = create_tool_registry()
    return NeonAgent(
        CappedProvider(provider), executor=SimulatedDesktop(registry, PermissionPolicy(), lambda *args, **kwargs: None),
        intent_router=intent,
        max_history_bytes=0 if unbudgeted else 3072,
    )


def seed_history(agent):
    for number in range(12):
        agent._remember_turn(
            Message(role="user", text=f"Explain the fictional field study {number}."),
            Message(role="assistant", text=("The fictional study compares several ordinary measurements. " * 16).strip()),
        )


def run_case(agent, scenario):
    if not scenario.voice:
        trace = Trace()
        token = active_trace.set(trace)
        try:
            with measure("Total typed turn"):
                agent.respond(scenario.prompt)
        finally:
            active_trace.reset(token)
        return {"turn_id": trace.turn_id, "events": trace_record(trace.events), "first_device_pcm_ms": None}

    pipeline = VoicePipeline(MockSpeech(), lambda _: None, max_chars=240, diagnostics=False)
    recording = Recording(16000, pack("<h", 1000) * 4800, SpeechDetection("fixture", .06, .2, .04))
    pipeline.run(
        validate=lambda: None, capture=lambda: recording,
        transcribe=lambda *_: TranscriptionResult(
            text=scenario.prompt, provider="simulated", model="fixture", requested_language="auto",
            audio_duration=.3, latency_seconds=0,
        ),
        respond=lambda text: agent.respond(text, voice_turn=True).user_text,
        max_record_seconds=2, spoken_reply=True,
    )
    sample = pipeline.performance.last()
    result = sample.record()
    first = result["timings_seconds"].get("Interaction start to first device PCM")
    result["first_device_pcm_ms"] = first * 1000 if first is not None else None
    return result


def describe_case(scenario, events, profile, elapsed_ms, error):
    routing = next((row for row in events if row["event"] == "intent_routing"), {})
    observed = next((row for row in events if row["event"] == "intent_tool_usage"), {})
    required = set(scenario.groups)
    expected_tools = set(scenario.tools)
    successful = set(observed.get("successful_tools", ()))
    attempts = [row for row in events if generation(row)]
    ranked = routing.get("ranked", ())
    top = ranked[0][0] if ranked else None
    correct_top = (top in required if required else top == "conversation") if top is not None else None
    missing = observed.get("tools_missing_from_candidate", [])
    full, proposed = routing.get("full_declarations_bytes"), routing.get("proposed_declarations_bytes")
    complete = error is None and expected_tools <= successful
    if profile and "outcome" in profile:
        complete = complete and profile["outcome"].startswith("Completed")
    fallback_candidate = bool(routing.get("uncertain") and complete and correct_top and (
        not required or required <= expand_groups({top})
    ))
    return {
        "scenario": scenario.name, "language": scenario.language, "input_mode": "voice_simulated" if scenario.voice else "typed",
        "context": scenario.context, "outcome": "ok" if complete else "failed", "error_category": error,
        "elapsed_ms": round(elapsed_ms, 2), "profile": profile,
        "generation_attempts": len(attempts), "payload_bytes": sum(row.get("payload_bytes") or 0 for row in attempts),
        "attempts": attempts, "expected_groups": sorted(required), "missing_expected_tools": sorted(expected_tools - successful),
        "intent": {
            "proposed_groups": routing.get("groups"), "observed_groups": observed.get("actual_groups"),
            "top_group": top, "top_group_correct": correct_top, "uncertain": routing.get("uncertain"),
            "missing_from_proposal": missing, "fallback_review_candidate": fallback_candidate,
            "potential_declaration_bytes_saved": full - proposed if complete and not missing and not routing.get("uncertain")
            and required <= set(routing.get("groups", ())) and full is not None and proposed is not None else None,
        },
    }


def latency_stats(values):
    ordered = sorted(values)
    return ({"samples": len(ordered), "median": round(median(ordered), 2),
             "p95": round(ordered[ceil(.95 * len(ordered)) - 1], 2)} if ordered else None)


def profiles(rows):
    stages = {}
    for row in rows:
        profile = row["profile"] or {}
        for stage, duration in profile.get("timings_seconds", {}).items():
            stages.setdefault(stage, []).append(duration * 1000)
        for event in profile.get("events", ()):
            if event["seconds"] is not None:
                stages.setdefault(event["stage"], []).append(event["seconds"] * 1000)
    return {stage: latency_stats(values) for stage, values in sorted(stages.items())}


def long_context_comparison(rows):
    matched = {}
    for variant in ("long_budgeted", "long_unbudgeted"):
        pairs = [row for row in rows if row["scenario"] == variant and row["outcome"] == "ok"]
        if not pairs:
            return None
        matched[variant] = {
            "payload_bytes": latency_stats([row["payload_bytes"] for row in pairs]),
            "elapsed_ms": latency_stats([row["elapsed_ms"] for row in pairs]),
            "usage": report(attempt for row in pairs for attempt in row["attempts"])["sessions"],
        }
    return matched


def run(settings, *, live, request_limit, token_limit, repeats=1, approved=False):
    if live and (not approved or settings.LLM_ALLOW_PAID_MODELS or settings.LLM_PROVIDER not in HOSTS):
        raise ConfigurationError("Approve live benchmarking on an eligible free-tier provider first.")
    if not 1 <= request_limit <= 20 or token_limit <= 0 or not 1 <= repeats <= 10:
        raise ValueError("Use 1–20 requests, a positive token budget and 1–10 repeats.")
    host = HOSTS[settings.LLM_PROVIDER] if live else "generativelanguage.googleapis.com"
    meter = Meter(host, request_limit, token_limit, live=live)
    audit = Audit(meter)
    selected = SCENARIOS[0]
    settings = settings.model_copy(update={"LLM_FALLBACK_ENABLED": False, "OPENROUTER_MODEL_FALLBACK_ENABLED": False,
                                          "LLM_MAX_RETRIES": 0, "NEON_INTENT_ROUTING_MODE": "observe"})
    router = LLMRouter()
    base_router = LLMRouter()

    def factory(config):
        provider = (base_router.create(config) if live else GeminiProvider(
            config, transport=httpx.MockTransport(lambda request: fixture_response(request, selected)),
        ))
        client = provider._client if live else provider._http
        client.event_hooks["request"].insert(0, meter.before_send)
        return provider

    router.register(settings.LLM_PROVIDER, factory)
    provider = router.create(settings, routed=True, audit=audit)
    intent = IntentRouter(settings.NEON_INTENT_MODEL_DIR, mode="observe", observer=audit.diagnostic, measure_payload=True)
    rows = []
    try:
        with patch("neon.core.agent.InputTurn.capture", return_value=None):
            for _ in range(repeats):
                agent = make_agent(provider, intent)
                for selected in SCENARIOS:
                    if meter.stop or meter.requests >= request_limit:
                        break
                    if selected.context != "short":
                        agent = make_agent(provider, intent, unbudgeted=selected.context == "unbudgeted")
                        seed_history(agent)
                    previous = len(audit.events)
                    started = perf_counter()
                    profile = None
                    error = None
                    try:
                        profile = run_case(agent, selected)
                    except LimitReached as exc:
                        meter.stop = error = str(exc)
                    except ToolSequenceError:
                        error = "tool_sequence_stopped"
                    except ProviderError as exc:
                        error = exc.category
                    rows.append(describe_case(selected, audit.events[previous:], profile,
                                              (perf_counter() - started) * 1000, error))
    finally:
        provider.close()
    return {
        "mode": "live_generation_simulated_desktop_and_voice" if live else "offline_mock_every_service",
        "provider": settings.LLM_PROVIDER, "generation_request_limit": request_limit, "token_budget": token_limit,
        "generation_requests_at_send_gate": meter.requests, "stop_reason": meter.stop or (
            "generation_request_limit" if meter.requests >= request_limit else None
        ),
        "token_source": "provider_reported" if live else "synthetic_fixture_counters",
        "historical_actual_savings_available": False,
        "turn_latency_ms": latency_stats([row["elapsed_ms"] for row in rows]),
        "turn_latency_after_first_case_ms": latency_stats([row["elapsed_ms"] for row in rows[1:]]),
        "stage_latency_ms": profiles(rows),
        "provider_first_headers_ms": latency_stats(row["first_response_headers_ms"] for row in audit.events
                                                    if generation(row) and "first_response_headers_ms" in row),
        "provider_first_text_ms": latency_stats(row["first_text_ms"] for row in audit.events
                                                if generation(row) and "first_text_ms" in row),
        "first_device_pcm_ms": latency_stats([row["profile"]["first_device_pcm_ms"] for row in rows
                                            if row["profile"] and row["profile"]["first_device_pcm_ms"] is not None]),
        "successful_turns": sum(row["outcome"] == "ok" for row in rows),
        "failed_turns": sum(row["outcome"] == "failed" for row in rows),
        "controlled_long_context_comparison": long_context_comparison(rows),
        "hinglish_top_group_errors": [row["scenario"] for row in rows if row["language"] == "hinglish"
                                     and row["intent"]["top_group_correct"] is False],
        "usage": report(audit.events), "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-provider", choices=tuple(HOSTS))
    parser.add_argument("--approve-live-free-tier", action="store_true",
                        help="Explicitly approve synthetic generation requests on the selected free-tier provider.")
    parser.add_argument("--request-limit", type=int, default=20)
    parser.add_argument("--token-budget", type=int, default=160_000)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if bool(args.live_provider) != args.approve_live_free_tier:
        parser.error("Live generation requires both --live-provider and --approve-live-free-tier.")
    if not 1 <= args.request_limit <= 20 or not 1 <= args.token_budget or not 1 <= args.repeats <= 10:
        parser.error("Use 1–20 requests, a positive token budget and 1–10 repeats.")
    try:
        settings = (load_settings().model_copy(update={"LLM_PROVIDER": args.live_provider}) if args.live_provider else
                    Settings(GEMINI_API_KEY="synthetic-key", GEMINI_MODEL="gemini-fixture"))
        results = run(settings, live=bool(args.live_provider), request_limit=args.request_limit,
                      token_limit=args.token_budget, repeats=args.repeats, approved=args.approve_live_free_tier)
    except (ConfigurationError, ProviderError):
        parser.exit(2, "Benchmark setup failed. Check authorized free-tier provider configuration.\n")
    output = json.dumps(results, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
