import asyncio
import sys
from array import array
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from neon.voice.tts import edge, playback, sapi
from neon.voice.tts.base import Cancellation, OnlineSpeechUnavailable, SpeechCancelled, SpeechError, SpeechOptions, Voice
from neon.voice.tts.language import select_voice
from support.voice_audio import output_backend

EN = Voice("en-IN-PrabhatNeural", "Prabhat", ("en-IN",), "Male")
HI = Voice("hi-IN-MadhurNeural", "Madhur", ("hi-IN",), "Male")
MIXED = Voice("en-IN-PrabhatIndicNeural", "Prabhat Indic", ("en-IN",), "Male")


@pytest.mark.parametrize(("language", "text", "voice"), [
    ("en", "Hello", EN), ("hi", "नमस्ते", HI), ("auto", "नमस्ते VS Code", HI),
    ("auto", "Hello", EN), ("hinglish", "Hello main Neon hoon", MIXED),
    ("hinglish", "Hello आज", MIXED),
])
def test_auto_voice_is_chosen_from_discovered_catalog(language, text, voice):
    assert select_voice((HI, MIXED, EN), "auto", language, text) == voice


def test_explicit_voice_and_missing_language():
    assert select_voice((HI, EN), EN.id.lower(), "hi", "नमस्ते") == EN
    with pytest.raises(SpeechError, match="selected TTS voice is unavailable"):
        select_voice((HI, EN), "Unknown", "en", "Hello")
    with pytest.raises(SpeechError, match="No TTS voice"):
        select_voice((EN,), "auto", "hi", "नमस्ते")
    assert select_voice((HI, EN), "auto", "hinglish", "आज use Python") == HI


@pytest.fixture
def edge_backend(monkeypatch):
    async def stream():
        yield {"type": "WordBoundary", "text": "private"}
        yield {"type": "audio", "data": b"abc"}
        yield {"type": "audio", "data": b"def"}

    backend = SimpleNamespace(
        list_voices=AsyncMock(return_value=[
            {"ShortName": EN.id, "FriendlyName": EN.name, "Locale": "en-IN", "Gender": "Male"},
            {"ShortName": HI.id, "FriendlyName": HI.name, "Locale": "hi-IN", "Gender": "Male"},
        ]),
        Communicate=Mock(return_value=SimpleNamespace(stream=stream)),
    )
    monkeypatch.setattr(edge, "import_module", Mock(return_value=backend))
    return backend


def test_edge_synthesizes_in_memory_and_measures_actual_intervals(edge_backend, monkeypatch):
    monkeypatch.setattr(edge, "monotonic", Mock(side_effect=[1.0, 1.25, 1.5]))

    def start_playback(audio, cancel, *, on_start):
        on_start()
        return 1.75

    play = Mock(side_effect=start_playback)
    monkeypatch.setattr(edge, "play_mp3", play)
    cancellation = Cancellation()
    phase = Mock()
    provider = edge.EdgeProvider()
    text = "Maine Visual Studio Code open kiya, अब 100% ready."
    options = SpeechOptions(language="hinglish", volume=70, rate=20, pitch=-5, timeout=4)
    result = provider.speak(text, options, cancellation, phase)
    edge_backend.Communicate.assert_called_once_with(
        text, HI.id, volume="-30%", rate="+20%", pitch="-5Hz", connect_timeout=4, receive_timeout=4,
    )
    play.assert_called_once()
    assert play.call_args.args == (b"abcdef", cancellation)
    phase.assert_called_once_with("playing")
    assert result.voice == HI
    assert (result.synthesis_seconds, result.first_audio_seconds, result.playback_seconds) == (.5, .25, 1.75)


def test_edge_bounds_audio_and_closes_stream(edge_backend, monkeypatch):
    completed = Mock()

    async def stream():
        try:
            yield {"type": "audio", "data": b"oversized"}
        finally:
            completed()

    edge_backend.Communicate.return_value = SimpleNamespace(stream=stream)
    monkeypatch.setattr(edge, "MAX_MP3_BYTES", 4)
    with pytest.raises(SpeechError, match="in-memory playback limit"):
        edge.EdgeProvider().synthesize("Hello", SpeechOptions(), Cancellation())
    completed.assert_called_once()


