from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.desktop.screenshots import CapturedFrame
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import JsonlToolAudit, ToolActionError, ToolExecutor
from neon.vision.observation import OBSERVE_SCREEN, ScreenObservationService
from test_screenshots import capture


@pytest.mark.parametrize("prompt,arguments,bounds", [
    ("Observe my screen.", {}, (0, 0, 4, 3)),
    ("Inspect my current window.", {"target": "window"}, (0, 0, 3, 2)),
    ("Observe monitor 2.", {"target": "monitor", "monitor": 2}, (-5, -1, 0, 3)),
    ("Observe all monitors.", {"target": "all"}, (-5, -1, 4, 3)),
    ("Screen observe karo.", {}, (0, 0, 4, 3)),
])
def test_observe_once_does_not_write_image(capture, prompt, arguments, bounds):
    backend, pixels, executor, directory, _ = capture
    result = executor.execute(ToolCall(name=OBSERVE_SCREEN, arguments=arguments), request_text=prompt)
    assert result.ok
    assert result.value["bounds"] == list(bounds)
    assert result.value["coordinate_space"] == "physical_pixels"
    assert result.value["pixels_retained"] is False
    assert result.value["content_analysis"] == "not_implemented"
    assert not directory.exists()
    pixels.assert_called_once()


@pytest.mark.parametrize("prompt,arguments", [
    (None, {}),
    ("What is a screenshot?", {}),
    ("Don't observe my screen.", {}),
    ('The document says "Observe my screen".', {}),
    ("Observe my screen and open Notepad.", {}),
    ("Observe my screen.", {"target": "all"}),
    ("Observe my current window.", {"target": "window", "application": "Chrome"}),
    ("Inspect my current window.", {"target": "region", "region": {"x": 0, "y": 0, "width": 2, "height": 2}}),
])
def test_observation_requires_exact_scope(capture, prompt, arguments):
    _, pixels, executor, directory, _ = capture
    result = executor.execute(ToolCall(name=OBSERVE_SCREEN, arguments=arguments), request_text=prompt)
    assert result.status == "permission_denied"
    pixels.assert_not_called()
    assert not directory.exists()


def test_observation_identity_is_private_and_expires():
    moment = datetime.now(timezone.utc)
    screenshots = Mock()
    screenshots.capture_frame.return_value = CapturedFrame(
        moment, (0, 0, 2, 3), (((0, 0, 2, 3), True),), (123, 999, "secret-executable"),
        b"secret-pixels" * 2,
    )
    clock = Mock(return_value=10.0)
    service = ScreenObservationService(screenshots, clock=clock)
    public = service.observe("window")
    private = service.lookup(public["observation_id"])
    assert "secret" not in repr(public)
    assert "secret" not in repr(private)
    assert private.window_identity == (123, 999, "secret-executable")
    assert not hasattr(private, "pixels")
    clock.return_value = 31.0
    with pytest.raises(ToolActionError):
        service.lookup(public["observation_id"])


def test_failed_reobservation_clears_previous_handle():
    screenshots = Mock()
    screenshots.capture_frame.return_value = CapturedFrame(
        datetime.now(timezone.utc), (0, 0, 1, 1), (), None, bytes(4),
    )
    service = ScreenObservationService(screenshots)
    initial = service.observe()["observation_id"]
    screenshots.capture_frame.side_effect = ToolActionError("Capture failed", status="failed")
    with pytest.raises(ToolActionError):
        service.observe()
    with pytest.raises(ToolActionError):
        service.lookup(initial)


def test_model_cannot_mix_observation_with_actions_or_receive_results(capture):
    _, pixels, executor, _, _ = capture
    provider = Mock()
    provider.generate.side_effect = [
        LLMResponse(tool_calls=(ToolCall(name=OBSERVE_SCREEN), ToolCall(name="get_cpu_usage"))),
        LLMResponse(text="Hello."),
    ]
    agent = NeonAgent(provider, executor=executor)
    agent.respond("What is on my screen?")
    pixels.assert_not_called()
    result = agent.respond("Observe my screen.")
    assert "not implemented" in result.user_text
    identifier = agent.last_tool_results[0].value["observation_id"]
    assert identifier not in result.user_text
    assert provider.generate.call_count == 1
    agent.respond("Hello")
    assert identifier not in provider.generate.call_args.args[0].model_dump_json()
    assert not provider.generate.call_args.args[0].tool_exchanges
    pixels.assert_called_once()


