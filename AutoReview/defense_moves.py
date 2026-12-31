"""Deterministic, bounded technical-input probes for a single offline exchange.

The action names describe attempts. A successful branch does not by itself
prove an IB, a throw break, an invulnerable move or even command acceptance.
Motion notation is always facing right. Only the emitted fragment is mirrored;
a cross-up after the branch starts intentionally gets no future-facing oracle.

Evidence:
* BB IM v9.0.1 BotRuntime.cpp (input byte, MirrorDirection, Burst and CA)
  and docs/Research/TriggerTimingInvestigation.md (button age while held).
* Ragna AntiAirC, BBCF-Roll5/DP_LAB.md, and the grounded command fields
  in rikimtasu/BBCF_CPU@104aa5d data/dustloop/{rg,jn,tb,mu,mk,iz,hb,es,
  bl,az,nt,ph,rm}.json. Only uncharged single motions are listed below.
  Other characters still get universal attempts. Conditions such as stance,
  air state, barrier gauge and action permissions are left to the game.
"""
from operator import index
from itertools import groupby

from characters import CHARACTERS


_SPECIAL = {name: '623C' for name in
            ('Ragna', 'Jin', 'Tsubaki', 'Mu', 'Makoto', 'Izayoi', 'Hibiki', 'Es')}
_SPECIAL.update(Azrael='623B', Bullet='623B', Naoto='623D', Nine='214D', Lambda='22D')
_BUTTON = {'A': 0x10, 'B': 0x20, 'C': 0x40, 'D': 0x80}
_AB, _BC, _ALL = 0x30, 0x60, 0xF0
_MIRROR = (0, 3, 2, 1, 6, 5, 4, 9, 8, 7)


def _mirror(word):
    return (word & 0xf0) | _MIRROR[word & 15]


def _attempts(special, heat, od, kind):
    """Yield name, command, start relative to event, screen-right keys, tail.

    The order is shared by all budgets. Interleave different answers before
    searching adjacent timings so that a small budget still tests movement,
    guard and interruption. A state change at event was caused by an earlier
    input, so guard begins before contact. No reading future hit outcomes.
    """
    unlock = kind == '防御解除'
    # The final direction and attack button start together. Hold five frames
    # so a press started during blockstun can remain valid on release.
    def strike(key, at):
        word = int(key[0]) | _BUTTON[key[1]]
        return '抢招尝试', key, at, [word]*5, 1

    def motion(at, hold=5):
        directions = (2, 5, 2) if special == '22D' else tuple(map(int, special[:-1]))
        button = directions[-1] | _BUTTON[special[-1]]
        desc='升龙尝试' if special.startswith('623') else '特殊技尝试'
        return (desc if hold==5 else desc+' · 点按',
                special, at, [*directions[:-1]] + [button]*hold, 1)

    def dash(at):
        return '后撤尝试', '44', at, [4, 5, 4, 4], 1

    def jump(at):
        return '后跳尝试', '7', at, [7]*5+[4]*12, 1

    guard_at = -1 if unlock else -3
    yield '蹲防', '1', guard_at, [1], 1
    yield '站防', '4', guard_at, [4], 4
    yield '蹲防护罩', '1AB', guard_at, [1 | _AB]*18, 1
    yield jump(-1)
    yield strike('2A', -1 if unlock else -4)
    yield motion(-2 if unlock else -5) if special else dash(-2)

    if special:
        yield dash(-2)
    yield strike('5A', -1 if unlock else -4)
    yield '站防护罩', '4AB', guard_at, [4 | _AB]*18, 4
    yield '直防尝试', '5→1', -3, [5, 5, 1], 1
    yield '直防尝试', '5→4', -3, [5, 5, 4], 4
    yield '拆投尝试', '5BC', 0, [5 | _BC]*3, 1
    if heat >= 5000:
        # Counter Assault requires blockstun, so try just before a known
        # release or shortly after a projected contact. Engine decides.
        yield '防御反击尝试', '6AB', -3 if unlock else 2, [6 | _AB]*3, 1
    if od >= 100000:
        yield 'OD / Burst 尝试', '5ABCD', 0 if unlock else 3, [5 | _ALL]*4, 1
    yield '站防转蹲防', '4→1', -3, [4]*7, 1
    yield '蹲防转站防', '1→4', -3, [1]*7, 4
    yield '垂直跳尝试', '8', 0, [8]*5+[4]*12, 1
    yield '后跳护罩', '7→4AB', -2, [7]*5+[4 | _AB]*12, 1

    # Against incoming pressure also try re-guarding before the motion.
    # The wait is a test value, not a prediction of actual block duration.
    if special and not unlock:
        for delay in (8, 12, 16):
            for guard in (1, 4):
                yield (f'直防后出招尝试 · {delay:+d}F', f'5→{guard}→{special}', -3,
                       [5, 5]+[guard]*(delay+1)+motion(delay)[3], 1)
    if special:
        # Sweep C/B/D press times from -5 through +4, including on-frame.
        for shift in (0, -1, 1, -2, 2, -3, -4, -5, 3, 4):
            yield motion(shift-2)
        yield motion(-2, hold=1)
    # Delay and advance generic actions as well. A duplicate input (e.g. a
    # direction already held) consumes no slot. Digits such as 44 use a
    # neutral between presses so that a second edge can be registered.
    for shift in (0, 1, -2, 2, -3, -4, -5, 3, 4):
        yield strike('2A', shift)
        yield strike('5A', shift)
        yield jump(shift)
        yield dash(shift)
        yield '拆投尝试', '5BC', shift, [5 | _BC]*3, 1
    # Extra choices when a very early anchor lacks enough pre-roll.
    for delay in (5, 7, 9, 11, 13, 15):
        yield strike('2A', delay)
        yield strike('5A', delay)
        yield jump(delay)
        yield dash(delay)
        if special:
            yield motion(delay)


