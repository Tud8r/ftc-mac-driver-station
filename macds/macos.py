"""
Stops macOS App Nap from throttling us when the window is hidden or in the background.
Without this, a minimized window can slow the network thread enough for the robot to time out.
Uses the Objective-C runtime through ctypes, so pyobjc isn't needed.
"""

import ctypes
import ctypes.util
import sys

_activity = None  # keep the activity token alive for the life of the process

# NSActivityUserInitiatedAllowingIdleSystemSleep | NSActivityLatencyCritical
_OPTIONS = 0x00FFFFFF & ~(1 << 20) | 0xFF00000000


def keep_app_awake(reason: bytes = b"Driving an FTC robot") -> bool:
    global _activity
    if sys.platform != "darwin" or _activity is not None:
        return False
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        ctypes.cdll.LoadLibrary(ctypes.util.find_library("Foundation"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send = objc.objc_msgSend
        send.restype = ctypes.c_void_p

        def msg(obj, sel, *args, argtypes=()):
            send.argtypes = [ctypes.c_void_p, ctypes.c_void_p, *argtypes]
            return send(obj, objc.sel_registerName(sel), *args)

        info = msg(objc.objc_getClass(b"NSProcessInfo"), b"processInfo")
        text = msg(objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", reason,
                   argtypes=(ctypes.c_char_p,))
        token = msg(info, b"beginActivityWithOptions:reason:", ctypes.c_uint64(_OPTIONS), text,
                    argtypes=(ctypes.c_uint64, ctypes.c_void_p))
        if token:
            msg(token, b"retain")
            _activity = token
            return True
    except (OSError, AttributeError, TypeError):
        pass
    return False