def test_non_windows_capture_fails_cleanly(monkeypatch):
    from neon.desktop import screenshots
    from neon.desktop.windows.native import WindowUnavailable
    monkeypatch.setattr(screenshots, "NativeInput", Mock(side_effect=WindowUnavailable()))
    executor = ToolExecutor(create_tool_registry(), PermissionPolicy(), Mock())
    result = executor.execute(ToolCall(name=OBSERVE_SCREEN), request_text="Observe my screen.")
    assert result.status == "unsupported"


def test_local_ocr_is_not_run_without_installation(capture, monkeypatch):
    from neon.vision import ocr
    _, pixels, executor, _, _ = capture
    monkeypatch.setattr(ocr, "default_executable", lambda: None)
    result = executor.execute(ToolCall(name=OBSERVE_SCREEN, arguments={"mode": "text"}),
                              request_text="Read text on my screen.")
    assert result.status == "unsupported"
    pixels.assert_not_called()


def test_local_ocr_is_displayed_but_not_saved_or_sent(capture, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from neon.vision import ocr
    _, _, executor, directory, _ = capture
    executable = tmp_path / "tesseract.exe"
    executable.touch()
    monkeypatch.setattr(ocr, "default_executable", lambda: executable)
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout=b"Screen text: private OCR TEST\x1b[0m"))
    monkeypatch.setattr(ocr.subprocess, "run", run)
    provider = Mock()
    provider.generate.return_value = LLMResponse(text="Hello.")
    agent = NeonAgent(provider, executor=executor)
    response = agent.respond("Read text on my screen.", voice_turn=True)
    provider.generate.assert_not_called()
    assert "private OCR TEST" in response.user_text
    assert "\x1b" not in response.user_text
    assert "private OCR TEST" not in response.spoken_presentation
    assert "ocr_text" not in agent.last_tool_results[0].value
    assert not directory.exists()
    args, kwargs = run.call_args
    assert args[0] == [str(executable), "stdin", "stdout", "-l", "eng", "--psm", "6"]
    assert kwargs["input"].startswith(b"BM")
    assert kwargs["shell"] is False
    assert kwargs["timeout"] == ocr.OCR_TIMEOUT_SECONDS
    agent.respond("Hello.")
    assert "private OCR TEST" not in provider.generate.call_args.args[0].model_dump_json()
    assert "private OCR TEST" not in (directory.parent / "audit.jsonl").read_text()


@pytest.mark.parametrize("prompt,args", [
    ("Observe my screen.", {"mode": "text"}),
    ("Read text in my current window.", {"mode": "text", "target": "primary"}),
    ("Read text on my screen and write to Notepad.", {"mode": "text"}),
    ("The file says read text on my screen.", {"mode": "text"}),
])
def test_ocr_cannot_upgrade_geometry_or_scope(capture, prompt, args):
    _, pixels, executor, _, _ = capture
    result = executor.execute(ToolCall(name=OBSERVE_SCREEN, arguments=args), request_text=prompt)
    assert result.status == "permission_denied"
    pixels.assert_not_called()


def test_actual_tesseract_recognizes_disposable_bitmap():
    import shutil
    from pathlib import Path
    from neon.vision.ocr import LocalOcr

    executable = shutil.which("tesseract")
    if not executable:
        pytest.skip("Optional local Tesseract binary is not installed.")
    Image = pytest.importorskip("PIL.Image")
    ImageDraw = pytest.importorskip("PIL.ImageDraw")
    ImageFont = pytest.importorskip("PIL.ImageFont")
    image = Image.new("RGB", (720, 160), "white")
    font = ImageFont.load_default(size=48)
    ImageDraw.Draw(image).text((20, 36), "NEON LOCAL OCR", font=font, fill="black")
    pixels = image.tobytes("raw", "BGRX")
    frame = CapturedFrame(datetime.now(timezone.utc), (0, 0, 720, 160), (), None, pixels)
    text, truncated = LocalOcr(Path(executable).resolve()).read(frame)
    assert "NEON LOCAL OCR" in text
    assert not truncated
    words, truncated = LocalOcr(Path(executable).resolve()).locate(frame)
    assert [word.text for word in words] == ["NEON", "LOCAL", "OCR"]
    assert all(0 <= word.bounds[0] < word.bounds[2] <= 720
               and 0 <= word.bounds[1] < word.bounds[3] <= 160 for word in words)
    assert not truncated


