"""Windows application sources and native launch verification."""

import ctypes
import os
import re
import stat
import subprocess
import unicodedata
from ctypes import wintypes
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Literal
from uuid import UUID

from neon.desktop.applications.identity import Application, KNOWN_NAMES
from neon.desktop.platform import detect_platform
from neon.desktop.terminal import system_executable
from neon.desktop.windows_com import _Guid
from neon.desktop.windows.native import WindowUnavailable, WindowsBackend
from neon.tools.execution import ToolExecutionCancelled, check_tool_cancellation
from neon.utils.timing import mark, measure
SOURCE_LIMIT = 512
SHORTCUT_ENTRY_LIMIT = 2048
PACKAGE_ID = re.compile(r"[A-Za-z0-9.-]{3,50}_[a-z0-9]{13}![A-Za-z0-9.-]{1,64}", re.IGNORECASE)
BLOCKED_EXECUTABLES = frozenset({
    "bash.exe", "cmd.exe", "cscript.exe", "dllhost.exe", "mshta.exe", "msiexec.exe",
    "conhost.exe", "windowsterminal.exe",
    "powershell.exe", "powershell_ise.exe", "pwsh.exe", "reg.exe", "regedit.exe",
    "regsvr32.exe", "rundll32.exe", "schtasks.exe", "wscript.exe", "wsl.exe", "wt.exe",
})
_TERMINAL_PACKAGE = "microsoft.windowsterminal_8wekyb3d8bbwe!app"
_SYSTEM_TERMINALS = {
    "cmd.exe": ("cmd.exe", "Command Prompt", ("/d",)),
    "powershell.exe": (r"WindowsPowerShell\v1.0\powershell.exe", "PowerShell", ("-NoProfile",)),
}
ORDINARY_BROWSER_EXECUTABLES = frozenset({"brave.exe", "msedge.exe", "chrome.exe", "firefox.exe", "opera.exe", "vivaldi.exe"})
BROWSER_PUBLISHERS = {"brave.exe": "brave software, inc.", "msedge.exe": "microsoft corporation"}
NOTEPAD_FAMILY = "microsoft.windowsnotepad_8wekyb3d8bbwe"
LOW_RISK_PACKAGES = frozenset({
    NOTEPAD_FAMILY, "microsoft.windowscalculator_8wekyb3d8bbwe",
    "5319275a.whatsappdesktop_cv1g1gvanyjgm", "spotifyab.spotifymusic_zpdnekdrzrea0",
})


@dataclass(frozen=True)
class LaunchObservation:
    status: Literal["verified", "unverified", "failed"]
    requested: bool
    evidence: str
    message: str
    foreground_identity: tuple | None = None


class _TrustFile(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("path", wintypes.LPCWSTR), ("file", wintypes.HANDLE),
        ("subject", ctypes.c_void_p),
    ]


class _TrustData(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("policy", ctypes.c_void_p), ("sip", ctypes.c_void_p),
        ("ui", wintypes.DWORD), ("revocation", wintypes.DWORD), ("choice", wintypes.DWORD),
        ("file", ctypes.POINTER(_TrustFile)), ("state_action", wintypes.DWORD), ("state", wintypes.HANDLE),
        ("url", wintypes.LPCWSTR), ("flags", wintypes.DWORD), ("context", wintypes.DWORD),
        ("signature_settings", ctypes.c_void_p),
    ]


class _ProviderCertificate(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("certificate", ctypes.c_void_p)]


