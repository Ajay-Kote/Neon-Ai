"""Phase 4B2: local OCR fixtures and optional real bundled-model smoke test."""

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.desktop import screenshots
from neon.tools.execution import ToolActionError
from neon.vision import grounding, ocr_worker
from neon.vision.cli import VisionCommands
from neon.vision.observation import ObservationSession
from neon.vision.ocr import MAX_LINES, LocalOCRService, OCRLine, OCRResult
from support.desktop_windows import CHROME
from test_screenshots import capture  # noqa: F401


def frame(**changes):
    original = screenshots.CapturedFrame(
        (-20, -10, 80, 90), (((-20, -10, 80, 90), True),),
        datetime(2027, 1, 2, tzinfo=timezone.utc), CHROME.identity, 144,
        b"\x01\x02\x03\xff" * 10_000,
    )
    return replace(original, **changes)


def scope():
    f = frame()
    return grounding.WindowScope(identity=f.window_identity, bounds=f.bounds, displays=f.displays,
                                 window_dpi=f.window_dpi)


def box(x=5, y=10):
    return [[x, y], [x + 20, y], [x + 20, y + 10], [x, y + 10]]


def output(boxes=None, texts=None, scores=None):
    return SimpleNamespace(boxes=boxes, txts=texts, scores=scores)


def test_converts_relative_ocr_boxes_and_filters_low_confidence_and_outside():
    raw = output([box(), box(), box(-100), box(10, 40)],
                 ["NEON ready", "uncertain", "outside", "\x1b[1mText\u202e"], [.99, .4, .9, .8])
    result = ocr_worker.convert_result(raw, scope().bounds)
    assert [(line.text, line.bounds) for line in result.lines] == [
        ("NEON ready", (-15, 0, 5, 10)), ("[1mText", (-10, 30, 10, 40)),
    ]
    assert result.limited
    assert result.lines[0].confidence == .99


def test_empty_and_truncated_results_are_explicit():
    empty = ocr_worker.convert_result(output(), scope().bounds)
    assert not empty.lines and not empty.limited
    count = MAX_LINES + 10
    limited = ocr_worker.convert_result(output([box()] * count, ["A" * 500] * count, [.9] * count), scope().bounds)
    assert len(limited.lines) == MAX_LINES and limited.limited
    assert len(limited.lines[0].text) == grounding.MAX_LABEL


@pytest.mark.parametrize("raw", [
    output([box()], None, [.8]), output([box()], ["A", "B"], [.8]),
    output([[[1, 2]]], ["A"], [.8]),
    output([box(float("nan"))], ["A"], [.8]),
    output([box()], ["A"], [float("inf")]),
    output([box()], ["A"], [1.5]),
])
def test_malformed_ocr_outputs_fail_closed(raw):
    with pytest.raises(ToolActionError):
        ocr_worker.convert_result(raw, scope().bounds)


def test_optional_models_must_exist_and_match_pinned_hashes(tmp_path, monkeypatch):
    with pytest.raises(ToolActionError):
        ocr_worker.bundled_models(tmp_path)
    for filename in ocr_worker.MODEL_FILES:
        (tmp_path / filename).write_bytes(b"wrong model")
    with pytest.raises(ToolActionError):
        ocr_worker.bundled_models(tmp_path)
    import hashlib
    expected = {filename: hashlib.sha256(b"wrong model").hexdigest()
                for filename in ocr_worker.MODEL_FILES}
    monkeypatch.setattr(ocr_worker, "MODEL_FILES", expected)
    assert ocr_worker.bundled_models(tmp_path) == [str(tmp_path / name) for name in expected]


def test_ocr_uses_top_down_bgr_array_not_file_or_url():
    pytest.importorskip("numpy")
    engine = Mock(return_value=output([box()], ["Save"], [.99]))
    capture = Mock()
    capture.capture_frame.return_value = frame()
    result = ocr_worker.read(scope(), capture=capture, engine_factory=lambda: engine)
    capture.capture_frame.assert_called_once_with(
        "window", max_pixels=16_000_000, measure_window_dpi=True,
        expected_window_identity=CHROME.identity,
    )
    args, kwargs = engine.call_args
    assert args[0].shape == (100, 100, 3)
    assert args[0][0, 0].tolist() == [1, 2, 3]
    assert args[0].flags.c_contiguous
    assert kwargs == {"use_cls": False}
    assert result.lines[0].text == "Save"


@pytest.mark.parametrize("changes", [
    {"window_identity": (123, 45, 67, 1.0, "changed")},
    {"bounds": (-21, -10, 79, 90)},
    {"window_dpi": 96},
    {"displays": (((0, 0, 100, 100), True),)},
])
def test_ocr_never_processes_a_changed_window(changes):
    source, engine = Mock(), Mock()
    source.capture_frame.return_value = frame(**changes)
    with pytest.raises(ToolActionError):
        ocr_worker.read(scope(), capture=source, engine_factory=engine)
    engine.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"pixels": b"\0" * 40000},
    {"pixels": b"short"},
    {"coordinate_space": "logical_pixels"},
])
def test_unreadable_frames_never_start_ocr_engine(changes):
    pytest.importorskip("numpy")
    engine = Mock()
    with pytest.raises(ToolActionError):
        ocr_worker.recognize_pixels(frame(**changes), engine_factory=engine)
    engine.assert_not_called()


