"""Read multi-move hit sequences from a Ghost's own v8 recordings."""
from bisect import bisect_left, bisect_right
from collections import Counter
import os
import re

import numpy as np

import reader
import run_review as worker


# Normalized display aliases. Keep the original names as identifiers: Shot
# and Assault, for example, map to different inputs on different characters.
# BBCFCharacterAudit, Steam 11073075, normal/{az,rg,jn}/scr_*.bbs registerMove.
_AZ = {"AZcombo1": "236C", "AZcombo2": "6C 派生", "AZcombo3": "6C 终段",
       "VanishingAttack": "236D", "VanishingAttack_Tame": "236[D]",
       "BoostDashStart": "冲刺启动", "BoostDash": "冲刺追击"}
_MOVES = {
    22: {"Shinkyaku": "214C", "DustAttack": "214D", "ShotAtemi": "214B",
         "Baigaeshi": "236B", "Dunk": "623B", "Assault": "236A",
         "SuperPunch": "236236D", "Hikou": "214214D"},
    0: {"Shot": "236D", "AntiAirC": "623C", "AntiAirD": "623D",
        "Air_AntiAirC": "j.623C", "Air_AntiAirD": "j.623D",
        "AntiAir2nd": "236C 派生", "AntiAir3rdTate": "214D 终段",
        "AntiAir3rdYoko": "236C 终段", "Assault": "214A", "MidAssault": "214B",
        "Air_MidAssault": "j.214B", "AirAssault": "214C", "JumpAssault": "214D",
        "Assault2nd": "214D 派生", "MidAssault2nd": "214D 派生"},
    1: {"Shot": "236A", "Shot_D": "236D", "AirShot": "j.236A",
        "AirShot_D": "j.236D", "AntiAir_Fast": "623B", "AntiAir_Slow": "623C",
        "AntiAir_D": "623D", "Assault": "214B", "Assault_D": "214D",
        "AirAssault": "j.214C", "AirAssault_D": "j.214D", "RushAssault": "33C"},
}


def label(action, char=None):
    """Display name, with internal names as the fallback for unverified moves."""
    m = re.fullmatch(r"NmlAtk(AIR)?([1-9])([ABCD])", action, re.I)
    if m:
        return ("j." if m[1] else "") + ("" if m[1] and m[2] == "5" else m[2]) + m[3]
    if char in (None, 22) and action in _AZ:
        return _AZ[action]
    return _MOVES.get(char, {}).get(action, action)


def action_names(bot):
    path = bot / "actions.txt"
    if not os.path.lexists(path):
        return {}
    names = {}
    for line in worker._read(path, 16 << 20).decode("utf-8-sig", "replace").splitlines():
        key, _, action = line.partition("\t")
        if re.fullmatch(r"[a-fA-F0-9]{1,8}", key) and 0 < len(action) <= 64:
            names[int(key, 16)] = action
    return names


def action_name(names, code):
    return names.get(int(code)) or f"#{int(code):08x}"