def _verified_publisher(path: str) -> str | None:
    """Read the verified Authenticode signer's organization using local trust data."""
    try:
        trust = ctypes.WinDLL("wintrust.dll", winmode=0x800)
        certificates = ctypes.WinDLL("crypt32.dll", winmode=0x800)
        verify = trust.WinVerifyTrust
        verify.argtypes = (wintypes.HWND, ctypes.POINTER(_Guid), ctypes.POINTER(_TrustData))
        verify.restype = ctypes.c_long
        provider = trust.WTHelperProvDataFromStateData
        provider.argtypes, provider.restype = (wintypes.HANDLE,), ctypes.c_void_p
        signer = trust.WTHelperGetProvSignerFromChain
        signer.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        signer.restype = ctypes.c_void_p
        certificate = trust.WTHelperGetProvCertFromChain
        certificate.argtypes = (ctypes.c_void_p, wintypes.DWORD)
        certificate.restype = ctypes.POINTER(_ProviderCertificate)
        name = certificates.CertGetNameStringW
        name.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                         ctypes.c_char_p, wintypes.LPWSTR, wintypes.DWORD)
        name.restype = wintypes.DWORD
        action = _Guid.from_buffer_copy(UUID("00aac56b-cd44-11d0-8cc2-00c04fc295ee").bytes_le)
        file = _TrustFile(size=ctypes.sizeof(_TrustFile), path=path)
        # No UI, file verification, state retained to read the signer, no network retrieval.
        data = _TrustData(size=ctypes.sizeof(_TrustData), ui=2, choice=1, file=ctypes.pointer(file),
                          state_action=1, flags=0x1000)
        try:
            if verify(None, ctypes.byref(action), ctypes.byref(data)) != 0 or not data.state:
                return None
            chain = provider(data.state)
            entry = signer(chain, 0, False, 0) if chain else None
            cert = certificate(entry, 0) if entry else None
            if not cert or not cert.contents.certificate:
                return None
            buffer = ctypes.create_unicode_buffer(256)
            # CERT_NAME_ATTR_TYPE plus the subject Organization OID.
            if 1 < name(cert.contents.certificate, 3, 0, b"2.5.4.10", buffer, len(buffer)) < len(buffer):
                return buffer.value.casefold()
        finally:
            if data.state:
                data.state_action = 2
                verify(None, ctypes.byref(action), ctypes.byref(data))
    except (AttributeError, OSError):
        return None
    return None


def _fixed_drive(root: str) -> bool:
    kernel32 = ctypes.WinDLL("kernel32.dll", winmode=0x800)
    drive_type = kernel32.GetDriveTypeW
    drive_type.argtypes = (wintypes.LPCWSTR,)
    drive_type.restype = wintypes.UINT
    return drive_type(root) == 3  # DRIVE_FIXED


def _local_path(value: str) -> bool:
    path = PureWindowsPath(value)
    return (
        path.is_absolute()
        and re.fullmatch(r"[a-zA-Z]:", path.drive) is not None
        and not any(char in value[2:] for char in ':*?"<>|\x00')
        and not any(part in (".", "..") for part in path.parts)
        and _fixed_drive(path.anchor)
    )


def _validated_executable(value: str, *, system_terminal=False) -> str | None:
    try:
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        value = os.path.expandvars(value)
        if not _local_path(value):
            return None
        path = Path(value).resolve(strict=True)
        if not _local_path(str(path)) or path.suffix.casefold() != ".exe" or not path.is_file():
            return None
        filename = path.name.casefold()
        if filename in BLOCKED_EXECUTABLES and (
            not system_terminal or filename not in _SYSTEM_TERMINALS
            or path != system_executable(_SYSTEM_TERMINALS[filename][0])
        ):
            return None
        # Reading the PE header excludes scripts and empty app-execution aliases.
        with path.open("rb") as stream:
            header = stream.read(64)
            if len(header) != 64 or header[:2] != b"MZ":
                return None
            stream.seek(int.from_bytes(header[60:64], "little"))
            if stream.read(4) != b"PE\0\0":
                return None
        return str(path)
    except (OSError, ValueError, RuntimeError):
        return None


def _display_name(name: str) -> str:
    # Collapse controls and whitespace, including terminal and bidi controls.
    clean = "".join(char if not unicodedata.category(char).startswith("C") else " " for char in name)
    return " ".join(clean.split())[:100]


