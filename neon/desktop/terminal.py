"""Fixed Windows utility invocations with bounded, private output."""

import ctypes
import locale
import re
import subprocess
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from pydantic import BaseModel, ConfigDict
from typing import Literal

from neon.desktop.platform import detect_platform
from neon.security.permissions import PermissionLevel
from neon.tools.execution import ToolActionError, ToolUnsupported, check_tool_cancellation

TERMINAL_TOOL = "run_terminal_diagnostic"
MAX_OUTPUT = 16384
TIMEOUT = 4.0
PLAN_GUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
_COMMANDS = {
    "cmd.exe": {("/d", "/c", "ver")},
    "powercfg.exe": {("/list",), ("/getactivescheme",)},
    "shutdown.exe": {("/s", "/t", "0"), ("/r", "/t", "0")},
}


def system_directory() -> Path:
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800)
    get_directory = kernel.GetSystemDirectoryW
    get_directory.argtypes, get_directory.restype = (ctypes.c_wchar_p, ctypes.c_uint), ctypes.c_uint
    buffer = ctypes.create_unicode_buffer(32768)
    if not 0 < get_directory(buffer, len(buffer)) < len(buffer):
        raise OSError("System directory unavailable")
    return Path(buffer.value).resolve(strict=True)


def system_executable(relative: str) -> Path:
    root = system_directory()
    requested = root / relative
    observed = requested.resolve(strict=True)
    if not root.is_absolute() or not observed.is_relative_to(root) or observed != requested or not observed.is_file():
        raise OSError("The system executable could not be verified")
    return observed


def run_system_utility(executable: str, arguments: tuple[str, ...], *, interruptible: bool = True) -> str:
    """Dispatch one explicitly supported utility and argument vector."""
    if not (arguments in _COMMANDS.get(executable, ()) or (
        executable == "powercfg.exe" and len(arguments) == 2 and arguments[0] == "/setactive"
        and re.fullmatch(PLAN_GUID, arguments[1])
    )):
        raise ToolActionError("The utility arguments are not allowlisted.", status="invalid_parameters")
    check_tool_cancellation()
    try:
        path = system_executable(executable)
        check_tool_cancellation()
        child = subprocess.Popen(
            [str(path), *arguments], executable=str(path), cwd=str(path.parent), shell=False,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (AttributeError, FileNotFoundError):
        raise ToolUnsupported("The required Windows system utility is unavailable.") from None
    except OSError:
        raise ToolActionError("Windows could not start the system utility with current permissions.",
                              status="failed") from None

    finished = Event()
    output = []

    def read():
        try:
            output.append(child.stdout.read(MAX_OUTPUT + 1))
        except OSError:
            pass
        finally:
            finished.set()

    reader = Thread(target=read, daemon=True)
    reader.start()
    deadline = monotonic() + TIMEOUT
    try:
        while not finished.wait(0.025) or child.poll() is None:
            if interruptible:
                check_tool_cancellation()
            if monotonic() >= deadline:
                raise ToolActionError("The system utility timed out.",
                                      status="failed" if interruptible else "unverified")
            if finished.is_set() and output and len(output[0]) > MAX_OUTPUT:
                break
            if finished.is_set():
                # The pipe can close just before Windows reports process exit.
                if child.poll() is None:
                    try:
                        child.wait(timeout=0.025)
                    except subprocess.TimeoutExpired:
                        continue
        if not output or len(output[0]) > MAX_OUTPUT:
            raise ToolActionError("No bounded diagnostic output could be verified.",
                                  status="failed" if interruptible else "unverified")
        if child.returncode != 0:
            raise ToolActionError("Windows rejected the operation or current permissions are insufficient.", status="failed")
        if interruptible:
            check_tool_cancellation()
        payload = output[0]
        encoding = ("utf-16" if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else
                    "utf-16-le" if b"\0" in payload[:64] else locale.getpreferredencoding(False))
        return payload.decode(encoding, errors="replace")
    finally:
        if child.poll() is None:
            child.kill()
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        reader.join(timeout=1)
        if not reader.is_alive():
            child.stdout.close()


class DiagnosticArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["windows_version"] = "windows_version"


def diagnostic_permission(arguments, text, semantic_intent):
    from neon.desktop.intents import direct_utility_evidence

    evidence = direct_utility_evidence(text, allow_question=True)
    if (arguments.operation == "windows_version" and evidence
            and re.search(r"\b(?:windows|win)\b|विंडोज़?", evidence)
            and re.search(r"\b(?:version|build)\b|वर्ज़?न|वर्शन|संस्करण|बिल्ड", evidence)):
        return PermissionLevel.READ_ONLY, None
    return PermissionLevel.BLOCKED, None


def run_terminal_diagnostic(operation="windows_version"):
    if not detect_platform().windows_compatible:
        raise ToolUnsupported("Windows diagnostics require Windows.")
    if operation != "windows_version":
        raise ToolActionError("The diagnostic operation is not allowlisted.", status="invalid_parameters")
    # 'ver' is a cmd builtin. The script is fixed, and /d disables registry AutoRun.
    text = run_system_utility("cmd.exe", ("/d", "/c", "ver"))
    version = re.search(r"\b\d{1,4}(?:\.\d{1,10}){2,3}\b", text)
    if version is None:
        raise ToolActionError("Windows did not return a recognized version.", status="unverified")
    return {"operation": operation, "windows_version": version[0]}
