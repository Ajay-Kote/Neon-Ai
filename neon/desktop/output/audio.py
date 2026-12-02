"""Core Audio master volume for the Windows default playback endpoint."""

import ctypes
import sys
from contextlib import ExitStack, contextmanager
from ctypes import wintypes

from neon.desktop.windows_com import _Guid, _guid, _method, _release

_POINTER = ctypes.c_void_p
_GUID_POINTER = ctypes.POINTER(_Guid)


def _invoke(instance, slot, parameters, *arguments):
    result = _method(instance, slot, ctypes.c_long, *parameters)(instance, *arguments)
    if result < 0:
        raise OSError("Windows Core Audio operation failed.")


def _default_device(enumerator):
    device = _POINTER()
    # eRender, eMultimedia. The recording endpoint is never opened.
    _invoke(enumerator, 4, (ctypes.c_int, ctypes.c_int, ctypes.POINTER(_POINTER)), 0, 1, ctypes.byref(device))
    if not device.value:
        raise OSError("No default playback endpoint.")
    return device


def _device_id(device, ole32) -> str:
    value = _POINTER()
    _invoke(device, 5, (ctypes.POINTER(_POINTER),), ctypes.byref(value))
    if not value.value:
        raise OSError("The playback endpoint has no identifier.")
    try:
        return ctypes.wstring_at(value.value)
    finally:
        ole32.CoTaskMemFree(value)


class PlaybackEndpoint:
    def __init__(self, enumerator, identifier: str, volume, ole32) -> None:
        self._enumerator = enumerator
        self._identifier = identifier
        self._volume = volume
        self._ole32 = ole32

    @property
    def identifier(self) -> str:
        return self._identifier

    def is_current(self) -> bool:
        device = _default_device(self._enumerator)
        try:
            return _device_id(device, self._ole32) == self._identifier
        finally:
            _release(device)

    def volume(self) -> int:
        scalar = ctypes.c_float()
        _invoke(self._volume, 9, (ctypes.POINTER(ctypes.c_float),), ctypes.byref(scalar))
        if not 0 <= scalar.value <= 1:
            raise OSError("Windows returned an invalid playback level.")
        return round(100 * scalar.value)

    def set_volume(self, percent: int) -> None:
        _invoke(self._volume, 7, (ctypes.c_float, _GUID_POINTER), percent / 100, None)

    def muted(self) -> bool:
        mute = wintypes.BOOL()
        _invoke(self._volume, 15, (ctypes.POINTER(wintypes.BOOL),), ctypes.byref(mute))
        return bool(mute.value)

    def set_muted(self, muted: bool) -> None:
        _invoke(self._volume, 14, (wintypes.BOOL, _GUID_POINTER), muted, None)


@contextmanager
def playback_endpoint():
    if sys.platform != "win32":
        raise OSError("Windows Core Audio is unavailable.")
    ole32 = ctypes.WinDLL("ole32.dll", winmode=0x800)
    ole32.CoInitializeEx.argtypes = (_POINTER, wintypes.DWORD)
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = ()
    ole32.CoUninitialize.restype = None
    ole32.CoTaskMemFree.argtypes = (_POINTER,)
    ole32.CoTaskMemFree.restype = None
    initialized = ole32.CoInitializeEx(None, 2)
    if initialized < 0 and initialized != -2147417850:  # RPC_E_CHANGED_MODE
        raise OSError("Windows COM initialization failed.")
    with ExitStack() as cleanup:
        if initialized >= 0:
            cleanup.callback(ole32.CoUninitialize)
        create = ole32.CoCreateInstance
        create.argtypes = (_GUID_POINTER, _POINTER, wintypes.DWORD, _GUID_POINTER, ctypes.POINTER(_POINTER))
        create.restype = ctypes.c_long
        enumerator = _POINTER()
        clsid = _guid("bcde0395-e52f-467c-8e3d-c4579291692e")
        iid = _guid("a95664d2-9614-4f35-a746-de8db63617e6")
        if create(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(enumerator)) < 0 or not enumerator.value:
            raise OSError("The Windows audio enumerator is unavailable.")
        cleanup.callback(_release, enumerator)
        device = _default_device(enumerator)
        cleanup.callback(_release, device)
        identifier = _device_id(device, ole32)
        volume = _POINTER()
        endpoint_iid = _guid("5cdf2c82-841e-4546-9722-0cf74078229a")
        _invoke(device, 3, (_GUID_POINTER, wintypes.DWORD, _POINTER, ctypes.POINTER(_POINTER)),
                ctypes.byref(endpoint_iid), 1, None, ctypes.byref(volume))
        if not volume.value:
            raise OSError("The default playback device has no volume interface.")
        cleanup.callback(_release, volume)
        yield PlaybackEndpoint(enumerator, identifier, volume, ole32)
