"""Generate a 16-bit color validation chart.

The chart packs the checks from the plan's step 4 into one frame:
a neutral grey ramp (shadow/gamma errors), saturated primaries and
secondaries, a row of procedural skin-tone patches, and a high-frequency
detail region for sharpness checks.

All maths happens in linear light so the encoded values are correct for
sRGB (the profile we tag the TIFF with).
"""

from __future__ import annotations

import array
import struct


def _srgb_encode(linear: float) -> float:
    c = max(0.0, min(1.0, linear))
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


def _to16(encoded01: float) -> int:
    return max(0, min(65535, int(round(encoded01 * 65535.0))))


def _patch(buf: array.array, width: int, x0: int, y0: int, w: int, h: int, rgb16) -> None:
    r, g, b = rgb16
    row = array.array("H", [r, g, b]) * w
    for y in range(y0, y0 + h):
        start = (y * width + x0) * 3
        buf[start : start + 3 * w] = row


def build_chart(width: int = 1920, height: int = 1080) -> bytes:
    """Return raw 16-bit little-endian RGB bytes for the chart."""
    buf = array.array("H", bytes(width * height * 3 * 2))

    # --- Background: neutral mid grey (18% linear).
    mid = _to16(_srgb_encode(0.18))
    buf[:] = array.array("H", [mid, mid, mid]) * (width * height)

    margin = max(8, width // 60)
    inner_w = width - margin * 2

    # --- Row 1: 21-step grey ramp (0..100% encoded).
    steps = 21
    sw = inner_w // steps
    ramp_h = height // 8
    ramp_y = margin
    for i in range(steps):
        v = _to16(i / (steps - 1))
        _patch(buf, width, margin + i * sw, ramp_y, sw, ramp_h, (v, v, v))

    # --- Row 2: primaries + secondaries + white/black.
    colors = [
        (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0),
        (0, 1, 1), (1, 0, 1), (1, 1, 1), (0, 0, 0),
    ]
    sw2 = inner_w // 8
    sat_h = height // 8
    sat_y = ramp_y + ramp_h + margin
    for i, lin in enumerate(colors):
        rgb = tuple(_to16(_srgb_encode(c)) for c in lin)
        _patch(buf, width, margin + i * sw2, sat_y, sw2, sat_h, rgb)

    # --- Row 3: procedural skin tones (sRGB-encoded), light to deep.
    skins_srgb = [
        (0.94, 0.78, 0.70), (0.86, 0.66, 0.55), (0.76, 0.55, 0.42),
        (0.62, 0.43, 0.33), (0.47, 0.31, 0.24), (0.33, 0.22, 0.17),
        (0.22, 0.15, 0.12), (0.14, 0.10, 0.08),
    ]
    sw3 = inner_w // 8
    skin_h = height // 8
    skin_y = sat_y + sat_h + margin
    for i, enc in enumerate(skins_srgb):
        _patch(buf, width, margin + i * sw3, skin_y, sw3, skin_h,
               tuple(_to16(c) for c in enc))

    # --- Row 4: fine 1px detail for sharpness / true 1:1 checks.
    detail_y = skin_y + skin_h + margin
    detail_h = height - detail_y - margin
    if detail_h > 4:
        white = _to16(1.0)
        black = _to16(0.0)
        for x in range(margin, width - margin):
            v = white if (x // 2) % 2 == 0 else black
            for y in range(detail_y, detail_y + detail_h):
                j = (y * width + x) * 3
                buf[j] = v
                buf[j + 1] = v
                buf[j + 2] = v

    if struct.pack("<H", 1) != b"\x01\x00":  # pragma: no cover - endian guard
        raise RuntimeError("host is big-endian; writer expects little-endian")
    return buf.tobytes()


def chart_dimensions(width: int = 1920, height: int = 1080):
    return width, height
