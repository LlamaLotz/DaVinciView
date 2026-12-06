"""Minimal, dependency-free 16-bit TIFF writer and header reader.

We write classic little-endian RGB TIFFs with an embedded ICC profile
(tag 34675) because that is the highest-quality lossless still that Safari
renders natively and color-manages.

No third-party libraries are used; struct does all the packing.
"""

from __future__ import annotations

import struct

# TIFF field types we use.
BYTE = 1
ASCII = 2
SHORT = 3
LONG = 4
RATIONAL = 5

_TYPE_SIZE = {BYTE: 1, ASCII: 1, SHORT: 2, LONG: 4, RATIONAL: 8}

# Standard sRGB profile values (D65, 2.2 toned 8-bit sRGB TRC).
_SRGB_PROFILE_FALLBACK = None  # filled lazily from the OS below


def _encode(typ: int, values) -> bytes:
    if typ == ASCII:
        raw = values if isinstance(values, (bytes, bytearray)) else str(values).encode("ascii")
        return bytes(raw).rstrip(b"\x00") + b"\x00"
    if typ == BYTE:
        return bytes(values)
    if typ == SHORT:
        return struct.pack("<%dH" % len(values), *values)
    if typ == LONG:
        return struct.pack("<%dI" % len(values), *values)
    if typ == RATIONAL:
        out = b""
        for num, den in values:
            out += struct.pack("<II", num, den)
        return out
    raise ValueError("unsupported TIFF type %r" % typ)


def write_tiff16(
    path: str,
    width: int,
    height: int,
    rgb_le_bytes: bytes,
    *,
    icc: bytes | None = None,
    software: bytes = b"DaVinciView",
) -> int:
    """Write an uncompressed 16-bit RGB TIFF.

    ``rgb_le_bytes`` must be ``width * height * 6`` bytes: three little-endian
    uint16 samples per pixel, row-major. Returns the file size in bytes.
    """
    expected = width * height * 6
    if len(rgb_le_bytes) != expected:
        raise ValueError("pixel buffer is %d bytes, expected %d" % (len(rgb_le_bytes), expected))

    # (tag, type, values). Order does not matter here; we sort before writing.
    entries = [
        (256, LONG, [width]),
        (257, LONG, [height]),
        (258, SHORT, [16, 16, 16]),
        (259, SHORT, [1]),  # no compression
        (262, SHORT, [2]),  # RGB
        (273, LONG, [0]),  # strip offset, patched after layout
        (277, SHORT, [3]),  # samples per pixel
        (278, LONG, [height]),  # one strip
        (279, LONG, [len(rgb_le_bytes)]),
        (282, RATIONAL, [(72, 1)]),
        (283, RATIONAL, [(72, 1)]),
        (284, SHORT, [1]),  # chunky
        (296, SHORT, [2]),  # inches
        (305, ASCII, software),
        (339, SHORT, [1, 1, 1]),  # unsigned integer samples
    ]
    if icc:
        entries.append((34675, BYTE, list(icc)))

    entries.sort(key=lambda e: e[0])

    ifd_offset = 8
    ifd_size = 2 + 12 * len(entries) + 4
    cursor = 8 + ifd_size

    # First pass: decide inline vs. out-of-line storage for each entry value.
    encoded = []
    for tag, typ, values in entries:
        if typ == ASCII:
            count = len(values) if isinstance(values, (bytes, bytearray)) else len(values) + 1
        else:
            count = len(values)
        raw = _encode(typ, values)
        encoded.append([tag, typ, count, raw])

    blobs = b""
    resolved = []
    for tag, typ, count, raw in encoded:
        if len(raw) <= 4:
            resolved.append((tag, typ, count, raw.ljust(4, b"\x00")))
        else:
            if cursor % 2:
                blobs += b"\x00"
                cursor += 1
            resolved.append((tag, typ, count, struct.pack("<I", cursor)))
            blobs += raw
            cursor += len(raw)

    if cursor % 2:
        blobs += b"\x00"
        cursor += 1
    strip_offset = cursor

    # Patch the strip offset entry now that layout is known.
    for i, (tag, typ, count, field) in enumerate(resolved):
        if tag == 273:
            resolved[i] = (tag, typ, count, struct.pack("<I", strip_offset))

    ifd = struct.pack("<H", len(resolved))
    for tag, typ, count, field in resolved:
        ifd += struct.pack("<HHI", tag, typ, count) + field
    ifd += struct.pack("<I", 0)  # no next IFD

    header = b"II" + struct.pack("<H", 42) + struct.pack("<I", ifd_offset)
    payload = header + ifd + blobs + rgb_le_bytes
    with open(path, "wb") as fh:
        fh.write(payload)
    return len(payload)


def read_tiff_info(path: str) -> dict:
    """Parse just the header/IFD so we can report bit depth, size and ICC."""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:2] not in (b"II", b"MM"):
        raise ValueError("not a TIFF file")
    le = data[:2] == b"II"
    e = "<" if le else ">"
    if struct.unpack(e + "H", data[2:4])[0] != 42:
        raise ValueError("not a classic TIFF")
    ifd = struct.unpack(e + "I", data[4:8])[0]
    count = struct.unpack(e + "H", data[ifd : ifd + 2])[0]

    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}
    tags: dict[int, tuple[int, int, bytes]] = {}
    for i in range(count):
        off = ifd + 2 + 12 * i
        tag, typ, cnt = struct.unpack(e + "HHI", data[off : off + 8])
        total = sizes.get(typ, 1) * cnt
        field = data[off + 8 : off + 12]
        if total <= 4:
            raw = field[:total]
        else:
            start = struct.unpack(e + "I", field)[0]
            raw = data[start : start + total]
        tags[tag] = (typ, cnt, raw)

    def u16(tag):
        return struct.unpack(e + "H", tags[tag][2][:2])[0]

    def u32(tag):
        return struct.unpack(e + "I", tags[tag][2][:4])[0]

    bits = []
    if 258 in tags:
        typ, cnt, raw = tags[258]
        bits = list(struct.unpack(e + "%dH" % cnt, raw[: cnt * 2]))

    return {
        "width": u32(256) if 256 in tags else 0,
        "height": u32(257) if 257 in tags else 0,
        "bits_per_sample": bits,
        "compression": u16(259) if 259 in tags else 1,
        "photometric": u16(262) if 262 in tags else None,
        "icc_bytes": len(tags[34675][2]) if 34675 in tags else 0,
        "samples_per_pixel": u16(277) if 277 in tags else None,
    }
