"""Offline fixture coverage. No game, user data, NumPy or network required."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture_review as c


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.data = c.read_report(c.DEFAULT_REPORT)
        self.data.update(demo=False, title="PERSONAL_NAME", bot="PERSONAL_NAME",
                         replay_id="PERSONAL_NAME", model_sha256="PERSONAL_NAME")
        self.key = self.data["points"][-1]["id"]
        self.output = self.base / "shots"

    def write_json(self):
        path = self.base / "report.json"
        path.write_text(json.dumps(self.data), encoding="utf-8")
        return path

    def html_with_clip(self):
        sub = self.base / "videos-context"
        sub.mkdir()
        video = sub / (self.key + ".mp4")
        video.write_bytes(b"opaque media; the tool must not decode this")
        self.data.update(videos=[self.key], context_videos={self.key: {"shift": 55}})
        html = self.base / "report.html"
        # Even a script before the JSON must never be run, or this test fails.
        html.write_text('<script>throw Error("untrusted")</script>'
                        '<script type="application/json" id="report">'
                        + json.dumps(self.data) + '</script><script>throw Error("not loaded")</script>',
                        encoding="utf-8")
        return html, video


class InputTests(Fixture):
    def test_prefer_video_index_and_anonymize(self):
        self.data.update(matchup="PERSONAL_NAME / Jin")
        self.data["points"][0]["reason"] = r"C:\Users\PERSONAL_NAME\Downloads"
        self.data["points"][1]["reason"] = "https://PERSONAL_NAME/"
        raw = self.write_json()
        html, video = self.html_with_clip()
        self.assertEqual(c.load_review(self.base)[0], html)
        self.assertEqual(c.load_review(raw)[0], raw)
        report, point, clip, verified = c.prepare(self.base)
        self.assertFalse(verified)
        self.assertNotIn("PERSONAL_NAME", json.dumps(report))
        self.assertEqual(point, self.key)
        self.assertEqual(clip, video.relative_to(self.base).as_posix())
        video.unlink()
        self.assertIsNone(c.prepare(html, self.key)[2])

    def test_export_precedence_and_receipts(self):
        raw = self.write_json()
        html, video = self.html_with_clip()
        def make_page(name):
            file = self.base / name
            file.write_bytes(html.read_bytes())
            return file
        make_page("partial-2.html")
        latest = make_page("partial-10.html")
        self.assertEqual(c.load_review(self.base)[0], latest)
        exported = make_page("with-video.html")
        self.assertEqual(c.load_review(self.base)[0], exported)
        short = self.base / "videos" / video.name
        short.parent.mkdir()
        short.write_bytes(b"old clip")
        digest = lambda x: hashlib.sha256(x.read_bytes()).hexdigest()
        timing = self.base / ("clip-time-" + self.key + ".json")
        timing.write_bytes(b"[40,20,30]")
        for version, prefix, file in [(1, "clip", short), (2, "clip-context", video)]:
            info = " " + digest(timing) if version == 2 else ""
            line = f"BBCLIP {version} {self.key} {digest(raw)} {digest(file)}{info}\n"
            stamp = self.base / f"{prefix}-{self.key}-{digest(file)[:16]}.txt"
            stamp.write_bytes(line.encode("ascii"))
        self.assertEqual(c.prepare(self.base)[2:], ("videos-context/"+video.name, True))
        timing.write_bytes(b"changed")
        self.assertEqual(c.prepare(self.base)[2:], ("videos/"+video.name, True))
        short.write_bytes(b"changed")
        self.assertEqual(c.prepare(self.base)[2:], (None, None))

    def test_legacy_json(self):
        self.data.pop("defense", None)
        self.data.pop("catalog", None)
        self.data.pop("videos", None)
        only = self.data["points"][0]
        self.data["points"] = [only]
        key = only.pop("id")
        report, chosen, video, _ = c.prepare(self.write_json())
        self.assertEqual(key, chosen)
        self.assertIsNone(video)
        self.assertEqual(report["catalog"], {})
        with self.assertRaises(ValueError):
            c.prepare(self.base, "R1-F98765")

    def test_reject_paths_and_ambiguous_html(self):
        self.assertEqual(c.find_clips(self.base, {}, ["../clips/bad"])[0], {})
        for path in ("https://invalid.example", r"\\server\share", "//network/folder"):
            with self.assertRaises(ValueError):
                c.local_path(path)
        file = self.base / "report.html"
        for source in ('<script>unsafe()</script>',
                       '<script id="report" type="application/json">{}</script>'*2):
            file.write_text(source, encoding="utf-8")
            with self.assertRaises(ValueError):
                c.read_report(file)

    def test_empty_report_and_no_side_loads(self):
        self.data.update(points=[], defense=None)
        _, key, video, _ = c.prepare(self.write_json())
        self.assertIsNone(key)
        self.assertIsNone(video)
        self.assertIn("'preview'==='preview'", c.studio_preview())


@unittest.skipUnless(importlib.util.find_spec("playwright") and shutil.which("chromium"),
                     "requires Python Playwright and Chromium on PATH")
class Browser(Fixture):
    def assert_pngs(self, result):
        saved = (self.output / "manifest.json").read_text(encoding="utf-8")
        self.assertEqual(result, json.loads(saved))
        self.assertNotIn(str(self.base), saved)
        self.assertNotIn("PERSONAL_NAME", saved)
        for shot in result["shots"]:
            header = (self.output / shot["file"]).read_bytes()[:24]
            self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", header[16:24]), (1920, 1080))
        self.assertEqual([r["source"] for r in result["shots"][:4]], ["preview"]*4)

    def test_demo_capture(self):
        result = c.capture(c.DEFAULT_REPORT, self.output)
        self.assert_pngs(result)
        self.assertTrue(result["demo"])
        self.assertEqual(len(result["shots"]), 8)
        self.assertEqual(result["shots"][-1]["source"], "demo")
        self.assertIsNone(result["video"])
        with self.assertRaises(ValueError):
            c.capture(c.DEFAULT_REPORT, self.output)

    def test_read_only_html_and_clip(self):
        html, video = self.html_with_clip()
        originals = {file: file.read_bytes() for file in (html,video)}
        result = c.capture(self.base, self.output, self.key)
        self.assert_pngs(result)
        self.assertEqual(result["video"], "videos-context/"+self.key+".mp4")
        self.assertEqual(result["shots"][4]["point"], self.key)
        self.assertEqual(result["shots"][5]["point"], self.key)
        self.assertEqual(result["shots"][6]["source"], "report")
        for file, before in originals.items():
            self.assertEqual(before, file.read_bytes())

    def test_json_only_no_search_or_video(self):
        self.data.pop("defense", None)
        self.data.pop("catalog", None)
        self.data["points"] = [self.data["points"][0]]
        point = self.data["points"][0]
        result = c.capture(self.write_json(), self.output)
        self.assert_pngs(result)
        self.assertEqual(len(result["shots"]), 7)
        self.assertEqual(result["shots"][-1]["frame"],
                         point["frame"] + point["runs"][point["representative"]]["first"])


if __name__ == "__main__":
    unittest.main()
