"""Exercise the local video picker using synthetic reports and a stub game."""
from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
import math
from pathlib import Path
import queue
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import render
import studio

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def synthetic():
    def point(i, rd, frame, phase, score):
        probe = phase == '试招'
        combo = phase == '连段'
        run = dict(length=120, original_length=120, command='623C' if probe else '', first=1)
        return dict(id=f'R{rd}-F{frame}', round=rd, frame=frame, phase=phase, score=score,
                    defense=probe, combo=combo, route=combo, representative=0, runs=[run],
                    kind='抗压 · 升龙尝试' if probe else '连段增伤' if combo else '解压反击')

    rows = [point(1, 2, 1482, '试招', 97.4), point(2, 2, 1488, '试招', 97.4),
            point(3, 1, 1569, '立回', 91), point(4, 1, 1593, '试招', 80),
            point(5, 1, 1608, '试招', 70)]
    rows.extend(point(i, 1, 40*i, '压制', 64-i) for i in range(6, 32))
    rows.append(point(32, 1, 531, '连段', 30.2))
    rows.extend(point(i, 1, 40*i, '防守', 48-i) for i in range(33, 36))
    return dict(demo=False, side=1, replay_id='0123abcd0123abcd', matchup='Ragna / Jin',
                bot='Player A vs Jin [Review]', settings=dict(adaptive=True), points=rows)


