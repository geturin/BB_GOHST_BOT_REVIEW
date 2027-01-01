"""Script integrity, staged supplementary training and native worker receipts."""
from pathlib import Path
import hashlib
import os
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import demo
import route_training as rt


class RouteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.game = Path(temporary.name)
        self.ai = self.game / "BBCF_IM" / "ReplayAI"
        self.bot = self.ai / "Bots" / "123456_0"
        self.bot.mkdir(parents=True)
        self.stage = self.ai / ".temporary" / "789012_0"
        self.stage.mkdir(parents=True)
        self.base = self.bot / "model.bin"
        self.base.write_bytes(b"leave this model alone")

    def test_script_hashes(self):
        with patch.dict(rt._SCRIPTS, {"train": (b"abcdef", 6, hashlib.sha256(b"abcdef").hexdigest())}, clear=True):
            with self.assertRaisesRegex(ValueError, "脚本"):
                rt._extract(b"abcdXX", self.stage)
            path = rt._extract(b"xxxxabcdefxxxx", self.stage)["train"]
            self.assertEqual(path.read_bytes(), b"abcdef")

    def test_release_scripts(self):
        dll = ROOT.parent / "native" / "out" / "dinput8.dll"
        if not dll.is_file():
            self.skipTest("available when testing alongside the built DLL")
        sources = rt._extract(dll.read_bytes(), self.stage)
        self.assertEqual(set(sources), {"routes", "eval", "scorecard", "stepedges", "pickscore", "train"})
        for script in sources.values():
            compile(script.read_bytes(), script.name, "exec")

    def test_environment(self):
        trainer = self.ai / "TrainerCUDA124"
        (trainer / "python").mkdir(parents=True)
        (trainer / "python" / "python.exe").touch()
        (trainer / "installed.ini").write_text("[Trainer]\nBuild=gpu\nCheck=+cu124\n")
        with patch.dict(os.environ, {"SC_OUT": "wrong.txt", "CUDA_VISIBLE_DEVICES": "3,2", "SETS": "untrusted"}):
            python, device, env = rt._environment(self.ai, "auto", 1)
        self.assertEqual(python, trainer / "python" / "python.exe")
        self.assertEqual(device, "cuda124")
        self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "2")
        self.assertNotIn("SC_OUT", env)
        self.assertNotIn("SETS", env)

    def test_cache_from_coexist(self):
        replay = demo.example_bytes(17, chars=(0, 1))
        name = next(n for n in rt.w._aliases(replay) if n.startswith("L"))
        (self.ai / "Cache").mkdir()
        origin = self.ai / "Cache" / name
        origin.write_bytes(replay)
        runtime = self.game / "BBCF_ReFrame"
        staged = runtime / "BBCF_IM" / "ReplayAI" / "Cache" / name
        staged.parent.parent.mkdir(parents=True)
        rt._verify_cache(runtime, {name: (0, 0, 1)}, [name])
        self.assertEqual(staged.read_bytes(), replay)
        self.assertEqual(origin.read_bytes(), replay)
        with self.assertRaisesRegex(ValueError, "座位"):
            rt._verify_cache(runtime, {name: (1, 0, 1)}, [name])
        staged.write_bytes(b"other")
        with self.assertRaises(ValueError):
            rt._verify_cache(runtime, {name: (0, 0, 1)}, [name])
        self.assertEqual(staged.read_bytes(), b"other")

    def test_plan_and_receipt(self):
        plan = self.stage.parent / "plan.txt"
        filename = "L0123456789abcdef.dat"
        plan.write_text(f"eval 789012 0 5 1 240\nset rewind 1\n{filename} 1:15:defend 2:7:env:60\n")
        self.assertEqual(rt._jobs(plan, self.stage, {filename: None}), [filename])
        with self.assertRaisesRegex(ValueError, "窗口"):
            rt._jobs(plan, self.stage, {})
        proc = Mock(pid=21, returncode=0)
        proc.poll.return_value = 0

        def launch(exe, slot):
            rt.w._sidecar(plan, ".done").write_text("1 1 pid 15 end\n")
            return proc
        with patch.object(rt.w, "_start", launch):
            with self.assertRaisesRegex(ValueError, "结算"):
                rt._play(self.game / "BBCF.exe", plan, 1, time.monotonic() + 2)
        self.assertFalse(list(self.ai.parent.glob("replayai_worker_*.txt")))

    def test_output_validation(self):
        router = self.stage / "routescore.bin"
        fc = 2*93 + 93*64 + 64 + 64*64 + 64 + 64 + 1
        header = struct.pack("<4I", 0x43534B50, 2, 93, 64)
        weights = np.ones(fc, dtype="<f4")
        router.write_bytes(header + weights.tobytes())
        rt._validate_model(router)
        weights[-1] = np.nan
        router.write_bytes(header + weights.tobytes())
        with self.assertRaisesRegex(ValueError, "参数"):
            rt._validate_model(router)
        edges = self.stage / "stepedges.tsv"
        edges.write_text("# from\tto\tair\t...\n1ab\t2cd\t0\t1\t2\t3\t7\t0\t1\t-1\t-1\t3\t4\t5\n")
        self.assertEqual(rt._validate_edges(edges), 1)
        score = self.stage / "scorecard.txt"
        score.write_text("scorecard\t1\nmeta\twindows\t7\noverall\t70.5\n")
        self.assertEqual(rt._validate_score(score), 70.5)
        score.write_text("scorecard\t1\nmeta\twindows\t0\noverall\t70.5\n")
        with self.assertRaisesRegex(ValueError, "评分卡"):
            rt._validate_score(score)

    def test_worker_cleanup_and_backup(self):
        old = self.bot / "scorecard.txt"
        old.write_bytes(b"old")
        snapshot = rt._snapshot(self.bot)
        with self.assertRaisesRegex(ValueError, "interrupt"):
            with rt._mounted(self.stage, self.bot.parent):
                self.assertTrue((self.bot.parent / self.stage.name).is_dir())
                raise ValueError("interrupt")
        self.assertTrue(self.stage.is_dir())
        (self.stage / old.name).write_bytes(b"new")
        rt._publish(self.bot, self.stage, [old.name], snapshot)
        self.assertEqual(old.read_bytes(), b"new")
        backups = list((self.ai / "RouteBackups").glob("*/scorecard.txt"))
        self.assertEqual([p.read_bytes() for p in backups], [b"old"])
        with self.assertRaisesRegex(ValueError, "改变"):
            rt._publish(self.bot, self.stage, [old.name], snapshot)
        self.assertEqual(self.base.read_bytes(), b"leave this model alone")

    def test_publication_rolls_back_a_failed_batch(self):
        old = self.bot / "stepedges.tsv"
        old.write_bytes(b"old")
        (self.stage / old.name).write_bytes(b"new")
        (self.stage / "routescore.bin").write_bytes(b"new")
        with self.assertRaises(OSError):
            rt._publish(self.bot, self.stage, [old.name, "routescore.bin", "scorecard.txt"], rt._snapshot(self.bot))
        self.assertEqual(old.read_bytes(), b"old")
        self.assertFalse((self.bot / "routescore.bin").exists())
        self.assertEqual(self.base.read_bytes(), b"leave this model alone")


if __name__ == "__main__":
    unittest.main()
