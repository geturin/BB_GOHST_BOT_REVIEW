"""Bounded BBCF Steam build 11073075 .dat reader, independent of Win32.

Layout from BB IM v9.0.1 src/Game/ReplayAi/ReplayDb.cpp (InputsFit,
StoreFetched), docs/Decompilation/ReplayHeader.md and BotData.h. These
are replay slots, including possible intro, freeze and round-end inputs.
The file alone does not identify the Fight phase, facing or game outcomes
apart from the rounds and match winners. A zero direction is not neutral.
"""
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import struct

import numpy as np

MAX_FILE = 65536
MAX_ROUND = 0x3840
RLE = 0x8CC
PAIR = struct.Struct('<HH')


@dataclass(frozen=True, eq=False)
class Replay:
    players: tuple[int, int] = field(repr=False)   # P1, P2; keep IDs private
    chars: tuple[int, int]
    flags: tuple[int, int]                         # 0x02 Stylish, 0x04 Type B
    timestamp: int                                # recorder PC's UTC match-end time
    winner: int                                   # 0=P1, 1=P2, 2=draw
    winners: tuple[int, ...]
    netplay: bool
    rounds: tuple[np.ndarray, ...] = field(repr=False)  # each (T, 2) u16
    used: int                                     # end of input payload in bytes

    def side(self, player: int, char: int | None = None) -> int:
        """Select one exact player, even for mirror matches."""
        if not player or self.players.count(player) != 1:
            raise ValueError('missing or ambiguous player')
        s = self.players.index(player)
        if char is not None and char != self.chars[s]:
            raise ValueError('wrong character for player')
        return s

    def input_id(self) -> str:
        """Duplicate key over both sides and the round boundaries, independent of recorder."""
        h = hashlib.sha256()
        for pair in self.rounds:
            h.update(struct.pack('<I', len(pair)))
            h.update(pair.tobytes())
        return h.hexdigest()


def valid_slices(pair: np.ndarray, side: int | None = None):
    """Yield uninterrupted intervals with valid directions. No interpolation across gaps.

    Default requires both players. For an own-input-only experiment, specify
    the target side to avoid conditioning its observations on the opponent.
    """
    if side not in (0, 1, None) or pair.ndim != 2 or pair.shape[1] != 2:
        raise ValueError('expected a two-player input matrix')
    d = (pair if side is None else pair[:, side]) & 15
    valid = (1 <= d) & (d <= 9)
    if side is None:
        valid = valid.all(axis=1)
    edges = np.flatnonzero(np.diff(np.r_[False, valid, False]))
    for start, stop in edges.reshape(-1, 2):
        yield slice(int(start), int(stop))


def _stream(data, pos, dest):
    # IM reads at least one RLE pair for each side, including unused slots.
    # Use recorded counts, not input=0 as a sentinel. Keep high bits intact.
    if len(dest) == 0:
        if pos + 4 > len(data):
            raise ValueError('missing unused RLE pair')
        return pos + 4
    n = 0
    while n < len(dest):
        if pos + 4 > len(data):
            raise ValueError('truncated RLE sequence')
        value, count = PAIR.unpack_from(data, pos)
        pos += 4
        # Training is deliberately stricter than IM's download preflight.
        if count == 0 or count > len(dest) - n:
            raise ValueError('invalid RLE count')
        dest[n:n+count] = value
        n += count
    return pos


def decode(data: bytes) -> Replay:
    """Read raw downloaded or zero-padded cached bytes. Does not authenticate the file."""
    if not isinstance(data, (bytes, bytearray)) or not RLE + 6*2*PAIR.size <= len(data) <= MAX_FILE:
        raise ValueError('wrong replay size')
    def u32(off):
        return struct.unpack_from('<I', data, off)[0]

    if u32(0x10) != 1 or sum(struct.unpack_from('<456H', data, 8)) % 65535:
        raise ValueError('invalid replay header or checksum')
    netplay = u32(0x304)
    if netplay not in (0, 1) or u32(0x31C) != netplay:
        raise ValueError('inconsistent netplay flags')
    chars = struct.unpack_from('<II', data, 0x230)
    if max(chars) >= 36 or chars != (u32(0x3B0), u32(0x41C)):
        raise ValueError('invalid character IDs')
    players = tuple(struct.unpack_from('<Q', data, off)[0] for off in (0x9C, 0x166))
    flags = data[0x3A8], data[0x414]
    n, winner = u32(0x840), u32(0x98)
    if n not in range(1, 7) or winner > 2:
        raise ValueError('invalid round count or winner')
    lengths = tuple(u32(0x488 + r*0xA0) for r in range(6))
    winners = tuple(u32(0x48C + r*0xA0) for r in range(n))
    if max(lengths) > MAX_ROUND or min(lengths[:n]) < 1 or max(winners) > 2:
        raise ValueError('invalid round length or winner')
    pos = RLE
    rounds = []
    for r, frames in enumerate(lengths):
        # An offline recording can contain a single trailing phantom tick.
        if r >= n and frames and (netplay or r != n or frames != 1):
            raise ValueError('unexpected additional round data')
        pair = np.empty((frames, 2), dtype='<u2')
        for side in (0, 1):
            pos = _stream(data, pos, pair[:, side])
        if r < n:
            pair.flags.writeable = False
            rounds.append(pair)
    return Replay(players, chars, flags, u32(0x18), winner, winners, bool(netplay), tuple(rounds), pos)


def read(path: str | Path) -> Replay:
    """Bound the file read before parsing."""
    p = Path(path)
    if not p.is_file() or p.is_symlink():
        raise ValueError('regular local replay file required')
    with p.open('rb') as f:
        return decode(f.read(MAX_FILE + 1))
