"""Synthetic BBPROBE1 traces. No game, DLL, or Ghost model is needed."""
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adaptive
import defense as df
import scan
from scoring import State


FREE = State(10000, 10000, heat=5000, od=100000)
GUARD = replace(FREE, block=5, flags=adaptive.GUARD)
HURT = replace(FREE, hp=9500, hit=15, flags=adaptive.HIT, hits=1)


def inputs(n):
    # Different directions and alternating buttons expose seat and off-by-one errors.
    return np.array([[4 | (i % 2)*16, 6 | (i % 3)*32] for i in range(n)], dtype=np.uint16)


class Selection(unittest.TestCase):
    def test_contact_reload_release_and_recent_hit(self):
        rows = [FREE, GUARD, replace(GUARD, block=4), replace(GUARD, block=12),
                FREE, FREE, HURT, HURT]
        signals = list(df.signals(dict(enumerate(rows))))
        self.assertEqual([(f, label) for f, label, _, _ in signals],
                         [(1, '即将防御'), (3, '连续防御'), (4, '防御解除'), (6, '防守失误')])
        self.assertEqual(len({s[3] for s in signals}), 1)
        self.assertGreater(signals[-1][2], signals[0][2])
        # Health loss during block is chip. Unrelated later hits are neutral.
        rows = [FREE, HURT, FREE, GUARD, replace(GUARD, hp=9990)] + [FREE]*18 + [HURT]
        self.assertFalse(any(s[1]=='防守失误' for s in df.signals(dict(enumerate(rows)))))
        self.assertFalse(list(df.signals({1: FREE, 2: replace(HURT, hp=0)})))

    def test_budgets_round_balance_and_reserved_markers(self):
        states = {}
        for rd in (1, 2):
            trace = dict.fromkeys(range(1, 1901), FREE)
            for f in range(40, 1740, 100):
                trace.update(dict.fromkeys(range(f, f+9), GUARD))
            states[rd] = trace
        q = SimpleNamespace(rounds=[inputs(1900), inputs(1900)], chars=(0, 1))
        for level, limit, probes in [('off', 0, 0), ('light', 6, 6),
                                     ('standard', 16, 16), ('deep', 32, 48)]:
            with self.subTest(level=level):
                count, anchors = df.pick(states, q, 1, level)
                self.assertEqual(count, 68)
                self.assertEqual(len(anchors), limit)
                self.assertEqual(sum(a.rd==2 for a in anchors), limit//2)
                self.assertEqual(len({(a.rd, a.group) for a in anchors}), limit)
                for a in anchors:
                    self.assertEqual(a.kind, '防御解除')
                    self.assertEqual(len(a.tests), probes)
                    self.assertEqual(a.original, q.rounds[a.rd-1][a.start:a.start+120, 1].tolist())
                    self.assertEqual(len({bytes(row[2]) for row in a.rows()}), probes+1)
        trace = {i: GUARD if 40<=i<=49 else FREE for i in range(1, 200)}
        _, anchors = df.pick({1: trace}, q, 0, 'light', occupied=[(1, 38)])
        release = next(a for a in anchors if a.event==50)
        self.assertEqual(release.start, 37)
        self.assertNotIn(38, [a.start for a in anchors])

    def test_reject_crossup_gap_invalid_either_seat_and_short_tail(self):
        # One event, no release by the end of the trace.
        trace = {i: FREE if i<40 else GUARD for i in range(1, 170)}
        q = SimpleNamespace(rounds=[inputs(170)], chars=(0, 1))
        pick = lambda tr: df.pick({1: tr}, q, 0, 'light')[1]
        self.assertEqual(len(pick(trace)), 1)
        self.assertFalse(pick({**trace, 37: replace(FREE, face=1)}))
        self.assertFalse(pick({i:s for i,s in trace.items() if i!=31}))
        self.assertFalse(pick({i:s for i,s in trace.items() if i<=55}))
        for side in (0, 1):
            q.rounds[0] = inputs(170)
            q.rounds[0][45, side] = 0
            self.assertFalse(pick(trace))

    def test_batch_limit_counts_controls_and_preserves_order(self):
        anchors = [df.Anchor(1, f, f+12, '防御解除', 4, f, [5]*120,
                             [dict(words=[1]*120)]*48) for f in range(10, 42)]
        parts = list(df.batches(anchors))
        self.assertEqual(list(map(len, parts)), [10, 10, 10, 2])
        self.assertEqual([a for part in parts for a in part], anchors)
        p = SimpleNamespace(seat=-2, key=123, char=1, seed=17, length=120, name='L'+'a'*16+'.dat')
        rows = [row for a in parts[0] for row in a.rows()]
        plan = df.plan(p, rows).decode('ascii')
        self.assertIn('seatside 1\n', plan)
        self.assertEqual(plan.count(':dfprobe:'), 490)
        self.assertEqual([line[6:] for line in plan.splitlines() if line.startswith('probe ')],
                         [bytes(words).hex() for _, _, words in rows])
        for bad in ([], [rows[0]]*513, [rows[-1], rows[0]], [(1, 10, [0])]):
            with self.assertRaises(ValueError):
                df.plan(p, bad)


START, N, FIRST = 20, 72, 10


def pressure(until):
    return [GUARD if 6<=i<until else FREE for i in range(N+1)]


class Branches(unittest.TestCase):
    def fixture(self, alt, ref=None, side=0, first=FIRST):
        """Snapshot i precedes decision i and reads back decision i-1."""
        pair = inputs(START+N+1)
        original = pair[START:START+N, side].tolist()
        words = original[:first] + [7]*(N-first)
        test = dict(name='后跳尝试', command='7', offset=first-12, words=words)
        anchor = df.Anchor(1, START, START+12, '防御解除', 4, 1, original, [test])
        if ref is None:
            ref = pressure(36)

        def frames(states, keys):
            result = {}
            for i, s in enumerate(states):
                prev = keys[i-1] if i else int(pair[START-1, side])
                active = i<len(states)-1
                result[START+i] = scan.Tick(s, int(active), keys[i] if active else -1,
                                            prev | 0x100, prev, 10000)
            return result

        logs = [frames(ref, original), frames(alt, words)]
        return anchor, dict(enumerate(ref, START)), pair, side, logs

    def test_escape_and_report_inputs_on_each_side(self):
        for side in (0, 1):
            args = self.fixture(pressure(13), side=side)
            a, _, pair, _, _ = args
            summary, point = df.summarize(*args)
            self.assertEqual(summary['best'], 0)
            choice = summary['options'][0]
            self.assertEqual(choice['status'], 'better')
            self.assertEqual(choice['original']['guarded']-choice['result']['guarded'], 23)
            run = point['runs'][0]
            self.assertFalse(run['turn'])
            self.assertEqual((run['first'], run['swing']), (FIRST, 0))
            self.assertEqual(run['inputs'], [[a.original[i], a.tests[0]['words'][i],
                                               int(pair[START+i, 1-side])] for i in range(N)])

    def test_control_and_prefix_drift_invalidates_candidate(self):
        for seat in (0, 1):
            for group, i, changes in [
                    (0, N, dict(state=replace(FREE, x=5))),
                    (0, 0, dict(prev=5)), (1, 0, dict(used=5)),
                    (1, FIRST, dict(state=replace(GUARD, y=1))),
                    (1, FIRST, dict(barrier=9000)), (1, N, dict(barrier=None)),
                    (1, FIRST+1, dict(used=5)), (1, FIRST+1, dict(prev=5)),
                    (1, FIRST, dict(decision=5)), (1, N, dict(active=1))]:
                with self.subTest(side=seat, log=group, tick=i, changes=changes):
                    args = self.fixture(pressure(13), side=seat)
                    frames = args[-1][group]
                    frames[START+i] = replace(frames[START+i], **changes)
                    summary, point = df.summarize(*args)
                    self.assertIsNone(point)
                    self.assertEqual(summary['options'][0]['status'], 'invalid')
                    self.assertIsNone(summary['options'][0]['score'])

    def test_missing_branch_does_not_shift_next_candidate(self):
        args = self.fixture(pressure(13))
        a, _, _, _, logs = args
        a.tests.insert(0, dict(name='站防', command='4', offset=-2, words=[4]*N))
        logs.insert(1, {})
        summary, point = df.summarize(*args)
        self.assertEqual([m['status'] for m in summary['options']], ['invalid', 'better'])
        self.assertEqual(summary['best'], 1)
        self.assertEqual(point['runs'][0]['command'], '7')
        logs[0].pop(START+3)
        summary, point = df.summarize(*args)
        self.assertIsNone(point)
        self.assertEqual([m['status'] for m in summary['options']], ['invalid', 'invalid'])

    def test_costs_worse_and_no_change(self):
        for cost, label in [(dict(heat=0), '热量'), (dict(od=0), 'OD')]:
            alt = [replace(s, **cost) if i>=14 else s for i,s in enumerate(pressure(13))]
            summary, point = df.summarize(*self.fixture(alt))
            self.assertIsNone(point)
            self.assertEqual(summary['options'][0]['status'], 'trade')
            self.assertIn(label, summary['options'][0]['reason'])
        for alt, status in [(pressure(36), 'same'), (pressure(13)[:20]+[HURT]*(N-19), 'worse'),
                            (pressure(13)[:20]+[replace(HURT, hp=0)], 'worse')]:
            summary, point = df.summarize(*self.fixture(alt))
            self.assertIsNone(point)
            self.assertEqual(summary['options'][0]['status'], status)

    def test_pure_escape_threshold_and_uninterrupted_tail(self):
        for saved, clean, expected in [(11, 18, 'trade'), (12, 17, 'trade'), (12, 18, 'better')]:
            alt = pressure(36-saved-1)
            alt[-clean-1] = GUARD
            summary, point = df.summarize(*self.fixture(alt))
            self.assertEqual(summary['options'][0]['status'], expected)
            self.assertEqual(point is not None, expected=='better')

    def test_post_divergence_barrier_use_is_scored_and_disclosed(self):
        args = self.fixture(pressure(13))
        alt = args[-1][1]
        for i in range(FIRST+1, N+1):
            alt[START+i].barrier = 8000
        summary, point = df.summarize(*args)
        row = summary['options'][0]
        self.assertEqual(row['result']['barrier'], 20)
        self.assertIn('屏障', row['reason'])
        self.assertLess(point['runs'][0]['parts']['barrier'], 0)

    def test_real_counter_vs_late_hit_and_chip(self):
        for when, chip, turn in [(18, False, True), (56, False, False), (18, True, False)]:
            alt = pressure(13)
            for i in range(when, N+1):
                alt[i] = replace(FREE, enemy=9500)
            alt[when] = replace(alt[when], oblock=5, oflags=adaptive.GUARD) if chip else (
                replace(alt[when], ohit=12, ohits=1, oflags=adaptive.HIT))
            summary, point = df.summarize(*self.fixture(alt))
            self.assertEqual(summary['options'][0]['status'], 'better')
            self.assertEqual(point['runs'][0]['turn'], turn)
            self.assertEqual(point['runs'][0]['parts']['counter']>0, turn)

    def test_shared_earlier_hit_is_not_a_new_counter(self):
        ref, alt = pressure(36), pressure(13)
        for rows in (ref, alt):
            rows[9] = replace(GUARD, enemy=9800, ohit=10, ohits=1, oflags=adaptive.HIT)
            for i in range(10, N+1):
                rows[i] = replace(rows[i], enemy=9800)
        for i in range(18, N+1):
            alt[i] = replace(FREE, enemy=9400)
        _, point = df.summarize(*self.fixture(alt, ref))
        self.assertFalse(point['runs'][0]['turn'])

    def test_delayed_ko_is_not_a_clean_escape(self):
        ref = pressure(36)
        ref[-1] = replace(HURT, hp=0)
        alt = pressure(13)
        alt[-1] = HURT
        summary, point = df.summarize(*self.fixture(alt, ref))
        self.assertEqual(summary['options'][0]['status'], 'trade')
        self.assertIsNone(point)
        _, point = df.summarize(*self.fixture(pressure(13), ref))
        self.assertIsNotNone(point)


if __name__ == '__main__':
    unittest.main()