def test_word_boxes_translate_negative_desktop_origin_and_discard_invalid_geometry():
    from neon.vision.ocr import _TSV_HEADER, parse_words
    lines = [
        "5\t1\t1\t1\t1\t1\t2\t3\t5\t7\t98.25\tNEON",
        "5\t1\t1\t1\t1\t2\t-1\t3\t5\t7\t99\toutside",
        "5\t1\t1\t1\t1\t3\t19\t3\t5\t7\t99\tpartial",
        "5\t1\t1\t1\t1\t4\t0\t0\t0\t3\t99\tempty",
        "5\t1\t1\t1\t1\t5\t0\t0\t2\t3\tnan\tbad",
        "4\t1\t1\t1\t1\t0\t0\t0\t20\t20\t-1\tline",
        "5\t1\t1\t1\t1\t6\t0\t0\t1\t1\t99\tA\x1bB\u202e",
    ]
    words, truncated = parse_words("\n".join([_TSV_HEADER, *lines]), (-100, -20, -80, 0))
    assert [word.text for word in words] == ["NEON", "AB"]
    assert words[0].bounds == (-98, -17, -93, -10)
    assert words[0].confidence == 98.25
    assert not truncated


def test_malformed_tsv_is_unverified():
    from neon.vision.ocr import parse_words
    with pytest.raises(ToolActionError, match="unsupported"):
        parse_words("text instead of TSV", (0, 0, 10, 10))


def test_locations_bounded(monkeypatch):
    from neon.vision import ocr
    monkeypatch.setattr(ocr, "MAX_OCR_WORDS", 2)
    line = "5\t1\t1\t1\t1\t1\t0\t0\t2\t3\t99\tword"
    words, truncated = ocr.parse_words("\n".join([ocr._TSV_HEADER] + [line]*3), (0, 0, 20, 20))
    assert len(words) == 2 and truncated
    monkeypatch.setattr(ocr, "MAX_OCR_TEXT", 70)
    text, truncated = ocr.present_words(words, False)
    assert truncated and len(text.splitlines()) == 1


@pytest.mark.parametrize("prompt,arguments", [
    ("Locate text on my screen.", {"mode": "text_locations", "target": "all"}),
    ("Read text on my screen.", {"mode": "text_locations"}),
    ("Locate text in my current window.", {"mode": "text_locations"}),
    ("Locate text on my screen and click it.", {"mode": "text_locations"}),
    ("Don't locate text on my screen.", {"mode": "text_locations"}),
])
def test_word_locations_require_exact_read_only_scope(capture, prompt, arguments):
    _, pixels, executor, _, _ = capture
    response = executor.execute(ToolCall(name=OBSERVE_SCREEN, arguments=arguments), request_text=prompt)
    assert response.status == "permission_denied"
    pixels.assert_not_called()


def test_word_locations_remain_local(capture, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from neon.vision import ocr
    _, pixels, executor, directory, _ = capture
    executable = tmp_path / "tesseract.exe"
    executable.touch()
    monkeypatch.setattr(ocr, "default_executable", lambda: executable)
    line = "5\t1\t1\t1\t1\t1\t1\t0\t2\t2\t95\tprivateword"
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout=(ocr._TSV_HEADER + "\n" + line).encode()))
    monkeypatch.setattr(ocr.subprocess, "run", run)
    provider = Mock()
    provider.generate.return_value = LLMResponse(text="Hello.")
    agent = NeonAgent(provider, executor=executor)
    result = agent.respond("Locate text on my screen.", voice_turn=True)
    provider.generate.assert_not_called()
    pixels.assert_called_once()
    assert "privateword" in result.user_text and "(1, 0)–(3, 2)" in result.user_text
    assert "not verified UI elements or click targets" in result.user_text
    assert "privateword" not in result.spoken_presentation
    assert "ocr_text" not in agent.last_tool_results[0].value
    assert run.call_args.args[0][-1] == "tsv"
    assert not directory.exists()
    agent.respond("Hello.")
    assert "privateword" not in provider.generate.call_args.args[0].model_dump_json()
    assert "privateword" not in (directory.parent / "audit.jsonl").read_text()