def test_edge_handles_no_audio(edge_backend):
    async def stream():
        yield {"type": "WordBoundary", "text": "private"}

    edge_backend.Communicate.return_value = SimpleNamespace(stream=stream)
    with pytest.raises(OnlineSpeechUnavailable, match="returned no audio"):
        edge.EdgeProvider().synthesize("Hello", SpeechOptions(), Cancellation())


def test_edge_errors_are_sanitized(edge_backend, caplog):
    edge_backend.list_voices.side_effect = OSError("private network details")
    with pytest.raises(OnlineSpeechUnavailable, match="unavailable") as exc:
        edge.EdgeProvider().voices(20, Cancellation())
    assert "private network details" not in str(exc.value) + caplog.text


def test_edge_timeout_and_cleanup():
    cleanup = Mock()

    async def never():
        try:
            await asyncio.Event().wait()
        finally:
            cleanup()

    with pytest.raises(OnlineSpeechUnavailable, match="timed out"):
        edge._run_online(never, 0, Cancellation())
    cleanup.assert_called_once()


def test_edge_cancellation_interrupts_waiting_for_audio(edge_backend):
    active = Event()
    cleanup = Mock()

    async def stream():
        try:
            active.set()
            await asyncio.Event().wait()
            yield {"type": "audio", "data": b"never"}
        finally:
            cleanup()

    edge_backend.Communicate.return_value = SimpleNamespace(stream=stream)
    cancel = Cancellation()
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(edge.EdgeProvider().synthesize, "Hello", SpeechOptions(timeout=3), cancel)
        assert active.wait(2)
        cancel.cancel()
        with pytest.raises(SpeechCancelled):
            result.result(timeout=2)
    cleanup.assert_called_once()


@pytest.fixture
def sapi_backend(monkeypatch):
    prefix = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens"
    hindi = Mock(
        Id=prefix + r"\TTS_MS_HI-IN_TEST", GetDescription=Mock(return_value="Hindi Voice"),
        GetAttribute=Mock(side_effect={"Language": "439", "Gender": "Female"}.__getitem__),
    )
    other = Mock(Id=prefix + r"\Other_Voice")
    engine = Mock(
        GetVoices=Mock(return_value=SimpleNamespace(Count=2, Item=[hindi, other].__getitem__)),
        WaitUntilDone=Mock(return_value=True),
    )
    com = Mock()
    dispatch = Mock(return_value=engine)
    monkeypatch.setattr(sapi.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "pythoncom", com)
    monkeypatch.setitem(sys.modules, "win32com.client", SimpleNamespace(Dispatch=dispatch))
    return engine, hindi, com, dispatch


def test_sapi_lists_only_local_desktop_voices_and_plays_plain_text(sapi_backend):
    engine, hindi, com, dispatch = sapi_backend
    provider = sapi.SapiProvider()
    assert provider.voices(20, Cancellation()) == (Voice(hindi.Id, "Hindi Voice", ("hi-IN",), "Female"),)
    text = "<volume level='100'> नमस्ते"
    result = provider.speak(text, SpeechOptions(language="hi", rate=24, volume=63), Cancellation(), Mock())
    assert engine.Voice is hindi
    assert (engine.Rate, engine.Volume) == (2, 63)
    engine.Speak.assert_called_once_with(text, sapi.ASYNC | sapi.PLAIN_TEXT)
    assert result.voice.id == hindi.Id
    assert result.synthesis_seconds is result.first_audio_seconds is None
    assert com.CoInitialize.call_count == com.CoUninitialize.call_count == dispatch.call_count == 2


def test_sapi_cancellation_purges_and_releases_com(sapi_backend):
    engine, _, com, _ = sapi_backend
    cancel = Cancellation()

    def wait(timeout):
        assert timeout == 50
        cancel.cancel()
        return False

    engine.WaitUntilDone.side_effect = wait
    with pytest.raises(SpeechCancelled):
        sapi.SapiProvider().speak("जी", SpeechOptions(language="hi"), cancel, Mock())
    assert engine.Speak.call_args.args == ("", sapi.ASYNC | sapi.PURGE | sapi.PLAIN_TEXT)
    com.CoUninitialize.assert_called_once()


