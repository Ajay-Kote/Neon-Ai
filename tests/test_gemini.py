import traceback
from unittest.mock import Mock

import httpx
import pytest
from google.genai import errors, types

from neon.core.config import Settings
from neon.llm import gemini
from neon.llm.base import LLMRequest, Message, ProviderError, ToolDefinition, ToolExchange, ToolResult
from neon.llm.router import LLMRouter


@pytest.fixture
def adapter(monkeypatch):
    client = Mock()
    constructor = Mock(return_value=client)
    monkeypatch.setattr(gemini.genai, "Client", constructor)
    settings = Settings(GEMINI_API_KEY="private-key", GEMINI_MODEL="models/gemini-example")
    provider = LLMRouter().create(settings)
    yield provider, client, constructor
    provider.close()


def test_generation_normalizes_response_and_roles(adapter):
    provider, client, constructor = adapter
    client.models.generate_content.return_value = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[
            types.Part(text="private reasoning", thought=True),
            types.Part(text='{"answer":"yes"}'),
            types.Part(function_call=types.FunctionCall(name="lookup", args={"x": 1})),
        ]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=5, candidates_token_count=3, total_token_count=8
        ),
    )
    response = provider.generate(LLMRequest(
        messages=(Message(role="user", text="Hello"), Message(role="assistant", text="Hi"),
                  Message(role="user", text="Ready?")),
        system_instruction="Be concise.",
        response_schema={"type": "object"},
    ))
    sent = client.models.generate_content.call_args.kwargs
    assert sent["model"] == "models/gemini-example"
    assert [content.role for content in sent["contents"]] == ["user", "model", "user"]
    assert sent["config"].system_instruction == "Be concise."
    assert sent["config"].response_mime_type == "application/json"
    assert sent["config"].automatic_function_calling.disable
    assert constructor.call_args.kwargs["http_options"].timeout == 20_000
    assert response.text == '{"answer":"yes"}'
    assert response.structured_data == {"answer": "yes"}
    assert response.tool_calls[0].arguments == {"x": 1}
    assert response.usage.total_tokens == 8


def test_model_validation_suggests_generation_models_without_switching(adapter):
    provider, client, _ = adapter
    client.models.get.return_value = types.Model(supported_actions=["embedContent"])
    client.models.list.return_value = [
        types.Model(name="models/gemini-unavailable", supported_actions=["embedContent"]),
        types.Model(name="models/gemini-alternative", supported_actions=["generateContent"]),
    ]
    with pytest.raises(ProviderError, match="gemini-alternative") as exc:
        provider.validate_model()
    assert "gemini-unavailable" not in str(exc.value)
    assert provider.model == "models/gemini-example"
    client.models.get.return_value = types.Model(supported_actions=["generateContent"])
    provider.validate_model()


def test_tool_definition_is_sent_and_tool_only_response_is_normalized(adapter):
    provider, client, _ = adapter
    client.models.generate_content.return_value = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[
            types.Part(function_call=types.FunctionCall(name="lookup", args={"query": "example"})),
        ]))],
    )
    schema = {"type": "object", "properties": {"query": {"type": "string"}}}
    response = provider.generate(LLMRequest(
        messages=(Message(role="user", text="Look up an example."),),
        tools=(ToolDefinition(name="lookup", description="Look up a value.", parameters=schema),),
    ))
    config = client.models.generate_content.call_args.kwargs["config"]
    assert config.tools[0].function_declarations[0].parameters_json_schema == schema
    assert response.tool_calls[0].name == "lookup"
    assert response.tool_calls[0].arguments == {"query": "example"}


def test_continuation_preserves_gemini_content_and_parallel_results(adapter):
    provider, client, _ = adapter
    tool_response = types.GenerateContentResponse(candidates=[
        types.Candidate(content=types.Content(role="model", parts=[
            types.Part(
                function_call=types.FunctionCall(name="lookup", id="first"),
                thought_signature=b"opaque signature",
            ),
            types.Part(function_call=types.FunctionCall(name="lookup", id="second")),
        ])),
    ])
    final = types.GenerateContentResponse(candidates=[
        types.Candidate(content=types.Content(role="model", parts=[types.Part(text="Done.")]))
    ])
    client.models.generate_content.side_effect = [tool_response, final]
    request = LLMRequest(
        messages=(Message(role="user", text="Look up two items."),),
        tools=(ToolDefinition(name="lookup", description="Look up a value.", parameters={"type": "object"}),),
    )
    response = provider.generate(request)
    assert "provider_state" not in response.model_dump()
    exchange = ToolExchange(response=response, results=(
        ToolResult(name="lookup", id="first", ok=True, value={"value": 7}),
        ToolResult(name="lookup", id="second", ok=False, error="Denied."),
    ))
    final_response = provider.generate(request.model_copy(update={
        "tool_exchanges": (exchange,), "allow_tool_calls": False,
    }))
    assert final_response.text == "Done."
    sent = client.models.generate_content.call_args.kwargs
    assert sent["contents"][1] == tool_response.candidates[0].content
    assert sent["contents"][1].parts[0].thought_signature == b"opaque signature"
    tool_parts = sent["contents"][2].parts
    assert [part.function_response.id for part in tool_parts] == ["first", "second"]
    assert [part.function_response.response for part in tool_parts] == [
        {"output": {"value": 7}}, {"error": "Denied."}
    ]
    assert sent["config"].tool_config.function_calling_config.mode == "NONE"


