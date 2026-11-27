"""Select a speech-to-text provider without opening a network connection."""

from neon.core.config import Settings
from neon.voice.stt.base import SpeechToTextProvider, TranscriptionError
from neon.voice.stt.groq import GroqSpeechToText


def create_stt_provider(settings: Settings) -> SpeechToTextProvider:
    if settings.NEON_STT_PROVIDER == "groq":
        return GroqSpeechToText(settings)
    raise TranscriptionError("Unsupported transcription provider. Set NEON_STT_PROVIDER=groq.")