def test_sapi_initialization_failure_still_releases_com(sapi_backend):
    _, _, com, dispatch = sapi_backend
    dispatch.side_effect = OSError("private")
    with pytest.raises(SpeechError, match="Could not list Windows desktop voices"):
        sapi.SapiProvider().voices(20, Cancellation())
    com.CoUninitialize.assert_called_once()


def test_sapi_rejects_pitch_without_initializing_com(sapi_backend):
    engine, _, com, _ = sapi_backend
    with pytest.raises(SpeechError, match="pitch"):
        sapi.SapiProvider().speak("Hello", SpeechOptions(pitch=4), Cancellation(), Mock())
    engine.Speak.assert_not_called()
    com.CoInitialize.assert_not_called()


def test_playback_drains_final_buffer_and_closes(output_backend):
    output, stream, decoder = output_backend
    out = bytearray(8)

    def play():
        args = output.RawOutputStream.call_args.kwargs
        with pytest.raises(output.CallbackStop):
            args["callback"](out, 4, None, None)
        args["finished_callback"]()

    stream.start.side_effect = play
    assert playback.play_mp3(b"abc", Cancellation()) >= 0
    decoder.assert_called_once_with(b"abc", nchannels=1, sample_rate=48000)
    assert out == array("h", [100, -100, 0, 0]).tobytes()
    stream.close.assert_called_once_with(ignore_errors=False)


def test_playback_cancellation_wakes_worker_and_closes(output_backend):
    _, stream, _ = output_backend
    active = Event()
    stream.start.side_effect = active.set
    cancel = Cancellation()
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(playback.play_mp3, b"abc", cancel)
        assert active.wait(2)
        cancel.cancel()
        with pytest.raises(SpeechCancelled):
            result.result(timeout=2)
    stream.close.assert_called_once()


@pytest.mark.parametrize("stage", ["device", "decode", "open", "start"])
def test_playback_errors_are_sanitized_and_close_open_stream(output_backend, stage):
    output, stream, decoder = output_backend
    operation = {
        "device": output.query_devices, "decode": decoder, "open": output.RawOutputStream, "start": stream.start,
    }[stage]
    operation.side_effect = OSError("private")
    with pytest.raises(SpeechError) as exc:
        playback.play_mp3(b"abc", Cancellation())
    assert "private" not in str(exc.value)
    assert stream.close.call_count == (1 if stage == "start" else 0)


def test_decoded_audio_is_bounded_and_decoder_closes(output_backend, monkeypatch):
    output, _, decoder = output_backend
    cleanup = Mock()

    def decode(*args, **kwargs):
        try:
            yield array("h", [1, 1])
        finally:
            cleanup()

    decoder.side_effect = decode
    monkeypatch.setattr(playback, "MAX_PCM_BYTES", 2)
    with pytest.raises(SpeechError, match="exceeded the playback limit"):
        playback.play_mp3(b"encoded", Cancellation())
    cleanup.assert_called_once()
    output.RawOutputStream.assert_not_called()


def test_cancelled_stream_does_not_hold_audio_job_during_network_cleanup(monkeypatch):
    provider = edge.EdgeProvider(streaming=True)
    entered, cleanup, release = Event(), Event(), Event()
    cancel = Cancellation()

    async def collect(*args):
        try:
            entered.set()
            await asyncio.Event().wait()
        finally:
            cleanup.set()
            release.wait(5)

    def play(source, cancellation, *_):
        assert entered.wait(2)
        cancellation.cancel()
        source.read(1024)

    monkeypatch.setattr(provider, "_collect", collect)
    monkeypatch.setattr(edge, "play_stream", play)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(provider.speak, "Preview", SpeechOptions(), cancel, Mock())
        try:
            assert cleanup.wait(2)
            with pytest.raises(SpeechCancelled):
                future.result(timeout=1)
        finally:
            release.set()
