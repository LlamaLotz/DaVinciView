"""Locate a usable sRGB ICC profile without third-party packages."""

from __future__ import annotations

import os
import sys

_CANDIDATES = {
    "win32": [
        os.path.join(
            os.environ.get("WINDIR", r"C:\Windows"),
            "System32",
            "spool",
            "drivers",
            "color",
            "sRGB Color Space Profile.icm",
        ),
    ],
    "darwin": [
        "/System/Library/ColorSync/Profiles/sRGB Profile.icc",
        "/Library/ColorSync/Profiles/sRGB Profile.icc",
    ],
    "linux": [
        "/usr/share/color/icc/sRGB.icc",
        "/usr/share/color/icc/sRGB.icm",
        "/usr/share/color/icc/colord/sRGB.icc",
        "/usr/share/color/icc/ghostscript/srgb.icc",
        "/usr/share/color/icc/ghostscript/srgb.icm",
        "/usr/local/share/color/icc/sRGB.icc",
    ],
}


def sRGB_profile_path() -> str | None:
    """Return a path to an sRGB ICC/ICM file, or None if none is found."""
    for path in _CANDIDATES.get(sys.platform, []):
        if os.path.isfile(path):
            return path
    return None


def sRGB_profile_bytes() -> bytes | None:
    path = sRGB_profile_path()
    if not path:
        return None
    with open(path, "rb") as fh:
        return fh.read()
