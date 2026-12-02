import json
from unittest.mock import Mock

import httpx
import pytest

from neon.core.config import Settings
from neon.llm import provider_diagnostics as diagnostics
from neon.llm.base import LLMRequest, Message, ProviderError, ToolDefinition
from neon.llm.gemini import GeminiProvider
from neon.llm.router import LLMRouter
from neon.llm.voice_budget import voice_request_budget
from neon.utils.provider_audit import ProviderAudit

SETTINGS = Settings(GEMINI_API_KEY="credential-never-record", GEMINI_MODEL="gemini-test")
REQUEST = LLMRequest(
    messages=(Message(role="user", text="private-prior-content"), Message(role="user", text="private-current-content")),
    system_instruction="private-system-content",
    tools=(ToolDefinition(name="local_tool", description="tool-description-private", parameters={"type": "object"}),),
)


@pytest.mark.parametrize(("status", "category"), [(400, "invalid_request"), (429, "rate_limit"), (503, "overload")])
def test_http_failure_and_retry_hint_are_metadata_only(status, category):
    wire_lengths = []

    def respond(request):
        wire_lengths.append(len(request.content))
        return httpx.Response(status, headers={"Retry-After": "41"}, json={
            "error": {"code": status, "message": "private-upstream-content"},
        })

    provider = GeminiProvider(SETTINGS, transport=httpx.MockTransport(respond))
    events = []
    try:
        with diagnostics.capture(events.append), voice_request_budget(5, 18, 1):
            with pytest.raises(ProviderError) as failure:
                provider.generate(REQUEST)
    finally:
        provider.close()
    attempt = next(row for row in events if row["event"] == "http_attempt")
    assert attempt["attempt"] == 1
    assert attempt["http_status"] == status and attempt["error_category"] == category
    assert attempt["http_sent"] is True
    assert wire_lengths == [attempt["payload_bytes"]]
    assert attempt["http_timeout_seconds"]["read"] == 5
    assert attempt["server_timeout_seconds"] == 10
    if status in {429, 503}:
        assert attempt["retry_decision"] == "server_retry_hint"
        assert failure.value.retry_after == 41
    shape = next(row for row in events if row["event"] == "request_shape")
    assert shape["tool_count"] == 1 and shape["history_messages"] == 1
    assert "private-" not in json.dumps(events)
    assert "credential-never-record" not in json.dumps(events)


@pytest.mark.parametrize(("fail", "sent"), [(httpx.ConnectError, False), (httpx.ReadTimeout, True)])
def test_transport_trace_distinguishes_connect_failure_and_timeout_after_send(fail, sent):
    def respond(request):
        if sent:
            request.extensions["trace"]("http11.send_request_body.complete", {"secret": "ignored"})
        raise fail("private upstream or socket text")

    events = []
    provider = GeminiProvider(SETTINGS, transport=httpx.MockTransport(respond))
    try:
        with diagnostics.capture(events.append), voice_request_budget(5, 18, 0), pytest.raises(ProviderError):
            provider.generate(REQUEST)
    finally:
        provider.close()
    attempt = next(row for row in events if row["event"] == "http_attempt")
    assert attempt["http_status"] is None and attempt["http_sent"] is sent
    assert attempt["transport_failure"] == ("read timeout" if sent else "connection error")
    assert "secret" not in json.dumps(events)


def test_cooldown_has_no_second_http_request_and_legacy_audit_unchanged(tmp_path):
    def send(request):
        if request.method == "GET":
            return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
        return httpx.Response(503, headers={"Retry-After": "55"}, json={"error": {"code": 503}})

    transport = Mock(side_effect=send)
    adapter = GeminiProvider(SETTINGS, transport=httpx.MockTransport(transport))
    factory = LLMRouter()
    factory.register("gemini", lambda _: adapter)
    log = tmp_path / "provider.jsonl"
    routed = factory.create(SETTINGS, routed=True, audit=ProviderAudit(log))
    try:
        with pytest.raises(ProviderError, match="overloaded"):
            routed.generate(REQUEST)
        with pytest.raises(ProviderError, match="cooldown") as cooldown:
            routed.generate(REQUEST)
        assert cooldown.value.category == "overload"
    finally:
        routed.close()
    assert transport.call_count == 2  # metadata plus one generation
    events = [json.loads(line) for line in (tmp_path / "provider-diagnostics.jsonl").read_text().splitlines()]
    assert any(row["event"] == "route_failure" and row["cooldown_seconds"] == 55 for row in events)
    rejection = next(row for row in events if row["event"] == "cooldown_rejection")
    assert rejection["http_sent"] is False
    assert not any(row["event"] == "http_attempt" and row["request_id"] == rejection["request_id"] for row in events)
    assert any(row["event"] == "fallback_eligibility" and row["reason"] == "disabled" for row in events)
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert [row["event"] for row in records] == ["configure", "validate", "generate"]
    assert "private-" not in json.dumps(events)


def test_probe_runs_all_cases_without_network_or_tool_dispatch():
    from scripts.gemini_diagnostic import run

    report = run(SETTINGS)
    assert report["transport"] == "mock_http_no_network"
    assert [result["case"] for result in report["results"]] == list("ABCDEF")
    assert all(result["outcome"] == "ok" for result in report["results"])
    typed = report["results"][4]["events"]
    voice = report["results"][5]["events"]
    assert next(row for row in typed if row["event"] == "request_shape")["history_messages"] == 24
    assert next(row for row in voice if row["event"] == "request_shape")["mode"] == "voice"
