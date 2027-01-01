"""Synthetic BAIS fixtures. No game or real replay files are used."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
import zlib

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import combo_library as lib
import reader


NAMES = ("CmnActStand", "AZcombo1", "AZcombo2", "VanishingAttack", "BoostDashStart",
         "BoostDash", "NmlAtk5A", "NmlAtkAIR2C", "NmlAtk5B", "NmlAtk2C")


def empty(n=80):
    fr = np.zeros(n, reader.frame_dt)
    fr["round"], fr["frame"] = 1, np.arange(100, 100+n)
    fr["sin"], fr["oin"] = 5, 21
    fr["s"]["facing"], fr["s"]["hp"], fr["o"]["hp"] = 1, 10000, 10000
    fr["o"]["x"], fr["s"]["x"] = -1800000, -1675000
    return fr, np.zeros(n, reader.combo_dt)


def hit(data, at, until, n=1, damage=200):
    fr, combo = data
    fr["o"]["hp"][at:] -= damage
    fr["o"]["hitstun"][at:until] = np.arange(until-at, 0, -1)
    combo["o"]["hits"][at:until] = n


def packed(rows):
    columns = rows.view(np.uint8).reshape(len(rows), -1).T
    return np.diff(columns, axis=1, prepend=np.zeros_like(columns[:, :1])).tobytes()


def key(i):
    return f"L{i:016x}.dat"


class ComboLibrary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.game = Path(tmp.name)
        self.bot = self.game/"BBCF_ReFrame"/"BBCF_IM"/"ReplayAI"/"Bots"/"1000001_22"
        self.bot.mkdir(parents=True)
        (self.bot / "actions.txt").write_text("".join(
            f"{i:08x}\t{a}\n" for i, a in enumerate(NAMES)))

    def add(self, data, i=1, mark=0):
        fr, combo = data
        body = packed(fr) + bytes(len(fr) * (49+84+96)) + packed(combo) + bytes(len(fr)*(80+96))
        z = zlib.compress(body)
        with (self.bot/"frames.bin").open("ab") as f:
            f.write(reader._HEADER.pack(reader._MAGIC, 8, 1, 0, len(fr), len(z), key(i).encode(), mark))
            f.write(z)
        with (self.bot/"replays.txt").open("a") as f:
            f.write(key(i)+"\n")

    def test_grouping_aliases_damage_and_read_only(self):
        for i in range(4):
            data = empty()
            data[0]["s"]["action"][3:18] = 1 if i else 6
            data[0]["s"]["action"][18:28] = 3 if i else 7
            hit(data, 8, 18)
            hit(data, 18, 22, 2, 200+20*i)
            self.add(data, i, mark=2 if i == 3 else 0)
        before = {p: p.read_bytes() for p in self.bot.iterdir()}
        result = lib.build(self.bot)
        self.assertEqual({p: p.read_bytes() for p in self.bot.iterdir()}, before)
        self.assertEqual(json.loads(json.dumps(result)), dict(games=3, count=3, routes=[
            dict(label="236C > 236D", actions=["AZcombo1","VanishingAttack"], hits=2, count=2, damage=430),
            dict(label="5A > j.2C", actions=["NmlAtk5A","NmlAtkAIR2C"], hits=2, count=1, damage=400)]))

    def test_no_whiffs_blocks_singles_or_multihit_move_alone(self):
        data = empty()
        fr = data[0]
        fr["s"]["action"][4:12] = 1
        fr["s"]["action"][12:18] = 3
        fr["o"]["blockstun"][10:16] = 7
        fr["s"]["action"][20:] = 6
        hit(data, 21, 30)
        hit(data, 35, 41)
        hit(data, 41, 48, 2)
        self.add(data)
        self.assertEqual(lib.build(self.bot), dict(games=1, count=0, routes=[]))

    def test_repeated_move_clock_and_delayed_counter(self):
        data = empty()
        fr, combo = data
        fr["s"]["action"] = 6
        fr["s"]["atime"] = np.arange(len(fr))
        fr["s"]["atime"][5:14] = 5
        fr["s"]["atime"][15:25] = np.arange(10)
        hit(data, 5, 13)
        combo["o"]["hits"][5] = 0
        hit(data, 13, 16, 2)
        hit(data, 16, 22, 3)
        hit(data, 22, 30, 1)
        self.add(data)
        row, = lib.build(self.bot)["routes"]
        self.assertEqual((row["label"], row["damage"], row["hits"]), ("5A ×2 > 5A", 600, 3))

    def test_only_hit_actions_no_post_hit_whiffs(self):
        data = empty()
        act = data[0]["s"]["action"]
        act[1:10], act[10:18], act[18:26] = 1, 2, 3
        act[26:35], act[35:50] = 5, 6
        hit(data, 5, 13)
        hit(data, 13, 20, 2)
        hit(data, 20, 45, 3)
        self.add(data)
        row, = lib.build(self.bot)["routes"]
        self.assertEqual(row["actions"], ["AZcombo1", "AZcombo2", "VanishingAttack"])
        self.assertEqual(row["label"], "236C > 6C 派生 > 236D")

    def test_never_link_across_round_gap_guard_or_count_reset(self):
        for i in range(4):
            data = empty()
            fr, combo = data
            fr["s"]["action"][5:15] = 6
            fr["s"]["action"][15:30] = 8
            hit(data, 10, 20)
            hit(data, 20, 28, 2)
            if i == 0:
                fr["frame"][15:] += 1
            if i == 1:
                fr["round"][15:] = 2
            if i == 2:
                fr["o"]["blockstun"][15] = 1
            if i == 3:
                combo["o"]["hits"][15:20] = 0
                combo["o"]["hits"][20:28] = 1
            self.add(data, i)
        self.assertEqual(lib.build(self.bot)["count"], 0)

    def test_fallback_and_legacy_reader_contract(self):
        data = empty()
        fr, combo = data
        fr["s"]["action"] = 42
        fr["s"]["action"][18:28] = 43
        hit(data, 8, 18)
        hit(data, 18, 31, 2)
        combo["o"]["hits"] = 0
        self.add(data)
        (self.bot/"actions.txt").unlink()
        self.assertEqual(len(next(reader.segments(self.bot))), 4)
        self.assertEqual(next(reader.segments(self.bot, with_side=True))[-1], 1)
        self.assertEqual(lib.build(self.bot)["routes"][0]["label"], "#0000002a > #0000002b")
        with (self.bot/"frames.bin").open("ab") as f:
            f.write(b"bad")
        with self.assertRaisesRegex(ValueError, "short header"):
            lib.build(self.bot)

    def test_character_move_names(self):
        self.assertEqual(lib.label("Shot", 0), "236D")
        self.assertEqual(lib.label("Shot", 1), "236A")
        self.assertEqual(lib.label("Shot", 8), "Shot")


if __name__ == "__main__":
    unittest.main()