@pytest.mark.parametrize(
    ("failure", "message", "attempts"),
    [
        (errors.ClientError(400, {"error": {"message": "private-key", "details": [
            {"reason": "API_KEY_INVALID"}
        ]}}), "denied access", 1),
        (errors.ClientError(429, {"error": {"message": "private-key"}}), "rate or quota", 3),
        (httpx.ConnectError("private-key"), "Could not reach Gemini", 3),
    ],
)
def test_api_errors_are_bounded_and_redacted(adapter, monkeypatch, failure, message, attempts):
    provider, client, _ = adapter
    delay = Mock()
    monkeypatch.setattr(gemini, "sleep", delay)
    client.models.generate_content.side_effect = failure
    request = LLMRequest(messages=(Message(role="user", text="private conversation"),))
    with pytest.raises(ProviderError, match=message) as exc:
        provider.generate(request)
    assert client.models.generate_content.call_count == attempts
    pauses = [call.args[0] for call in delay.call_args_list]
    assert len(pauses) == attempts - 1
    assert all(ceiling / 2 <= pause <= ceiling for pause, ceiling in zip(pauses, (0.5, 1.0)))
    formatted = "".join(traceback.format_exception(exc.value))
    assert "private-key" not in formatted
    assert "private conversation" not in formatted


def test_empty_response(adapter):
    provider, client, _ = adapter
    client.models.generate_content.return_value = types.GenerateContentResponse()
    with pytest.raises(ProviderError, match="no usable response"):
        provider.generate(LLMRequest(messages=(Message(role="user", text="Hello"),)))


def test_gemini_safety_stop_is_categorized(adapter):
    provider, client, _ = adapter
    client.models.generate_content.return_value = types.GenerateContentResponse(
        candidates=[types.Candidate(finish_reason=types.FinishReason.SAFETY)],
    )
    with pytest.raises(ProviderError, match="restricted this response") as exc:
        provider.generate(LLMRequest(messages=(Message(role="user", text="Hello"),)))
    assert exc.value.category == "safety"


def test_gemini_rejects_entire_batch_with_an_unnamed_tool(adapter):
    provider, client, _ = adapter
    client.models.generate_content.return_value = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[
            types.Part(function_call=types.FunctionCall(name="clock")),
            types.Part(function_call=types.FunctionCall(args={"private": "value"})),
        ]))],
    )
    request = LLMRequest(messages=(Message(role="user", text="Read the clock."),))
    with pytest.raises(ProviderError, match="malformed tool calls") as exc:
        provider.generate(request)
    assert exc.value.category == "invalid_response"
    assert "private" not in str(exc.value)


def test_desktop_plan_preserves_whole_number_arguments_from_gemini_struct(adapter):
    provider, client, _ = adapter
    client.models.generate_content.return_value = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[
            types.Part(function_call=types.FunctionCall(name="desktop_plan", args={
                "actions": [{"name": "set_volume", "arguments": {"percent": 80.0}, "evidence": "80%"}],
            })),
        ]))],
    )
    response = provider.generate(LLMRequest(messages=(Message(role="user", text="Set volume 80%"),)))
    percent = response.tool_calls[0].arguments["actions"][0]["arguments"]["percent"]
    assert type(percent) is int and percent == 80

@pytest.mark.parametrize("failure,category", [
    (errors.ServerError(503, {"error": {"message": "busy"}}), "overload"),
    (httpx.ReadTimeout("slow"), "timeout"),
])
@pytest.mark.parametrize("enabled", [False, True])
def test_typed_gemini_routes_to_enabled_fallback_before_backoff(monkeypatch, failure, category, enabled):
    from neon.llm.base import LLMResponse

    client = Mock()
    client.models.get.return_value = types.Model(supported_actions=["generateContent"])
    client.models.generate_content.side_effect = failure
    monkeypatch.setattr(gemini.genai, "Client", Mock(return_value=client))
    sleep = Mock()
    monkeypatch.setattr(gemini, "sleep", sleep)
    settings = Settings(
        GEMINI_API_KEY="gemini-test-key", GEMINI_MODEL="gemini-test",
        GROQ_API_KEY="groq-test-key", GROQ_MODEL="qwen/qwen3.8-27b", GROQ_FREE_TIER_CONFIRMED=True,
        LLM_FALLBACK_ENABLED=enabled, LLM_FALLBACK_ORDER=("groq",),
    )
    router = LLMRouter()
    alternate = Mock()
    alternate.generate.return_value = LLMResponse(text="Ready.")
    router.register("groq", Mock(return_value=alternate))
    provider = router.create(settings, routed=True)
    request = LLMRequest(messages=(Message(role="user", text="Find my report"),))
    if enabled:
        assert provider.generate(request).provider_name == "groq"
        client.models.generate_content.assert_called_once()
        alternate.generate.assert_called_once()
        sleep.assert_not_called()
    else:
        with pytest.raises(ProviderError) as first:
            provider.generate(request)
        assert first.value.category == category
        assert client.models.generate_content.call_count == 3
        with pytest.raises(ProviderError) as cooldown:
            provider.generate(request)
        assert cooldown.value.category == category and cooldown.value.retry_after > 0
        assert client.models.generate_content.call_count == 3
        alternate.generate.assert_not_called()
