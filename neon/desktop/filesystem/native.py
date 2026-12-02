"""Windows known folders, local drives and reparse-safe path inspection."""

import ctypes
import os
import stat
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path
from uuid import UUID

KNOWN_FOLDERS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
}
REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
HIDDEN_OR_SYSTEM = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM


def known_folders() -> dict[str, Path]:
    shell = ctypes.WinDLL("shell32.dll", winmode=0x800)
    lookup = shell.SHGetKnownFolderPath
    lookup.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p))
    lookup.restype = ctypes.c_long
    free = ctypes.WinDLL("ole32.dll", winmode=0x800).CoTaskMemFree
    free.argtypes = (ctypes.c_void_p,)
    free.restype = None
    folders = {}
    for name, identifier in KNOWN_FOLDERS.items():
        pointer = ctypes.c_wchar_p()
        guid = ctypes.create_string_buffer(UUID(identifier).bytes_le)
        try:
            if lookup(guid, 0x4000, None, ctypes.byref(pointer)) == 0 and pointer.value:
                folders[name] = Path(pointer.value)
        finally:
            if pointer:
                free(pointer)
    return folders


def local_drives() -> set[str]:
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800)
    get_type = kernel.GetDriveTypeW
    get_type.argtypes = (wintypes.LPCWSTR,)
    get_type.restype = wintypes.UINT
    mask = kernel.GetLogicalDrives()
    return {
        drive for index in range(26)
        if mask & (1 << index) and get_type(drive := f"{chr(65 + index)}:\\") in {2, 3}
    }


@contextmanager
def pinned_path(path: Path, *, access=0x80, sharing=1, include_handle=False):
    """Keep each component in place and reject reparse points without following them."""
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    create = kernel.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL

    get_info = kernel.GetFileInformationByHandleEx
    get_info.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    get_info.restype = wintypes.BOOL

    final_path = kernel.GetFinalPathNameByHandleW
    final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    final_path.restype = wintypes.DWORD

    with ExitStack() as handles:
        for component in (*reversed(path.parents), path):
            final = component == path
            handle = create(str(component), access if final else 0x80, sharing if final else 1, None, 3, 0x02200000, None)
            if handle in (None, ctypes.c_void_p(-1).value):
                raise OSError("Path is unavailable.")
            handles.callback(close, handle)
            attributes = (wintypes.DWORD * 2)()
            if not get_info(handle, 9, ctypes.byref(attributes), ctypes.sizeof(attributes)):
                raise OSError("Path attributes are unavailable.")
            if attributes[0] & REPARSE:
                raise OSError("Reparse points are outside the discovery scope.")
        buffer = ctypes.create_unicode_buffer(32768)
        size = final_path(handle, buffer, len(buffer), 0)
        canonical = buffer.value.removeprefix("\\\\?\\")
        if not 0 < size < len(buffer) or Path(canonical) != path:
            raise OSError("Path does not match its canonical Windows name.")
        metadata = os.lstat(path)
        yield (metadata, handle) if include_handle else metadata


def shell_open(path: Path, folder: bool) -> None:
    os.startfile(str(path), "explore" if folder else "open")


class _RenameInfo(ctypes.Structure):
    _fields_ = [
        ("flags", wintypes.DWORD), ("root", wintypes.HANDLE),
        ("length", wintypes.DWORD), ("filename", wintypes.WCHAR * 1),
    ]


def rename_handle(handle, destination: Path) -> None:
    """Rename the pinned source on the same volume, without replacing a name."""
    encoded = str(destination).encode("utf-16-le")
    offset = _RenameInfo.filename.offset
    buffer = ctypes.create_string_buffer(max(ctypes.sizeof(_RenameInfo), offset + len(encoded)))
    info = _RenameInfo.from_buffer(buffer)
    info.length = len(encoded)
    ctypes.memmove(ctypes.addressof(buffer) + offset, encoded, len(encoded))
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    rename = kernel.SetFileInformationByHandle
    rename.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    rename.restype = wintypes.BOOL
    if not rename(handle, 3, buffer, ctypes.sizeof(buffer)):
        raise OSError("Windows refused the non-replacing rename.")


def recycle(path: Path) -> None:
    """Submit a recycle-only IFileOperation and check its completion status."""
    from neon.desktop.windows_com import _guid, _method, _release

    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800)
    drive_type = kernel.GetDriveTypeW
    drive_type.argtypes = (wintypes.LPCWSTR,)
    drive_type.restype = wintypes.UINT
    if drive_type(path.anchor) != 3:
        raise OSError("Recycle Bin handoff requires a fixed local drive.")

    pointer = ctypes.c_void_p
    ole = ctypes.WinDLL("ole32.dll", winmode=0x800)
    shell = ctypes.WinDLL("shell32.dll", winmode=0x800)
    initialize = ole.CoInitializeEx
    initialize.argtypes = (pointer, wintypes.DWORD)
    initialize.restype = ctypes.c_long
    create = ole.CoCreateInstance
    create.argtypes = (pointer, pointer, wintypes.DWORD, pointer, ctypes.POINTER(pointer))
    create.restype = ctypes.c_long
    shell_item = shell.SHCreateItemFromParsingName
    shell_item.argtypes = (wintypes.LPCWSTR, pointer, pointer, ctypes.POINTER(pointer))
    shell_item.restype = ctypes.c_long

    def checked(result):
        if result < 0:
            raise OSError("Windows did not complete the Recycle Bin operation.")

    with ExitStack() as cleanup:
        checked(initialize(None, 2))
        cleanup.callback(ole.CoUninitialize)
        operation = pointer()
        checked(create(ctypes.byref(_guid("3AD05575-8857-4850-9277-11B85BDB8E09")), None, 1,
                       ctypes.byref(_guid("947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8")), ctypes.byref(operation)))
        cleanup.callback(_release, operation)
        item = pointer()
        checked(shell_item(str(path), None, ctypes.byref(_guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")), ctypes.byref(item)))
        cleanup.callback(_release, item)

        def invoke(slot, signature=(), *arguments):
            checked(_method(operation, slot, ctypes.c_long, *signature)(operation, *arguments))

        # FOFX_RECYCLEONDELETE, FOFX_EARLYFAILURE, FOFX_NOCOPYHOOKS,
        # FOF_NO_CONNECTED_ELEMENTS, FOF_NOERRORUI and FOF_SILENT.
        # No permanent-delete fallback.
        invoke(5, (wintypes.DWORD,), 0x00982404)
        invoke(18, (pointer, pointer), item, None)
        invoke(21)
        aborted = wintypes.BOOL()
        invoke(22, (ctypes.POINTER(wintypes.BOOL),), ctypes.byref(aborted))
        if aborted.value:
            raise OSError("Windows aborted the Recycle Bin operation.")
