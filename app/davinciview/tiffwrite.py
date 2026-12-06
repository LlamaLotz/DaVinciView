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


def read_tiff_rgb16(path: str) -> tuple[int, int, bytes]:
    """Return ``(width, height, rgb16_le)`` for an uncompressed 16-bit RGB TIFF.

    The samples are normalised to little-endian pairs so callers can take the
    high byte at a fixed offset (``data[1::2]``) regardless of how the file was
    written. Only uncompressed, single-plane RGB TIFFs are supported, which is
    what Resolve and our own writer produce.
    """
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

    tags: dict[int, tuple[int, int, bytes]] = {}
    for i in range(count):
        off = ifd + 2 + 12 * i
        tag, typ, cnt = struct.unpack(e + "HHI", data[off : off + 8])
        total = _TYPE_SIZE.get(typ, 1) * cnt
        field = data[off + 8 : off + 12]
        if total <= 4:
            raw = field[:total]
        else:
            start = struct.unpack(e + "I", field)[0]
            raw = data[start : start + total]
        tags[tag] = (typ, cnt, raw)

    def values(tag):
        if tag not in tags:
            return []
        typ, cnt, raw = tags[tag]
        if typ == SHORT:
            return list(struct.unpack(e + "%dH" % cnt, raw[: cnt * 2]))
        if typ == LONG:
            return list(struct.unpack(e + "%dI" % cnt, raw[: cnt * 4]))
        return []

    width = (values(256) or [0])[0]
    height = (values(257) or [0])[0]
    bits = values(258) or [16]
    compression = (values(259) or [1])[0]
    samples = (values(277) or [3])[0]
    photometric = (values(262) or [2])[0]
    planar = (values(284) or [1])[0]

    if compression != 1:
        raise ValueError("compressed TIFF (compression=%d) is not supported" % compression)
    if any(b != 16 for b in bits):
        raise ValueError("expected 16-bit samples, got %r" % (bits,))
    if samples < 3:
        raise ValueError("expected RGB, got %d samples per pixel" % samples)
    if photometric != 2:
        raise ValueError("expected RGB photometric, got %d" % photometric)
    if planar != 1:
        raise ValueError("planar TIFF layout is not supported")

    offsets = values(273)
    byte_counts = values(279)
    if not offsets:
        raise ValueError("missing strip offsets")

    expected = width * height * samples * 2
    payload = bytearray()
    for i, start in enumerate(offsets):
        length = byte_counts[i] if i < len(byte_counts) else expected
        payload += data[start : start + length]
        if len(payload) >= expected:
            break

    if len(payload) < expected:
        raise ValueError("truncated pixel data: %d of %d bytes" % (len(payload), expected))

    # Drop any alpha channel by keeping the first three samples of each pixel,
    # then normalise to little-endian pairs.
    if samples == 3 and le:
        out = bytes(payload[:expected])
    else:
        out = bytearray(width * height * 6)
        for px in range(width * height):
            src = px * samples * 2
            for c in range(3):
                lo = payload[src + c * 2]
                hi = payload[src + c * 2 + 1]
                if le:
                    out[px * 6 + c * 2] = lo
                    out[px * 6 + c * 2 + 1] = hi
                else:  # big-endian source -> reorder into little-endian
                    out[px * 6 + c * 2] = hi
                    out[px * 6 + c * 2 + 1] = lo
        out = bytes(out)

    return width, height, out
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

    tags: dict[int, tuple[int, int, bytes]] = {}
    for i in range(count):
        off = ifd + 2 + 12 * i
        tag, typ, cnt = struct.unpack(e + "HHI", data[off : off + 8])
        total = _TYPE_SIZE.get(typ, 1) * cnt
        field = data[off + 8 : off + 12]
        if total <= 4:
            raw = field[:total]
        else:
            start = struct.unpack(e + "I", field)[0]
            raw = data[start : start + total]
        tags[tag] = (typ, cnt, raw)

    def first_int(tag, default=None):
        """Read the first value of a tag, whatever its type.

        Resolve writes ImageWidth/ImageLength as SHORT while our own writer
        uses LONG, so callers must not assume a width.
        """
        if tag not in tags:
            return default
        typ, _cnt, raw = tags[tag]
        if typ == SHORT:
            return struct.unpack(e + "H", raw[:2])[0]
        if typ == LONG:
            return struct.unpack(e + "I", raw[:4])[0]
        if typ == BYTE:
            return raw[0] if raw else default
        return default

    bits = []
    if 258 in tags:
        typ, cnt, raw = tags[258]
        fmt = "H" if typ == SHORT else "I"
        step = 2 if typ == SHORT else 4
        bits = list(struct.unpack(e + "%d%s" % (cnt, fmt), raw[: cnt * step]))

    return {
        "width": first_int(256, 0),
        "height": first_int(257, 0),
        "bits_per_sample": bits,
        "compression": first_int(259, 1),
        "photometric": first_int(262),
        "icc_bytes": len(tags[34675][2]) if 34675 in tags else 0,
        "samples_per_pixel": first_int(277),
    }


