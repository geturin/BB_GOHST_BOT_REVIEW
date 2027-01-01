"""Index a Ghost's own v8 recordings, independently of the runtime network.

An action is what the player object was doing, not necessarily the cause of
the hit (helpers, traps). The index records observations, never command
acceptance. No file path supplied by a browser is opened here.
"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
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
_MIRROR = (0, 3, 2, 1, 6, 5, 4, 9, 8, 7)
_VANISH = ("VanishingAttack", "VanishingAttack_Tame")
_DASH = ("BoostDashStart", "BoostDash")
_STATS = ("opportunities", "inputs", "moves", "hits", "dashes", "followups")


def label(action, char=None):
    """Display name, with internal names as the fallback for unverified moves."""
    m = re.fullmatch(r"NmlAtk(AIR)?([1-9])([ABCD])", action, re.I)
    if m:
        return ("j." if m[1] else "") + ("" if m[1] and m[2] == "5" else m[2]) + m[3]
    if char in (None, 22) and action in _AZ:
        return _AZ[action]
    return _MOVES.get(char, {}).get(action, action)


def action_names(bot):
    path = Path(bot) / "actions.txt"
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


def _direction(word, left):
    d = int(word) & 15
    return 0 if d > 9 else _MIRROR[d] if left else d


def _notation(word, left):
    return (str(_direction(word, left) or "?")
            + "".join(c for i, c in enumerate("ABCD") if int(word) & (16 << i)))


def motion_frames(ticks):
    """Return D press frames near a facing-relative 2,3,6. Evidence only.

    Look back up to 14 frames. Direction may complete from 3 frames before
    the button to 1 frame after. A held D is one press, never repeated.
    """
    prev, held = None, False
    down = diagonal = press = finish = -100
    out = []
    for frame, word, left in ticks:
        frame, word = int(frame), int(word)
        d = _direction(word, left)
        if prev is None or frame != prev + 1 or not d:
            down = diagonal = press = finish = -100
            held = False
        prev = frame
        if d == 2:
            down, diagonal = frame, -100
        elif d == 3 and frame - down <= 14:
            diagonal = frame
        elif d == 6 and diagonal > down and frame - down <= 14:
            finish = frame
        elif d not in (3, 5, 6):
            diagonal = down = -100
        if word & 128 and not held:
            press = frame
        held = bool(word & 128)
        if press >= 0 and -1 <= press - finish <= 3:
            out.append(press)
            press = -100
    return out


def _cached(folder, name):
    if not re.fullmatch(worker.NAME, name):
        return False
    roots = [folder.parent.parent]
    game = folder.parent.parent.parent.parent
    if game.name.casefold() == "bbcf_reframe":
        roots.append(game.parent / "BBCF_IM" / "ReplayAI")
    for ai in roots:
        try:
            if worker._regular(ai / "Cache" / name).stat().st_size == 65536:
                return True
        except (OSError, ValueError):
            pass
    return False


@dataclass
class _Run:
    first: int
    last: int
    hits: list
    checks: list = field(default_factory=list)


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
            yield _Run(first, stop-1, [first, *hits])


def _az_checks(fr, starts, moves, runs, stats):
    """Observe contiguous AZ cancel chains, including block and whiff.

    A 236C > 6C string contributes one opportunity. Input and action are
    independent observations. A follow-up must land in the *same* run as D.
    """
    if not any(m in ("AZcombo1", "AZcombo2") for m in moves):
        return
    # ReplaySim observes both BotRecorder and BotEval *after* a battle
    # tick. State i carries the word just consumed (table[i-1]), while
    # BotRuntime::nextInput and the report label decisions at i. _records
    # has already split each round at all discontinuities.
    words = fr["sin"][1:]
    inputs = motion_frames(zip(range(len(words)), words, fr["s"]["facing"][:-1]))
    hits = {h: run for run in runs for h in run.hits}
    hit_frames = sorted(hits)
    firsts = [r.first for r in runs]
    attempts = []
    for k, name in enumerate(moves):
        if name not in ("AZcombo1", "AZcombo2"):
            continue
        if k and moves[k-1] == "AZcombo1" and name == "AZcombo2":
            continue
        j = k + 1
        if name == "AZcombo1" and moves[j:j+1] == ["AZcombo2"]:
            j += 1
        start, turn = starts[k], starts[j]
        # An input at turn cannot have caused an action already seen at turn.
        signals = inputs[bisect_left(inputs, start):bisect_left(inputs, turn)]
        has_move = j < len(moves) and moves[j] in _VANISH
        while j < len(moves) and moves[j] in _VANISH:
            j += 1
        until = starts[j]
        landed = hit_frames[bisect_left(hit_frames, turn):bisect_left(hit_frames, until)]
        while has_move and j < len(moves) and moves[j] in _DASH:
            j += 1
        dash = bool(landed) and starts[j] > until
        follow = dash and hits[landed[0]].hits[-1] >= starts[j]
        for key, yes in zip(_STATS, (True, signals, has_move, landed, dash, follow)):
            stats[key] += int(bool(yes))
        blocked = np.any(np.diff(fr["o"]["blockstun"][max(0, turn-1):until]) > 0)
        if follow:
            note = "236D 命中，冲刺后续命中"
        elif dash:
            note = "236D 命中，冲刺后未见连击"
        elif landed:
            note = "236D 命中，未见冲刺"
        elif has_move:
            note = "236D 期间出现防御硬直" if blocked else "236D 动作未见命中"
        elif signals:
            note = "有 236D 输入迹象，未见对应动作"
        else:
            note = "未见 236D 输入或动作"
        # Attach to a touched combo. Do not merge two combos if D was a
        # reset. If nothing connected, preserve a separate zero-hit attempt.
        touched = hit_frames[bisect_left(hit_frames, start):bisect_left(hit_frames, until)]
        prev = bisect_right(firsts, start) - 1
        if touched:
            run = hits[touched[0]]
            if landed and hits[landed[0]] is not run:
                note += "（另一起手）"
        elif prev >= 0 and runs[prev].last >= start:
            run = runs[prev]
        else:
            run = _Run(start, starts[j]-1, [])
            attempts.append(run)
        press = signals[-1] if signals else None
        held = 0
        if press is not None:
            while press + held < len(words) and int(words[press+held]) & 128:
                held += 1
        run.checks.append(dict(start=start, stop=starts[j], press=press, held=held,
                               action=turn if has_move else None,
                               hit=landed[0] if landed else None, note=note))
    runs.extend(attempts)


def _context(fr, victim, pos):
    s, o = fr["s"][pos], fr["o"][pos]
    sx, ox = int(s["x"]), int(o["x"])
    # BBCF IM BotRuntime kWall, 1 pixel = 1000 game units.
    left = ox < sx or (ox == sx and bool(s["facing"]))
    wall = max(0, 1865000 - (-ox if left else ox)) // 1000
    return dict(height=int(o["y"]) // 1000, distance=abs(ox-sx) // 1000, wall=wall,
                heat=round(int(s["heat"]) / 100, 2), od=bool(s["odtime"] > 0),
                gauges=victim["o"][pos, 16:19].tolist(),
                self_gauges=victim["s"][pos, 16:19].tolist())


def _id(*values):
    return hashlib.sha256(repr(values).encode()).hexdigest()[:20]


def _slice(fr, combo, victim, names, char, src, offset, stats, target):
    # A fresh action time may restart a move under the same action hash.
    action, age = fr["s"]["action"], fr["s"]["atime"]
    changed = (action[1:] != action[:-1]) | ((age[1:] < age[:-1]) & (age[1:] <= 1))
    starts = [0, *(np.flatnonzero(changed)+1).tolist(), len(fr)]
    moves = [action_name(names, action[i]) for i in starts[:-1]]
    runs = list(_runs(fr, combo))
    if char in (None, 22):
        _az_checks(fr, starts, moves, runs, stats)
    rd, base = int(fr["round"][0]), int(fr["frame"][0])
    for run in sorted(runs, key=lambda r: r.first):
        first, last = run.first, run.last
        if target is not None and target != (rd, base + first):
            continue
        a = min([first] + [c["start"] for c in run.checks])
        b = max([last] + [c["stop"]-1 for c in run.checks])
        lower = bisect_right(starts, a)-1
        upper = bisect_right(starts, b)
        hit_steps = [bisect_right(starts, i)-1 for i in run.hits]
        contacts = defaultdict(list)
        for hit, i in zip(run.hits, hit_steps):
            contacts[i].append(hit)
        # Retain intermediate actions, including non-damaging cancels.
        path = [i for i in range(lower, upper)
                if i in contacts or not moves[i].startswith("CmnAct")]
        if not path:
            continue
        flags = int(fr["o"]["flags"][first]) if run.hits else 0
        hp = fr["o"]["hp"]
        before = max(0, first-1)
        if (first > 1 and run.hits and hp[first] == hp[before] < hp[first-2]
                and fr["o"]["hitstun"][before] <= 0 and fr["o"]["blockstun"][before] <= 0):
            before -= 1
        damage = max(0, int(hp[before]) - max(0, int(hp[first:last+1].min()))) if run.hits else 0
        route = tuple((moves[i], len(contacts[i])) for i in path)
        sample = dict(**src, id=_id(src["file"], offset+first, rd, base+first, route),
                      round=rd, frame=base+first, end=base+last, hits=len(run.hits), damage=damage,
                      actions=[moves[i] for i in path], hit_actions=[moves[i] for i in hit_steps],
                      ch=(flags >> 1) & 3 == 2, fc=bool(flags & 8),
                      az=" / ".join(c["note"] for c in run.checks),
                      **_context(fr, victim, max(0, first-1)))
        if target is not None:
            steps = []
            prior = None
            for i in range(lower, upper):
                for at in contacts[i] or [starts[i]]:
                    hit = bool(contacts[i])
                    steps.append(dict(frame=base+at, start=base+starts[i], action=moves[i],
                                      label=label(moves[i], char), hit=hit, air=bool(fr["o"]["y"][at] > 0),
                                      delta=at-prior if prior is not None else 0,
                                      count=int(combo["o"]["hits"][at]),
                                      time=int(combo["o"]["time"][at]),
                                      proration=int(combo["o"]["proration"][at]),
                                      **_context(fr, victim, max(0, at-1) if hit else at)))
                    prior = at
            checks = []
            for c in run.checks:
                checks.append({k: v + base if k in ("start", "stop", "press", "action", "hit")
                               and v is not None else v for k, v in c.items()})
            # Pair decisions with the actor's orientation before the input
            # takes effect. The last state has no next word in this segment.
            inputs = [dict(frame=base+t, self=_notation(fr["sin"][t+1], fr["s"]["facing"][t]),
                           opp=_notation(fr["oin"][t+1], fr["o"]["facing"][t]))
                      for t in range(max(0, starts[lower]-18), min(len(fr)-1, b+7))]
            sample.update(steps=steps, checks=checks, inputs=inputs)
        yield route, sample


def _records(bot, stats, log, only=None, target=None):
    bot = worker._local(bot)
    worker._regular(bot / "frames.bin")
    if os.path.lexists(bot / "replays.txt"):
        worker._regular(bot / "replays.txt")
    names = action_names(bot)
    m = re.fullmatch(r"[0-9]+_([0-9]{1,2})(?:_v[0-9]+)?", bot.name)
    char = int(m[1]) if m else None
    for game, row in enumerate(reader.segments(bot, with_side=True, with_combo=True, only=only), 1):
        name, opp, fr, _, combo, victim, side = row
        src = dict(file=name, opp=opp, side=side, cached=_cached(bot, name))
        stats["games"] += 1
        if game % 50 == 0:
            log(f"已读取 {game} 场训练录像")
        split = (fr["round"][1:] != fr["round"][:-1]) | (np.diff(fr["frame"].astype(int)) != 1)
        bounds = [0, *(np.flatnonzero(split)+1).tolist(), len(fr)]
        for a, b in zip(bounds, bounds[1:]):
            if b-a < 2:
                continue
            for key, item in _slice(fr[a:b], combo[a:b], victim[a:b], names, char,
                                    src, a, stats, target):
                yield char, key, item


def build(bot, log=print):
    """Return JSON-safe groups. Keep compact samples, decode details on demand."""
    groups, stats = {}, Counter()
    for char, key, sample in _records(bot, stats, log):
        if key not in groups:
            labels = [label(name, char) + (f" ×{hits}" if hits > 1 else "")
                      for name, hits in key]
            groups[key] = dict(id=_id(key), label=" > ".join(labels),
                               starter=label(key[0][0], char), samples=[])
        groups[key]["samples"].append(sample)
    if not stats["games"]:
        raise ValueError("未找到选手本人的 v8 训练录像。")
    routes = list(groups.values())
    for route in routes:
        samples = route["samples"]
        route.update(count=len(samples), games=len({s["file"] for s in samples}),
                     hits=max(s["hits"] for s in samples),
                     damage=round(sum(s["damage"] for s in samples) / len(samples)))
    routes.sort(key=lambda r: (-r["count"], -r["damage"], r["id"]))
    return dict(games=stats["games"], count=sum(r["count"] for r in routes),
                routes=routes, az={k: stats[k] for k in _STATS})


def lookup(bot, file, rd, frame):
    """Re-read a single replay by checked manifest ID, requiring a unique anchor."""
    rows = [sample for _, _, sample in _records(
        bot, Counter(), lambda _: None, only=file, target=(rd, frame))]
    if len(rows) != 1:
        raise ValueError("原录像或对应起手已变化，请重新读取连段库。")
    return rows[0]


def detail(bot, sample):
    row = lookup(bot, sample["file"], sample["round"], sample["frame"])
    if row["id"] != sample["id"]:
        raise ValueError("动作序列已变化，请重新读取连段库。")
    return row
