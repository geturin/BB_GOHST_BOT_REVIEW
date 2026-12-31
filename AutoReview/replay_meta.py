"""从本地 IM v8 单人 Bot 和对应的联网回放缓存生成 Roll5 私有清单。"""

import argparse
from collections import Counter
import configparser
import csv
from datetime import datetime, timedelta
import hashlib
import os
from pathlib import Path
import re
import struct
import time

import numpy as np

import reader


def _account(value):
    # Public universe, individual desktop Steam account, nonzero account number.
    return value >> 32 == 0x01100001 and bool(value & 0xffffffff)


def _settings(bot):
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        with (bot / "bot.ini").open(encoding="utf-8-sig") as f:
            cfg.read_file(f)
        key, own = int(cfg["Bot"]["SteamId"]), int(cfg["Bot"]["Character"])
    except (configparser.Error, KeyError, ValueError):
        raise ValueError("bot.ini 缺少有效的 Bot 信息") from None
    # Lists have synthetic keys. Require a unique actual player across all .dat files.
    if 1000 <= key < 1000000:
        key = None
    if (key is not None and not _account(key)) or own not in range(36):
        raise ValueError("不支持此 Bot 的身份或角色")
    return key, own


def _end_time(data):
    # Same three clocks as replay_header.match_time. ctime() is locale-independent.
    stamp, = struct.unpack_from("<I", data, 0x18)
    try:
        local = datetime(*struct.unpack_from("<6I", data, 0x20))
        utc = datetime(1970, 1, 1) + timedelta(seconds=stamp)
    except (ValueError, OverflowError):
        raise ValueError("回放日期无效") from None
    offset = (local - utc).total_seconds()
    if (utc.year < 2015 or stamp > time.time() + 86400 or
            not -43200 <= offset <= 50400 or offset % 900 or
            local.ctime().encode("ascii") != data[0x38:0x50]):
        raise ValueError("结束时间缺失或各时间字段不一致")
    return stamp


def _read_dat(cache, name):
    # Never resolve an arbitrary string from replays.txt as a local path.
    if not re.fullmatch(r"(?:[0-9a-f]{25}|L[0-9a-f]{16})\.dat", name):
        raise ValueError("只支持数据库和 IM 本地缓存生成的录像标识")
    path = cache / name
    if path.is_symlink() or not path.is_file():
        raise ValueError("找不到同名常规回放文件")
    with path.open("rb") as f:
        data = f.read(65537)
    if len(data) != 65536:
        raise ValueError("需要完整的 64 KiB 缓存文件")
    if name.startswith("L"):
        # BotList::CacheLocalFile uses this exact, nonstandard initial value.
        h = 1469598103934665603
        for b in data:
            h = (h ^ b) * 1099511628211 & 0xffffffffffffffff
        expected = f"L{h:016x}.dat"
    else:
        # Match the server's file ID scheme, not an authenticity check.
        fields = data[0x230:0x238] + data[0x9c:0xa4] + data[0x166:0x16e] + data[0x8d0:]
        expected = hashlib.md5(fields, usedforsecurity=False).hexdigest()[:25] + ".dat"
    if name != expected:
        raise ValueError("缓存内容与标识不一致")
    return data


def _match(data, header, own, opp, frames):
    def u32(pos):
        return struct.unpack_from("<I", data, pos)[0]

    checksum = sum(struct.unpack_from("<456H", data, 8))
    if checksum % 65535 or u32(0x10) != 1 or u32(0x304) != 1 or u32(0x31c) != 1:
        raise ValueError("回放头校验错误或非联网对局")
    side = header[6]
    players = tuple(struct.unpack_from("<Q", data, p)[0] for p in (0x9c, 0x166))
    if players[0] == players[1] or not all(map(_account, players)):
        raise ValueError("无法识别两名不同玩家")
    chars = (u32(0x230), u32(0x234))
    if (chars != (u32(0x3b0), u32(0x41c)) or header[19] not in (0, own + 1)
            or chars[side] != own or chars[1 - side] != opp or opp >= 36):
        raise ValueError("双方角色与记录不符")
    winner = u32(0x98)
    if winner > 2 or header[16] not in (255, int(winner != side)):
        raise ValueError("胜负标记不符")
    rounds = u32(0x840)
    if not 1 <= rounds <= 6:
        raise ValueError("回合数无效")
    lengths = [u32(0x488 + i * 0xa0) for i in range(rounds)]
    changes = np.diff(frames["round"].astype("i4"))
    if (not all(0 < n <= 14400 for n in lengths)
            or np.any(changes < 0)
            or np.any((changes == 0) & (np.diff(frames["frame"].astype("i4")) != 1))
            or not np.array_equal(np.unique(frames["round"]), np.arange(1, rounds + 1))
            or np.any(frames["frame"] > np.array(lengths)[frames["round"] - 1])):
        raise ValueError("录制回合或帧号与回放不符")
    recorder = struct.unpack_from("<Q", data, 0x238)[0]
    return players[side], players[1-side], recorder, _end_time(data)


