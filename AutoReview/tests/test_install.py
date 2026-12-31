"""Exercise the local install life cycle with synthetic PE headers, no real game or DLL."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install_im as im
import run_review as w
import scan


NT = 0x80


def image(dll=False, checksum=False, build=True):
    data = bytearray(1025)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, NT)
    data[NT:NT+4] = b"PE\0\0"
    struct.pack_into("<HHI", data, NT+4, 0x14c, 1, 0x6442636E if build else 0)
    struct.pack_into("<HHH", data, NT+20, 224, 0x102 | (0x2000 if dll else 0), 0x10b)
    struct.pack_into("<I", data, NT+40, 0x003A557A)
    struct.pack_into("<I", data, NT+80, 0x0160C000)
    data[-1] = 123
    if dll:
        data[512:519] = b"BBSCAN1"
        flag = "BBCF_IM_REVIEW_MANUAL".encode("utf-16le")
        data[640:640+len(flag)] = flag
    if checksum:
        struct.pack_into("<I", data, NT+88, scan.checksum(data, NT+88))
    return bytes(data)


class TestInstall(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.game = self.base / "游戏 路径"
        self.game.mkdir()
        self.exe = self.game / im.ORIGINAL
        self.dll = self.game / im.DLL
        self.copy = self.game / im.COPY
        self.manifest = self.game / im.MANIFEST
        self.source = self.base / im.DLL
        self.source.write_bytes(image(dll=True))
        self.stock = image()
        self.exe.write_bytes(self.stock)
        digest = patch.object(w, "EXE_SHA256", hashlib.sha256(self.stock).hexdigest())
        digest.start()
        self.addCleanup(digest.stop)

    def install(self):
        im.install(self.game, self.source)
        self.assertTrue(im.inspect_game(self.game)["installed"])

    def test_clean_install_repeat_uninstall(self):
        user_file = self.game / "BBCF_IM" / "ReplayAI" / "Bots" / "example" / "model.bin"
        user_file.parent.mkdir(parents=True)
        user_file.write_bytes(b"keep")
        stamp = self.exe.stat().st_mtime_ns
        self.assertEqual(im.inspect_game(self.game)["status"], "clean")
        self.install()
        self.assertEqual(im.game_exe(self.game), self.copy)
        self.assertEqual(self.dll.read_bytes(), self.source.read_bytes())
        alternate = self.copy.read_bytes()
        self.assertEqual([i for i in range(len(self.stock)) if alternate[i] != self.stock[i]], [NT+22])
        self.assertTrue(scan.compatible(alternate))
        receipt = json.loads(self.manifest.read_bytes())
        self.assertEqual(receipt["copy_sha256"], hashlib.sha256(alternate).hexdigest())
        self.install()
        self.source.write_bytes(image(dll=True) + b"other")
        with self.assertRaises(ValueError):
            im.install(self.game, self.source)
        im.uninstall(self.game)
        self.assertEqual(im.inspect_game(self.game)["status"], "clean")
        self.assertEqual(self.exe.stat().st_mtime_ns, stamp)
        self.assertEqual(self.exe.read_bytes(), self.stock)
        self.assertEqual(user_file.read_bytes(), b"keep")
        self.assertEqual(set(self.game.iterdir()), {self.exe, self.game / "BBCF_IM"})

    def test_nonzero_checksum_and_already_laa(self):
        original = image(checksum=True)
        self.exe.write_bytes(original)
        w.EXE_SHA256 = hashlib.sha256(original).hexdigest()
        self.install()
        flagged = self.copy.read_bytes()
        self.assertEqual(struct.unpack_from("<I", flagged, NT+88)[0], scan.checksum(flagged, NT+88))
        self.assertTrue(scan.compatible(flagged))
        im.uninstall(self.game)
        self.assertEqual(self.exe.read_bytes(), original)
        self.exe.write_bytes(flagged)
        self.install()
        self.assertEqual(im.game_exe(self.game), self.exe)
        self.assertFalse(self.copy.exists())
        self.copy.write_bytes(b"belongs to someone else")
        im.uninstall(self.game)
        self.assertEqual(self.exe.read_bytes(), flagged)
        self.assertEqual(self.copy.read_bytes(), b"belongs to someone else")

    def test_missing_wrong_build_and_modified_game(self):
        self.assertEqual(im.inspect_game(self.base / "missing")["status"], "invalid")
        for wrong in [image(build=False), self.stock + b"edited", b"unrecognized"]:
            self.exe.write_bytes(wrong)
            with patch.object(w, "EXE_SHA256", hashlib.sha256(wrong).hexdigest()
                              if wrong == image(build=False) else w.EXE_SHA256):
                self.assertEqual(im.inspect_game(self.game)["status"], "incompatible")
                with self.assertRaises(ValueError):
                    im.install(self.game, self.source)
                self.assertEqual(set(self.game.iterdir()), {self.exe})

    def test_malformed_or_other_dll(self):
        for other in [self.stock + b"BBSCAN1", image(dll=True).replace(b"BBSCAN1", b"UNKNOWN"),
                      image(dll=True)[:640],  # Earlier scanner without StudioRequested().
                      b"BBSCAN1", image(dll=True).replace(b"\x4c\x01", b"\x64\x86")]:
            self.source.write_bytes(other)
            with self.assertRaises(ValueError):
                im.install(self.game, self.source)
            self.assertEqual(set(self.game.iterdir()), {self.exe})

    def test_unmanaged_file_never_claimed(self):
        for path in [self.copy, self.dll, self.game / "DINPUT8.DLL", self.manifest]:
            with self.subTest(path=path):
                path.write_bytes(self.source.read_bytes())
                state = im.inspect_game(self.game)
                self.assertFalse(state["can_install"] or state["can_uninstall"])
                with self.assertRaises(ValueError):
                    im.install(self.game, self.source)
                with self.assertRaises(ValueError):
                    im.uninstall(self.game)
                self.assertEqual(path.read_bytes(), self.source.read_bytes())
                path.unlink()

    def test_modified_file_blocks_entire_uninstall(self):
        self.install()
        for path in [self.copy, self.dll, self.manifest]:
            with self.subTest(path=path):
                original = path.read_bytes()
                if path == self.manifest:
                    receipt = json.loads(original)
                    receipt["delete"] = "../other.txt"
                    path.write_bytes(im._encode(receipt))
                else:
                    path.write_bytes(original + b"changed")
                self.assertEqual(im.inspect_game(self.game)["status"], "modified")
                with self.assertRaises(ValueError):
                    im.game_exe(self.game)
                with self.assertRaises(ValueError):
                    im.uninstall(self.game)
                self.assertEqual(set(self.game.iterdir()), {self.exe, self.copy, self.dll, self.manifest})
                path.write_bytes(original)

    def test_game_update_prevents_launch_but_allows_cleanup(self):
        self.install()
        self.exe.write_bytes(b"Steam updated")
        self.assertTrue(im.inspect_game(self.game)["can_uninstall"])
        with self.assertRaises(ValueError):
            im.game_exe(self.game)
        im.uninstall(self.game)
        self.assertEqual(set(self.game.iterdir()), {self.exe})
        self.assertEqual(self.exe.read_bytes(), b"Steam updated")

    def test_partial_uninstall_retry(self):
        self.install()
        self.dll.unlink()
        state = im.inspect_game(self.game)
        self.assertTrue(state["can_uninstall"])
        self.assertFalse(state["installed"])
        im.uninstall(self.game)
        self.assertEqual(set(self.game.iterdir()), {self.exe})

    def test_racing_mod_during_publish_is_preserved(self):
        publish = w._publish

        def race(src, dest):
            if dest == self.dll:
                self.dll.write_bytes(b"another installer")
            publish(src, dest)

        with patch.object(w, "_publish", race), self.assertRaises(FileExistsError):
            im.install(self.game, self.source)
        self.assertEqual(self.dll.read_bytes(), b"another installer")
        self.assertEqual(set(self.game.iterdir()), {self.exe, self.dll})

    def test_symlink_rejected_even_for_matching_file(self):
        self.install()
        self.dll.unlink()
        try:
            self.dll.symlink_to(self.source)
        except OSError:
            self.skipTest("No symlink permission")
        with self.assertRaises(ValueError):
            im.uninstall(self.game)
        self.assertTrue(self.dll.is_symlink())
        self.assertTrue(self.copy.exists())
        self.assertEqual(self.source.read_bytes(), image(dll=True))


if __name__ == "__main__":
    unittest.main()
