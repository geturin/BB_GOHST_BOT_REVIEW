"""Independent local Ghost import with small synthetic BAIS v8 data."""
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import coexist_models as move
import reader
import run_review as files
import studio


class ModelImport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name) / "游戏 文件"
        self.game.mkdir()
        self.runtime = self.game / "BBCF_ReFrame"
        bots = Path("BBCF_IM/ReplayAI/Bots")
        self.src = self.game / bots
        self.dst = self.runtime / bots

    def make(self, key="95312_0_v2", opponents=(1,) * 5):
        folder = self.src / key
        folder.mkdir(parents=True)
        player, char, *_ = key.split("_")
        names = [f"L{i:016x}.dat" for i in range(len(opponents))]
        (folder / "bot.ini").write_text(
            f"[Bot]\nName=test\nSteamId={player}\nCharacter={char}\nReplays={len(names)}\n", "utf8")
        (folder / "replays.txt").write_text("".join(name + "\n" for name in names), "ascii")
        (folder / "review-opponent.txt").write_text("1\n", "ascii")
        n = 10
        data = zlib.compress(bytes(reader._WIDTH * n))
        with (folder / "frames.bin").open("wb") as stream:
            for i, (name, opponent) in enumerate(zip(names, opponents)):
                stream.write(reader._HEADER.pack(reader._MAGIC, 8, i % 2, opponent,
                                                 n, len(data), name.encode(), 0))
                stream.write(data)
        # list_models checks segment headers and a nonempty model, as in Studio.
        (folder / "model.bin").write_bytes(struct.pack("<6I", 0x4E4E4242, 6, 80, 16, 256, 79))
        return folder

    def link(self, path, other):
        try:
            path.symlink_to(other, target_is_directory=other.is_dir())
        except OSError as exc:
            self.skipTest(str(exc))
        if not os.path.lexists(path):
            self.skipTest("symlink creation returned success without creating a link")

    def test_preview_without_install_then_copy_only_data(self):
        self.assertEqual(move.candidates(self.game, self.runtime), [])
        folder = self.make()
        self.make("95312_1", (1, 1, 3, 1, 1))
        self.make("95313_2", (1,) * 4)
        for name in ("custom.ini", "dates.tsv", "colours.tsv", "actions.txt", "list.txt",
                     "mech.bin", "routescore.bin", "routescore_7.bin", "stepedges.tsv",
                     "envelope.tsv", "pickscore.bin", "tunables.txt"):
            (folder / name).write_bytes(name.encode())
        for i, path in enumerate(sorted(folder.iterdir())):
            os.utime(path, (1672013000 + i, 1672013000 + i))
        wanted = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}
        for name in ("dinput8.dll", "setup.cmd", "plugin.ini", "settings.ini", "x.py",
                     "model_test.bin", "foo.exe", "routescore_8.bin", "extra.tsv"):
            (folder / name).write_bytes(b"ignored")
        (folder / "Trainer").mkdir()
        (folder / "Trainer/tool.exe").write_bytes(b"ignored")
        expected = studio.list_models(self.game)
        self.assertEqual([m["key"] for m in expected], [folder.name])
        self.assertEqual(move.candidates(self.game, self.runtime), expected)
        self.assertFalse(self.runtime.exists())
        self.runtime.mkdir()
        self.assertEqual(move.import_all(self.game, self.runtime), 1)
        self.assertEqual(studio.list_models(self.runtime), expected)
        copied = self.dst / folder.name
        self.assertEqual({p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                          for p in copied.iterdir()}, wanted)
        plan = files.Plan((2 << 58) | 95312, 0, 120, 95312, 42, "", 1, 1)
        self.assertEqual(len(files._training(copied, plan, b"not a replay")), 5)
        self.assertFalse((copied / "frames.bin").samefile(folder / "frames.bin"))
        (copied / "model.bin").write_bytes(b"local copy")
        self.assertEqual(move.candidates(self.game, self.runtime), [])
        self.assertEqual(move.import_all(self.game, self.runtime), 0)
        self.assertEqual((folder / "model.bin").read_bytes(), wanted["model.bin"][0])
        self.assertEqual((copied / "model.bin").read_bytes(), b"local copy")

    def test_case_insensitive_conflict_also_when_entry_is_file(self):
        a, b = self.make(), self.make("95312_1")
        self.dst.mkdir(parents=True)
        occupied = self.dst / a.name.upper()
        occupied.write_bytes(b"external file")
        self.assertEqual([m["key"] for m in move.candidates(self.game, self.runtime)], [b.name])
        self.assertEqual(move.import_all(self.game, self.runtime), 1)
        self.assertEqual(occupied.read_bytes(), b"external file")
        self.assertTrue((self.dst / b.name / "frames.bin").is_file())

    def test_links_and_reparse_ancestors_are_not_used(self):
        a, b = self.make(), self.make("95312_1")
        self.dst.mkdir(parents=True)
        self.link(a / "dates.tsv", b / "model.bin")
        self.link(self.dst / b.name, self.game / "missing")
        self.assertEqual(move.candidates(self.game, self.runtime), [])
        self.assertEqual(move.import_all(self.game, self.runtime), 0)
        self.assertEqual([p.name for p in self.dst.iterdir()], [b.name])

    def test_runtime_parent_is_not_traversed(self):
        self.make()
        self.runtime.mkdir()
        external = self.game / "other"
        external.mkdir()
        self.link(self.runtime / "BBCF_IM", external)
        self.assertEqual(move.candidates(self.game, self.runtime), [])
        with self.assertRaises(ValueError):
            move.import_all(self.game, self.runtime)
        self.assertEqual(list(external.iterdir()), [])

    def test_windows_reparse_attribute_on_regular_looking_files(self):
        folder = self.make()
        self.dst.mkdir(parents=True)
        sidecar = folder / "actions.txt"
        sidecar.write_text("action", "ascii")
        original = Path.lstat

        def attribute(path):
            info = original(path)
            if path == link:
                return SimpleNamespace(st_mode=info.st_mode,
                                       st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return info

        with patch.object(Path, "lstat", attribute):
            link = sidecar
            self.assertEqual(move.candidates(self.game, self.runtime), [])
            self.assertEqual(move.import_all(self.game, self.runtime), 0)
            link = self.dst.parent
            self.assertEqual(move.candidates(self.game, self.runtime), [])
            with self.assertRaises(ValueError):
                move.import_all(self.game, self.runtime)
        self.assertEqual(list(self.dst.iterdir()), [])

    def test_preflight_counts_every_model_before_creating_any_files(self):
        a = self.make()
        self.make("95312_1")
        self.runtime.mkdir()
        free = sum(p.stat().st_size for p in a.iterdir()) + 1
        with patch.object(move.shutil, "disk_usage", return_value=SimpleNamespace(free=free)):
            with self.assertRaisesRegex(ValueError, "空间"):
                move.import_all(self.game, self.runtime)
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_interrupted_copy_leaves_first_bot_complete_and_retryable(self):
        a, b = self.make("95312_0"), self.make("95312_1")
        self.runtime.mkdir()
        original = move._copy

        def interrupted(path, dest, info):
            original(path, dest, info)
            if path == b / "frames.bin":
                raise OSError("write stopped")

        with patch.object(move, "_copy", side_effect=interrupted), self.assertRaises(OSError):
            move.import_all(self.game, self.runtime)
        self.assertEqual(list(self.dst.iterdir()), [self.dst / a.name])
        self.assertFalse(list(self.runtime.glob(".ghost-*")))
        self.assertEqual(move.import_all(self.game, self.runtime), 1)
        self.assertEqual(studio.list_models(self.runtime), studio.list_models(self.game))

    def test_concurrent_create_never_overwrites_a_new_folder(self):
        folder = self.make()
        self.runtime.mkdir()
        original = move._copy
        new = self.dst / folder.name

        def competing(path, dest, info):
            original(path, dest, info)
            if path.name == "model.bin":
                new.mkdir()

        with patch.object(move, "_copy", side_effect=competing), self.assertRaises(ValueError):
            move.import_all(self.game, self.runtime)
        self.assertEqual(list(new.iterdir()), [])
        self.assertFalse(list(self.runtime.glob(".ghost-*")))

    def test_source_changes_while_copying(self):
        folder = self.make()
        self.runtime.mkdir()
        original = move._copy

        def changed(path, dest, info):
            original(path, dest, info)
            if path.name == "model.bin":
                path.write_bytes(b"a different model")

        with patch.object(move, "_copy", side_effect=changed), self.assertRaises(ValueError):
            move.import_all(self.game, self.runtime)
        self.assertFalse((self.dst / folder.name).exists())
        self.assertFalse(list(self.runtime.glob(".ghost-*")))


if __name__ == "__main__":
    unittest.main()
