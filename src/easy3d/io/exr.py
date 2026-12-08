"""OpenEXR files (scanline, ZIP compressed, 32-bit float or half channels), in pure Python.

Writes what renders need: any number of named float channels per pixel (``R G B A`` for the image,
``Albedo.R`` ... for passes), the way Blender's multilayer EXRs are read back by compositors. The
reader understands what this writer produces (plus uncompressed / ZIPS files) for tests and reloads.

ZIP compression splits each block's bytes into even / odd halves, stores byte deltas and deflates
them. The delta step runs on Python big integers with SWAR byte arithmetic, so a 1080p render
encodes in well under a second without numpy.
"""

import struct
import zlib
from array import array

MAGIC = 20000630
NO_COMPRESSION, ZIPS_COMPRESSION, ZIP_COMPRESSION = 0, 2, 3
LINES = {NO_COMPRESSION: 1, ZIPS_COMPRESSION: 1, ZIP_COMPRESSION: 16}
UINT, HALF, FLOAT = 0, 1, 2
SIZE = {UINT: 4, HALF: 2, FLOAT: 4}


# -- ZIP predictor -----------------------------------------------------------------------------------
def _bytes_of(value, n):
    return int.from_bytes(bytes([value]) * n, "little")


def _predict(raw):
    """OpenEXR's ZIP preprocessing: reorder even / odd bytes, then byte deltas + 128."""
    t = raw[0::2] + raw[1::2]
    n = len(t)
    if n < 2:
        return t
    a = int.from_bytes(t, "little")
    full = (1 << (8 * n)) - 1
    b = (a << 8) & full                       # byte i holds t[i - 1]
    hi = _bytes_of(0x80, n)
    lo = full ^ hi
    diff = ((a | hi) - (b & lo)) ^ ((a ^ (b ^ full)) & hi)   # per-byte a - b, no borrows across bytes
    diff = (diff & full) ^ hi                 # + 128
    out = bytearray(diff.to_bytes(n, "little"))
    out[0] = t[0]
    return bytes(out)


def _unpredict(data):
    n = len(data)
    t = bytearray(data)
    for i in range(1, n):
        t[i] = (t[i - 1] + t[i] - 128) & 0xFF
    half = (n + 1) // 2
    out = bytearray(n)
    out[0::2] = t[:half]
    out[1::2] = t[half:]
    return bytes(out)


# -- writing -----------------------------------------------------------------------------------------
def _attr(name, kind, value):
    return name.encode() + b"\0" + kind.encode() + b"\0" + struct.pack("<i", len(value)) + value


def _floats(data, count):
    """float32 array from bytes / array / sequence."""
    if isinstance(data, array) and data.typecode == "f":
        a = data
    elif isinstance(data, (bytes, bytearray, memoryview)):
        a = array("f")
        a.frombytes(bytes(data))
    else:
        a = array("f", data)
    if len(a) != count:
        raise ValueError(f"channel has {len(a)} values, the image {count} pixels")
    return a


