"""Read native BBCF IM v8 replay segments with Python and NumPy only."""

import os
from contextlib import ExitStack
from pathlib import Path
import struct
import zlib

import numpy as np


# BotData.h uses one-byte packing. The field names match replayai_eval.py.
_side = np.dtype([
    ("x", "<i4"), ("y", "<i4"), ("action", "<u4"), ("atime", "<i2"),
    ("hitstun", "<i2"), ("blockstun", "<i2"), ("hitstop", "<i2"),
    ("hp", "<i4"), ("heat", "<i4"), ("barrier", "<i4"), ("od", "<i4"),
    ("odtime", "<i2"), ("facing", "u1"), ("flags", "u1"),
])
frame_dt = np.dtype([
    ("round", "<u2"), ("frame", "<u2"), ("sin", "<u2"), ("oin", "<u2"),
    ("s", _side), ("o", _side),
])
_helper = np.dtype([
    ("action", "<u4"), ("x", "<i2"), ("y", "<i2"), ("flags", "u1"),
])
ext_dt = np.dtype([
    ("timer", "<i2"), ("sc", "u1"), ("oc", "u1"),
    ("sh", _helper, (2,)), ("oh", _helper, (3,)),
])
# BotData::FrameComboPacked describes the combo *received* by each side.
_combo = np.dtype([("time", "<i2"), ("proration", "<i2"), ("hits", "u1")])
combo_dt = np.dtype([("s", _combo), ("o", _combo)])
victim_dt = np.dtype([("s", "<i2", (20,)), ("o", "<i2", (20,))])

_HEADER = struct.Struct("<IHBBII4x31sB")
_MAGIC = 0x53494142
_WIDTH = 88 + 49 + 84 + 96 + 10 + 80 + 96  # v8, all seven arrays
_MAX_BYTES = 64 * 1024**2  # per packed or unpacked segment, not per bot
_MAX_LINE = 4096


def _name(manifest, short, number):
    if manifest is not None:
        line = manifest.readline(_MAX_LINE + 1)
        if not line or len(line) > _MAX_LINE:
            raise ValueError(f"segment {number}: missing or oversized replays.txt line")
        raw = line.rstrip(b"\r\n")
        if number == 1:
            raw = raw.removeprefix(b"\xef\xbb\xbf")
        if short and raw[:31] != short:
            raise ValueError(f"segment {number}: replays.txt and header disagree")
    else:
        raw = short
    if not raw.strip() or b"\0" in raw:
        raise ValueError(f"segment {number}: invalid replay identifier")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"segment {number}: invalid UTF-8 replay identifier") from None


def _index(stream, manifest):
    """Check layout and identifiers before yielding anything. Never read a body here."""
    length = os.fstat(stream.fileno()).st_size
    index, seen = [], set()
    number = 0
    while stream.tell() < length:
        number += 1
        header = stream.read(_HEADER.size)
        if len(header) != _HEADER.size:
            raise ValueError(f"segment {number}: short header")
        magic, ver, side, opp, count, size, field, mark = _HEADER.unpack(header)
        offset = stream.tell()
        if magic != _MAGIC or ver != 8:
            raise ValueError(f"segment {number}: expected a BAIS v8 header")
        if not size or offset + size > length:
            raise ValueError(f"segment {number}: invalid compressed length")
        # Even an excluded segment occupies a row in replays.txt. Its identifier
        # may describe a derived window and is not used as a native replay ID.
        if not mark:
            if side > 1 or not count:
                raise ValueError(f"segment {number}: invalid side or frame count")
            if size > _MAX_BYTES or count * _WIDTH > _MAX_BYTES:
                raise ValueError(f"segment {number}: segment exceeds size limit")
            name = _name(manifest, field.split(b"\0", 1)[0], number)
            if name in seen:
                raise ValueError(f"segment {number}: duplicate replay identifier")
            seen.add(name)
            index.append((number, offset, size, count, name, opp))
        elif manifest is not None:
            _name(manifest, b"", number)
        stream.seek(offset + size)
    if manifest is not None and manifest.read(1):
        raise ValueError("replays.txt has more rows than frames.bin")
    return index


def _array(data, count, offset, dtype):
    # The byte deltas run down each column separately, wrapping modulo 256.
    columns = np.frombuffer(data, dtype=np.uint8, count=dtype.itemsize * count,
                            offset=offset).reshape(dtype.itemsize, count)
    rows = np.cumsum(columns, axis=1, dtype=np.uint8).T
    return np.frombuffer(rows.tobytes(), dtype=dtype)


def _decode(stream, number, size, count, *, with_combo=False):
    packed = stream.read(size)
    if len(packed) != size:
        raise ValueError(f"segment {number}: short body")
    expected = count * _WIDTH
    decoder = zlib.decompressobj()
    try:
        # A single extra byte detects expansion beyond the declared size.
        # Never call flush() on an unbounded or incomplete input stream.
        data = decoder.decompress(packed, expected + 1)
    except zlib.error:
        raise ValueError(f"segment {number}: invalid zlib data") from None
    if (len(data) != expected or not decoder.eof or decoder.unused_data
            or decoder.unconsumed_tail):
        raise ValueError(f"segment {number}: invalid v8 body length or end of stream")
    basic = (_array(data, count, 0, frame_dt),
             _array(data, count, count * frame_dt.itemsize, ext_dt))
    if not with_combo:
        return basic
    start = count * (frame_dt.itemsize + ext_dt.itemsize + 84 + 96)
    return (*basic, _array(data, count, start, combo_dt),
            _array(data, count, start + count * combo_dt.itemsize, victim_dt))


def segments(bot, *, with_side=False, with_combo=False, only=None):
    """Yield (filename, opponent character ID, frames, extras), one native v8 segment at a time.

    The read-only arrays are independent across iterations. A replay may span
    multiple rounds or gaps. Keep those boundaries when making training windows.
    with_combo appends combo and victim arrays before the optional side.
    only selects a single identifier in the checked index, never a path.
    """
    folder = Path(bot)
    try:
        with ExitStack() as stack:
            stream = stack.enter_context((folder / "frames.bin").open("rb"))
            try:
                manifest = stack.enter_context((folder / "replays.txt").open("rb"))
            except FileNotFoundError:
                manifest = None
            for number, offset, size, count, name, opp in _index(stream, manifest):
                if only is not None and name != only:
                    continue
                stream.seek(offset)
                data = _decode(stream, number, size, count, with_combo=with_combo)
                if with_side:
                    stream.seek(offset - _HEADER.size)
                    head = _HEADER.unpack(stream.read(_HEADER.size))
                    yield name, opp, *data, head[2]
                else:
                    yield name, opp, *data
    except OSError:
        # Error messages must not expose player IDs, replay names, or local paths.
        raise ValueError("cannot read bot recording files") from None
