"""Write an 8-bit RGB PNG from a 16-bit TIFF, using only the stdlib.

Safari is the only browser that decodes TIFF, so everything else would show
nothing. This module produces a small companion ``latest.png`` for those
browsers. It is derived from the master TIFF, so we never ask Resolve for a
second export (which would mean a second NR pass).

The TIFF's 16-bit samples are reduced to 8 bits by taking the high byte. That
truncates rather than rounds, which is at most half a code value of bias and is
invisible on an 8-bit panel. Doing it with a byte slice keeps a 4K frame fast in
pure Python.
"""

from __future__ import annotations

import struct
import zlib

from . import tiffwrite


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def write_png8(path: str, width: int, height: int, rgb8: bytes, *, icc: bytes | None = None) -> int:
    """Write an 8-bit RGB PNG. Returns the file size in bytes."""
    stride = width * 3
    expected = stride * height
    if len(rgb8) != expected:
        raise ValueError("pixel buffer is %d bytes, expected %d" % (len(rgb8), expected))

    # PNG wants a filter byte at the start of every scanline; 0 means "none".
    raw = bytearray(expected + height)
    src = memoryview(rgb8)
    for y in range(height):
        dst = y * (stride + 1)
        raw[dst] = 0
        raw[dst + 1 : dst + 1 + stride] = src[y * stride : (y + 1) * stride]

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8-bit, truecolour

    out = bytearray(b"\x89PNG\r\n\x1a\n")
    out += _chunk(b"IHDR", ihdr)
    if icc:
        # iCCP: name, NUL, compression method 0, zlib-compressed profile.
        out += _chunk(b"iCCP", b"sRGB\x00\x00" + zlib.compress(icc, 9))
    out += _chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    out += _chunk(b"IEND", b"")

    with open(path, "wb") as fh:
        fh.write(out)
    return len(out)


def png_from_tiff(src_tiff: str, dst_png: str, *, icc: bytes | None = None) -> int:
    """Derive an 8-bit PNG from a 16-bit RGB TIFF."""
    width, height, raw16 = tiffwrite.read_tiff_rgb16(src_tiff)
    # Little-endian uint16: the high byte of each sample sits at an odd index.
    rgb8 = raw16[1::2]
    return write_png8(dst_png, width, height, rgb8, icc=icc)
