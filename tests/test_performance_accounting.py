"""Provider-reported counters, privacy-safe timing and benchmark guardrails."""

import json

import httpx
import pytest
from google.genai import types

from neon.core.config import ConfigurationError, Settings
from neon.llm import provider_diagnostics
from neon.llm.base import LLMRequest, Message
from neon.llm.groq import GroqProvider
from neon.llm.token_usage import chat_usage, gemini_usage
from neon.utils.timing import Event
from neon.voice.performance import Sample
from scripts import benchmark_live_performance
from scripts.benchmark_live_performance import LimitReached, Meter, run
from scripts.provider_usage_report import report


def test_reported_token_components_are_preserved_without_arithmetic():
    gemini = gemini_usage(types.GenerateContentResponseUsageMetadata(
        prompt_token_count=100, candidates_token_count=17, cached_content_token_count=40,
        thoughts_token_count=8, total_token_count=125,
    ))
    chat = chat_usage({
        "prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125,
        "prompt_tokens_details": {"cached_tokens": 40}, "completion_tokens_details": {"reasoning_tokens": 8},
    })
    assert (gemini.output_tokens, chat.output_tokens) == (17, 25)
    for usage in (gemini, chat):
        assert (usage.input_tokens, usage.cached_input_tokens, usage.thinking_tokens, usage.total_tokens) == (
            100, 40, 8, 125,
        )
    assert chat_usage({"prompt_tokens": 10}).total_tokens is None
    assert chat_usage({"prompt_tokens": True}) is None


def test_chat_stream_reports_cumulative_usage_once(monkeypatch):
    def event(data):
        return b"data: " + json.dumps(data).encode() + b"\n\n"

    response = b"".join((
        event({"usage": {"prompt_tokens": 100}, "choices": [{"delta": {"content": "Synthetic"}}]}),
        event({"usage": {"prompt_tokens": 100, "completion_tokens": 25},
               "choices": [{"delta": {}, "finish_reason": "stop"}]}),
        event({"usage": {"total_tokens": 125, "completion_tokens_details": {"reasoning_tokens": 8}}, "choices": []}),
        b"data: [DONE]\n\n",
    ))
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=response)), **kwargs,
    ))
    settings = Settings(LLM_PROVIDER="groq", GROQ_MODEL="openai/gpt-oss-20b", GROQ_API_KEY="synthetic",
                        GROQ_FREE_TIER_CONFIRMED=True)
    provider = GroqProvider(settings)
    events = []
    try:
        with provider_diagnostics.capture(events.append):
            answer = provider.generate_stream(
                LLMRequest(messages=(Message(role="user", text="PRIVATE INPUT"),), turn_id="turn-a"), lambda _: None,
            )
    finally:
        provider.close()
    attempt, = events
    assert answer.usage.thinking_tokens == 8
    assert attempt["turn_id"] == "turn-a"
    assert attempt["first_response_headers_ms"] <= attempt["first_text_ms"] <= attempt["duration_ms"]
    assert attempt["token_usage"] == {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125, "thinking_tokens": 8}
    assert "PRIVATE INPUT" not in repr(events)


def test_usage_rollup_counts_attempts_once_and_skips_route_totals():
    first = {
        "event": "http_attempt", "operation": "generate", "provider": "gemini", "model": "fixture",
        "timestamp": "2026-12-01T01:00:00+00:00", "request_id": "r1", "session_id": "s", "turn_id": "t",
        "http_requests_sent": 1, "attempt": 1, "duration_ms": 10,
        "token_usage": {"input_tokens": 100, "output_tokens": 25, "cached_input_tokens": 30,
                        "thinking_tokens": 8, "total_tokens": 125},
    }
    retry = {**first, "attempt": 2, "http_requests_sent": 0, "http_requests_built": 1, "http_sent": None,
             "token_usage": None}
    continuation = {**first, "request_id": "r2", "continuation_rounds": 1, "duration_ms": 20}
    result = report([first, first, retry, continuation, {**first, "event": "request_outcome"}],
                    [{**first, "event": "fallback"}], request_limit=10, token_limit=300)
    day = result["days_utc"]["2026-12-01"]
    assert day["generation_attempts"] == 3 and day["confirmed_generation_requests"] == 2
    assert day["generation_retry_attempts"] == day["continuation_attempts"] == day["provider_fallback_attempts"] == 1
    assert day["generation_send_unknown"] == 1 and day["estimated_remaining_local_generation_requests"] == 7
    assert day["reported_tokens"]["total_tokens"] == 250 and day["estimated_remaining_local_tokens"] == 50
    assert day["peak_reported_total_tokens_per_rolling_minute"] == 250
    assert result["turns"]["s/t"]["average_reported_tokens_per_reporting_turn"] == 250
    assert result["requests"]["s/r1"]["reported_tokens"]["total_tokens"] == 125


def test_timing_export_excludes_details():
    sample = Sample("Completed", (("Total", 1.2),), (Event("Model request", .5, "PRIVATE DETAIL", False, .2),))
    assert sample.record()["events"] == [
        {"stage": "Model request", "seconds": .5, "offset_seconds": .2, "failed": False},
    ]
    assert "PRIVATE" not in json.dumps(sample.record())


def test_live_benchmark_requires_approval_and_refuses_gemini_project_billing():
    settings = Settings(GEMINI_API_KEY="synthetic", GEMINI_MODEL="gemini-fixture")
    for approved in (False, True):
        with pytest.raises(ConfigurationError):
            run(settings, live=True, approved=approved, request_limit=20, token_limit=160_000)


def test_meter_stops_next_dispatch_after_quota_or_unreported_usage():
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions", content=b"{}")
    for status in (429, 200):
        meter = Meter("api.groq.com", 20, 160_000, live=True)
        meter.before_send(request)
        meter.observe({"event": "http_attempt", "operation": "generate", "http_requests_built": 1,
                       "http_status": status, "http_sent": True})
        with pytest.raises(LimitReached):
            meter.before_send(request)
        assert meter.requests == 1


def test_offline_harness_reports_simulated_stages_and_equivalent_context_pair(tmp_path):
    settings = Settings(GEMINI_API_KEY="fixture-key-not-in-payload", GEMINI_MODEL="gemini-fixture",
                        NEON_INTENT_MODEL_DIR=tmp_path)
    result = run(settings, live=False, request_limit=20, token_limit=160_000)
    assert result["mode"] == "offline_mock_every_service"
    assert result["successful_turns"] == 8 and result["generation_requests_at_send_gate"] <= 20
    assert result["first_device_pcm_ms"]["samples"] == 2
    assert result["token_source"] == "synthetic_fixture_counters"
    pair = result["controlled_long_context_comparison"]
    assert pair["long_budgeted"]["payload_bytes"]["median"] < pair["long_unbudgeted"]["payload_bytes"]["median"]


def test_default_benchmark_cli_uses_offline_fixture_without_quota_database(tmp_path, monkeypatch, capsys):
    database = tmp_path / "quota.sqlite3"
    monkeypatch.setattr("sys.argv", ["benchmark_live_performance"])
    monkeypatch.setattr(benchmark_live_performance, "Settings", lambda **kwargs: Settings(
        **kwargs, NEON_INTENT_MODEL_DIR=tmp_path, LLM_QUOTA_DB=database,
    ))

    benchmark_live_performance.main()

    result = json.loads(capsys.readouterr().out)
    assert result["successful_turns"] == 8
    assert result["generation_requests_at_send_gate"] == 9
    assert not database.exists()
