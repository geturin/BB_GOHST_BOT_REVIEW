"""Offline viewer checks. Only browser tests need Python Playwright and Chromium on PATH."""
from pathlib import Path
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import raw_inputs
import viewer

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def fixture():
    """Synthetic .dat inputs and outcomes."""
    replay = raw_inputs.read(HERE / "sample.dat")

    def point(rd, start, value):
        seq = replay.rounds[rd - 1][start:start+120].tolist()
        if (rd, start) == (2, 683):
            # Known 5A -> 5B change for the P2 direction/button navigation test.
            seq[0] = seq[3] = [6, 0x15]
        inputs = [[b, b, a] for a, b in seq]  # P2 review, P1 fixed
        changed = [[b, b ^ 0x30 if k in (3, 9) else b, a] for k, (a, b) in enumerate(seq)]
        original = dict(taken=300, dealt=0, pressured=22, heat=50, ko='无',
                        first_hit=None, first_taken=10, od_spent=False)
        ghost = dict(taken=0, dealt=500, pressured=3, heat=25, ko='无',
                     first_hit=9, first_taken=None, od_spent=False)
        same = dict(seed=21, length=16, first=None, turn=False, score=0, swing=0,
                    original=original, ghost=original, inputs=inputs[:16])
        rep = dict(seed=42, length=len(seq), first=3, turn=True, score=value, swing=800,
                   original=original, ghost=ghost, inputs=changed)
        return dict(id=f'R{rd}-F{start}', round=rd, frame=start, score=value, kind='解压反击',
                    reason='少受 300 HP，输出变化 +500 HP，受控帧变化 −19。', improved=2,
                    attempts=3, median=800, representative=1, runs=[same, rep, dict(rep, seed=77)])

    return dict(demo=True, title='BB 录像复盘', replay_id='sample.dat', side=2,
                matchup='P1 × P2', bot='本地演示', rounds=[len(r) for r in replay.rounds],
                tested=10, rejected=1, points=[point(1, 700, 30), point(2, 683, 51.1),
                                              point(2, 695, 35), point(2, 2014, 39)])