def write(path, width, height, channels, half=False, compression=ZIP_COMPRESSION):
    """Write `channels` ({name: one float per pixel, rows top first}) to an EXR file."""
    if width <= 0 or height <= 0 or not channels:
        raise ValueError("an EXR needs a size and at least one channel")
    ptype = HALF if half else FLOAT
    names = sorted(channels)                   # the format stores channels in name order
    planes = []
    for name in names:
        a = _floats(channels[name], width * height)
        if half:
            planes.append(struct.pack(f"<{len(a)}e", *(min(max(v, -65504.0), 65504.0) for v in a)))
        else:
            if a.itemsize != 4:
                raise ValueError("float32 expected")
            planes.append(a.tobytes())         # little-endian on every platform we ship
    vsize = SIZE[ptype]
    row = width * vsize

    chlist = b"".join(n.encode() + b"\0" + struct.pack("<iB3xii", ptype, 0, 1, 1) for n in names) + b"\0"
    box = struct.pack("<iiii", 0, 0, width - 1, height - 1)
    header = struct.pack("<ii", MAGIC, 2) + b"".join([
        _attr("channels", "chlist", chlist),
        _attr("compression", "compression", bytes([compression])),
        _attr("dataWindow", "box2i", box),
        _attr("displayWindow", "box2i", box),
        _attr("lineOrder", "lineOrder", b"\0"),
        _attr("pixelAspectRatio", "float", struct.pack("<f", 1.0)),
        _attr("screenWindowCenter", "v2f", struct.pack("<ff", 0.0, 0.0)),
        _attr("screenWindowWidth", "float", struct.pack("<f", 1.0)),
    ]) + b"\0"

    lines = LINES[compression]
    chunks = []
    for y0 in range(0, height, lines):
        y1 = min(height, y0 + lines)
        raw = b"".join(p[y * row:(y + 1) * row] for y in range(y0, y1) for p in planes)
        data = raw
        if compression != NO_COMPRESSION:
            packed = zlib.compress(_predict(raw), 6)
            if len(packed) < len(raw):
                data = packed
        chunks.append(struct.pack("<ii", y0, len(data)) + data)
    offset = len(header) + 8 * len(chunks)
    table = []
    for c in chunks:
        table.append(struct.pack("<Q", offset))
        offset += len(c)
    with open(path, "wb") as f:
        f.write(header)
        f.write(b"".join(table))
        for c in chunks:
            f.write(c)


# -- reading -----------------------------------------------------------------------------------------
def read(path):
    """(width, height, {name: array('f')}) of a scanline EXR (NO / ZIPS / ZIP compression)."""
    with open(path, "rb") as f:
        buf = f.read()
    magic, version = struct.unpack_from("<ii", buf, 0)
    if magic != MAGIC:
        raise ValueError(f"{path} is not an OpenEXR file")
    if version & 0x200:
        raise ValueError("tiled EXR files are not supported")
    pos = 8
    attrs = {}
    while buf[pos] != 0:
        end = buf.index(b"\0", pos)
        name = buf[pos:end].decode()
        pos = end + 1
        end = buf.index(b"\0", pos)
        pos = end + 1
        (size,) = struct.unpack_from("<i", buf, pos)
        pos += 4
        attrs[name] = buf[pos:pos + size]
        pos += size
    pos += 1
    chans, cpos, cl = [], 0, attrs["channels"]
    while cl[cpos] != 0:
        end = cl.index(b"\0", cpos)
        name = cl[cpos:end].decode()
        (ptype,) = struct.unpack_from("<i", cl, end + 1)
        chans.append((name, ptype))
        cpos = end + 1 + 16
    comp = attrs["compression"][0]
    if comp not in LINES:
        raise ValueError(f"EXR compression {comp} is not supported")
    x0, y0, x1, y1 = struct.unpack("<iiii", attrs["dataWindow"])
    w, h = x1 - x0 + 1, y1 - y0 + 1
    lines = LINES[comp]
    count = (h + lines - 1) // lines
    offsets = struct.unpack_from(f"<{count}Q", buf, pos)
    planes = {n: [] for n, _ in chans}
    for off in offsets:
        ly, size = struct.unpack_from("<ii", buf, off)
        data = buf[off + 8:off + 8 + size]
        n_lines = min(lines, y1 - ly + 1)
        expect = n_lines * w * sum(SIZE[t] for _, t in chans)
        if comp != NO_COMPRESSION and size < expect:
            data = _unpredict(zlib.decompress(data))
        p = 0
        for _ in range(n_lines):
            for name, t in chans:
                n = w * SIZE[t]
                planes[name].append((t, data[p:p + n]))
                p += n
    out = {}
    for name, t in chans:
        joined = b"".join(d for _, d in planes[name])
        if t == HALF:
            out[name] = array("f", struct.unpack(f"<{len(joined) // 2}e", joined))
        elif t == FLOAT:
            a = array("f")
            a.frombytes(joined)
            out[name] = a
        else:
            out[name] = array("f", struct.unpack(f"<{len(joined) // 4}I", joined))
    return w, h, out