def add_icc_tag(src: str, dst: str, icc: bytes, software: bytes = b"DaVinciView") -> int:
    """Rewrite a TIFF with an ICC profile tag, without touching pixel data.

    Resolve exports 16-bit TIFFs with no colour tag at all, so the Air would
    have to guess how to interpret the samples. We keep the existing image
    bytes exactly where they are (every out-of-line offset stays valid) and
    append a fresh IFD at the end that repeats the original entries plus
    tag 34675. The header's IFD pointer is repointed at it.
    """
    with open(src, "rb") as fh:
        data = fh.read()
    if data[:2] not in (b"II", b"MM"):
        raise ValueError("not a TIFF file")
    e = "<" if data[:2] == b"II" else ">"
    if struct.unpack(e + "H", data[2:4])[0] != 42:
        raise ValueError("not a classic TIFF")

    ifd = struct.unpack(e + "I", data[4:8])[0]
    count = struct.unpack(e + "H", data[ifd : ifd + 2])[0]

    # Keep each original entry exactly as stored (tag, type, count, 4-byte field).
    entries = []
    for i in range(count):
        off = ifd + 2 + 12 * i
        tag, typ, cnt = struct.unpack(e + "HHI", data[off : off + 8])
        if tag in (34675, 305):  # replace ICC, refresh Software
            continue
        entries.append((tag, typ, cnt, data[off + 8 : off + 12]))

    entries.append((305, ASCII, len(software), None))
    entries.append((34675, BYTE, len(icc), None))
    entries.sort(key=lambda item: item[0])

    new_ifd = len(data) + (len(data) & 1)          # keep it word aligned
    blob_start = new_ifd + 2 + 12 * len(entries) + 4
    blob_start += blob_start & 1

    header = bytearray(data)
    if len(header) & 1:
        header += b"\x00"
    header += b"\x00" * (new_ifd - len(header))

    blobs = bytearray()
    ifd_bytes = bytearray(struct.pack(e + "H", len(entries)))

    # Software goes first so the ICC offset lands after it, both word aligned.
    sw_offset = blob_start + len(blobs)
    blobs += software + b"\x00"
    if len(blobs) & 1:
        blobs += b"\x00"
    icc_offset = blob_start + len(blobs)
    blobs += icc

    for tag, typ, cnt, field in entries:
        if typ == ASCII:
            value = struct.pack(e + "I", sw_offset)
        elif tag == 34675:
            value = struct.pack(e + "I", icc_offset)
        else:
            value = field
        ifd_bytes += struct.pack(e + "HHI", tag, typ, cnt) + value
    ifd_bytes += struct.pack(e + "I", 0)           # no next IFD

    struct.pack_into(e + "I", header, 4, new_ifd)
    out = bytes(header) + bytes(ifd_bytes) + bytes(blobs)
    with open(dst, "wb") as fh:
        fh.write(out)
    return len(out)
