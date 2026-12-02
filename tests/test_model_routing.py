from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest

from neon.core.config import GEMINI_PRIORITY, ProjectQuota, QuotaProfile, Settings
from neon.llm.base import LLMRequest, LLMResponse, Message, ProviderError, ToolDefinition
from neon.llm.quota import Limits, QuotaBlocked, QuotaLedger
from neon.llm.router import LLMRouter


def profile(model, **kwargs):
    return QuotaProfile(model=model, scope="test-project", free_tier_verified=True,
                        tool_calling_verified=True, **kwargs)


def request(text="hello", **kwargs):
    return LLMRequest(messages=(Message(role="user", text=text),), **kwargs)


def manager(tmp_path, **overrides):
    first, second, third = GEMINI_PRIORITY
    external = "nvidia/nemotron-3.5-lightning:free"
    qwen = "qwen/qwen3.8-27b"
    caps = dict(rpm=10, tpm=8000, rpd=20, daily_reset="rolling")
    settings = Settings(**(dict(
        GEMINI_API_KEY="gemini-test-credential", GEMINI_MODEL=first,
        OPENROUTER_API_KEY="openrouter-test-credential", OPENROUTER_MODEL=external,
        GROQ_API_KEY="groq-test-credential", GROQ_MODEL=qwen, GROQ_FREE_TIER_CONFIRMED=True,
        LLM_FALLBACK_ENABLED=True, LLM_QUOTA_DB=tmp_path / "quota.db",
        LLM_QUOTA_PROFILES={"gemini": profile(first), second: profile(second), third: profile(third),
                            "openrouter": profile(external, **caps), "groq": profile(qwen, **caps)},
    ) | overrides))
    adapters = {}
    changes = []
    router = LLMRouter()
    for name in ("gemini", "openrouter", "groq"):
        def factory(settings, name=name):
            model = getattr(settings, f"{name.upper()}_MODEL")
            adapter = adapters[model] = Mock(model=model, accounts_generation_attempts=False)
            adapter.generate.return_value = LLMResponse(text="ok")
            return adapter
        router.register(name, factory)
    routed = router.create(settings, routed=True, on_transition=lambda *change: changes.append(change))
    return routed, adapters, changes


@pytest.mark.parametrize("category", ["timeout", "overload", "rate_limit", "transient"])
def test_model_error_and_cooldown(tmp_path, category):
    routed, adapters, changes = manager(tmp_path)
    assert routed.generate(request()).model_name == GEMINI_PRIORITY[0]
    adapters[GEMINI_PRIORITY[0]].generate.side_effect = ProviderError("synthetic failure", category)
    assert routed.generate(request("namaste")).model_name == GEMINI_PRIORITY[1]
    assert routed.generate(request("नमस्ते")).model_name == GEMINI_PRIORITY[1]
    assert len(changes) == 1
    assert changes[0][:2] == ("Gemini 3.1 Flash Lite", "Gemini 3.5 Flash Lite")


@pytest.mark.parametrize("category", ["authentication", "billing", "unsupported_capability", "invalid_response"])
def test_terminal_errors_end_the_turn(tmp_path, category):
    routed, adapters, changes = manager(tmp_path)
    routed.generate(request())
    adapters[GEMINI_PRIORITY[0]].generate.side_effect = ProviderError("terminal", category)
    with pytest.raises(ProviderError, match="terminal"):
        routed.generate(request())
    assert list(adapters) == [GEMINI_PRIORITY[0]] and not changes


def test_shared_limit_and_consent(tmp_path):
    routed, adapters, changes = manager(tmp_path, LLM_FALLBACK_ENABLED=False, LLM_GEMINI_PROJECT_QUOTA={"rpm": 1})
    routed.generate(request())
    with pytest.raises(ProviderError):
        routed.generate(request())
    assert not changes and list(adapters) == [GEMINI_PRIORITY[0]]
    routed.set_fallback(True)
    assert routed.generate(request()).provider_name == "openrouter"
    assert "project_rpm" in routed.providers()[1].capacity.reasons


