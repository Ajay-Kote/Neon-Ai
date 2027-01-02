"""Private one-shot OCR process. Only bundled, verified CPU models are used."""

import hashlib
import math
import sys
from pathlib import Path

from neon.desktop.screenshots import ScreenshotService
from neon.tools.execution import ToolActionError, ToolUnsupported
from neon.vision.grounding import (
    MAX_LABEL, MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, WindowScope, contains, safe_label,
)
from neon.vision.observation import MAX_OBSERVATION_PIXELS
from neon.vision.ocr import MAX_LINES, MIN_CONFIDENCE, OCRLine, OCRResult

MODEL_FILES = {
    "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
}


def bundled_models(directory):
    paths = []
    for filename, expected_hash in MODEL_FILES.items():
        path = directory / filename
        if not path.is_file():
            raise ToolUnsupported("Bundled offline OCR models are missing.")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != expected_hash:
            raise ToolUnsupported("Bundled offline OCR model verification failed.")
        paths.append(str(path))
    return paths


def create_engine():
    import rapidocr
    import onnxruntime
    from rapidocr.utils.download_file import DownloadFile

    det, rec = bundled_models(Path(rapidocr.__file__).resolve().parent / "models")

    # The pinned package includes these weights and an embedded character
    # dictionary. Reject all optional download paths, including fonts/dicts.
    def no_download(*args, **kwargs):
        raise ToolUnsupported("Local OCR cannot download missing model assets.")

    DownloadFile.run = staticmethod(no_download)
    onnxruntime.disable_telemetry_events()
    return rapidocr.RapidOCR(params={
        "Global.use_cls": False,
        "Global.text_score": MIN_CONFIDENCE,
        "Global.max_side_len": 1800,
        "Global.log_level": "error",
        "Det.model_path": det,
        "Rec.model_path": rec,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    })


def convert_result(output, bounds):
    """Convert local image coordinates to physical desktop bounds conservatively."""
    boxes, texts, scores = output.boxes, output.txts, output.scores
    if boxes is None and texts is None and scores is None:
        return OCRResult(lines=(), limited=False)
    if any(value is None for value in (boxes, texts, scores)) or not len(boxes) == len(texts) == len(scores):
        raise ToolActionError("OCR returned incomplete results.", status="unverified")
    left, top, _, _ = bounds
    result = []
    limited = len(texts) > MAX_LINES
    for box, raw_text, raw_score in zip(boxes[:MAX_LINES], texts[:MAX_LINES], scores[:MAX_LINES], strict=True):
        if len(box) != 4 or any(len(point) != 2 for point in box):
            raise ToolActionError("OCR returned invalid geometry.", status="unverified")
        xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
        score = float(raw_score)
        if not all(math.isfinite(n) for n in (*xs, *ys, score)) or not 0 <= score <= 1:
            raise ToolActionError("OCR returned invalid confidence or geometry.", status="unverified")
        if score < MIN_CONFIDENCE:
            limited = True
            continue
        physical = (left + math.floor(min(xs)), top + math.floor(min(ys)),
                    left + math.ceil(max(xs)), top + math.ceil(max(ys)))
        text = safe_label(raw_text)
        if not text or not contains(bounds, physical):
            limited = True
            continue
        if len(raw_text) > MAX_LABEL:
            limited = True
        result.append(OCRLine(text=text, bounds=physical, confidence=score))
    return OCRResult(lines=tuple(result), limited=limited)


def recognize_pixels(frame, *, engine_factory=create_engine):
    import numpy as np

    if (frame.width <= 0 or frame.height <= 0 or frame.width * frame.height > MAX_OBSERVATION_PIXELS
            or len(frame.pixels) != frame.width * frame.height * 4
            or frame.coordinate_space != "physical_pixels" or frame.dpi_context != "per_monitor_v2"
            or all(not any(frame.pixels[channel::4]) for channel in range(3))):
        raise ToolActionError("The local image is incomplete or unreadable.", status="unverified")
    # GDI supplies top-down BGRA; RapidOCR accepts a BGR array, not a URL/file.
    bgr = np.ascontiguousarray(np.frombuffer(frame.pixels, dtype=np.uint8)
                               .reshape(frame.height, frame.width, 4)[:, :, :3])
    return convert_result(engine_factory()(bgr, use_cls=False), frame.bounds)


def read(scope, *, capture=None, engine_factory=create_engine):
    service = capture if capture is not None else ScreenshotService(None, None)
    # Check the expected native window before reading pixels, then verify all
    # geometry against the approved observation before handing pixels to OCR.
    frame = service.capture_frame(
        "window", max_pixels=MAX_OBSERVATION_PIXELS, measure_window_dpi=True,
        expected_window_identity=scope.identity,
    )
    if (frame.window_identity != scope.identity or frame.bounds != scope.bounds
            or frame.window_dpi != scope.window_dpi or frame.displays != scope.displays):
        raise ToolActionError("The observed window changed before OCR.", status="unverified")
    return recognize_pixels(frame, engine_factory=engine_factory)


def main():
    try:
        payload = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if sys.platform != "win32" or len(payload) > MAX_REQUEST_BYTES:
            return 3
        scope = WindowScope.model_validate_json(payload)
        result = read(scope)
        encoded = result.model_dump_json().encode("utf-8")
        if len(encoded) > MAX_RESPONSE_BYTES:
            return 4
        sys.stdout.buffer.write(encoded)
        sys.stdout.buffer.flush()
        return 0
    except (ImportError, ToolUnsupported):
        return 3
    except Exception:
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
