"""Facts about the computer the desktop app runs on."""

from __future__ import annotations

import ctypes
import sys


def under_rosetta() -> bool:
    """True when this process is an Intel build translated by Rosetta.

    That is the Intel (x64) app on an Apple silicon Mac. Programs it starts
    run as Intel too, Chrome included, which makes the sign-in window lag by
    seconds and lets Humble's pages time out.
    """
    if sys.platform != "darwin":
        return False
    try:
        libc = ctypes.CDLL(None)
        value = ctypes.c_int(0)
        size = ctypes.c_size_t(ctypes.sizeof(value))
        # sysctl.proc_translated: 1 under Rosetta, 0 native; missing on Intel Macs.
        if libc.sysctlbyname(
            b"sysctl.proc_translated", ctypes.byref(value), ctypes.byref(size), None, 0
        ):
            return False
        return value.value == 1
    except Exception:
        return False
