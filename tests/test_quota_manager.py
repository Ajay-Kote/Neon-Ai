from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent, ToolSequenceError
from neon.core.config import QuotaProfile, Settings
from neon.llm.base import LLMRequest, LLMResponse, Message, ProviderError, TokenUsage, ToolCall
from neon.llm.quota import Limits, QuotaBlocked, QuotaLedger
from neon.llm.router import LLMRouter
from neon.llm.voice_budget import VoiceBudget, VoiceDeadlineExceeded, voice_budget
from neon.security.permissions import PermissionLevel, PermissionPolicy
from neon.tools.builtin import NoArguments
from neon.tools.execution import ToolExecutor
from neon.tools.registry import ToolRegistry


def limits(*, rpm=10, tpm=100, rpd=100, reset="utc"):
    return Limits("test", rpm, tpm, rpd, reset)


@pytest.mark.parametrize(("elapsed", "expired"), [(59.999, False), (60, True), (60.001, True)])
def test_rolling_rpm_and_tpm_expiry_boundary(tmp_path, elapsed, expired):
    now = [1_800_000_000.0]
    ledger = QuotaLedger(tmp_path / "quota.sqlite3", clock=lambda: now[0])
    profile = limits(rpm=1, tpm=10)
    ledger.charge(profile, 10)
    now[0] += elapsed
    if expired:
        assert ledger.capacity(profile).used == (0, 0, 1)
        ledger.charge(profile, 1)
        assert ledger.capacity(profile).reasons == ("rpm",)
    else:
        with pytest.raises(QuotaBlocked) as blocked:
            ledger.charge(profile, 1)
        assert blocked.value.capacity.reasons == ("rpm", "tpm")


@pytest.mark.parametrize(("elapsed", "blocked"), [(86399.999, True), (86400, False), (86400.001, False)])
def test_rolling_rpd_expiry_boundary(tmp_path, elapsed, blocked):
    now = [1_800_000_000.0]
    ledger = QuotaLedger(tmp_path / "rolling.sqlite3", clock=lambda: now[0])
    profile = limits(rpd=1, reset="rolling")
    ledger.charge(profile, 1)
    now[0] += elapsed
    assert ledger.capacity(profile).reasons == (("rpd",) if blocked else ())


def test_daily_quota_and_restart_recovery(tmp_path):
    now = [1_800_000_000.0]
    path = tmp_path / "quota.sqlite3"
    profile = limits(rpd=1)
    QuotaLedger(path, clock=lambda: now[0]).charge(profile, 1)
    with pytest.raises(QuotaBlocked):
        QuotaLedger(path, clock=lambda: now[0]).charge(profile, 1)
    now[0] += 86401
    assert QuotaLedger(path, clock=lambda: now[0]).capacity(profile).remaining[2] == 1


def test_concurrent_charges_are_atomic(tmp_path):
    ledger = QuotaLedger(tmp_path / "quota.sqlite3")
    profile = limits(rpm=5)
    barrier = Barrier(10)

    def attempt():
        barrier.wait()
        try:
            ledger.charge(profile, 1)
            return True
        except QuotaBlocked:
            return False

    with ThreadPoolExecutor(max_workers=10) as pool:
        assert sum(pool.map(lambda _: attempt(), range(10))) == 5


def test_provider_scope_defaults_and_verified_profile_requirements():
    gemini = QuotaProfile(model="gemini-test", scope="project", free_tier_verified=True,
                          tool_calling_verified=True)
    assert (Limits.from_profile("gemini", gemini).rpm,
            Limits.from_profile("gemini", gemini).tpm,
            Limits.from_profile("gemini", gemini).rpd) == (13, 225000, 450)
    groq = QuotaProfile(model="model", scope="org", free_tier_verified=True,
                        tool_calling_verified=True, rpm=30, tpm=8000, rpd=1000, daily_reset="utc")
    assert Limits.from_profile("groq", groq).rpm == 30
    assert Limits.from_profile("groq", QuotaProfile(model="model", scope="org",
        free_tier_verified=True, tool_calling_verified=True)) is None