def _runs(fr, combo):
    """Find damage windows without IM's usual 600 HP / 30F minimum.

    Prefer changes of the native hit counter over damage deltas. Respect
    counter resets, guards and loss of hitstun. A 1–2 tick interruption
    requires a continuous, nonzero counter to bridge it.
    """
    stun, block, hp = (fr["o"][key] for key in ("hitstun", "blockstun", "hp"))
    count = combo["o"]["hits"]
    valid = (stun > 0) & (block <= 0)
    ko = (hp[1:] <= 0) & (hp[:-1] > 0) & (block[1:] <= 0)
    valid[1:] |= ko
    begins = np.flatnonzero(valid & ~np.r_[False, valid[:-1]]).tolist()
    ends = np.flatnonzero(valid & ~np.r_[valid[1:], False]).tolist()
    resets = np.flatnonzero((count[1:] < count[:-1]) & valid[1:] & valid[:-1]) + 1
    rises = ((count[1:] > count[:-1]) |
             ((count[1:] == 0) & (count[:-1] == 0)
              & (stun[1:] > stun[:-1]) & (hp[1:] < hp[:-1])))
    events = (np.flatnonzero(rises & valid[1:]) + 1).tolist()
    groups = []
    for a, b in zip(begins, ends):
        if groups:
            prev = groups[-1][1]
            if (a - prev <= 3 and count[prev] > 0
                    and np.all(count[prev:a+1] >= count[prev])
                    and not np.any(block[prev:a] > 0)):
                groups[-1][1] = b
                continue
        groups.append([a, b])
    for a, b in groups:
        starts = [a, *resets[np.searchsorted(resets, a):np.searchsorted(resets, b+1)].tolist(), b+1]
        for first, stop in zip(starts, starts[1:]):
            # Do not invent an opener at the first row after a recording gap.
            if first == 0:
                continue
            if first > a and count[first] == 0 and hp[first] >= hp[first-1]:
                # A cleared hit counter without a hit is the end of the
                # previous combo. Some reactions outlast that clear.
                idx = bisect_right(events, first)
                if idx == len(events) or events[idx] >= stop:
                    continue
                first = events[idx]
            hits = events[bisect_right(events, first):bisect_left(events, stop)]
            # Some reactions begin one tick before hit 1 is registered.
            if hits and count[first] == 0 and count[hits[0]] == 1 and hits[0] == first+1:
                hits.pop(0)
            if hits:
                yield [first, *hits], stop


def _chains(fr, combo, names):
    # Index individual uses of a move. The same action can repeat without
    # changing the hash, but its animation clock restarts on a new use.
    action, age = fr["s"]["action"], fr["s"]["atime"]
    changed = (action[1:] != action[:-1]) | ((age[1:] < age[:-1]) & (age[1:] <= 1))
    starts = [0, *(np.flatnonzero(changed)+1).tolist()]
    hp = fr["o"]["hp"]
    for hits, stop in _runs(fr, combo):
        contacts = Counter(starts[bisect_right(starts, frame)-1] for frame in hits)
        if len(contacts) < 2:  # A single multi-hit attack is not a chain.
            continue
        # Only list actions at actual contacts. A button pressed after the
        # last hit cannot establish a combo extension.
        route = tuple((action_name(names, action[i]), n) for i, n in contacts.items())
        first = hits[0]
        before = first-1
        if (first > 1 and hp[first] == hp[before] < hp[first-2]
                and fr["o"]["hitstun"][before] <= 0 and fr["o"]["blockstun"][before] <= 0):
            before -= 1
        damage = int(hp[before]) - max(0, int(hp[first:stop].min()))
        if damage > 0:
            yield route, damage


def build(bot, log=print):
    """Aggregate the current bot without opening game, model weights or replay cache."""
    bot = worker._local(bot)
    worker._regular(bot / "frames.bin")
    if os.path.lexists(bot / "replays.txt"):
        worker._regular(bot / "replays.txt")
    names = action_names(bot)
    m = re.fullmatch(r"[0-9]+_([0-9]{1,2})(?:_v[0-9]+)?", bot.name)
    char = int(m[1]) if m else None
    seen, damage = Counter(), Counter()
    games = 0
    for games, row in enumerate(reader.segments(bot, with_combo=True), 1):
        _, _, fr, _, combo = row
        if games % 50 == 0:
            log(f"已读取 {games} 场训练录像")
        split = (fr["round"][1:] != fr["round"][:-1]) | (np.diff(fr["frame"].astype(int)) != 1)
        bounds = [0, *(np.flatnonzero(split)+1).tolist(), len(fr)]
        for a, b in zip(bounds, bounds[1:]):
            if b-a < 3:
                continue
            for key, dealt in _chains(fr[a:b], combo[a:b], names):
                seen[key] += 1
                damage[key] += dealt
    if not games:
        raise ValueError("未找到选手本人的 v8 训练录像。")
    routes = []
    for key, count in seen.most_common():
        labels = [label(name, char) + (f" ×{hits}" if hits > 1 else "") for name, hits in key]
        routes.append(dict(label=" > ".join(labels), actions=[name for name, _ in key],
                           hits=sum(hits for _, hits in key), count=count, damage=round(damage[key]/count)))
    return dict(games=games, count=sum(seen.values()), routes=routes)
