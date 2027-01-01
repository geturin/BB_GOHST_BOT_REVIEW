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
    return fr, np.zeros(n, reader.combo_dt), np.zeros(n, reader.victim_dt)


def hit(data, at, until, n=1, damage=200):
    fr, combo, _ = data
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
        fr, combo, victim = data
        body = packed(fr) + bytes(len(fr) * (49+84+96)) + packed(combo) + packed(victim) + bytes(len(fr)*96)
        z = zlib.compress(body)
        with (self.bot/"frames.bin").open("ab") as f:
            f.write(reader._HEADER.pack(reader._MAGIC, 8, 1, 0, len(fr), len(z), key(i).encode(), mark))
            f.write(z)
        with (self.bot/"replays.txt").open("a") as f:
            f.write(key(i)+"\n")

    def test_short_combo_repeat_and_coexist_cache(self):
        data = empty()
        fr, combo, victim = data
        fr["s"]["action"][7:20] = 6
        fr["s"]["action"][20:30] = 7
        fr["s"]["odtime"][9] = 20
        fr["o"]["flags"][10] = 4|8
        fr["o"]["y"][9] = 32000
        victim["o"][9, 16:19] = (0, 22, 9)
        victim["s"][9, 16:19] = (1000, 8, 123)
        hit(data, 10, 20)
        hit(data, 20, 30, 2)
        combo["o"]["proration"][20] = 73
        combo["o"]["time"][20] = 19
        for i in range(4):
            self.add(data, i, mark=2 if i == 1 else 0)
        root = self.game/"BBCF_IM"/"ReplayAI"/"Cache"
        root.mkdir(parents=True)
        (root/key(2)).write_bytes(bytes(65536))
        result = lib.build(self.bot)
        json.dumps(result)
        self.assertEqual((result["games"], result["count"], len(result["routes"])), (3, 3, 1))
        route = result["routes"][0]
        self.assertEqual((route["label"], route["damage"], route["hits"]), ("5A > j.2C", 400, 2))
        self.assertEqual([s["cached"] for s in route["samples"]], [False, True, False])
        sample = lib.detail(self.bot, route["samples"][1])
        self.assertEqual([s["frame"] for s in sample["steps"]], [110, 120])
        self.assertEqual((sample["steps"][1]["time"], sample["steps"][1]["proration"]), (19, 73))
        self.assertEqual(sample["gauges"], [0, 22, 9])
        self.assertEqual(sample["self_gauges"], [1000, 8, 123])
        self.assertEqual((sample["height"], sample["distance"], sample["wall"]), (32, 125, 65))
        self.assertTrue(sample["ch"] and sample["fc"] and sample["od"])
        self.assertEqual(sample["side"], 1)
        json.dumps(sample)
        saved = route["samples"][0]
        with self.assertRaises(ValueError):
            lib.detail(self.bot, {**saved, "id": "different"})
        with self.assertRaises(ValueError):
            lib.lookup(self.bot, "../something", 1, 110)

    def test_repeated_move_hitstop_delayed_count_and_combo_reset(self):
        data = empty()
        fr, combo, _ = data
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
        sample = lib.lookup(self.bot, key(1), 1, 105)
        self.assertEqual(sample["actions"], ["NmlAtk5A"] * 2)
        self.assertEqual(sample["hit_actions"], ["NmlAtk5A"] * 3)
        self.assertEqual(sample["damage"], 600)
        self.assertEqual(lib.lookup(self.bot, key(1), 1, 122)["damage"], 200)

    def test_gap_round_and_counter_absent(self):
        data = empty()
        fr, combo, _ = data
        fr["s"]["action"] = 6
        fr["s"]["action"][10:14] = 8
        hit(data, 4, 10)
        hit(data, 10, 17)
        hit(data, 20, 28)
        hit(data, 35, 42)
        hit(data, 50, 58)
        combo["o"]["hits"] = 0
        fr["frame"][23:] += 5
        fr["round"][39:] = 2
        self.add(data)
        x = lib.build(self.bot)
        self.assertEqual(x["count"], 4)
        self.assertEqual(lib.lookup(self.bot, key(1), 1, 104)["hits"], 2)
        self.assertEqual(lib.lookup(self.bot, key(1), 1, 120)["end"], 122)
        self.assertEqual(lib.lookup(self.bot, key(1), 1, 140)["end"], 143)
        self.assertEqual(lib.lookup(self.bot, key(1), 2, 155)["damage"], 200)

    def test_different_contact_counts_and_cleared_counter(self):
        data = empty()
        fr = data[0]
        fr["s"]["action"] = 6
        hit(data, 4, 10)
        hit(data, 10, 15, 2)
        fr["o"]["hitstun"][15:17] = 1  # reaction persists after the count clears
        hit(data, 25, 35)
        self.add(data)
        x = lib.build(self.bot)
        self.assertEqual(x["count"], 2)
        self.assertEqual([r["label"] for r in x["routes"]], ["5A ×2", "5A"])
        self.assertEqual([r["starter"] for r in x["routes"]], ["5A", "5A"])

    def test_az_cancel_signal_and_continuation(self):
        data = empty()
        fr, combo, _ = data
        act = fr["s"]["action"]
        act[4:12], act[12:21], act[21:31] = 1, 2, 3
        act[31], act[32:35], act[35:45] = 4, 5, 6
        fr["sin"][18:23] = [2, 1, 132, 132, 132]
        for j, (t, stop) in enumerate([(8, 15), (15, 24), (24, 38), (38, 44)], 1):
            hit(data, t, stop, j)
        self.add(data)
        self.add(data, 2, mark=3)
        x = lib.build(self.bot)
        self.assertEqual(x["az"], dict(opportunities=1, inputs=1, moves=1, hits=1, dashes=1, followups=1))
        sample = lib.detail(self.bot, x["routes"][0]["samples"][0])
        self.assertEqual(sample["checks"][0]["press"], 119)
        self.assertEqual(sample["checks"][0]["held"], 3)
        self.assertEqual(sample["checks"][0]["action"], 121)
        self.assertEqual(sample["checks"][0]["hit"], 124)
        self.assertEqual([s["frame"] for s in sample["steps"] if s["hit"]], [108, 115, 124, 138])
        self.assertEqual(next(s["self"] for s in sample["inputs"] if s["frame"] == 119), "6D")
        self.assertEqual(sample["hit_actions"], [NAMES[i] for i in (1, 2, 3, 6)])

    def test_input_frame_and_side_switch_are_aligned_to_decisions(self):
        data = empty()
        fr = data[0]
        fr["round"] = 2
        fr["s"]["action"][3:16] = 1
        fr["s"]["action"][16:24] = 3
        hit(data, 10, 18)
        hit(data, 18, 23, 2)
        # F115 sends 4D while facing left, F116 observes the move and new
        # facing. The post-tick slots at F116 hold the two F115 decisions.
        fr["sin"][14:17] = [2, 1, 132]
        fr["oin"][16] = 22
        fr["s"]["facing"][16:] = 0
        fr["o"]["facing"][16:] = 1
        fr["frame"][24:] += 2
        self.add(data)
        sample = lib.lookup(self.bot, key(1), 2, 110)
        event = sample["checks"][0]
        self.assertEqual((event["press"], event["action"], event["hit"]), (115, 116, 118))
        self.assertEqual(sample["inputs"][15], dict(frame=115, self="6D", opp="6A"))
        self.assertEqual(sample["inputs"][-1]["frame"], 122)  # no crossing the gap after F123

    def test_az_press_after_the_move_is_not_a_cancel_signal(self):
        data = empty()
        fr = data[0]
        fr["s"]["action"][4:12] = 1
        fr["s"]["action"][12:21] = 3
        fr["sin"][11:14] = [2, 1, 132]  # decision F112, move already visible
        self.add(data)
        event = lib.lookup(self.bot, key(1), 1, 104)["checks"][0]
        self.assertEqual(event["action"], 112)
        self.assertIsNone(event["press"])

    def test_az_whiffs_guard_and_non_cancel(self):
        data = empty()
        fr = data[0]
        act = fr["s"]["action"]
        act[1:10], act[10:19] = 1, 3
        fr["o"]["blockstun"][15:22] = 4
        act[25:34] = 1
        fr["sin"][30:33] = [2, 1, 132]
        act[38:43], act[45:52] = 1, 3   # interrupted, not a cancel
        act[54:61], act[61:68] = 1, 3
        self.add(data)
        x = lib.build(self.bot)
        self.assertEqual(x["count"], 4)
        self.assertEqual(x["az"], dict(opportunities=4, inputs=1, moves=2, hits=0, dashes=0, followups=0))
        self.assertIn("防御", lib.lookup(self.bot, key(1), 1, 101)["az"])
        self.assertIn("输入迹象", lib.lookup(self.bot, key(1), 1, 125)["az"])
        self.assertIn("未见命中", lib.lookup(self.bot, key(1), 1, 154)["az"])

    def test_reset_cannot_count_as_az_followup(self):
        data = empty()
        act = data[0]["s"]["action"]
        act[1:10], act[10:20], act[20:25], act[25:45] = 1, 3, 5, 6
        hit(data, 5, 15)
        hit(data, 15, 26, 2)
        hit(data, 28, 38)
        self.add(data)
        out = lib.build(self.bot)
        self.assertEqual((out["az"]["hits"], out["az"]["dashes"], out["az"]["followups"]), (1, 1, 0))
        self.assertEqual(out["count"], 2)

    def test_motion_mirror_gap_and_held_D(self):
        self.assertEqual(lib.motion_frames([(1, 2, 1), (2, 1, 1), (3, 132, 1), (4, 132, 1)]), [3])
        self.assertEqual(lib.motion_frames([(1, 2, 0), (2, 131, 0), (3, 6, 0)]), [2])
        self.assertFalse(lib.motion_frames([(1, 2, 0), (2, 3, 0), (5, 134, 0)]))
        self.assertFalse(lib.motion_frames([(1, 2, 0), (2, 1, 0), (3, 132, 0)]))
        self.assertEqual(lib.action_name({}, 5), "#00000005")
        self.assertEqual(lib.label("Shot", 0), "236D")
        self.assertEqual(lib.label("Shot", 1), "236A")
        self.assertEqual(lib.label("Shot", 8), "Shot")

    def test_missing_names_and_corruption(self):
        data = empty()
        data[0]["s"]["action"] = 42
        hit(data, 8, 18)
        self.add(data)
        (self.bot/"actions.txt").unlink()
        self.assertEqual(lib.build(self.bot)["routes"][0]["label"], "#0000002a")
        with (self.bot/"frames.bin").open("ab") as f:
            f.write(b"bad")
        with self.assertRaisesRegex(ValueError, "short header"):
            lib.build(self.bot)


if __name__ == "__main__":
    unittest.main()