class Portable(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.page_file = Path(folder.name) / '时间轴.html'
        self.report = fixture()

    def test_safe_embedding_and_exclusive_create(self):
        self.report['title'] = '</script><script>alert("x")</script><img src=""> &\u2028'
        viewer.render(self.report, self.page_file)
        html = self.page_file.read_text(encoding='utf-8')
        self.assertNotIn('<img', html)
        self.assertEqual(html.count('</script>'), 2)
        self.assertIn("connect-src 'none'", html)
        data = re.search(r'application/json">(.*?)</script>', html).group(1)
        self.assertEqual(json.loads(data), self.report)
        with self.assertRaises(FileExistsError):
            viewer.render(self.report, self.page_file)

    def test_inconsistent_data(self):
        run = self.report['points'][0]['runs'][1]
        for w in (0, 10, 16, 256, -1, True, 7.1):
            with self.subTest(word=w), self.assertRaises(ValueError):
                run['inputs'][0][2] = w
                viewer.render(self.report, self.page_file)
        run['inputs'][0][2] = 5
        run['first'] = 10
        with self.assertRaises(ValueError):
            viewer.render(self.report, self.page_file)
        run['first'] = 3
        run['length'] += 1
        with self.assertRaises(ValueError):
            viewer.render(self.report, self.page_file)
        self.assertFalse(self.page_file.exists())


@unittest.skipUnless(sync_playwright and shutil.which('chromium'), 'requires playwright and chromium')
class Browser(unittest.TestCase):
    def wait_for(self, p, condition):
        # Poll outside the page. The report's CSP disables string evaluation inside it.
        for _ in range(100):
            if p.evaluate(condition):
                return
            p.wait_for_timeout(35)
        self.fail(condition)

    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch(executable_path=shutil.which('chromium'), headless=True)
        cls.addClassCleanup(cls.browser.close)

    def load(self, report):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        page_file = self.tmp / '测试.html'
        viewer.render(report, page_file)
        p = self.browser.new_page(viewport=dict(width=1280, height=920))
        self.addCleanup(p.close)
        p.set_default_timeout(4000)
        problems = []
        p.on('pageerror', lambda err: problems.append(str(err)))
        p.on('request', lambda r: problems.append(r.url) if r.url.startswith(('https:', 'http:')) else None)
        self.addCleanup(self.assertEqual, problems, [])
        p.set_content(page_file.read_text(encoding='utf-8'))
        return p

    def test_navigation(self):
        p = self.load(fixture())
        self.assertTrue(p.is_visible('#demo'))
        self.assertEqual(p.locator('.round').count(), 3)
        self.assertEqual(p.locator('.marker').count(), 4)
        self.assertEqual(p.locator('.rail:empty').count(), 1)
        self.assertEqual(p.locator('.point .mono').all_inner_texts(),
                         ['R2 · F683', 'R2 · F2014', 'R2 · F695', 'R1 · F700'])
        self.assertEqual(p.inner_text('#frame'), 'F683')
        self.assertEqual(p.inner_text('#ownLabel'), 'P2 原始')
        self.assertEqual(p.inner_text('#oppLabel'), 'P1 对手')
        self.assertEqual(p.inner_text('#aNow'), '·5A')
        self.assertEqual(p.inner_text('#bNow'), '→6')
        self.assertEqual(p.input_value('#seed'), '1')
        self.assertIn('+800', p.inner_text('tr.emph'))
        self.assertIn('符合', p.inner_text('#turn'))
        p.click('#first')
        self.assertEqual(p.inner_text('#frame'), 'F686')
        self.assertEqual(p.inner_text('#gNow'), '·5B')
        p.click('#diffNext')
        self.assertEqual(p.inner_text('#frame'), 'F692')
        self.assertTrue(p.is_disabled('#diffNext'))
        p.click('#prev')
        p.keyboard.press('Shift+ArrowRight')
        self.assertEqual(p.inner_text('#frame'), 'F696')
        p.click('#reset')
        self.assertEqual(p.inner_text('#frame'), 'F683')
        p.select_option('#seed', '0')
        self.assertTrue(p.is_disabled('#first'))
        self.assertTrue(p.is_disabled('#diffNext'))
        self.assertTrue(p.is_hidden('#choose'))
        self.assertEqual(p.inner_text('#to'), 'F698')
        self.assertIn('未触发', p.inner_text('#turn'))
        p.locator('.marker').filter(has_text='03').click()
        self.assertEqual(p.inner_text('#frame'), 'F695')
        self.assertEqual(p.input_value('#seed'), '1')
        p.locator('.point').last.click()
        self.assertEqual(p.inner_text('#frame'), 'F700')
        p.locator('#position').focus()
        p.keyboard.press('End')
        self.assertTrue(p.is_disabled('#next'))
        self.assertEqual(p.inner_text('#frame'), 'F819')
        for width in (390, 1280):
            p.set_viewport_size(dict(width=width, height=844))
            self.wait_for(p, 'document.body.scrollWidth <= innerWidth')
            marks = p.locator('.round:nth-child(2) .marker')
            x, y = [marks.nth(i).bounding_box() for i in (0, 1)]
            self.assertGreaterEqual(abs(x['y'] - y['y']), x['height'])

    def test_empty_and_escaped(self):
        title = '</script><script>throw Error(1)</script>'
        p = self.load(dict(fixture(), title=title, points=[], demo=False))
        self.assertEqual(p.inner_text('#title'), title)
        self.assertTrue(p.is_visible('#empty'))
        self.assertTrue(p.is_hidden('#layout'))
        self.assertTrue(p.is_hidden('#demo'))
        self.assertEqual(p.locator('.marker').count(), 0)

    def test_example_all_markers_and_seeds(self):
        import demo
        report = demo.report()
        p = self.load(report)
        self.assertTrue(p.is_visible('#demo'))
        self.assertEqual(p.locator('.marker').count(), len(report['points']))
        for i, point in enumerate(report['points']):
            p.locator('.point').nth(i).click()
            self.assertEqual(p.inner_text('#frame'), 'F'+str(point['frame']))
            for j, run in enumerate(point['runs']):
                p.select_option('#seed', str(j))
                self.assertEqual(p.input_value('#seed'), str(j))
                self.assertEqual(p.inner_text('#length'), f"共同 {run['length']} 帧")
                self.assertEqual(p.inner_text('#turn'), '符合反击判据' if run['turn'] else '未触发反击判据')
                self.assertTrue(p.is_visible('#parts'))
                if run['first'] is not None:
                    p.click('#first')
                    self.assertEqual(p.inner_text('#frame'), 'F'+str(point['frame']+run['first']))
                    self.assertEqual(p.inner_text('#diffNow'), '不同')

    @unittest.skipUnless(shutil.which('ffmpeg'), 'requires ffmpeg')
    def test_local_clip_binding(self):
        p = self.load(fixture())
        path = self.tmp / 'R2-F683.mp4'
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i',
                        'color=c=black:s=128x72:r=60:d=2', '-c:v', 'libx264', str(path)], check=True)
        p.set_input_files('#file', str(path))
        self.wait_for(p, 'document.getElementById("clip").readyState >= 1')
        p.click('#diffNext')
        self.wait_for(p, 'Math.abs(document.getElementById("clip").currentTime - 0.05) < 0.001')
        p.locator('#clip').evaluate('v => v.currentTime=0.25')
        self.wait_for(p, 'document.getElementById("frame").textContent === "F698"')
        p.select_option('#seed', '0')
        self.assertTrue(p.is_hidden('#clip'))
        p.click('#rep')
        self.assertTrue(p.is_visible('#clip'))
        p.locator('.point').last.click()
        self.assertTrue(p.is_hidden('#clip'))
        p.locator('.point').first.click()
        self.assertTrue(p.is_visible('#clip'))
        p.click('#remove')
        self.assertTrue(p.is_hidden('#clip'))
        short = self.tmp / 'short.mp4'
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', str(path),
                        '-frames:v', '10', '-c:v', 'libx264', str(short)], check=True)
        p.set_input_files('#file', str(short))
        self.wait_for(p, 'document.getElementById("clipNote").textContent.includes("停用")')
        p.locator('#position').focus()
        p.keyboard.press('End')
        self.assertEqual(p.inner_text('#frame'), 'F802')
        self.assertEqual(p.locator('#clip').evaluate('v => v.currentTime'), 0)


if __name__ == '__main__':
    unittest.main()