def _executable_app(name: str, value: str, source: str) -> "Application | None":
    target = _validated_executable(value)
    if target is None:
        return None
    filename = PureWindowsPath(target).name
    known = KNOWN_NAMES.get(filename.casefold())
    label = _display_name(known or name or PureWindowsPath(filename).stem)
    return Application(label, target, "win32", source, (_display_name(name),)) if label else None


def _registered_command(value: str) -> str | None:
    # Accept a plain executable or a file-handler registration with one document placeholder.
    match = re.fullmatch(r'\s*(?:"([^"]+\.exe)"|([^"]+?\.exe))(?:\s+(?:"%[1l]"|%[1l]))?\s*', value, re.IGNORECASE)
    return next(item for item in match.groups() if item is not None) if match else None


def _registry_apps():
    import winreg

    sources = (
        (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths", "App Paths", ""),
        (r"SOFTWARE\Classes\Applications", "Windows registration", r"\shell\open\command"),
    )
    for base, source, suffix in sources:
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                access = winreg.KEY_READ | view
                try:
                    with winreg.OpenKey(hive, base, 0, access) as root:
                        for index in range(min(SOURCE_LIMIT, winreg.QueryInfoKey(root)[0])):
                            name = winreg.EnumKey(root, index)
                            if not name.casefold().endswith(".exe"):
                                continue
                            try:
                                with winreg.OpenKey(root, name + suffix, 0, access) as entry:
                                    value, kind = winreg.QueryValueEx(entry, None)
                            except OSError:
                                continue
                            if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                                target = _registered_command(value) if suffix else value
                                if target and (app := _executable_app(name[:-4], target, source)):
                                    yield app
                except OSError:
                    continue


def _registered_browsers():
    import winreg

    base = r"SOFTWARE\Clients\StartMenuInternet"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            access = winreg.KEY_READ | view
            try:
                with winreg.OpenKey(hive, base, 0, access) as root:
                    for index in range(min(64, winreg.QueryInfoKey(root)[0])):
                        try:
                            key = winreg.EnumKey(root, index)
                            with winreg.OpenKey(root, key, 0, access) as item:
                                name = winreg.QueryValueEx(item, None)[0]
                                with winreg.OpenKey(item, r"shell\open\command", 0, access) as command:
                                    value = winreg.QueryValueEx(command, None)[0]
                        except OSError:
                            continue
                        if not isinstance(name, str) or not isinstance(value, str):
                            continue
                        target = _registered_command(value)
                        if target and (app := _executable_app(name, target, "Windows registration")):
                            yield replace(app, registered_browser=True, machine_browser=hive == winreg.HKEY_LOCAL_MACHINE)
            except OSError:
                continue


def _shortcut_paths(roots):
    remaining = SHORTCUT_ENTRY_LIMIT
    pending = [(root, 0) for root in roots]
    while pending and remaining:
        directory, depth = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    remaining -= 1
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            if depth < 6 and stat.S_ISDIR(info.st_mode):
                                pending.append((Path(entry.path), depth + 1))
                            elif stat.S_ISREG(info.st_mode) and entry.name.casefold().endswith(".lnk"):
                                yield Path(entry.path)
                    except OSError:
                        pass
                    if not remaining:
                        break
        except OSError:
            continue


def _shell_apps():
    import pythoncom
    from win32com.client import Dispatch

    pythoncom.CoInitialize()
    try:
        packaged = []
        notes = []
        try:
            shell = Dispatch("Shell.Application")
            apps_folder = shell.NameSpace("shell:AppsFolder")
            if apps_folder is None:
                raise OSError("AppsFolder unavailable")
            items = apps_folder.Items()
            if not items.Count:
                notes.append("Windows AppsFolder returned no entries in this session.")
            for index in range(min(SOURCE_LIMIT, items.Count)):
                try:
                    item = items.Item(index)
                    identity = item.ExtendedProperty("System.AppUserModel.ID") or item.Path
                    name = _display_name(item.Name)
                    if name and isinstance(identity, str) and _launchable_package(identity):
                        if identity.casefold() == _TERMINAL_PACKAGE:
                            packaged.append(Application("Windows Terminal", identity, "packaged", "Windows AppsFolder", (name,)))
                        else:
                            packaged.append(Application(name, identity, "packaged", "Windows AppsFolder"))
                except (AttributeError, pythoncom.com_error):
                    continue
        except (AttributeError, OSError, pythoncom.com_error):
            notes.append("Windows AppsFolder is unavailable.")

        shortcuts = []
        try:
            scripts = Dispatch("WScript.Shell")
            roots = [Path(scripts.SpecialFolders.Item(name)) for name in ("Programs", "AllUsersPrograms")]
            for path in _shortcut_paths(root for root in roots if _local_path(str(root))):
                try:
                    shortcut = scripts.CreateShortcut(str(path))
                    if not shortcut.Arguments.strip() and (
                        app := _executable_app(path.stem, shortcut.TargetPath, "Start Menu")
                    ):
                        shortcuts.append(app)
                except (AttributeError, pythoncom.com_error):
                    continue
        except (AttributeError, pythoncom.com_error):
            notes.append("Start Menu shortcut discovery is unavailable.")
        return packaged, shortcuts, notes
    finally:
        pythoncom.CoUninitialize()


def _known_locations(include_calculator: bool = True):
    windows = Path(os.environ.get("SystemRoot", ""))
    paths = [windows / "explorer.exe", windows / "System32" / "notepad.exe"]
    if include_calculator:
        paths.append(windows / "System32" / "calc.exe")
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if root := os.environ.get(variable):
            paths.extend((
                Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(root) / "Microsoft VS Code" / "Code.exe",
                Path(root) / "Programs" / "Microsoft VS Code" / "Code.exe",
            ))
    if roaming := os.environ.get("APPDATA"):
        paths.append(Path(roaming) / "Spotify" / "Spotify.exe")
    return paths


def _known_apps(packaged):
    has_calculator = any(app.target.partition("!")[0].casefold() == "microsoft.windowscalculator_8wekyb3d8bbwe"
                         for app in packaged)
    for path in _known_locations(include_calculator=not has_calculator):
        if app := _executable_app("", str(path), "Known installation location"):
            yield app
    for relative, label, _ in _SYSTEM_TERMINALS.values():
        try:
            path = system_executable(relative)
            if target := _validated_executable(str(path), system_terminal=True):
                yield Application(label, target, "win32", "Known installation location")
        except (AttributeError, OSError):
            continue


def terminal_name(app: "Application") -> str | None:
    if app.kind == "packaged":
        return "windows terminal" if app.target.casefold() == _TERMINAL_PACKAGE else None
    entry = _SYSTEM_TERMINALS.get(PureWindowsPath(app.target).name.casefold())
    return entry[1].casefold() if entry else None


def is_terminal(app: "Application") -> bool:
    return terminal_name(app) is not None


def is_low_risk(app: "Application") -> bool:
    if is_terminal(app):
        return False
    try:
        if ctypes.WinDLL("shell32.dll", winmode=0x800).IsUserAnAdmin():
            return False
    except (AttributeError, OSError):
        return False
    if app.kind == "packaged":
        return app.target.partition("!")[0].casefold() in LOW_RISK_PACKAGES
    target = PureWindowsPath(app.target)
    if app.machine_browser and target.name.casefold() in ORDINARY_BROWSER_EXECUTABLES:
        roots = (os.environ.get(key) for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"))
        if any(root and target.is_relative_to(PureWindowsPath(root)) for root in roots):
            return True
    if app.registered_browser and (publisher := BROWSER_PUBLISHERS.get(target.name.casefold())):
        with measure("Browser publisher verification"):
            if _verified_publisher(app.target) == publisher:
                return True
    return any(str(PureWindowsPath(path)).casefold() == app.target.casefold() for path in _known_locations())


def _notepad_alias_is_active(identity: str) -> bool:
    root = os.environ.get("LOCALAPPDATA")
    if not root:
        return False
    path = Path(root) / "Microsoft" / "WindowsApps" / "notepad.exe"
    try:
        import pywintypes
        import win32file
    except ImportError:
        return False
    try:
        if path.lstat().st_reparse_tag != 0x8000001B:  # IO_REPARSE_TAG_APPEXECLINK
            return False
        handle = win32file.CreateFile(
            str(path), 0, 7, None, 3, 0x00200000, None,  # OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT
        )
        try:
            data = win32file.DeviceIoControl(handle, 0x900A8, None, 16384)  # FSCTL_GET_REPARSE_POINT
        finally:
            handle.Close()
        size = int.from_bytes(data[4:6], "little")
        if len(data) < 12 or 8 + size > len(data) or int.from_bytes(data[:4], "little") != 0x8000001B:
            return False
        fields = data[12:8 + size].decode("utf-16-le").casefold().split("\0")
        return identity.casefold() in fields
    except (OSError, UnicodeError, pywintypes.error):
        return False


def _notepad_redirects() -> set[str]:
    import winreg

    base = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\notepad.exe"
    redirects = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            if winreg.QueryValueEx(key, "UseFilter")[0] != 1:
                return redirects
            for index in range(min(32, winreg.QueryInfoKey(key)[0])):
                try:
                    with winreg.OpenKey(key, winreg.EnumKey(key, index)) as subkey:
                        path = winreg.QueryValueEx(subkey, "FilterFullPath")[0]
                        enabled = winreg.QueryValueEx(subkey, "AppExecutionAliasRedirect")[0] == 1
                        families = winreg.QueryValueEx(subkey, "AppExecutionAliasRedirectPackages")[0].casefold()
                        if enabled and ({NOTEPAD_FAMILY, "*"} & set(families.split(";"))):
                            redirects.add(path.casefold())
                except OSError:
                    continue
    except OSError:
        pass
    return redirects


def canonicalize_notepad(apps: list["Application"]) -> list["Application"]:
    packages = [app for app in apps if app.kind == "packaged" and app.target.casefold() == NOTEPAD_FAMILY + "!app"]
    if len(packages) != 1:
        return apps
    package = packages[0]
    redirected = _notepad_redirects() if _notepad_alias_is_active(package.target) else set()
    roots = {PureWindowsPath(root).joinpath("WindowsApps").as_posix().casefold() for root in (
        os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles"),
    ) if root}
    windows = PureWindowsPath(os.environ.get("SystemRoot", ""))
    system_targets = {
        str(windows / directory / "notepad.exe").casefold() for directory in ("", "System32", "SysWOW64")
    }
    redirected.intersection_update(system_targets)
    equivalents = []
    distinct = []
    for app in apps:
        path = PureWindowsPath(app.target)
        parts = path.parts
        packaged_file = (
            len(parts) >= 4 and path.parents[2].as_posix().casefold() in roots
            and re.fullmatch(r"microsoft\.windowsnotepad_\d+(?:\.\d+){3}_(?:x86|x64|arm64|neutral)__8wekyb3d8bbwe",
                             parts[-3].casefold())
            and tuple(part.casefold() for part in parts[-2:]) == ("notepad", "notepad.exe")
        )
        if app.kind == "win32" and (packaged_file or app.target.casefold() in redirected):
            equivalents.append(app)
        elif app != package:
            distinct.append(app)
    names = tuple(name for app in equivalents for name in (app.name, *app.alternate_names))
    return [replace(package, alternate_names=(*package.alternate_names, *names)), *distinct]


def discover() -> tuple[list["Application"], tuple[str, ...]]:
    try:
        packaged, shortcuts, notes = _shell_apps()
    except ImportError:
        packaged, shortcuts = [], []
        notes = ["Windows Shell bindings unavailable. Start Menu shortcuts and packaged apps were skipped."]
    # Prefer the app's Start Menu name to the executable name for identical targets.
    return canonicalize_notepad([
        *packaged, *shortcuts, *_registry_apps(), *_registered_browsers(), *_known_apps(packaged),
    ]), tuple(notes)


def _launchable_package(identity: str) -> bool:
    normalized = identity.casefold()
    return bool(PACKAGE_ID.fullmatch(identity)) and (
        not normalized.startswith("microsoft.windowsterminal") or normalized == _TERMINAL_PACKAGE
    )


def _activate_package(identity: str) -> int:
    ole32 = ctypes.WinDLL("ole32.dll", winmode=0x800)
    initialize = ole32.CoInitializeEx
    initialize.argtypes = (ctypes.c_void_p, wintypes.DWORD)
    initialize.restype = ctypes.c_long
    uninitialize = ole32.CoUninitialize
    uninitialize.argtypes = ()
    uninitialize.restype = None
    initialized = initialize(None, 2)  # COINIT_APARTMENTTHREADED
    if initialized < 0 and initialized != -2147417850:  # RPC_E_CHANGED_MODE
        raise OSError("COM initialization failed")

    try:
        class_id = _Guid.from_buffer_copy(UUID("45ba127d-10a8-46ea-8ab7-56ea9078943c").bytes_le)
        interface_id = _Guid.from_buffer_copy(UUID("2e941141-7f97-4756-ba1d-9decde894a3d").bytes_le)
        instance = ctypes.c_void_p()
        create = ole32.CoCreateInstance
        create.argtypes = (ctypes.POINTER(_Guid), ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Guid),
                           ctypes.POINTER(ctypes.c_void_p))
        create.restype = ctypes.c_long
        # CLSCTX_INPROC_SERVER
        if create(ctypes.byref(class_id), None, 1, ctypes.byref(interface_id), ctypes.byref(instance)) < 0:
            raise OSError("Windows activation manager unavailable")
        if not instance.value:
            raise OSError("Windows activation manager unavailable")
        vtable = ctypes.cast(instance, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
        activate = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR,
            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        )(vtable[3])
        try:
            pid = wintypes.DWORD()
            if activate(instance, identity, None, 2, ctypes.byref(pid)) < 0:  # AO_NOERRORUI
                raise OSError("Windows rejected application activation")
            return pid.value
        finally:
            release(instance)
    finally:
        if initialized >= 0:
            uninitialize()


def _window_backend() -> WindowsBackend | None:
    try:
        return WindowsBackend()
    except WindowUnavailable:
        return None


def _application_windows(backend: WindowsBackend | None, app: "Application"):
    if backend is None:
        return ()
    try:
        windows = backend.snapshot().windows
    except WindowUnavailable:
        return ()
    if app.kind == "packaged":
        return tuple(window for window in windows if (window.package or "").casefold() == app.target.casefold())
    return tuple(window for window in windows
                 if PureWindowsPath(window.executable) == PureWindowsPath(app.target))


def launch(app: "Application", *, new_window: bool = False, require_foreground: bool = False) -> LaunchObservation:
    platform = detect_platform()
    if any(probe.status != "available" for probe in (platform.interactive_session, platform.interactive_desktop)):
        return LaunchObservation("failed", False, "none", "An interactive Windows desktop could not be verified.")
    dispatched = False
    try:
        target = None
        if app.kind == "win32":
            target = (_validated_executable(app.target, system_terminal=True)
                      if is_terminal(app) else _validated_executable(app.target))
            if target is None or target.casefold() != app.target.casefold():
                raise OSError("The discovered executable is no longer available")
        elif not _launchable_package(app.target):
            raise OSError("Invalid package registration")
        if new_window and (
            target is None or PureWindowsPath(target).name.casefold() not in {"chrome.exe", "msedge.exe", "brave.exe"}
            or not is_low_risk(app)
        ):
            return LaunchObservation("failed", False, "new_window_unsupported", "A new window is unsupported for this app.")
        backend = _window_backend()
        existing = _application_windows(backend, app)
        before = {window.identity for window in existing}
        if existing and not new_window and backend is not None:
            foreground = [window for window in existing if window.foreground]
            if len(existing) > 1 and not foreground:
                return LaunchObservation("unverified", False, "existing_windows_ambiguous",
                                         "Multiple windows are open. Choose a window to focus.")
            selected = foreground[0] if foreground else existing[0]
            observation = backend.perform(selected, "focus")
            return LaunchObservation(
                observation.status, False,
                "existing_window_focused" if observation.status == "verified" else "existing_window_not_focused",
                "The existing window was focused." if observation.status == "verified" else
                "Windows did not confirm focus on the existing window.",
                selected.identity if observation.status == "verified" else None,
            )

        foreground_identity = None

        candidate_identity = None

        def new_visible_window() -> bool:
            nonlocal candidate_identity, foreground_identity
            check_tool_cancellation()
            visible = tuple(window for window in _application_windows(backend, app)
                            if window.identity not in before and window.state != "minimized")
            foreground = next((window for window in visible if window.foreground), None)
            if require_foreground:
                if candidate_identity is None:
                    candidate = foreground or (visible[0] if len(visible) == 1 else None)
                    candidate_identity = candidate.identity if candidate is not None else None
                foreground_identity = (foreground.identity if foreground is not None
                                       and foreground.identity == candidate_identity else None)
                return foreground_identity is not None
            foreground_identity = foreground.identity if foreground is not None else None
            return bool(visible)

        check_tool_cancellation()
        if app.kind == "packaged":
            with measure("Windows packaged activation"):
                mark("Windows dispatch requested")
                pid = _activate_package(app.target)
            if pid:
                dispatched = True
                if new_visible_window() or (require_foreground and backend is not None
                                            and backend._wait_for(new_visible_window)):
                    return LaunchObservation("verified", True, "new_window_observed", "An application window appeared.",
                                             foreground_identity)
                return LaunchObservation("verified", True, "windows_activation",
                                         "Windows confirmed application activation.")
        else:
            assert target is not None
            with measure("Windows process dispatch"):
                mark("Windows dispatch requested")
                terminal = _SYSTEM_TERMINALS.get(PureWindowsPath(target).name.casefold())
                options = terminal[2] if terminal is not None else ()
                console = (
                    {"creationflags": subprocess.CREATE_NEW_CONSOLE} if terminal is not None else
                    {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
                )
                process = subprocess.Popen(
                    [target, "--new-window"] if new_window else [target, *options], executable=target,
                    cwd=str(Path(target).parent), shell=False,
                    **console,
                )
                dispatched = True
            with measure("Windows startup verification"):
                try:
                    exit_code = process.wait(timeout=0.35)
                except subprocess.TimeoutExpired:
                    exit_code = None
                except OSError:
                    return LaunchObservation("unverified", True, "verification_unavailable",
                                             "The launch was dispatched. Windows did not verify startup.")
            if new_visible_window() or (backend is not None and (new_window or require_foreground or exit_code == 0)
                                        and backend._wait_for(new_visible_window)):
                return LaunchObservation("verified", True, "new_window_observed", "An application window appeared.",
                                         foreground_identity)
            if exit_code is None and not new_window:
                return LaunchObservation("verified", True, "child_process_running", "The application's new process is running.")
            if exit_code:
                return LaunchObservation("failed", True, "child_process_exited",
                                         "The application process exited with an error.")
    except ToolExecutionCancelled:
        if not dispatched:
            raise
        return LaunchObservation("unverified", True, "verification_unavailable",
                                 "The launch was dispatched. Startup verification was cancelled.")
    except OSError:
        return LaunchObservation("failed", False, "none", "Windows could not start the discovered application.")
    return LaunchObservation("unverified", True, "none",
                             "Launch was requested. Application startup could not be verified.")
