"""Normalize reported counters without estimating missing fields."""

from neon.llm.base import TokenUsage


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _usage(**counters):
    values = {name: _count(value) for name, value in counters.items()}
    return TokenUsage(**values) if any(value is not None for value in values.values()) else None


def gemini_usage(metadata):
    if metadata is None:
        return None
    return _usage(
        input_tokens=metadata.prompt_token_count, output_tokens=metadata.candidates_token_count,
        cached_input_tokens=metadata.cached_content_token_count, thinking_tokens=metadata.thoughts_token_count,
        total_tokens=metadata.total_token_count,
    )


def chat_usage(metadata):
    if not isinstance(metadata, dict):
        return None
    prompt = metadata.get("prompt_tokens_details")
    completion = metadata.get("completion_tokens_details")
    return _usage(
        input_tokens=metadata.get("prompt_tokens"), output_tokens=metadata.get("completion_tokens"),
        cached_input_tokens=prompt.get("cached_tokens") if isinstance(prompt, dict) else None,
        thinking_tokens=completion.get("reasoning_tokens") if isinstance(completion, dict) else None,
        total_tokens=metadata.get("total_tokens"),
    )


def merge_usage(previous: TokenUsage | None, snapshot: TokenUsage | None) -> TokenUsage | None:
    if previous is None or snapshot is None:
        return snapshot or previous
    return previous.model_copy(update=snapshot.model_dump(exclude_none=True))
