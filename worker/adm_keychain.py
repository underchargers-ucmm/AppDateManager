"""Keep secret values out of subprocess arguments, project configurations and SQLite."""
import ctypes as C
import hashlib
import os
import sys

import adm_platform
from adm_store import ROOT

SERVICE = b"AppDateManager"
MANAGED = {"EXPO_TOKEN", "GITHUB_TOKEN", "ADM_STORE_PASSWORD", "ADM_KEY_PASSWORD"}

def account(project, name):
    return f"{project}:{name}".encode()

def framework():
    if sys.platform != "darwin":
        raise ValueError("Credentials require macOS Keychain")
    sec = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, count, string = C.c_void_p, C.c_uint32, C.c_char_p
    sec.SecKeychainFindGenericPassword.argtypes = [ptr, count, string, count, string,
                                                  C.POINTER(count), C.POINTER(ptr), C.POINTER(ptr)]
    sec.SecKeychainAddGenericPassword.argtypes = [ptr, count, string, count, string, count, ptr, ptr]
    sec.SecKeychainItemModifyAttributesAndData.argtypes = [ptr, ptr, count, ptr]
    sec.SecKeychainItemDelete.argtypes = [ptr]
    sec.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
    cf.CFRelease.argtypes = [ptr]
    return sec, cf

def check(result):
    if result != 0:
        raise ValueError(f"macOS Keychain returned {result}. Check that your login Keychain is unlocked and ADM has access.")

def file(project, name):
    """Windows: one file for each key, encrypted by Windows for this user."""
    return ROOT / "keys" / hashlib.sha256(account(project, name)).hexdigest()

def get(project, name):
    if adm_platform.WINDOWS:
        try:
            return adm_platform.adm_windows.reveal(file(project, name).read_bytes())
        except Exception as error:
            raise ValueError("This key is not saved on this computer, or it belongs to another Windows user.") from error
    sec, _ = framework()
    key = account(project, name)
    size, data = C.c_uint32(), C.c_void_p()
    check(sec.SecKeychainFindGenericPassword(None, len(SERVICE), SERVICE, len(key), key,
                                            C.byref(size), C.byref(data), None))
    try:
        return C.string_at(data, size.value).decode()
    finally:
        sec.SecKeychainItemFreeContent(None, data)

def change(project, name, value=None):
    if adm_platform.WINDOWS:
        path = file(project, name)
        if value is None:
            return path.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_suffix(".new")
        fresh.write_bytes(adm_platform.adm_windows.protect(value))
        os.replace(fresh, path)
        return
    sec, cf = framework()
    key = account(project, name)
    item = C.c_void_p()
    status = sec.SecKeychainFindGenericPassword(None, len(SERVICE), SERVICE, len(key), key, None, None, C.byref(item))
    if status == -25300:
        if value is not None:
            raw = value.encode()
            check(sec.SecKeychainAddGenericPassword(None, len(SERVICE), SERVICE, len(key), key, len(raw), C.c_char_p(raw), None))
        return
    check(status)
    try:
        if value is None:
            check(sec.SecKeychainItemDelete(item))
        else:
            raw = value.encode()
            check(sec.SecKeychainItemModifyAttributesAndData(item, None, len(raw), C.c_char_p(raw)))
    finally:
        cf.CFRelease(item)