@unittest.skipUnless(sync_playwright and shutil.which('chromium'), 'requires Playwright and Chromium')
class Studio14(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch(executable_path=shutil.which('chromium'))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.p = self.browser.new_page(viewport=dict(width=1400, height=904))
        self.addCleanup(self.p.close)
        self.p.set_default_timeout(3500)
        errors = []
        self.p.on('pageerror', lambda error: errors.append(str(error)))
        self.addCleanup(self.assertEqual, errors, [])

    def layout(self):
        for width in (320, 390, 762, 830, 1024, 1440):
            self.p.set_viewport_size(dict(width=width, height=900))
            self.assertLessEqual(self.p.evaluate('document.body.scrollWidth'), width)

    def test_scopes(self):
        p = self.p
        p.set_content(studio.studio_html('preview'))
        p.evaluate('() => { call=(op,payload)=>window.last=[op,payload] }')
        self.assertTrue(p.is_visible('[data-scope=unique][aria-pressed=true]'))
        self.assertIn('1 秒', p.inner_text('#vnote'))
        self.assertIn('恢复原录像输入', p.inner_text('#vnote'))
        self.assertIn('评分不变', p.inner_text('#vnote'))
        self.assertIn('RE:FRAME 0.1.1', p.inner_text('footer'))
        self.assertIn('报告所在盘', p.inner_text('#hint'))
        self.layout()
        for key in ['unique', 'all', 'smart']:
            p.click('[data-scope='+key+']')
            explanation=p.inner_text('#scopeNote')
            self.assertIn('只启动一次游戏', explanation)
            self.assertIn('编码并校验 MP4', explanation)
            self.assertIn('自动删除', explanation)
            self.assertIn('失败时保留', explanation)
            self.assertNotIn('分批', explanation)
            p.click('#go')
            self.assertEqual(p.evaluate('last[1].scope'), key)
        p.click('#video')
        self.assertFalse(p.is_visible('#scopeRow'))
        p.click('#go')
        self.assertFalse(p.evaluate('last[1].video'))
        p.click('#video')
        p.evaluate('data.job.running=true;paint()')
        self.assertEqual(p.locator('[data-scope]:disabled').count(), 3)

    def test_rerecord_only_known_legacy_clips(self):
        p = self.p
        p.set_content(studio.studio_html('preview'))
        p.evaluate("""() => {
            call=(op,payload)=>window.last=[op,payload];
            data.history[0].video=4;
            data.history[0].count=5;
            data.check.outdated=true;
            goTab('history');
            openClips({key:'demo',recommended:['R1-F1','R1-F2','R1-F5'],
                items:[true,false,undefined,false,false].map((context,i)=>({
                    id:'R1-F'+(i+1),rank:i+1,score:91,group:'试招',phase:'防守',
                    kind:'抗压 · 升龙尝试',video:i<4,context,bytes:(i===3?2:1)*2**30
                }))})
        }""")
        self.assertIn('1.4 或更早', p.inner_text('#noticeUpdate'))
        self.assertIn('回合边界', p.inner_text('#clipContext'))
        self.assertIn('2 处旧短片', p.inner_text('#clipLegacyHint'))
        self.assertTrue(p.is_disabled('input[value="R1-F1"]'))
        self.assertTrue(p.is_disabled('input[value="R1-F3"]'))
        self.assertEqual(p.locator('#clipRows input:disabled').count(), 2)
        self.layout()
        p.click('#clipRedo')
        self.assertTrue(p.is_disabled('#clipRecord'))
        p.evaluate('data.check.outdated=false;paint()')
        self.assertIn('2 处重录', p.inner_text('#clipBalance'))
        self.assertIn('只启动一次游戏', p.inner_text('#clipWorkflow'))
        self.assertIn('峰值', p.inner_text('#clipEstimate'))
        self.assertIn('2.2 GiB', p.inner_text('#clipEstimate'))
        self.assertIn('128 MiB', p.inner_text('#clipEstimate'))
        self.assertIn('报告所在盘', p.inner_text('#clipEstimate'))
        p.click('#clipRecord')
        self.assertEqual(p.evaluate('last'), ['record', {'key':'demo', 'ids':['R1-F2', 'R1-F4']}])
        for button in ('clipAll', 'clipSmart', 'clipUnique'):
            p.click('#'+button)
            self.assertEqual(p.inner_text('#clipCount'), '1')
            self.assertIn('1.2 GiB', p.inner_text('#clipEstimate'))
            self.assertTrue(p.is_checked('input[value="R1-F5"]'))
        p.check('input[value="R1-F4"]')
        self.assertIn('2.2 GiB', p.inner_text('#clipEstimate'))
        p.click('#clipRecord')
        self.assertEqual(p.evaluate('last[1].ids'), ['R1-F4', 'R1-F5'])
        p.click('#clipClear')
        p.select_option('#clipState', 'short')
        self.assertEqual(p.locator('.clipRow').count(), 2)
        p.click('#clipFilterAdd')
        self.assertEqual(p.inner_text('#clipCount'), '2')

    def serve(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        game = root/'game'
        game.mkdir()
        out = root/'review-20250102-170000-000000'
        out.mkdir()
        report = synthetic()
        snapshot = json.dumps(report).encode()
        (out/'report.json').write_bytes(snapshot)
        (out/'report.html').write_text('old')
        (out/'with-video.html').write_text('old complete')
        (out/'videos').mkdir()
        for i in (0, 1, 31):
            path = out/'videos'/(report['points'][i]['id']+'.mp4')
            path.write_bytes(b'synthetic test')
            render._stamp(snapshot, path, create=True)
        old = root/'review-20250101-170000-000000'
        old.mkdir()
        (old/'report.json').write_bytes(snapshot)
        session = queue.Queue()
        stack.enter_context(patch.multiple(studio, STORE=root, NATIVE=False, DLL=root/'stub.dll'))
        stack.enter_context(patch.object(studio.webbrowser, 'open', session.put))
        stack.enter_context(patch.object(studio.hardware, 'query', return_value=[]))
        stack.enter_context(patch.object(studio, 'discover', return_value=game))
        stack.enter_context(patch.object(studio, 'list_models', return_value=[]))
        stack.enter_context(patch.object(studio.install_im, 'game_exe', return_value=game/'fake.exe'))
        stack.enter_context(patch.object(studio.install_im, 'inspect_game', return_value=dict(
            installed=True, sha256='', message='test')))
        dispatched = stack.enter_context(patch.object(studio.Studio, 'run'))
        with redirect_stdout(StringIO()):
            thread = threading.Thread(target=studio.serve, daemon=True)
            thread.start()
            url = session.get(timeout=8)
        self.p.goto(url)
        self.p.wait_for_selector('#workbox')
        self.p.click('[data-tab=history]')

        def close():
            self.p.click('#exit')
            thread.join(timeout=4)
            self.assertFalse(thread.is_alive())
        self.addCleanup(close)
        return dispatched

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg')
    def test_catalog_and_dispatch(self):
        recorded = self.serve()
        p = self.p
        self.assertIn('已录 3 / 全部 35 处', p.inner_text('#history'))
        self.layout()
        p.get_by_text('选点录制', exact=True).click()
        p.wait_for_selector('#clipPanel')
        self.assertEqual(p.locator('.clipRow').count(), 35)
        items = p.evaluate('clipPlan.items')
        legacy = [row for row in items if row['video'] and row.get('context') is False]
        self.assertEqual(p.locator('.clipRow input:disabled').count(), 3-len(legacy))
        self.assertTrue(p.is_disabled('#clipRecord'))
        p.click('#clipPrevious summary')
        self.assertIn('R1-F1569', p.inner_text('#clipChanges'))
        self.layout()
        p.click('#clipPrevious summary')
        p.click('#clipSmart')
        self.assertEqual(p.inner_text('#clipCount'), '1')
        self.assertTrue(p.is_checked('input[value="R1-F1569"]'))
        p.click('#clipUnique')
        self.assertEqual(p.inner_text('#clipCount'), '31')
        self.assertFalse(p.is_checked('input[value="R1-F1608"]'))
        p.click('#clipClear')
        p.fill('#clipFind', 'r1 · F1569')
        self.assertEqual(p.locator('.clipRow').count(), 1)
        p.click('#clipFilterAdd')
        p.fill('#clipFind', '#05')
        self.assertIn('相似', p.inner_text('#clipRows'))
        self.assertIn('1 处在筛选范围外', p.inner_text('#clipHidden'))
        p.click('.clipRow')
        needed = max(row['bytes'] for row in items if row['id'] in ('R1-F1569','R1-F1608'))
        self.assertIn(f'{math.ceil((needed + (128 << 20)) * 10 / (1 << 30))/10:.1f} GiB',
                      p.inner_text('#clipEstimate'))
        p.select_option('#clipState', 'ready')
        self.assertIn('没有符合条件', p.inner_text('#clipRows'))
        p.click('#clipReset')
        p.select_option('#clipCategory', '立回')
        self.assertIn('解压反击', p.inner_text('#clipRows'))
        with p.expect_response(lambda r: r.request.post_data_json.get('action') == 'record'):
            p.click('#clipRecord')
        self.assertEqual(recorded.call_args.args[1][-1], 'R1-F1569,R1-F1608')
        p.get_by_text('补录全部', exact=True).click()
        p.wait_for_selector('#clipPanel')
        self.assertEqual(p.inner_text('#clipCount'), '32')
        peak = max(row['bytes'] for row in items if not row['video'])
        self.assertIn(f'{math.ceil((peak + (128 << 20)) * 10 / (1 << 30))/10:.1f} GiB',
                      p.inner_text('#clipEstimate'))
        self.assertNotIn('批', p.inner_text('#clipEstimate'))
        self.assertEqual(recorded.call_count, 1)
        with p.expect_response(lambda r: r.request.post_data_json.get('action') == 'record'):
            p.click('#clipRecord')
        ids = recorded.call_args.args[1][-1].split(',')
        self.assertEqual(len(ids), 32)
        self.assertFalse({'R1-F531', 'R2-F1482', 'R2-F1488'}.intersection(ids))


if __name__ == '__main__':
    unittest.main()
