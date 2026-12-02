import httpx
import pytest

from neon.core.config import QuotaProfile, Settings
from scripts import provider_switch_stress as stress


def test_offline_stress_runs_all_routes_without_a_probe(capsys):
    assert stress.main([]) == 0
    report = capsys.readouterr().out
    assert "PASS #14" in report and "provider=groq" in report.splitlines()[13]
    assert "provider=openrouter" in report.splitlines()[15]
    assert "provider=gemini" in report.splitlines()[17]
    assert "primary capacity and health recovered" in report
    assert "one approved action executed, one denied" in report
    assert "13 primary, 13 secondary, 4 backup, OpenRouter, Groq, primary recovered" in report


@pytest.mark.parametrize("failure", [None, "cancel", "catalog", "generation", "shared", "slow38", "deadline38"])
def test_live_gemini_fallback_is_bounded(tmp_path, monkeypatch, capsys, failure):
    models = stress.GEMINI_PRIORITY
    settings = Settings(
        GEMINI_API_KEY="mock-gemini-credential", GEMINI_MODEL=models[0],
        LLM_GEMINI_PROJECT_QUOTA={"rpm": 2 if failure == "shared" else 3},
        LLM_QUOTA_DB=tmp_path / "quota.sqlite3",
        LLM_QUOTA_PROFILES={
            key: QuotaProfile(model=model, scope="project", free_tier_verified=True,
                              tool_calling_verified=True, rpm=rpm, tpm=250_000, rpd=rpd)
            for key, model, rpm, rpd in zip(("gemini", *models[1:]), models, (15, 15, 5), (500, 500, 20))
        },
    )
    wire = []
    retest = failure in {"slow38", "deadline38"}
    if retest:
        from neon.llm import request_budget

        clock = [100.]
        monkeypatch.setattr(request_budget, "monotonic", lambda: clock[0])

    def handle(request):
        assert request.url.host == "generativelanguage.googleapis.com"
        model = request.url.path.rsplit("/", 1)[-1].split(":")[0]
        wire.append((request.method, model))
        if request.method == "GET":
            if model == models[1] and failure == "catalog":
                return httpx.Response(403, json={"error": {"message": "Synthetic denial"}})
            return httpx.Response(200, json={"name": f"models/{model}",
                                             "supportedGenerationMethods": ["generateContent"]})
        assert b'"tools"' not in request.content
        if retest:
            clock[0] += 21 if failure == "deadline38" else 8
        if model == models[1] and failure == "generation":
            return httpx.Response(429, json={"error": {"message": "Synthetic limit"}})
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "Hello."}]}, "finishReason": "STOP"}],
        })

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(**(kwargs | {"transport": httpx.MockTransport(handle)})))
    monkeypatch.setattr(stress, "load_settings", lambda: settings)
    monkeypatch.setattr("builtins.input", lambda _: "" if failure == "cancel" else "FREE QUOTA VERIFIED")
    if retest:
        assert stress.main(["--live-gemini-38"]) == int(failure == "deadline38")
        assert wire == [("GET", models[-1]), ("POST", models[-1])]
        output = capsys.readouterr().out
        assert "attempt budget 20 s" in output and "connect 5" in output and "read 20" in output
        assert ("read timeout" if failure == "deadline38" else "PASS Gemini 3.8 live retest") in output
        return
    assert stress.main(["--live-gemini-fallback"]) == int(failure is not None)
    expected = [(method, model) for model in models for method in ("GET", "POST")]
    assert wire == expected[:{None: 6, "cancel": 0, "catalog": 3, "generation": 4, "shared": 4}[failure]]
    assert all(p.rpm_threshold is None for p in settings.LLM_QUOTA_PROFILES.values())
    if failure is None:
        assert capsys.readouterr().out.count("RPM safety threshold") == 2
        ledger = stress.QuotaLedger(settings.LLM_QUOTA_DB)
        assert all(ledger.capacity(stress.Limits.from_profile("gemini", p)).used[0] == 1
                   for p in settings.LLM_QUOTA_PROFILES.values())


@pytest.fixture
def configured(tmp_path, monkeypatch):
    profiles = {
        name: QuotaProfile(model=model, scope="confirmed-free", free_tier_verified=True, tool_calling_verified=True,
                           rpm=13, tpm=8_000, rpd=50, daily_reset="rolling")
        for name, model in (("gemini", stress.GEMINI), ("groq", stress.GROQ))
    }
    settings = Settings(
        GEMINI_API_KEY="mock-gemini-credential", GEMINI_MODEL=stress.GEMINI,
        GROQ_API_KEY="mock-groq-credential", GROQ_MODEL=stress.GROQ, GROQ_FREE_TIER_CONFIRMED=True,
        LLM_QUOTA_PROFILES=profiles, LLM_QUOTA_DB=tmp_path / "quota.sqlite3",
    )
    monkeypatch.setattr(stress, "load_settings", lambda: settings)
    return settings


def test_live_requires_confirmation_before_creating_a_client(configured, monkeypatch, capsys):
    def unexpected_client(**_):
        pytest.fail("Network client constructed before consent")

    monkeypatch.setattr(httpx, "Client", unexpected_client)
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert stress.main(["--live"]) == 1
    assert "cancelled before network access" in capsys.readouterr().out
    assert not configured.LLM_QUOTA_DB.exists()


@pytest.mark.parametrize(("status", "error_category"), [(200, None), (429, "rate_limit"),
                                                         (402, "billing"), (200, "safety")])
def test_confirmed_live_path_with_mock_transport(configured, monkeypatch, capsys, status, error_category):
    wire = []
    real_client = httpx.Client

    def handle(request):
        gemini = request.url.host == "generativelanguage.googleapis.com"
        wire.append(("gemini" if gemini else "groq", request.method))
        if request.method == "GET":
            if gemini:
                return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
            return httpx.Response(200, json={"data": [{"id": stress.GROQ}]})
        assert b'"tools"' not in request.content
        if gemini and error_category:
            if status != 200:
                return httpx.Response(status, json={"error": {"message": "synthetic provider failure"}})
            return httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})
        if gemini:
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": "Hello."}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 2, "totalTokenCount": 10},
            })
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello."}}]})

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(
        **{**kwargs, "transport": httpx.MockTransport(handle)}
    ))
    monkeypatch.setattr("builtins.input", lambda _: "FREE QUOTA VERIFIED")
    result = stress.main(["--live"])
    output = capsys.readouterr().out
    if error_category:
        assert result == 1 and error_category in output
        assert wire == [("gemini", "GET"), ("gemini", "POST")]
    else:
        assert result == 0 and "PASS live" in output
        assert wire == [("gemini", "GET"), ("gemini", "POST"), ("gemini", "POST"),
                        ("groq", "GET"), ("groq", "POST")]
    assert configured.LLM_QUOTA_PROFILES["gemini"].rpm == 13


def test_live_checks_shared_local_headroom_before_dispatch(configured, monkeypatch, capsys):
    limits = stress.Limits.from_profile("gemini", configured.LLM_QUOTA_PROFILES["gemini"])
    stress.QuotaLedger(configured.LLM_QUOTA_DB).charge(limits, 1)

    def unexpected_client(**_):
        pytest.fail("Network client constructed without quota headroom")

    monkeypatch.setattr(httpx, "Client", unexpected_client)
    monkeypatch.setattr("builtins.input", lambda _: "FREE QUOTA VERIFIED")
    assert stress.main(["--live"]) == 1
    assert "insufficient local headroom" in capsys.readouterr().out
