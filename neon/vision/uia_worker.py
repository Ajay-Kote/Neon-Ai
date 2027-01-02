"""Internal Windows UI Automation reader. Stdout is a bounded private IPC reply."""

import sys
from pathlib import Path

from neon.desktop.input.native import NativeInput
from neon.desktop.screenshots import ScreenshotService, _window_dpi
from neon.tools.execution import ToolActionError, ToolUnsupported
from neon.vision.grounding import MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, WindowScope, _read_tree


def create_automation():
    # UIA client is initialized only in this disposable worker, not the voice
    # or model process. Resolve the OS type library by its system directory.
    sys.coinit_flags = 0  # MTA; comtypes initializes COM on import.
    import comtypes
    import comtypes.client
    import win32api

    library = comtypes.client.GetModule(str(Path(win32api.GetSystemDirectory()) / "UIAutomationCore.dll"))
    return comtypes.client.CreateObject(
        library.CUIAutomation, interface=library.IUIAutomation, clsctx=comtypes.CLSCTX_INPROC_SERVER,
    )


def verify_scope(backend, scope):
    if not backend.available():
        raise ToolUnsupported("The interactive desktop is unavailable.")
    window = backend.windows.inspect(scope.identity[0])
    if window is None or window.identity != scope.identity:
        raise ToolActionError("The observed window changed.", status="unverified")
    displays = tuple(sorted(backend.monitors(), key=lambda item: (not item[1], item[0])))
    if displays != scope.displays:
        raise ToolActionError("The display layout changed.", status="unverified")
    if (ScreenshotService(None, None)._window_bounds(backend, window) != scope.bounds
            or _window_dpi(backend, window) != scope.window_dpi):
        raise ToolActionError("The window geometry or DPI changed.", status="unverified")


def inspect(scope, *, native=NativeInput, automation=create_automation):
    backend = native()
    with backend.physical_pixels():
        verify_scope(backend, scope)
        client = automation()
        root = client.ElementFromHandle(scope.identity[0])
        result = _read_tree(root, client.ControlViewWalker, scope)
        verify_scope(backend, scope)
    return result


def main():
    # All exceptions are intentionally redacted. No accessibility text or
    # platform exception is written to stderr, logs, or provider requests.
    try:
        payload = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(payload) > MAX_REQUEST_BYTES or sys.platform != "win32":
            return 3
        scope = WindowScope.model_validate_json(payload)
        # Set the apartment before NativeInput imports pythoncom indirectly.
        sys.coinit_flags = 0
        result = inspect(scope)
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
