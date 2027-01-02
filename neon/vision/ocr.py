"""An optional local Tesseract adapter; no cloud, shell or temporary image files."""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import unicodedata

from neon.desktop.screenshots import CapturedFrame, _bitmap_info
from neon.tools.execution import ToolActionError, ToolUnsupported, check_tool_cancellation

MAX_OCR_PIXELS = 8_500_000
MAX_OCR_TEXT = 4_000
MAX_OCR_WORDS = 100
OCR_TIMEOUT_SECONDS = 10


def default_executable() -> Path | None:
    # Do not use the current directory, a PATH search or provider-supplied path
    # for a subprocess receiving potentially sensitive pixels.
    if sys.platform != "win32":
        return None
    program_files = os.environ.get("ProgramFiles")
    if not program_files:
        return None
    path = Path(program_files) / "Tesseract-OCR" / "tesseract.exe"
    return path if path.is_absolute() and path.is_file() else None


def bitmap(frame: CapturedFrame) -> bytes:
    width, height = frame.bounds[2] - frame.bounds[0], frame.bounds[3] - frame.bounds[1]
    if min(width, height) <= 0 or width * height > MAX_OCR_PIXELS or len(frame.pixels) != width * height * 4:
        raise ToolActionError("The screen image is incomplete or too large for local OCR.", status="invalid_parameters")
    return (struct.pack("<2sIHHI", b"BM", 54 + len(frame.pixels), 0, 0, 54)
            + _bitmap_info(width, height) + frame.pixels)


class LocalOcr:
    def __init__(self, executable: Path | None = None):
        self.executable = executable

    def resolve(self) -> Path:
        path = self.executable or default_executable()
        if path is None or not path.is_absolute() or not path.is_file():
            raise ToolUnsupported(
                "Local OCR requires Tesseract with English language data installed in the standard Program Files location."
            )
        return path

    def _run(self, frame: CapturedFrame, *, locations: bool = False) -> str:
        path = self.resolve()
        image = bitmap(frame)
        check_tool_cancellation()
        args = [str(path), "stdin", "stdout", "-l", "eng", "--psm", "6"]
        if locations:
            args.append("tsv")
        try:
            result = subprocess.run(
                args,
                input=image, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=OCR_TIMEOUT_SECONDS, check=False, shell=False,
                cwd=str(path.parent),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise ToolActionError("Local OCR exceeded its time budget.", status="failed") from None
        except OSError:
            raise ToolUnsupported("Local OCR could not start.") from None
        check_tool_cancellation()
        if result.returncode != 0:
            raise ToolActionError("Local OCR failed. Check the Tesseract installation and English language data.",
                                  status="failed")
        return result.stdout.decode("utf-8", errors="replace")

    def read(self, frame: CapturedFrame) -> tuple[str, bool]:
        # OCR output is untrusted content. Never interpret recognized instructions.
        text = "".join(ch for ch in self._run(frame) if ch in "\n\t" or not unicodedata.category(ch).startswith("C")).strip()
        return text[:MAX_OCR_TEXT], len(text) > MAX_OCR_TEXT

    def locate(self, frame: CapturedFrame) -> tuple[tuple[OcrWord, ...], bool]:
        return parse_words(self._run(frame, locations=True), frame.bounds)


@dataclass(frozen=True)
class OcrWord:
    text: str
    bounds: tuple[int, int, int, int]
    confidence: float


_TSV_HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def parse_words(tsv: str, bounds: tuple[int, int, int, int]) -> tuple[tuple[OcrWord, ...], bool]:
    """Translate validated OCR-relative word bounds into physical desktop pixels.

    Boxes are reference information only, not identities or click targets.
    A malformed geometry row is never clipped, approximated, or guessed.
    """
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    lines = iter(tsv.splitlines())
    if next(lines, None) != _TSV_HEADER:
        raise ToolActionError("Local OCR returned an unsupported word-location format.", status="unverified")
    words = []
    truncated = False
    for index, line in enumerate(lines):
        if index >= 3000:
            truncated = True
            break
        parts = line.split("\t", 11)
        if len(parts) != 12 or parts[0] != "5":
            continue
        try:
            x, y, w, h = map(int, parts[6:10])
            confidence = float(parts[10])
        except ValueError:
            continue
        if not (0 <= x < x+w <= width and 0 <= y < y+h <= height
                and math.isfinite(confidence) and 0 <= confidence <= 100):
            continue
        text = "".join(c for c in parts[11] if not unicodedata.category(c).startswith("C")).strip()
        if not text:
            continue
        if len(words) >= MAX_OCR_WORDS:
            truncated = True
            break
        if len(text) > 120:
            text = text[:120]
            truncated = True
        words.append(OcrWord(text, (left+x, top+y, left+x+w, top+y+h), confidence))
    return tuple(words), truncated


def present_words(words: tuple[OcrWord, ...], truncated: bool) -> tuple[str, bool]:
    lines = [f"{word.text} · ({word.bounds[0]}, {word.bounds[1]})–({word.bounds[2]}, {word.bounds[3]}) · OCR confidence {word.confidence:.0f}/100"
             for word in words]
    accepted = []
    remaining = MAX_OCR_TEXT
    for line in lines:
        if len(line) + 1 > remaining:
            truncated = True
            break
        accepted.append(line)
        remaining -= len(line) + 1
    return "\n".join(accepted), truncated
