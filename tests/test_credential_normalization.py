"""Exercise credential handling with synthetic values and offline transports."""

import json
from contextlib import closing

import httpx
import pytest

from neon.core.config import ENV_FIELDS, Settings, load_settings
from neon.llm import provider_diagnostics
from neon.llm.base import LLMRequest, LLMResponse, Message, ProviderError, ToolCall, ToolDefinition, ToolExchange, ToolResult
from neon.llm.gemini import GeminiProvider
from neon.llm.router import LLMRouter
from neon.voice.stt.base import TranscriptionError
from neon.voice.tts.base import SpeechError
from neon.voice.tts.service import SpeechService
from support.providers import SETTINGS, catalog_item, setup_router
from support.speech_to_text import audio, consent, make_provider


KEYS = {
    "gemini": "synthetic-gemini-acceptance-fixture",
    "groq": "synthetic-groq-acceptance-fixture",
    "openrouter": "synthetic-openrouter-acceptance-fixture",
}
HOSTS = {"generativelanguage.googleapis.com": "gemini", "api.groq.com": "groq", "openrouter.ai": "openrouter"}
SAFE = LLMRequest(messages=(Message(role="user", text="Say hello briefly."),))


@pytest.fixture
def routed_transport(monkeypatch):
    original_client = httpx.Client
    attempts = []
    failing = set()

    def handle(request):
        name = HOSTS[request.url.host]
        attempts.append((name, request.method))
        actual = request.headers.get("x-goog-api-key") if name == "gemini" else request.headers.get("Authorization")
        expected = KEYS[name] if name == "gemini" else f"Bearer {KEYS[name]}"
        if actual != expected:
            pytest.fail("Mock authentication did not receive the canonical credential.", pytrace=False)
        if any(key.encode() in request.content for key in KEYS.values()):
            pytest.fail("A protected credential reached a mock request body.", pytrace=False)
        if request.method == "GET":
            if name == "gemini":
                return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
            if name == "groq":
                return httpx.Response(200, json={"data": [{"id": SETTINGS["GROQ_MODEL"]}]})
            info = {"is_free_tier": True} if request.url.path.endswith("/key") else catalog_item()
            return httpx.Response(200, json={"data": info})
        if name == "gemini" and "connect-once" in failing:
            failing.remove("connect-once")
            raise httpx.ConnectError("Synthetic connection failure.", request=request)
        if name in failing:
            return httpx.Response(503, json={"error": {"message": "Synthetic outage."}})
        if name == "gemini":
            return httpx.Response(200, json={"candidates": [{
                "content": {"parts": [{"text": "Hello."}]}, "finishReason": "STOP",
            }]})
        payload = json.loads(request.content)
        if payload.get("stream"):
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Hello."},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        if payload.get("tools") and not any(message["role"] == "tool" for message in payload["messages"]):
            return httpx.Response(200, json={"choices": [{
                "message": {"tool_calls": [{
                    "type": "function", "id": "local-1", "function": {"name": "read_fixture", "arguments": "{}"},
                }]},
                "finish_reason": "tool_calls",
            }]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello."}, "finish_reason": "stop"}]})

    class MockClient(original_client):
        def __init__(self, **kwargs):
            super().__init__(**(kwargs | {"transport": httpx.MockTransport(handle)}))

    monkeypatch.setattr(httpx, "Client", MockClient)
    routers = []

    def create(primary="groq", *, pad=True, **options):
        keys = {f"{name.upper()}_API_KEY": f" \t{key}\r\n" if pad else key for name, key in KEYS.items()}
        settings = Settings(**(SETTINGS | keys | {"LLM_PROVIDER": primary} | options))
        router = LLMRouter().create(settings, routed=True)
        routers.append(router)
        return router

    yield create, attempts, failing
    for router in routers:
        router.close()


@pytest.mark.parametrize("name", tuple(KEYS))
@pytest.mark.parametrize("pad", [False, True], ids=["canonical", "padded"])
def test_authentication_uses_canonical_values_and_allows_ordinary_turns(routed_transport, name, pad):
    create, attempts, _ = routed_transport
    events = []
    with provider_diagnostics.capture(events.append):
        assert create(name, pad=pad).generate(SAFE).text == "Hello."
    assert [provider for provider, method in attempts if method == "POST"] == [name]
    assert events
    if any(key in json.dumps(events) for key in KEYS.values()):
        pytest.fail("A credential appeared in successful request diagnostics.", pytrace=False)


@pytest.mark.parametrize("path", ["ordinary", "stream", "tool_result", "tool_arguments", "provider_state"])
def test_all_configured_credentials_blocked_before_mock_transport(routed_transport, path):
    create, attempts, _ = routed_transport
    router = create(LLM_FALLBACK_ENABLED=True)
    emitted = []
    diagnostics = []
    for key in KEYS.values():
        for form in (key, f" \t{key}\r\n"):
            request = SAFE.model_copy(update={"messages": (Message(role="user", text=form),)})
            if path in {"tool_result", "tool_arguments", "provider_state"}:
                call = ToolCall(name="read_fixture", id="local-1",
                                arguments={"fixture": form} if path == "tool_arguments" else {})
                response = LLMResponse(
                    tool_calls=(call,), provider_name="groq", model_name=SETTINGS["GROQ_MODEL"],
                    provider_state={"fixture": form} if path == "provider_state" else None,
                )
                result = ToolResult(name=call.name, id=call.id, ok=True,
                                    value={"fixture": form} if path == "tool_result" else {})
                request = SAFE.model_copy(update={"tool_exchanges": (ToolExchange(response=response, results=(result,)),)})
            with provider_diagnostics.capture(diagnostics.append):
                with pytest.raises(ProviderError, match="Remove API credentials") as error:
                    if path == "stream":
                        router.generate_stream(request, emitted.append)
                    else:
                        router.generate(request)
            if key in str(error.value):
                pytest.fail("A credential appeared in a rejection message.", pytrace=False)
    assert not attempts and not emitted
    assert sum(event["event"] == "local_rejection" for event in diagnostics) == 2 * len(KEYS)
    if any(key in json.dumps(diagnostics) for key in KEYS.values()):
        pytest.fail("A credential appeared in request diagnostics.", pytrace=False)


def test_safe_stream_retries_and_fallback_use_only_canonical_auth(routed_transport, monkeypatch):
    create, attempts, failing = routed_transport
    deltas = []
    assert create().generate_stream(SAFE, deltas.append).text == "Hello."
    assert "".join(deltas) == "Hello."
    attempts.clear()
    monkeypatch.setattr(f"{GeminiProvider.__module__}.sleep", lambda _: None)
    failing.add("connect-once")
    assert create("gemini", LLM_FALLBACK_ENABLED=False, LLM_MAX_RETRIES=1).generate(SAFE).provider_name == "gemini"
    assert [provider for provider, method in attempts if method == "POST"] == ["gemini", "gemini"]
    attempts.clear()
    failing.add("gemini")
    router = create("gemini", LLM_FALLBACK_ENABLED=True, LLM_FALLBACK_ORDER=("groq",), LLM_MAX_RETRIES=1)
    assert router.generate(SAFE).provider_name == "groq"
    assert [provider for provider, method in attempts if method == "POST"] == ["gemini", "groq"]


def test_real_mocked_continuation_blocks_secret_and_accepts_safe_result(routed_transport):
    create, attempts, _ = routed_transport
    router = create()
    request = SAFE.model_copy(update={"tools": (
        ToolDefinition(name="read_fixture", description="Read fixture data.", parameters={"type": "object"}),
    )})
    response = router.generate(request)
    call, = response.tool_calls

    def continuation(value):
        result = ToolResult(name=call.name, id=call.id, ok=True, value={"answer": value})
        return request.model_copy(update={"tool_exchanges": (ToolExchange(response=response, results=(result,)),)})

    with pytest.raises(ProviderError, match="Remove API credentials"):
        router.generate(continuation(KEYS["gemini"]))
    assert attempts.count(("groq", "POST")) == 1
    assert router.generate(continuation("Safe fixture result.")).text == "Hello."
    assert attempts.count(("groq", "POST")) == 2


def test_split_streamed_credential_never_reaches_observer():
    key = KEYS["openrouter"]
    router, providers, factories = setup_router(OPENROUTER_API_KEY=f"\t{key}\n", LLM_FALLBACK_ENABLED=True)
    emitted = []

    def generate(_request, emit):
        emit(key[:10])
        emit(key[10:])
        return LLMResponse(text=key)

    providers["gemini"].generate_stream.side_effect = generate
    try:
        with pytest.raises(ProviderError, match="credential"):
            router.generate_stream(SAFE, emitted.append)
        if emitted:
            pytest.fail("The stream observer received a credential fragment.", pytrace=False)
        factories["groq"].assert_not_called()
        factories["openrouter"].assert_not_called()
    finally:
        router.close()


@pytest.mark.parametrize("value", [None, "", " \t\r\n", "synthetic\ninternal-control"], ids=["missing", "empty", "blank", "internal-control"])
@pytest.mark.parametrize("name", tuple(KEYS))
def test_invalid_authentication_fails_safely(name, value):
    settings = Settings(**(SETTINGS | {"LLM_PROVIDER": "test", f"{name.upper()}_API_KEY": value}))
    if value is None or not value.strip():
        if {value, ""} & set(settings.credential_needles()):
            pytest.fail("A missing or blank credential became a filter needle.", pytrace=False)
    with pytest.raises(ProviderError, match="Set .*KEY|invalid characters") as error:
        LLMRouter().create(settings.model_copy(update={"LLM_PROVIDER": name}))
    assert error.value.category == "configuration"


def test_dotenv_preserves_raw_for_filtering_and_canonicalizes_at_use(tmp_path, monkeypatch, routed_transport):
    key = KEYS["groq"]
    for name in ENV_FIELDS:
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text(f'LLM_PROVIDER=groq\nGROQ_API_KEY=" \\t{key}\\n"\nGROQ_MODEL={SETTINGS["GROQ_MODEL"]}\n'
                   "GROQ_FREE_TIER_CONFIRMED=true\n", encoding="utf-8")
    settings = load_settings(env)
    if set(settings.credential_needles()) != {key, f" \t{key}\n"}:
        pytest.fail("Loaded credential forms were not preserved.", pytrace=False)
    with closing(LLMRouter().create(settings, routed=True)) as router:
        assert router.generate(SAFE).text == "Hello."


def test_stt_canonical_auth_and_credential_echo_rejected(audio, consent, caplog):
    key = KEYS["groq"]
    secondary = KEYS["gemini"]

    def handle(request):
        if request.headers.get("Authorization") != f"Bearer {key}" or key.encode() in request.read():
            pytest.fail("STT credential did not stay in the canonical authorization header.", pytrace=False)
        return httpx.Response(200, json={"text": secondary})

    provider = make_provider(handle, GROQ_API_KEY=f"\t{key}\n", GEMINI_API_KEY=f" {secondary} ")
    with pytest.raises(TranscriptionError, match="contained a configured credential") as error:
        provider.transcribe(audio, language="en", consent=consent)
    if any(value in str(error.value) + caplog.text for value in (key, secondary)):
        pytest.fail("A credential appeared in STT output.", pytrace=False)


def test_tts_keeps_the_same_credential_filter():
    key = KEYS["openrouter"]
    settings = Settings(LLM_PROVIDER="test", OPENROUTER_API_KEY=f" \t{key}\r\n")
    speech = SpeechService(settings, {})
    speech.check_credentials("A safe spoken answer.")
    for form in (key, f" \t{key}\r\n"):
        with pytest.raises(SpeechError, match="refused text containing a credential") as error:
            speech.check_credentials(form)
        if key in str(error.value):
            pytest.fail("A credential appeared in TTS output.", pytrace=False)


def test_gemini_catalog_suggestions_omit_credential_echo():
    key = KEYS["groq"]

    def handle(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"models": [
                {"name": f"models/gemini-{key}", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-safe", "supportedGenerationMethods": ["generateContent"]},
            ]})
        return httpx.Response(404, json={"error": {"code": 404, "message": "Unavailable", "status": "NOT_FOUND"}})

    settings = Settings(GEMINI_API_KEY=KEYS["gemini"], GEMINI_MODEL="gemini-fixture", GROQ_API_KEY=f"\t{key}\n")
    with closing(GeminiProvider(settings, transport=httpx.MockTransport(handle))) as provider:
        with pytest.raises(ProviderError, match="gemini-safe") as error:
            provider.validate_model()
    if key in str(error.value):
        pytest.fail("A credential appeared in a Gemini model suggestion.", pytrace=False)