def _split(opponent):
    # Assign once per opponent, including across new sessions and dataset extensions.
    code = hashlib.blake2s(struct.pack("<Q", opponent), digest_size=4, person=b"Roll5").digest()
    bucket = int.from_bytes(code, "little") % 10
    return "train" if bucket < 7 else "val" if bucket == 7 else "test"


def build(bot, cache, opponent=None, gap_seconds=0):
    """Return private (replay, session, order, split) rows and the own character index."""
    bot, cache = Path(bot), Path(cache)
    if gap_seconds < 0 or (opponent is not None and opponent not in range(36)):
        raise ValueError("请检查时间间隔或对手角色")
    target, own = _settings(bot)
    records, seen = [], set()
    with (bot / "frames.bin").open("rb") as stream, (bot / "replays.txt").open("rb") as names:
        index = reader._index(stream, names)
        for number, offset, size, count, name, opp in index:
            stream.seek(offset - reader._HEADER.size)
            header = stream.read(reader._HEADER.size)
            if header[20:51].split(b"\0")[0] != name.encode("utf-8"):
                raise ValueError(f"第 {number} 段缺少匹配的完整录像名")
            frames, _ = reader._decode(stream, number, size, count)
            try:
                data = _read_dat(cache, name)
                player, other, recorder, stamp = _match(data, header, own, opp, frames)
                if target is None:
                    target = player
                if player != target:
                    raise ValueError("目标玩家不符或混入其他玩家")
                # Frame inputs already use the bot's side first, even when P1 and P2 swapped.
                inputs = hashlib.sha256(frames["sin"].tobytes() + frames["oin"].tobytes()).digest()
                if inputs in seen:
                    raise ValueError("发现重复输入轨迹")
                seen.add(inputs)
                records.append((stamp, other, opp, recorder, name))
            except ValueError as e:
                raise ValueError(f"第 {number} 段，{e}") from None

    rows, previous, session = [], None, 0
    for stamp, other, opp, recorder, name in sorted(records):
        if previous and stamp == previous[0]:
            raise ValueError("多场结束时间相同，无法确定顺序")
        # Group before filtering the matchup so an intervening game still breaks a set.
        if (not previous or stamp - previous[0] > gap_seconds or not _account(recorder)
                or previous[1:] != (other, opp, recorder)):
            session += 1
            order = 0
        previous = stamp, other, opp, recorder
        order += 1
        if opponent is None or opponent == opp:
            rows.append((name, f"S{session:06d}", order, _split(other)))
    if not rows:
        raise ValueError("没有符合条件的普通联网记录")
    return rows, own


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot", help="含 bot.ini、frames.bin 和 replays.txt 的目录")
    parser.add_argument("cache", help="含同名 .dat 的 IM Cache 目录")
    parser.add_argument("--out", type=Path, default=Path("manifest.csv"), help="新清单路径")
    parser.add_argument("--opponent", type=int, help="只输出指定对手角色编号，0 至 35")
    parser.add_argument("--gap-seconds", type=int, default=0, help="相邻结束时间最大差，默认每场单独成组")
    a = parser.parse_args(argv)
    try:
        rows, own = build(a.bot, a.cache, a.opponent, a.gap_seconds)
        # Exclusive creation with owner-only permissions on POSIX.
        with open(a.out, "x", encoding="utf-8", newline="",
                  opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            writer = csv.writer(f)
            writer.writerow(("replay", "session", "order", "split"))
            writer.writerows(rows)
    except FileExistsError:
        parser.error("输出已存在，请另选新路径")
    except OSError:
        parser.error("无法读取输入或写入清单，请检查本地文件与权限")
    except ValueError as e:
        parser.error(str(e))
    counts = Counter(row[3] for row in rows)
    print(f"己方角色 {own}，共 {len(rows)} 场，{len({r[1] for r in rows})} 个候选会话。"
          f"训练 {counts['train']}，验证 {counts['val']}，测试 {counts['test']}。")
    if len(counts) < 3:
        print("部分集合为空。请补充独立对手，训练至少需要训练集和验证集。")
    print("清单含可关联的录像标识，仅供本地使用。跨场记忆启用前请复核会话。")


if __name__ == "__main__":
    main()
