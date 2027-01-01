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

    def test_edges_order_and_opponent(self):
        name = "L0123456789abcdef.dat"
        edge = self.stage.parent / "stepedges.txt"
        edge.write_text(f"eval 789012 0 1000 999 240\nset rewind 1\nenvaxis dx -150 10\n"
                        f"{name} 2:600:env:100 1:100:env:60 1:9:env:62\n")
        self.assertEqual(rt._jobs(edge, self.stage, {name:None}), [name])
        self.assertEqual(edge.read_text().splitlines()[-1], f"{name} 1:9:env:62 1:100:env:60 2:600:env:100")
        plan = self.stage.parent / "route_o.txt"
        plan.write_text(f"eval 789012 0 5 0 240\nopp 909090 1\n{name} 1:20:defend\n")
        self.assertEqual(rt._jobs(plan, self.stage, {name:None}, "909090 1"), [name])
        for invalid in (None,"909090 2","111111 1"):
            with self.assertRaises(ValueError):
                rt._jobs(plan, self.stage, {name:None}, invalid)

    def test_empty_measurement_receipt(self):
        plan = self.stage.parent / "stepedges.txt"
        proc = Mock(pid=331, returncode=0)
        proc.poll.return_value = 0
        def launch(exe, slot):
            rt.w._sidecar(plan, ".done").write_text("1 1 pid 331 end\n")
            rt.w._sidecar(plan, ".out.csv").write_text("job,file,window,kind\n0,a,0,env\n")
            return proc
        with patch.object(rt.w, "_start", launch):
            with self.assertRaisesRegex(ValueError, "衔接任务"):
                rt._play(self.game / "BBCF.exe", plan, 1, time.monotonic() + 2)

    def test_default_training_waits_for_im(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from types import SimpleNamespace
        gs = rt.gs
        data = gs.Corpus("demo", 123, 0, [gs.Pick("a.dat", 0, 1, (0, 1), b"")] * 5, b"excluded")
        lock = self.ai.parent / "review_train.lock"
        for fail in (True, False):
            output = StringIO()
            def finish(exe, folder, key, char, device, gpu_index, timeout, *, exclude):
                self.assertTrue(lock.exists())
                self.assertEqual((folder, key, char, device, gpu_index, exclude),
                                 (self.bot, 123456, 0, "cuda124", 2, b"excluded"))
                self.assertNotIn("GHOST_READY", output.getvalue())
                if fail:
                    raise ValueError("worker stopped")
            def start():
                return gs.build(self.game, data, run=True, device="cuda124", gpu_index=2)
            with redirect_stdout(output), patch.object(rt, "finish_locked", side_effect=finish), patch.multiple(
                    gs, os=SimpleNamespace(name="nt",path=os.path), _number=Mock(return_value=123456),
                    _preflight=Mock(return_value=(self.game/"BBCF.exe", self.ai, True)), _stage=Mock(return_value=self.bot),
                    trainer_path=Mock(return_value=self.bot), _spawn=Mock(), _wait=Mock(return_value=("done",100,5,123,0,500)), _validate=Mock(return_value="ok")):
                if fail:
                    with self.assertRaisesRegex(ValueError, "123456_0 已保留.*worker stopped"):
                        start()
                    self.assertNotIn("GHOST_READY", output.getvalue())
                else:
                    self.assertEqual(start(), self.bot.name)
                    self.assertEqual(output.getvalue().count("GHOST_READY 123456_0"), 1)
            self.assertFalse(lock.exists())
            self.assertEqual(self.base.read_bytes(), b"leave this model alone")
            (self.bot / "review-opponent.txt").unlink()

    def test_route_threshold_and_card_failure(self):
        scripts = {key:key for key in rt._SCRIPTS}
        for count in (99, 100):
            with self.subTest(count=count):
                played = []
                def script(command, cwd, env, end):
                    task = command[5]
                    if task=="train":
                        self.assertEqual(command[7:9], ["--holdout", "5"])
                        return 0,"DONE trained (processor)"
                    if task=="scorecard":
                        return 1, "exam failed"
                    if task=="routes":
                        self.assertEqual(env["MAX_HELD"], "100")
                        if command[6]=="train":
                            self.assertEqual([Path(n).stem for n in command[8:]], ["route_s","route_x1","route_x2"])
                    return 0,""
                def play(exe, plan, jobs, end):
                    played.append(plan.stem)
                    if plan.stem.startswith("route_"):
                        rt.w._sidecar(plan, ".picks.bin").write_bytes(bytes(4928))
                        rt.w._sidecar(plan, ".out.csv").write_bytes(b"output")
                with patch.multiple(rt, _script=script, _opponent=Mock(return_value=None),
                        _jobs=Mock(return_value=["a.dat"]), _verify_cache=Mock(), _play=play,
                        _validate_model=Mock(), _validate_edges=Mock(return_value=4)), patch.object(rt.gs,"_model"):
                    res, names = rt._pipeline(self.game/"BBCF.exe", self.bot, self.stage, scripts, dict.fromkeys(range(count)),
                                               Path("python"), "cpu", {}, time.monotonic()+20)
                self.assertEqual(played, (["route_s","route_x1","route_x2"] if count==100 else []) + ["stepedges"])
                self.assertEqual(res["routes"], 5 if count==100 else 0)
                self.assertEqual(res["edges"], 4)
                self.assertIn("exam failed", res["issue"])
                self.assertIn("stepedges.tsv", names)
                self.assertNotIn("scorecard.txt", names)
                self.assertEqual(set(names).intersection(rt._ROUTERS), set(rt._ROUTERS) if count==100 else set())


if __name__ == "__main__":
    unittest.main()