def test_quota_routing_fallback_to_openrouter(tmp_path):
    profiles = {
        name: QuotaProfile(model=model, scope="project", free_tier_verified=True,
                           tool_calling_verified=True, rpm=10, tpm=10000, rpd=50,
                           daily_reset="rolling")
        for name, model in (("gemini", "gemini-test"), ("groq", "model-g"), ("openrouter", "model-o"))
    }
    settings = Settings(GEMINI_API_KEY="gemini-key-secret", GEMINI_MODEL="gemini-test", GROQ_API_KEY="groq-key-secret",
                        GROQ_MODEL="model-g", GROQ_FREE_TIER_CONFIRMED=True, OPENROUTER_API_KEY="openrouter-key-secret",
                        OPENROUTER_MODEL="model-o", LLM_FALLBACK_ENABLED=True,
                        LLM_FALLBACK_ORDER=("gemini", "groq", "openrouter"),
                        LLM_QUOTA_PROFILES=profiles, LLM_QUOTA_DB=tmp_path / "ledger.sqlite3")
    router = LLMRouter()
    providers = {}
    for name in profiles:
        model = getattr(settings, f"{name.upper()}_MODEL")
        providers[name] = Mock(model=model, accounts_generation_attempts=False)
        providers[name].validate_model.return_value = None
        providers[name].generate.return_value = LLMResponse(text=name, usage=TokenUsage(total_tokens=3))
        router.register(name, lambda _, p=providers[name]: p)
    routed = router.create(settings, routed=True)
    request = LLMRequest(messages=(Message(role="user", text="hi"),))
    limits = routed._limits
    for name in ("gemini", "groq"):
        routed._quota.charge(limits[name], 10000)
    assert routed.generate(request).provider_name == "openrouter"
    assert routed.generate(request).provider_name == "openrouter"
    assert providers["openrouter"].generate.call_count == 2
    routed.close()


def test_end_to_end_rpm_failback_without_probes_or_action_replay(tmp_path):
    now = [1_800_000_000.0]
    profiles = {
        name: QuotaProfile(model=model, scope="scope", free_tier_verified=True,
                           tool_calling_verified=name != "openrouter", rpm=1, tpm=10000, rpd=50,
                           daily_reset="rolling")
        for name, model in (("gemini", "gemini-test"), ("groq", "model-g"), ("openrouter", "model-o"))
    }
    settings = Settings(GEMINI_API_KEY="gemini-secret-key", GEMINI_MODEL="gemini-test",
                        GROQ_API_KEY="groq-secret-key", GROQ_MODEL="model-g", GROQ_FREE_TIER_CONFIRMED=True,
                        OPENROUTER_API_KEY="openrouter-secret-key", OPENROUTER_MODEL="model-o",
                        LLM_FALLBACK_ENABLED=True, LLM_FALLBACK_ORDER=("groq", "openrouter"),
                        LLM_QUOTA_PROFILES=profiles, LLM_QUOTA_DB=tmp_path / "ledger.sqlite3")
    router = LLMRouter()
    providers = {}
    for name in profiles:
        model = getattr(settings, f"{name.upper()}_MODEL")
        providers[name] = Mock(model=model, accounts_generation_attempts=False)
        providers[name].validate_model.return_value = None
        providers[name].generate.return_value = LLMResponse(
            text=name, usage=TokenUsage(input_tokens=2, total_tokens=2),
        )
        router.register(name, lambda _, p=providers[name]: p)
    routed = router.create(settings, routed=True, quota_clock=lambda: now[0])
    routed.validate_model()
    actions = Mock(return_value={"complete": True})
    registry = ToolRegistry()
    registry.tool("do_action", "Record a test action.", NoArguments, category="test",
                  capabilities=frozenset({"system"}),
                  permission=PermissionLevel.CONFIRM)(actions)
    agent = NeonAgent(routed, executor=ToolExecutor(registry, PermissionPolicy(lambda *_: True), Mock()))
    gemini, groq, openrouter = (providers[name] for name in ("gemini", "groq", "openrouter"))
    gemini.generate.side_effect = [LLMResponse(tool_calls=(ToolCall(name="do_action", id="once"),))]
    with pytest.raises(ToolSequenceError, match="Local provider capacity") as stopped:
        agent.respond("Perform the action")
    assert stopped.value.results[0].value == {"complete": True}
    gemini.generate.side_effect = None
    gemini.validate_model.assert_called_once_with()
    groq.generate.assert_not_called()
    assert agent.respond("Second turn").provider_name == "groq"
    assert routed.active_name == "groq"
    with pytest.raises(ProviderError, match="All eligible providers") as unavailable:
        agent.respond("While both routes are full")
    assert unavailable.value.category == "unavailable"
    assert (gemini.generate.call_count, groq.generate.call_count) == (1, 1)
    now[0] += 60
    assert agent.respond("Third turn").provider_name == "gemini"
    assert routed.active_name == "gemini"
    assert (gemini.generate.call_count, groq.generate.call_count) == (2, 1)

    now[0] += 60
    gemini.generate.side_effect = ProviderError("Rate limited", "rate_limit", retry_after=90)
    assert agent.respond("Gemini hits a remote limit").provider_name == "groq"
    gemini.generate.side_effect = None
    now[0] += 60
    gemini_status = next(entry for entry in routed.providers() if entry.name == "gemini")
    assert gemini_status.capacity.reasons == ("cooldown",)
    assert gemini_status.cooldown_remaining == 30
    assert agent.respond("During cooldown").provider_name == "groq"
    now[0] += 30
    assert agent.respond("At cooldown expiry").provider_name == "gemini"
    assert (gemini.generate.call_count, groq.generate.call_count) == (4, 3)
    gemini.validate_model.assert_called_once_with()
    groq.validate_model.assert_called_once_with()
    openrouter.validate_model.assert_not_called()
    openrouter.generate.assert_not_called()
    actions.assert_called_once_with()
    routed.close()


