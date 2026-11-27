from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from neon.voice.stt import normalization
from neon.voice.stt.base import TranscriptionResult


def result_for(text, *, language="hinglish"):
    return TranscriptionResult(
        text=text, provider="Groq", model="whisper-large-v3-turbo", requested_language=language,
        audio_duration=5, latency_seconds=1.2,
    )


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("नियोन मेरे लाप्टॉप का बैटरी परसंटेज बताओ", "Neon mere laptop ka battery percentage batao"),
        ("Neon Chrome open करो YouTube पर Java Tutorial", "Neon Chrome open karo YouTube par Java Tutorial"),
        ("आज मौसम कैसा है?", "aaj mausam kaisa hai?"),
        ("१२:३० बजे; Wi-Fi 6E, C++ और GitHub!", "12:30 baje; Wi-Fi 6E, C++ aur GitHub!"),
        ("Chrome\tपर  99.5%।\nJava", "Chrome\tpar  99.5%।\nJava"),
        ("Neon, mere laptop ka battery percentage batao.", "Neon, mere laptop ka battery percentage batao."),
        ("éclair – Chrome, Wi-Fi 6E 👩‍💻", "éclair – Chrome, Wi-Fi 6E 👩‍💻"),
    ],
)
def test_normalization_preserves_original_and_transforms_only_devanagari(original, expected, monkeypatch):
    monkeypatch.setattr(normalization, "monotonic", Mock(side_effect=[10, 10.125]))
    source = result_for(original)
    result = normalization.normalize_transcription(source)
    assert (result.original_text, result.text) == (original, original)
    assert (result.display_text, result.normalized_text) == (expected, expected)
    assert result.normalization_status == ("unchanged" if expected == original else "normalized")
    assert result.normalization_latency_seconds == 0.125
    assert result.latency_seconds == 1.2
    assert source.normalized_text is None
    assert original not in repr(result)
    assert expected not in repr(result)


@pytest.mark.parametrize("language", ["auto", "en", "hi"])
def test_other_languages_are_never_normalized(language, monkeypatch):
    romanize = Mock()
    monkeypatch.setattr(normalization, "romanize_hinglish", romanize)
    result = result_for("Chrome पर Java", language=language)
    assert normalization.normalize_transcription(result) is result
    romanize.assert_not_called()


def test_normalization_failure_preserves_original_without_logging(monkeypatch, caplog):
    original = "Chrome पर Java"
    monkeypatch.setattr(normalization, "romanize_hinglish", Mock(side_effect=ImportError("private detail")))
    result = normalization.normalize_transcription(result_for(original))
    assert result.normalization_status == "failed"
    assert result.normalized_text is None
    assert result.display_text == original
    assert result.normalization_latency_seconds >= 0
    assert original not in caplog.text
    assert "private detail" not in caplog.text


def test_unattached_mark_falls_back_to_original():
    result = normalization.normalize_transcription(result_for("Chrome ा Java"))
    assert result.normalization_status == "failed"
    assert result.display_text == "Chrome ा Java"


@pytest.mark.parametrize("text", ["", "  \n ", 17, None])
def test_empty_and_non_text_transcripts_are_rejected(text):
    with pytest.raises(ValidationError):
        result_for(text)