def test_shared_quota_is_atomic_across_models(tmp_path):
    project = ProjectQuota(rpm=2)
    caps = [Limits.from_profile("gemini", profile(model), project=project) for model in GEMINI_PRIORITY]
    barrier = Barrier(6)

    def charge(i):
        ledger = QuotaLedger(tmp_path / "shared.db")
        barrier.wait()
        try:
            ledger.charge(caps[i % 3], 10)
        except QuotaBlocked as exc:
            assert "project_rpm" in exc.capacity.reasons
            return False
        return True

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sum(pool.map(charge, range(6))) == 2


def test_project_token_and_daily_limits_cross_model_boundaries(tmp_path):
    now = [1_800_000_000.]
    ledger = QuotaLedger(tmp_path / "project.db", clock=lambda: now[0])
    project = ProjectQuota(tpm=10, rpd=2)
    primary, secondary, backup = [Limits.from_profile("gemini", profile(m), project=project) for m in GEMINI_PRIORITY]
    ledger.charge(primary, 8)
    assert ledger.capacity(secondary, 3).reasons == ("project_tpm",)
    ledger.charge(secondary, 2)
    now[0] += 60
    assert ledger.capacity(backup).reasons == ("project_rpd",)
    now[0] += 86400
    assert not ledger.capacity(backup).reasons


def test_failed_secondary_continuation_preserves_one_authorized_action(tmp_path):
    from neon.core.agent import NeonAgent, ToolSequenceError
    from neon.llm.base import ToolCall
    from neon.security.permissions import PermissionLevel, PermissionPolicy
    from neon.tools.builtin import NoArguments
    from neon.tools.execution import ToolExecutor
    from neon.tools.registry import ToolRegistry

    routed, adapters, _ = manager(tmp_path)
    routed.generate(request())
    adapters[GEMINI_PRIORITY[0]].generate.side_effect = ProviderError("timeout", "timeout")
    routed.generate(request())
    owner = adapters[GEMINI_PRIORITY[1]]
    owner.generate.side_effect = [LLMResponse(tool_calls=(ToolCall(name="test_action", id="once"),)),
                                  ProviderError("continuation timeout", "timeout")]
    registry = ToolRegistry()
    action = Mock(return_value={"verified": True})
    registry.tool("test_action", "Synthetic action", NoArguments, category="test", capabilities=frozenset({"system"}),
                  permission=PermissionLevel.CONFIRM)(action)
    confirm = Mock(return_value=True)
    agent = NeonAgent(routed, executor=ToolExecutor(registry, PermissionPolicy(confirm), Mock()))
    with pytest.raises(ToolSequenceError):
        agent.respond("Perform the test action")
    action.assert_called_once_with()
    confirm.assert_called_once()
    assert set(adapters) == set(GEMINI_PRIORITY[:2])


def test_missing_credentials_and_groq_desktop_skip(tmp_path):
    routed, adapters, _ = manager(tmp_path, GEMINI_API_KEY=None, OPENROUTER_API_KEY=None)
    tools = tuple(ToolDefinition(name=f"tool_{i}", description="desktop", parameters={}) for i in range(55))
    with pytest.raises(ProviderError, match="All eligible"):
        routed.generate(request("desktop ka kaam karo", tools=tools))
    assert not adapters and len(tools) == 55
    assert routed.generate(request("battery kitni hai", workload_hint="read_only", tools=tools[:1])).provider_name == "groq"


def test_empty_profiles_fail_before_client_creation(tmp_path):
    routed, adapters, changes = manager(tmp_path, LLM_QUOTA_PROFILES={})
    with pytest.raises(ProviderError, match="All eligible"):
        routed.generate(request())
    assert not adapters and not changes


