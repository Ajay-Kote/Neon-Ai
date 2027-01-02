"""Disposable Windows-only practice window for Phase 4C.

This process has no network, file-management, or application automation
features. The only button increments its in-memory counter. The edit control
has no submit, save, or external destination.
"""

import re
import sys

CLASS_NAME = "NEON_Phase4C_Practice"
BUTTON_ID = 4101
COUNTER_ID = 4102
EDIT_ID = 4103
BUTTON_LABEL = "Increment"
SAMPLE_TEXT = "NEON practice"


def title_for(token: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("Invalid practice window token.")
    return f"NEON Practice · {token}"


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if sys.platform != "win32" or len(args) != 1:
        return 3
    try:
        title = title_for(args[0])
        import ctypes
        from ctypes import wintypes
        import win32api
        import win32con as c
        import win32gui as g

        module = win32api.GetModuleHandle(None)
        user = ctypes.WinDLL("user32.dll", winmode=0x800)
        user.SetProcessDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        user.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        user.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
        user.SetTimer.restype = ctypes.c_size_t

        controls = {}
        count = 0

        def procedure(hwnd, message, wparam, lparam):
            nonlocal count
            if message == c.WM_COMMAND:
                control, notification = wparam & 0xFFFF, (wparam >> 16) & 0xFFFF
                if (control == BUTTON_ID and notification == 0
                        and lparam == controls.get(BUTTON_ID)):
                    count += 1
                    g.SetWindowText(controls[COUNTER_ID], str(count))
                    return 0
            if message == c.WM_TIMER and wparam == 1:
                g.DestroyWindow(hwnd)
                return 0
            if message == c.WM_DESTROY:
                g.PostQuitMessage(0)
                return 0
            return g.DefWindowProc(hwnd, message, wparam, lparam)

        window_class = g.WNDCLASS()
        window_class.hInstance = module
        window_class.lpszClassName = CLASS_NAME
        window_class.lpfnWndProc = procedure
        window_class.hCursor = g.LoadCursor(0, c.IDC_ARROW)
        window_class.hbrBackground = c.COLOR_WINDOW + 1
        g.RegisterClass(window_class)
        hwnd = g.CreateWindow(
            CLASS_NAME, title, c.WS_OVERLAPPED | c.WS_CAPTION | c.WS_SYSMENU | c.WS_MINIMIZEBOX,
            c.CW_USEDEFAULT, c.CW_USEDEFAULT, 440, 240, 0, 0, module, None,
        )

        def child(kind, text, style, x, y, width, height, identifier):
            return g.CreateWindow(kind, text, c.WS_CHILD | c.WS_VISIBLE | style,
                                  x, y, width, height, hwnd, identifier, module, None)

        child("STATIC", "NEON controlled interaction practice (no external effects)", 0, 15, 12, 395, 24, 4110)
        controls[BUTTON_ID] = child("BUTTON", BUTTON_LABEL, c.WS_TABSTOP | c.BS_PUSHBUTTON, 15, 48, 155, 34, BUTTON_ID)
        child("STATIC", "Counter:", 0, 185, 54, 65, 24, 4111)
        controls[COUNTER_ID] = child("STATIC", "0", 0, 260, 54, 100, 24, COUNTER_ID)
        child("STATIC", "Practice text (unsaved):", 0, 15, 100, 250, 22, 4112)
        controls[EDIT_ID] = child("EDIT", "", c.WS_TABSTOP | c.WS_BORDER | c.ES_AUTOHSCROLL, 15, 130, 375, 32, EDIT_ID)
        g.ShowWindow(hwnd, c.SW_SHOWNORMAL)
        g.UpdateWindow(hwnd)
        # Self-closes even if the parent terminal disappears.
        if not user.SetTimer(hwnd, 1, 60000, None):
            g.DestroyWindow(hwnd)
            return 4
        g.PumpMessages()
        return 0
    except Exception:
        # No raw platform errors or local data leave the fixture.
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