def test_native_capture_rejects_changed_expected_window_before_pixels(capture):
    backend, pixels, _, directory, _ = capture
    with pytest.raises(ToolActionError):
        screenshots.ScreenshotService(None, directory).capture_frame(
            "window", expected_window_identity=(999, 99, 99, 1.0, "other"),
        )
    pixels.assert_not_called()
    assert not directory.exists()
    backend.user.SendInput.assert_not_called()


@pytest.fixture
def session():
    source = Mock()
    source.capture_frame.return_value = frame()
    clock = [100.0]
    return ObservationSession(capture=source, clock=lambda: clock[0]), source, clock


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(grounding, "sys", SimpleNamespace(platform="win32", executable=sys.executable))
    response = OCRResult(lines=(OCRLine(text="NEON ready", bounds=(-15, 0, 5, 10), confidence=.99),),
                         limited=False)
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout=response.model_dump_json().encode("utf-8")))
    return LocalOCRService(run=run), run


def test_ocr_reader_enforces_same_local_worker_scope_and_timeout(session, service):
    observation, _, _ = session
    reader, run = service
    observation.observe("window", approved=True)
    result = reader.read(observation, approved=True)
    assert result.lines[0].text == "NEON ready"
    args, kwargs = run.call_args
    assert args[0][-1] == "neon.vision.ocr_worker"
    assert kwargs["timeout"] <= 12.0
    assert b"pixels" not in kwargs["input"]


def test_ocr_unapproved_stale_and_invalid_response(session, service):
    observation, _, clock = session
    reader, run = service
    observation.observe("window", approved=True)
    with pytest.raises(ToolActionError):
        reader.read(observation)
    clock[0] += 16
    with pytest.raises(ToolActionError):
        reader.read(observation, approved=True)
    run.assert_not_called()
    observation.observe("window", approved=True)
    run.return_value.stdout = b'{"lines":[{"text":"X","bounds":[0,0,999,999],"confidence":0.9}],"limited":false}'
    with pytest.raises(ToolActionError):
        reader.read(observation, approved=True)
    assert observation.latest() is None


@pytest.mark.parametrize("reply", ["n", "", "yes", KeyboardInterrupt()])
def test_ocr_decline_never_reads_pixels(session, service, reply):
    observation, source, _ = session
    reader, run = service
    console, wait = Mock(), Mock()
    if isinstance(reply, str):
        console.input.return_value = reply
    else:
        console.input.side_effect = reply
    VisionCommands(console, session=observation, ocr=reader, wait=wait).handle("read window")
    source.capture_frame.assert_not_called()
    run.assert_not_called()
    assert observation.latest() is None


def test_ocr_command_does_not_send_text_to_provider(monkeypatch, session, service, tmp_path):
    observation, _, _ = session
    reader, run = service
    console = Mock()
    console.input.side_effect = ["/vision read window", "y", "/vision status", "/exit"]
    provider, router = Mock(model="test-model"), Mock()
    router.create.return_value = provider
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "VisionCommands", lambda c: VisionCommands(
        c, session=observation, ocr=reader, wait=Mock()))
    assert main.main() == 0
    assert run.call_count == 1
    provider.generate.assert_not_called()
    assert observation.latest() is None
    assert not (tmp_path / "logs" / "tool-executions.jsonl").exists()
    calls = [call for call in console.print.call_args_list if "NEON ready ·" in call.args[0]]
    assert calls and calls[0].kwargs["markup"] is False


def test_real_bundled_ocr_on_synthetic_screen(monkeypatch):
    pytest.importorskip("rapidocr")
    pytest.importorskip("onnxruntime")
    from PIL import Image, ImageDraw, ImageFont
    import socket

    def unexpected_network(*args, **kwargs):
        raise AssertionError("The OCR fixture must not attempt network access.")

    monkeypatch.setattr(socket.socket, "connect", unexpected_network)
    monkeypatch.setattr(socket.socket, "connect_ex", unexpected_network)
    # Programmatically generated text fixture (no personal data or desktop).
    image = Image.new("RGBA", (640, 180), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=48)
    draw.text((24, 25), "NEON READY", font=font, fill="black")
    draw.text((24, 95), "Local OCR 2027", font=font, fill="black")
    fixture = screenshots.CapturedFrame(
        (0, 0, 640, 180), (((0, 0, 640, 180), True),),
        datetime(2027, 1, 2, tzinfo=timezone.utc), None, None, image.tobytes("raw", "BGRA"),
    )
    result = ocr_worker.recognize_pixels(fixture)
    text = " ".join(line.text for line in result.lines).casefold()
    assert "neon ready" in text and "local ocr 2027" in text
    assert all(grounding.contains(fixture.bounds, line.bounds) for line in result.lines)