def test_mismatched_first_use_catalog_entry_falls_back_without_charging(tmp_path):
    import httpx

    from neon.llm.gemini import GeminiProvider

    primary, secondary, backup = GEMINI_PRIORITY
    now = [1_800_000_000.]
    wire = []

    def handle(req):
        model = req.url.path.rsplit("/", 1)[-1].split(":")[0]
        wire.append((req.method, model))
        if req.method == "GET":
            returned = backup if model == primary and now[0] == 1_800_000_000. else model
            return httpx.Response(200, json={"name": f"models/{returned}",
                                             "supportedGenerationMethods": ["generateContent"]})
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
        })

    settings = Settings(GEMINI_MODEL=primary, GEMINI_API_KEY="test-credential",
                        LLM_FALLBACK_ENABLED=False, LLM_QUOTA_DB=tmp_path / "quota.db",
                        LLM_QUOTA_PROFILES={"gemini": profile(primary), secondary: profile(secondary)})
    router = LLMRouter()
    router.register("gemini", lambda config: GeminiProvider(config, transport=httpx.MockTransport(handle)))
    notify = Mock()
    routed = router.create(settings, routed=True, quota_clock=lambda: now[0], on_transition=notify)
    try:
        assert routed.generate(request()).model_name == secondary
        assert routed.providers()[0].capacity.used == (0, 0, 0)
        assert routed.generate(request()).model_name == secondary
        notify.assert_not_called()
        now[0] += 60
        assert routed.generate(request()).model_name == primary
        assert wire == [("GET", primary), ("GET", secondary), ("POST", secondary), ("POST", secondary),
                        ("GET", primary), ("POST", primary)]
        notify.assert_called_once_with("Gemini 3.5 Flash Lite", "Gemini 3.1 Flash Lite", "Primary recovered")
    finally:
        routed.close()


def test_openrouter_reported_remaining_is_shared_across_processes(tmp_path):
    cap = Limits.from_profile("openrouter", profile("example/free:free", rpm=20, tpm=8000, rpd=50))
    now = 1_800_000_000.
    ledger = QuotaLedger(tmp_path / "snapshot.db", clock=lambda: now)
    ledger.observe_daily_remaining(cap, now, 1)
    ledger.charge(cap, 20)
    second = QuotaLedger(ledger.path, clock=lambda: now)
    with pytest.raises(QuotaBlocked) as stopped:
        second.charge(cap, 20)
    assert stopped.value.capacity.reasons == ("rpd",)


@pytest.mark.parametrize(("workload", "seconds", "expected"), [
    ("conversation", 1., 10.), ("read_only", 7., 14.), ("desktop", 1., 20.), ("desktop", 19., 30.),
])
def test_bounded_observed_timeout(tmp_path, workload, seconds, expected):
    from neon.llm.request_budget import _budget

    routed, adapters, _ = manager(tmp_path)
    turn = request(workload_hint=workload)
    routed.generate(turn)
    routed._latencies[workload].extend([seconds] * 6)
    seen = []

    def respond(_):
        seen.append(_budget.get().policy.attempt_seconds)
        return LLMResponse(text="done")

    adapters[GEMINI_PRIORITY[0]].generate.side_effect = respond
    routed.generate(turn)
    assert seen == [expected]


@pytest.mark.parametrize(("payload_limit", "account_remaining", "expected"), [
    (1024, 1, ["GET", "GET", "POST"]), (10, 2, ["GET", "GET"]), (1024, 0, ["GET"]),
])
def test_openrouter_wire_and_account_preflight(tmp_path, monkeypatch, payload_limit, account_remaining, expected):
    import httpx

    model = "nvidia/nemotron-3.5-lightning:free"
    calls = []

    def handle(req):
        calls.append(req.method)
        if req.url.path.endswith("/key"):
            data = {"is_free_tier": True, "free_model_daily_requests": {
                "used": 2 - account_remaining, "limit": 2, "remaining": account_remaining,
            }}
        elif req.method == "GET":
            data = {"id": model, "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "endpoints": [{"tag": "fixture", "model_id": model, "context_length": 8192,
                                   "pricing": {"prompt": "0", "completion": "0"},
                                   "supported_parameters": ["tools", "tool_choice", "max_tokens"]}]}
        else:
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
        return httpx.Response(200, json={"data": data})

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(**kw, transport=httpx.MockTransport(handle)))
    settings = Settings(GEMINI_MODEL=GEMINI_PRIORITY[0], OPENROUTER_MODEL=model, OPENROUTER_API_KEY="test-secret",
                        LLM_FALLBACK_ENABLED=True, LLM_QUOTA_DB=tmp_path / "ledger.db",
                        LLM_QUOTA_PROFILES={"openrouter": profile(model, rpm=10, tpm=8000, rpd=20,
                                                                  payload_bytes=payload_limit)})
    routed = LLMRouter().create(settings, routed=True)
    try:
        if "POST" in expected:
            assert routed.generate(request()).provider_name == "openrouter"
        with pytest.raises(ProviderError):
            routed.generate(request())
        assert calls == expected
    finally:
        routed.close()