def sequence(words, left):
    """Right-facing notation with the exact duration of each planned press."""
    return [[_mirror(word) if left else word, sum(1 for _ in run)]
            for word, run in groupby(words)]


def generate(char: int, left: bool, heat: int, od: int, original: list[int],
             event: int, kind: str, limit: int) -> list[dict]:
    """Return at most limit unique full input strings; original is immutable.

    Event is an offset into the input window. Each returned offset identifies
    the beginning of the entire attempt, including any button-release frame.
    The actual first changed input may be later. Heat and OD use raw units.
    """
    base = [index(w) for w in original]
    if not 0 <= char < len(CHARACTERS) or left not in (0, 1):
        raise ValueError('角色或朝向无效')
    if not 0 <= event < len(base) or not 0 <= limit <= 48:
        raise ValueError('防守事件或试招上限无效')
    if any(not 0 < w <= 255 or not 1 <= (w & 15) <= 9 for w in base):
        raise ValueError('原录像输入无效')
    seen = {bytes(base)}
    out = []
    for name, command, shift, keys, tail in _attempts(_SPECIAL.get(CHARACTERS[char]), heat, od, kind):
        if len(out) >= limit:
            break
        # On a very early event, keep the whole motion intact by starting at
        # the first available input. The emitted offset always reflects that.
        start = max(0, event+shift)
        if start+len(keys) > len(base):
            continue
        if left:
            keys = [_mirror(w) for w in keys]
            tail = _mirror(tail)
        # Barrier is often held on the preceding frame. Release before
        # testing an A/B press or a chord, keeping the existing direction.
        if start:
            prev = base[start-1]
            if (prev & keys[0] & 0xf0) or (command == '44' and prev & 15 == keys[0]):
                start -= 1
                keys = [5 if command == '44' else prev & 15] + keys
        words = base[:start] + keys + [tail]*(len(base)-start-len(keys))
        identity = bytes(words)
        if identity in seen:
            continue
        seen.add(identity)
        out.append(dict(name=name, command=command, offset=start-event, words=words))
    return out
