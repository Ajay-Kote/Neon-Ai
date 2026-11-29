"""Run one authorized microphone-to-Groq request without the voice pipeline."""

import argparse

from rich.console import Console

from neon.core.config import ConfigurationError, load_stt_settings
from neon.utils.timing import Trace, active_trace, measure
from neon.voice.audio import AudioRecorder
from neon.voice.errors import AudioError
from neon.voice.stt import create_stt_provider
from neon.voice.stt.authorization import request_cloud_consent
from neon.voice.stt.base import CloudConsent, TranscriptionAudio, TranscriptionError
from neon.voice.stt.groq import timeout_summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("fixed", "vad"), default="fixed")
    parser.add_argument("--seconds", type=float, help="Fixed duration or VAD capture limit in seconds")
    args = parser.parse_args(argv)
    console = Console(markup=False, highlight=False)
    consent = CloudConsent()
    trace = Trace()
    token = active_trace.set(trace)
    try:
        settings = load_stt_settings()
        provider = create_stt_provider(settings)
        provider.validate_configuration()
        if args.seconds is not None and not 0.1 <= args.seconds <= settings.NEON_AUDIO_MAX_RECORD_SECONDS:
            raise AudioError(f"Recording duration must be between 0.1 and {settings.NEON_AUDIO_MAX_RECORD_SECONDS:g} seconds.")
        console.print(f"Groq {provider.model} | {args.mode} capture | language {settings.NEON_STT_LANGUAGE}")
        console.print(timeout_summary(settings.NEON_STT_TIMEOUT_SECONDS))
        request_cloud_consent(consent, console)
        if not consent.granted:
            return 1
        recorder = AudioRecorder(settings)
        recorder.set_enabled(True)
        try:
            with measure("Microphone capture"):
                recording = recorder.record(
                    args.seconds, vad=args.mode == "vad",
                    before_start=lambda limit: console.print(f"Speak now. Capture limit {limit:g} s."),
                )
        finally:
            recorder.set_enabled(False)
        audio = TranscriptionAudio(recording=recording, max_seconds=settings.NEON_AUDIO_MAX_RECORD_SECONDS)
        provider.transcribe(audio, language=settings.NEON_STT_LANGUAGE, consent=consent)
        console.print("Transcription succeeded.")
        return 0
    except (ConfigurationError, AudioError, TranscriptionError) as exc:
        console.print(str(exc))
        return 1
    finally:
        consent.revoke()
        active_trace.reset(token)
        for event in trace.events:
            elapsed = f" | {event.seconds:.3f} s" if event.seconds is not None else ""
            detail = f" | {event.detail}" if event.detail else ""
            console.print(f"{event.stage}{detail}{elapsed}{' | failed' if event.failed else ''}")


if __name__ == "__main__":
    raise SystemExit(main())
