"""An optional local Tesseract adapter; no cloud, shell or temporary image files."""
from __future__ import annotations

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

    def read(self, frame: CapturedFrame) -> tuple[str, bool]:
        path = self.resolve()
        image = bitmap(frame)
        check_tool_cancellation()
        try:
            result = subprocess.run(
                [str(path), "stdin", "stdout", "-l", "eng", "--psm", "6"],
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
        text = result.stdout.decode("utf-8", errors="replace")
        # OCR output is untrusted content. Remove terminal controls, preserve
        # ordinary line breaks and never interpret any recognized instruction.
        text = "".join(ch for ch in text if ch in "\n\t" or not unicodedata.category(ch).startswith("C")).strip()
        return text[:MAX_OCR_TEXT], len(text) > MAX_OCR_TEXT
