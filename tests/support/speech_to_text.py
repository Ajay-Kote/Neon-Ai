"""Speech to text fixtures and helpers."""

from array import array

import httpx
import pytest

from neon.core.config import Settings
from neon.voice.models import Recording
from neon.voice.stt import groq
from neon.voice.stt.base import CloudConsent, TranscriptionAudio


TEST_KEY = "test-credential"


@pytest.fixture
def consent():
    consent = CloudConsent()
    consent.grant(free_plan_confirmed=True, upload_approved=True)
    return consent


@pytest.fixture
def audio():
    recording = Recording(16000, array("h", [146, -146] * 800).tobytes())
    return TranscriptionAudio(recording=recording, max_seconds=30)


def make_provider(handler, **overrides):
    settings = Settings.model_validate({
        "LLM_PROVIDER": "test", "NEON_STT_CLOUD_ENABLED": True, "GROQ_API_KEY": TEST_KEY, **overrides,
    })
    return groq.GroqSpeechToText(settings, transport=httpx.MockTransport(handler))
