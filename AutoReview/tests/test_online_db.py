"""ReplayDB v2 with offline synthetic recordings, no network requests."""
import gzip
import io
import json
from pathlib import Path
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ghost_setup
import online_db as db
import raw_inputs
import run_review

PLAYER = str(0x0110000100000001)
OTHER = str(0x0110000100000002)


def sample(direction=5, tail=6, stylish=False):
    """300 frames, target Jin on P2 against Ragna on P1, no zero padding."""
    data = bytearray(raw_inputs.RLE)
    for offset, value in ((0x10, 1), (0x304, 1), (0x31c, 1), (0x234, 1),
                          (0x41c, 1), (0x488, 300), (0x840, 1)):
        struct.pack_into("<I", data, offset, value)
    struct.pack_into("<Q", data, 0x9c, int(OTHER))
    struct.pack_into("<Q", data, 0x166, int(PLAYER))
    data[0x3a8] = 2
    data[0x414] = 2 if stylish else 0
    struct.pack_into("<H", data, 12, -sum(struct.unpack_from("<456H", data, 8)) % 65535)
    data.extend(struct.pack("<6H", 5, 300, direction, 299, tail, 1) + bytes(40))
    raw = bytes(data)
    name = next(n for n in run_review._aliases(raw.ljust(65536, b"\0")) if not n.startswith("L"))
    row = dict(filename=name, netplay=1, p1_steamid64=OTHER, p2_steamid64=PLAYER,
               p1="对手", p2="测试玩家", p1_level=3, p2_level=5, datetime_="2026-12-02 23:59:59",
               winner=0, rounds="1:300", match_frames=300,
               p1_toon=0, p2_toon=1, p1_stylish=True, p2_stylish=False)
    return row, raw


def archive(entries):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, raw in entries:
            member = tarfile.TarInfo(name + ".gz")
            payload = gzip.compress(raw)
            member.size = len(payload)
            tar.addfile(member, io.BytesIO(payload))
    return out.getvalue()


