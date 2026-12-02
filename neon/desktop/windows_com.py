"""Shared ctypes helpers for native Windows COM interfaces."""

import ctypes
from ctypes import wintypes
from uuid import UUID


class _Guid(ctypes.Structure):
    _fields_ = [
        ("data1", ctypes.c_uint32), ("data2", ctypes.c_uint16), ("data3", ctypes.c_uint16),
        ("data4", ctypes.c_ubyte * 8),
    ]


def _guid(value: str) -> _Guid:
    return _Guid.from_buffer_copy(UUID(value).bytes_le)


def _method(instance, slot, result, *arguments):
    pointer = ctypes.c_void_p
    table = ctypes.cast(instance, ctypes.POINTER(ctypes.POINTER(pointer))).contents
    return ctypes.WINFUNCTYPE(result, pointer, *arguments)(table[slot])


def _release(instance) -> None:
    _method(instance, 2, wintypes.ULONG)(instance)
