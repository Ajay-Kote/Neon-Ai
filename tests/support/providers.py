"""Providers fixtures and helpers."""

from unittest.mock import Mock

from neon.core.config import Settings
from neon.llm.base import LLMResponse, TokenUsage
from neon.llm.router import LLMRouter


SETTINGS = {
    "GEMINI_API_KEY": "private-gemini-api-key", "GEMINI_MODEL": "gemini-example",
    "GROQ_API_KEY": "private-groq-api-key", "GROQ_MODEL": "qwen/qwen3.8-27b", "GROQ_FREE_TIER_CONFIRMED": True,
    "OPENROUTER_API_KEY": "private-openrouter-api-key", "OPENROUTER_MODEL": "google/gemma-4-31b-it:free",
}


def setup_router(*, audit=None, on_transition=None, quota_clock=None, **updates):
    settings = Settings(**(SETTINGS | updates))
    router = LLMRouter()
    providers = {name: Mock(model=getattr(settings, f"{name.upper()}_MODEL")) for name in (
        "gemini", "groq", "openrouter",
    )}
    factories = {}
    for name, provider in providers.items():
        provider.validate_model.return_value = None
        provider.generate.return_value = LLMResponse(text=f"From {name}", usage=TokenUsage(total_tokens=5))
        factories[name] = Mock(return_value=provider)
        router.register(name, factories[name])
    clock_options = {} if quota_clock is None else {"quota_clock": quota_clock}
    return router.create(settings, routed=True, audit=audit, on_transition=on_transition,
                         **clock_options), providers, factories


OPENROUTER_MODEL = "google/gemma-4-31b-it:free"


def catalog_item(**updates):
    endpoint = {
        "model_id": OPENROUTER_MODEL,
        "tag": "google-ai-studio",
        "pricing": {"prompt": "0", "completion": "0", "request": "0"},
        "supported_parameters": ["tools", "tool_choice", "max_tokens"],
    }
    return {
        "id": OPENROUTER_MODEL,
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "endpoints": [endpoint | updates],
    }