def test_cooldown_expiry_and_no_authorized_capacity(tmp_path):
    now = [100.0]
    ledger = QuotaLedger(tmp_path / "cooldown.sqlite3", clock=lambda: now[0])
    profile = limits(rpm=5)
    ledger.cooldown(profile, "rate_limit", 90)
    assert "cooldown" in ledger.capacity(profile).reasons
    now[0] += 90
    assert not ledger.capacity(profile).reasons
    incompatible = QuotaProfile(model="other-model", scope="x", free_tier_verified=True,
                                tool_calling_verified=False, rpm=5, tpm=5000, rpd=10,
                                daily_reset="rolling")
    settings = Settings(GEMINI_API_KEY="gemini-secret-key", GEMINI_MODEL="gemini-test",
                        LLM_FALLBACK_ENABLED=True, LLM_QUOTA_PROFILES={"gemini": incompatible},
                        LLM_QUOTA_DB=tmp_path / "none.sqlite3")
    routed = LLMRouter().create(settings, routed=True)
    with pytest.raises(ProviderError, match="All eligible providers"):
        routed.generate(LLMRequest(messages=(Message(role="user", text="hi"),)))


def test_unconfigured_profile_is_skipped_and_deadline_is_checked(tmp_path):
    profile = QuotaProfile(model="gemini-test", scope="project", free_tier_verified=True,
                           tool_calling_verified=True, rpm=10, tpm=10000, rpd=50, daily_reset="rolling")
    settings = Settings(GEMINI_API_KEY="g", GEMINI_MODEL="gemini-test", LLM_FALLBACK_ENABLED=True,
                        LLM_FALLBACK_ORDER=("gemini",), LLM_QUOTA_PROFILES={"gemini": profile},
                        LLM_QUOTA_DB=tmp_path / "ledger.sqlite3")
    router = LLMRouter()
    provider = Mock(model="gemini-test", accounts_generation_attempts=False)
    provider.validate_model.return_value = None
    provider.generate.return_value = LLMResponse(text="ok")
    router.register("gemini", lambda _: provider)
    routed = router.create(settings, routed=True)
    token = voice_budget.set(VoiceBudget(1, 0, 0))
    try:
        with pytest.raises(VoiceDeadlineExceeded):
            routed.generate(LLMRequest(messages=(Message(role="user", text="hi"),)))
    finally:
        voice_budget.reset(token)
    provider.generate.assert_not_called()
