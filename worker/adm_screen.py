"""Capture only the ADM-owned macOS window identified by the desktop process."""
import ctypes
import pathlib
import subprocess
import sys
import tempfile

MAX_BYTES = 8_388_608
PNG = b"\x89PNG\r\n\x1a\n"


def window_number(pid):
    cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, index = ctypes.c_void_p, ctypes.c_long
    cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    cg.CGWindowListCopyWindowInfo.restype = ptr
    cf.CFArrayGetCount.argtypes = [ptr]
    cf.CFArrayGetCount.restype = index
    cf.CFArrayGetValueAtIndex.argtypes = [ptr, index]
    cf.CFArrayGetValueAtIndex.restype = ptr
    cf.CFDictionaryGetValue.argtypes = [ptr, ptr]
    cf.CFDictionaryGetValue.restype = ptr
    cf.CFNumberGetValue.argtypes = [ptr, index, ptr]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [ptr]

    def number(row, key):
        value = cf.CFDictionaryGetValue(row, ptr.in_dll(cg, key))
        out = ctypes.c_int64()
        return out.value if value and cf.CFNumberGetValue(value, 4, ctypes.byref(out)) else None

    windows = cg.CGWindowListCopyWindowInfo(1 | 16, 0)
    ids = []
    if windows:
        try:
            for i in range(cf.CFArrayGetCount(windows)):
                row = cf.CFArrayGetValueAtIndex(windows, i)
                if number(row, "kCGWindowOwnerPID") == pid and number(row, "kCGWindowLayer") == 0:
                    ids.append(number(row, "kCGWindowNumber"))
        finally:
            cf.CFRelease(windows)
    if len(ids) != 1 or not ids[0]:
        raise ValueError("Open a single visible ADM window before requesting a screenshot")
    return ids[0]


def capture(pid):
    if sys.platform != "darwin" or type(pid) is not int or pid < 2:
        raise ValueError("ADM window capture requires the macOS desktop app")
    window = window_number(pid)
    with tempfile.TemporaryDirectory(prefix="adm-window-") as folder:
        path = pathlib.Path(folder) / "window.png"
        try:
            result = subprocess.run(["/usr/sbin/screencapture", "-x", "-o", "-t", "png", "-l", str(window), str(path)],
                                    capture_output=True, timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError("macOS could not capture the ADM window") from None
        if result.returncode or not path.is_file():
            raise ValueError("macOS window capture failed. Check local Screen Recording permission.")
        if not 24 <= path.stat().st_size <= MAX_BYTES:
            raise ValueError("ADM window screenshot exceeds the supported size")
        raw = path.read_bytes()
    if not raw.startswith(PNG) or window_number(pid) != window:
        raise ValueError("The ADM window changed during capture")
    return raw