class TestReplayDB(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "选手录像"
        self.player = dict(steamid64=PLAYER, name="测试玩家", games=99, wins=42, max_level=21)
        self.profile = dict(steamid64=PLAYER, replays=99)
        self.calls, self.pages, self.data = [], [], {}
        for target, kw in ((db, dict(_request=self.respond)), (db.time, dict(sleep=lambda n: None))):
            mock = patch.multiple(target, **kw)
            mock.start()
            self.addCleanup(mock.stop)

    def add(self, pairs):
        self.pages.append([row for row, raw in pairs])
        self.data.update((row["filename"], raw) for row, raw in pairs)

    def respond(self, route, **params):
        self.calls.append((route, params))
        if route == "directory":
            result = dict(offset=params["offset"], total=26, players=[self.player])
        elif route == "players/" + PLAYER:
            result = self.profile
        elif route == "replays":
            i = int(params.get("cursor", 0))
            result = dict(replays=self.pages[i], next_cursor=str(i+1) if i+1 < len(self.pages) else None)
        else:
            self.assertEqual(route, "bundle")
            return archive((name, self.data[name]) for name in params["files"].split(","))
        return json.dumps(result).encode()

    def test_directory_search_and_numeric_filter(self):
        result = db.players(1, " 测试 ", 0, 25, 25)
        self.assertEqual(result, dict(offset=25, total=26, players=[
            dict(id=PLAYER, name="测试玩家", games=99, wins=42, level=21, allowed=True)]))
        self.assertEqual(self.calls[0], ("directory", dict(sort="games", order="desc", offset=25,
                         limit=25, character=1, q="测试", opponent=0)))
        db.players(1, PLAYER, -1)
        self.assertNotIn("opponent", self.calls[-1][1])
        self.assertEqual(self.calls[-1][1]["steam"], PLAYER)
        db.players(0)
        self.assertNotIn("q", self.calls[-1][1])

    def test_real_corpus_contract_and_pagination(self):
        self.add([sample(2), sample(2, tail=9), sample(3), sample(4)])
        self.add([sample(5), sample(6), sample(7)])
        events = []
        self.assertEqual(db.download(self.dest, int(PLAYER), 1, 5, 0, events.append), 5)
        self.assertIn("跳过 1 场", events[-1])
        self.assertEqual(len(list(self.dest.iterdir())), 5)
        self.assertTrue(all(f.stat().st_size == 65536 for f in self.dest.iterdir()))
        result = ghost_setup.corpus(replays=self.dest, player=int(PLAYER), character=1)
        self.assertEqual(len(result.picks), 5)
        self.assertTrue(all(p.side == 1 and p.chars == (0, 1) for p in result.picks))
        pages = [params for route, params in self.calls if route == "replays"]
        self.assertEqual(pages, [dict(character=1, netplay=1, stylish=0, opponent_character=0,
                                      player=PLAYER, limit=5, **more) for more in ({}, {"cursor": "1"})])
        for route, params in self.calls:
            if route == "bundle":
                self.assertLessEqual(len(params["files"].split(",")), 5)

    def test_skip_mismatched_metadata_bad_replay_and_stylish(self):
        self.add([sample(1), sample(2), sample(3), sample(4), sample(5), sample(6, stylish=True),
                  sample(7), sample(8), sample(9)])
        rows = self.pages[0]
        rows[0]["p2_toon"] = 2
        rows[1]["p1_toon"] = 3
        rows[2]["p2_stylish"] = True
        rows[3]["p1_steamid64"] = PLAYER
        rows[4]["netplay"] = 0
        rows[6]["p1_steamid64"] = str(int(OTHER)+1)
        self.data[rows[7]["filename"]] = self.data[rows[8]["filename"]]
        self.assertEqual(db.download(self.dest, PLAYER, 1, 9, opponent=0), 1)
        self.assertEqual([p.name for p in self.dest.iterdir()], [rows[-1]["filename"]])
        requested = next(params["files"] for route, params in self.calls if route == "bundle")
        self.assertEqual(requested.split(","), [r["filename"] for r in rows[5:]])

    def test_permissions_are_checked_before_download(self):
        self.add([sample()])
        for record, key, flag in [(self.player, "playerAllowsBots", False), (self.profile, "allow_bots", 0),
                                  (self.pages[0][0], "p2_bot_opt_out", True),
                                  (self.pages[0][0], "allows_bots", None)]:
            with self.subTest(key=key), patch.dict(record, {key: flag}):
                with self.assertRaises(ValueError):
                    db.download(self.dest, PLAYER, 1)
                self.assertFalse(self.dest.exists())
        self.assertNotIn("bundle", [r for r, params in self.calls])

    def test_unsafe_or_wrong_contents_rejected_before_publish(self):
        row, raw = sample()
        self.add([(row, raw[:-1])])
        with self.assertRaises(ValueError):
            db.download(self.dest, PLAYER, 1)
        row["filename"] = "../not-a-replay.dat"
        with self.assertRaises(ValueError):
            db.download(self.dest, PLAYER, 1)
        self.assertEqual(list(self.dest.parent.iterdir()), [])

    def test_no_reuse_or_invalid_requests(self):
        self.dest.mkdir()
        with self.assertRaises(ValueError):
            db.download(self.dest, PLAYER, 1)
        for args in ((1, "x"), (36,), (1, "", 36), (1, "", 0, 51), (1, "", 0, 25, 10001)):
            with self.assertRaises(ValueError):
                db.players(*args)
        for args in ((PLAYER, 1, 0), (PLAYER, 1, 2001), ("invalid", 1), (PLAYER, True)):
            with self.assertRaises(ValueError):
                db.download(self.dest.parent / "new", *args)
        self.assertEqual(self.calls, [])

    def test_archive_limits_and_unrequested_members(self):
        row, raw = sample()
        name = row["filename"]
        for payload in (b"damaged", archive([]), archive([(name, bytes(65537))]),
                        archive([("../" + name, raw)]), archive([(name, raw)]*2)):
            with self.assertRaises(ValueError):
                db._bundle(payload, {name})

    def test_browse_filters_dates_outcome_opponent_and_offset(self):
        row, _ = sample()
        other_result = dict(row, winner=1)
        body = dict(count=59, count_capped=False, replays=[row, other_result], next_cursor="next")
        with patch.object(db, "_json", return_value=body) as query:
            result = db.replays(PLAYER, 1, 0, offset=20, limit=20, won=False,
                                from_date="2026-10-01", to_date="2026-12-02", opponent_query=OTHER)
            query.assert_called_once_with("replays", player=PLAYER, character=1, netplay=1, stylish=0,
                                          limit=20, offset=20, count=1, result="loss", opponent=OTHER,
                                          opponent_character=0, to="2026-12-02 23:59:59",
                                          **{"from": "2026-10-01"})
            self.assertEqual(result["total"], 59)
            self.assertTrue(result["more"])
            self.assertEqual(len(result["replays"]), 1)
            selected = result["replays"][0]
            self.assertEqual(selected["side"], 1)
            self.assertEqual(selected["p1_steamid64"], OTHER)
            self.assertEqual(selected["datetime"], row["datetime_"])
            self.assertEqual(selected["p2_level"], 5)
            body.update(count_capped=True)
            result = db.replays(PLAYER, 1, won=True, opponent_query="abcdefghijklM😀XYZ")
            self.assertEqual(query.call_args.kwargs["opponent_name"], "abcdefghijklM")
            self.assertEqual(query.call_args.kwargs["result"], "win")
            self.assertEqual([r["winner"] for r in result["replays"]], [1])
            self.assertIsNone(result["total"])
            self.assertTrue(result["more"])
            self.assertFalse(db.replays(PLAYER, 1, offset=10000)["more"])

    def test_browse_invalid_filters(self):
        for params in (dict(offset=10001), dict(limit=0), dict(won="win"), dict(opponent_query=PLAYER),
                       dict(opponent_query="a"), dict(from_date="2026-02-29"), dict(to_date="20261231"),
                       dict(from_date="2026-10-01", to_date="2026-01-01")):
            with self.assertRaises(ValueError):
                db.replays(PLAYER, 1, **params)
        self.assertEqual(self.calls, [])

    def test_selected_nonconsecutive_uploads_of_same_game_both_kept(self):
        self.add([sample(2), sample(4), sample(2, tail=9)])
        result = db.replays(PLAYER, 1)
        rows = result["replays"][::2]
        self.calls.clear()
        self.assertEqual(db.download_selected(self.dest, PLAYER, 1, rows, 0), 2)
        self.assertNotIn("replays", [r for r, _ in self.calls])
        self.assertEqual(self.calls[-1], ("bundle", dict(files=",".join(r["filename"] for r in rows))))
        self.assertEqual({p.name for p in self.dest.iterdir()}, {r["filename"] for r in rows})
        for row in rows:
            name = row["filename"]
            self.assertEqual((self.dest / name).read_bytes(), self.data[name].ljust(65536, b"\0"))

    def test_selected_mismatch_aborts_without_substitution_or_partial_output(self):
        self.add([sample(2), sample(3), sample(4)])
        first, second, third = db.replays(PLAYER, 1)["replays"]
        self.calls.clear()
        for changes in (dict(winner=1), dict(p1_stylish=False), dict(p2_toon=13),
                        dict(side=0), dict(netplay=0), dict(p2_stylish=True),
                        dict(p1_steamid64=str(int(OTHER)+1)), dict(allows_bots=False)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                db.download_selected(self.dest, PLAYER, 1, [first, dict(second, **changes)], 0)
            self.assertEqual(list(self.dest.parent.iterdir()), [])
        self.data[second["filename"]] = self.data[third["filename"]]
        with self.assertRaisesRegex(ValueError, "文件名"):
            db.download_selected(self.dest, PLAYER, 1, [first, second], 0)
        self.assertFalse(self.dest.exists())
        self.assertTrue(all(third["filename"] not in p["files"] for k, p in self.calls if k == "bundle"))

    def test_selected_count_limits_and_consent_rechecked(self):
        self.add([sample(3)])
        row = db.replays(PLAYER, 1)["replays"][0]
        self.calls.clear()
        for rows in ([], [row, row], [row] * 2001):
            with self.assertRaises(ValueError):
                db.download_selected(self.dest, PLAYER, 1, rows)
        self.assertEqual(self.calls, [])
        with patch.dict(self.profile, {"allow_bots": False}), self.assertRaises(ValueError):
            db.download_selected(self.dest, PLAYER, 1, [row])
        self.assertNotIn("bundle", [r for r, _ in self.calls])
        self.assertEqual(db.download_selected(self.dest, PLAYER, 1, [row]), 1)

    def test_match_key_trims_tail_and_ignores_high_input_bits(self):
        a, b, high, other = (raw_inputs.decode(sample(d, tail)[1])
                             for d, tail in [(5, 6), (5, 9), (0x105, 6), (3, 6)])
        self.assertNotEqual(a.input_id(), b.input_id())
        self.assertIsInstance(db.match_key(a), bytes)
        self.assertEqual(db.match_key(a), db.match_key(b))
        self.assertEqual(db.match_key(a), db.match_key(high))
        self.assertNotEqual(db.match_key(a), db.match_key(other))

    def test_minimum_and_exclusion_preflight_without_network(self):
        self.add([sample()])
        row = db.replays(PLAYER, 1)["replays"][0]
        self.calls.clear()
        for action, requested in [(db.download, 1), (db.download_selected, [row])]:
            with self.assertRaisesRegex(db.InsufficientMatches, "1 场.*2 场"):
                action(self.dest, PLAYER, 1, requested, minimum=2)
            for bad in [True, 0, 2001, -1]:
                with self.assertRaises(ValueError):
                    action(self.dest, PLAYER, 1, requested, minimum=bad)
            for invalid in [Path("sample.dat"), b"truncated", bytes(65536)]:
                with self.assertRaises(ValueError):
                    action(self.dest, PLAYER, 1, requested, exclude=invalid)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.calls, [])

    def test_batch_replaces_heldout_and_duplicates_across_pages(self):
        reserved = sample(2, tail=9)[1].ljust(65536, b"\0")
        self.add([sample(2), sample(3), sample(3, tail=7)])
        self.add([sample(4), sample(5), sample(6)])
        number = db.download(self.dest, PLAYER, 1, 3, minimum=3, exclude=reserved)
        self.assertEqual(number, 3)
        self.assertEqual({f.name for f in self.dest.iterdir()},
                         {self.pages[0][1]["filename"], self.pages[1][0]["filename"],
                          self.pages[1][1]["filename"]})
        self.assertEqual([len(p["files"].split(",")) for r, p in self.calls if r == "bundle"], [3, 2])

    def test_short_batch_publishes_nothing_until_minimum_met(self):
        reserved = sample(1, tail=8)[1].ljust(65536, b"\0")
        self.add([sample(1), sample(2), sample(2, tail=9), sample(3, stylish=True)])
        with self.assertRaises(db.InsufficientMatches) as problem:
            db.download(self.dest, PLAYER, 1, 4, minimum=2, exclude=reserved)
        err = problem.exception
        self.assertEqual((err.requested, err.minimum, err.usable), (4, 2, 1))
        self.assertEqual((err.duplicates, err.held_out, err.invalid), (1, 1, 1))
        self.assertEqual(list(self.dest.parent.iterdir()), [])
        self.assertEqual(db.download(self.dest, PLAYER, 1, 4, minimum=1, exclude=reserved), 1)

    def test_selected_minimum_excludes_heldout_and_duplicates_without_replacement(self):
        excluded = sample(1, tail=9)[1].ljust(65536, b"\0")
        self.add([sample(1), sample(2), sample(2, tail=8), sample(3), sample(4), sample(5),
                  sample(6), sample(7)])
        rows = db.replays(PLAYER, 1)["replays"][:-1]
        self.calls.clear()
        with self.assertRaises(db.InsufficientMatches) as problem:
            db.download_selected(self.dest, PLAYER, 1, rows, minimum=6, exclude=excluded)
        self.assertEqual(problem.exception.usable, 5)
        self.assertFalse(self.dest.exists())
        number = db.download_selected(self.dest, PLAYER, 1, rows, minimum=5, exclude=excluded)
        self.assertEqual(number, 7)
        self.assertEqual({f.name for f in self.dest.iterdir()}, {r["filename"] for r in rows})
        self.assertNotIn("replays", [r for r, _ in self.calls])
        self.assertTrue(all(self.pages[0][-1]["filename"] not in p["files"]
                            for r, p in self.calls if r == "bundle"))
        heldout = self.dest.parent / "review.dat"
        heldout.write_bytes(excluded)
        corpus = ghost_setup.corpus(replays=self.dest, player=int(PLAYER), character=1, exclude=heldout)
        self.assertEqual(len(corpus.picks), 5)


class TestNetwork(unittest.TestCase):
    def test_http_errors_do_not_fall_back_or_retry_denials(self):
        for code in (302, 401, 403, 429):
            with patch.object(db, "build_opener") as fake:
                request = fake.return_value.open
                request.side_effect = HTTPError(db.BASE, code, "stop", {}, None)
                with self.assertRaisesRegex(ValueError, str(code)):
                    db.players(2, "a&b")
                self.assertEqual(request.call_count, 1)
                url = request.call_args.args[0].full_url
                self.assertTrue(url.startswith(db.BASE + "directory?"))
                self.assertIn("q=a%26b", url)


if __name__ == "__main__":
    unittest.main()
