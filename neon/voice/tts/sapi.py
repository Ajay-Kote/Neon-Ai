"""Offline Windows desktop speech via SAPI's COM automation API."""

import locale
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from time import monotonic
from neon.utils.timing import measure

from neon.voice.tts.base import Cancellation, Capabilities, PlaybackResult, SpeechError, SpeechOptions, Voice
from neon.voice.tts.language import select_voice
from neon.voice.tts.playback import MAX_PLAYBACK_SECONDS

ASYNC = 1
PURGE = 2
PLAIN_TEXT = 16


@contextmanager
def _sapi_voice() -> Iterator:
    if sys.platform != "win32":
        raise SpeechError("Windows SAPI is available only on Windows.")
    try:
        import pythoncom
        from win32com.client import Dispatch
    except (ImportError, OSError):
        raise SpeechError("Windows SAPI is unavailable. Install the Windows requirements.") from None

    pythoncom.CoInitialize()
    try:
        yield Dispatch("SAPI.SpVoice")
    finally:
        pythoncom.CoUninitialize()


def _voice_tokens(engine):
    tokens = engine.GetVoices()
    for index in range(tokens.Count):
        token = tokens.Item(index)
        # Use the built-in desktop voice family, whose engines run locally.
        token_id = token.Id
        if not token_id.casefold().startswith(
            r"hkey_local_machine\software\microsoft\speech\voices\tokens\tts_ms_"
        ):
            continue
        languages = token.GetAttribute("Language").split(";")
        locales = []
        for language in languages:
            try:
                code = locale.windows_locale.get(int(language, 16))
            except ValueError:
                continue
            if code:
                locales.append(code.replace("_", "-"))
        try:
            gender = token.GetAttribute("Gender")
        except Exception:
            gender = ""
        yield Voice(token_id, token.GetDescription(), tuple(locales), gender), token


class SapiProvider:
    name = "sapi"
    capabilities = Capabilities(online=False, pitch=False)

    def voices(self, timeout: int, cancel: Cancellation) -> tuple[Voice, ...]:
        cancel.check()
        try:
            with _sapi_voice() as engine:
                try:
                    result = tuple(voice for voice, _ in _voice_tokens(engine))
                finally:
                    del engine
        except SpeechError:
            raise
        except Exception:
            raise SpeechError("Could not list Windows desktop voices. Check installed Windows speech voices.") from None
        cancel.check()
        return result

    def speak(
        self, text: str, options: SpeechOptions, cancel: Cancellation, phase: Callable[[str], None],
    ) -> PlaybackResult:
        if options.pitch:
            raise SpeechError("Windows SAPI has no pitch control in NEON. Set the pitch to 0 before using it.")
        cancel.check()
        try:
            with _sapi_voice() as engine:
                try:
                    return self._play(engine, text, options, cancel, phase)
                finally:
                    del engine
        except SpeechError:
            raise
        except Exception:
            cancel.check()
            raise SpeechError("Windows SAPI could not speak. Check the installed voice and default audio output.") from None

    def _play(self, engine, text, options, cancel, phase) -> PlaybackResult:
        entries = tuple(_voice_tokens(engine))
        if not entries:
            raise SpeechError("No Windows SAPI desktop voices were found. Install a Windows speech voice.")
        voice = select_voice(tuple(item[0] for item in entries), options.voice, options.language, text)
        engine.Voice = next(token for metadata, token in entries if metadata == voice)
        engine.Rate = round(options.rate / 10)
        engine.Volume = options.volume
        cancel.check()
        started = monotonic()
        complete = False
        try:
            with measure("SAPI playback submission"):
                engine.Speak(text, ASYNC | PLAIN_TEXT)
            phase("playback submitted")
            while not complete:
                cancel.check()
                if monotonic() - started >= MAX_PLAYBACK_SECONDS:
                    raise SpeechError("Windows SAPI playback timed out.")
                complete = engine.WaitUntilDone(50)
            cancel.check()
            return PlaybackResult(voice, monotonic() - started)
        finally:
            if not complete:
                engine.Speak("", ASYNC | PURGE | PLAIN_TEXT)
