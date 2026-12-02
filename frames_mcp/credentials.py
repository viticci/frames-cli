"""Keep endpoint credentials in macOS Keychain without subprocess arguments."""

from __future__ import annotations

import ctypes
import hashlib
from functools import lru_cache
from pathlib import Path

SERVICE = b"frames-mcp-server"
NOT_FOUND = -25300
DUPLICATE = -25299


class CredentialError(RuntimeError):
    """An endpoint credential could not be stored or read."""


def account(path: Path) -> bytes:
    # Separate custom installations and test prefixes without storing paths in Keychain.
    return hashlib.sha256(str(path.absolute()).encode()).hexdigest().encode()


@lru_cache(maxsize=1)
def _security():
    library = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    pointer = ctypes.c_void_p
    uint = ctypes.c_uint32
    signatures = {
        "SecKeychainFindGenericPassword": [pointer, uint, ctypes.c_char_p, uint, ctypes.c_char_p,
                                           ctypes.POINTER(uint), ctypes.POINTER(pointer), ctypes.POINTER(pointer)],
        "SecKeychainAddGenericPassword": [pointer, uint, ctypes.c_char_p, uint, ctypes.c_char_p,
                                          uint, pointer, ctypes.POINTER(pointer)],
        "SecKeychainItemModifyAttributesAndData": [pointer, pointer, uint, pointer],
        "SecKeychainItemFreeContent": [pointer, pointer],
    }
    for name, arguments in signatures.items():
        function = getattr(library, name)
        function.argtypes = arguments
        function.restype = ctypes.c_int32
    library.CFRelease.argtypes = [pointer]
    library.CFRelease.restype = None
    return library


def _check(status: int) -> None:
    if status:
        raise CredentialError(f"Keychain is unavailable (status {status}). Unlock your login Keychain and retry.")


def read(path: Path) -> str | None:
    library = _security()
    name = account(path)
    length = ctypes.c_uint32()
    data = ctypes.c_void_p()
    status = library.SecKeychainFindGenericPassword(
        None, len(SERVICE), SERVICE, len(name), name, ctypes.byref(length), ctypes.byref(data), None)
    if status == NOT_FOUND:
        return None
    _check(status)
    try:
        return ctypes.string_at(data, length.value).decode("utf-8")
    finally:
        library.SecKeychainItemFreeContent(None, data)


def write(path: Path, token: str) -> None:
    library = _security()
    name, value = account(path), token.encode("utf-8")
    status = library.SecKeychainAddGenericPassword(
        None, len(SERVICE), SERVICE, len(name), name, len(value), value, None)
    if status != DUPLICATE:
        _check(status)
        return
    item = ctypes.c_void_p()
    _check(library.SecKeychainFindGenericPassword(
        None, len(SERVICE), SERVICE, len(name), name, None, None, ctypes.byref(item)))
    try:
        _check(library.SecKeychainItemModifyAttributesAndData(item, None, len(value), value))
    finally:
        library.CFRelease(item)
