"""Pressure search controls and report. Uses offline synthetic data only."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import demo
import studio
import viewer

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def synthetic_report():
    report = demo.report()
    p = report['points'][0]
    run = p['runs'][p['representative']]
    run.update(seed=0, command='623C', name='升龙试招', offset=-2)
    p.update(defense=True, kind='抗压 · 升龙试招', representative=0,
             runs=[run], attempts=1, improved=1, distinct=1)
    before = dict(run['original'], barrier=-3.1)
    after = dict(run['ghost'], barrier=7)
    winning = dict(name=run['name'], command=run['command'], offset=run['offset'],
                   original=before, result=after, length=42,
                   score=38, status='better', reason='少受伤害')
    invalid = dict(name='后跳', command='7', offset=0, result=None,
                   score=None, status='invalid', reason='原样重放校验失败 <img>')
    trade = dict(winning, name='蹲防', command='1', offset=1,
                 score=3, status='trade', reason='局部改善')
    entry = dict(id=p['id'], round=p['round'], frame=p['frame'], event=p['frame'] + 12,
                 kind='防御解除', original=dict(before, barrier=-5), length=120, best=1,
                 options=[invalid, winning, trade])
    other = dict(entry, id='R1-F70', frame=70, event=82, round=1,
                 best=None, options=[invalid, trade])
    report['defense'] = dict(level='standard', events=4, checked=2, tried=5, valid=3,
                             solutions=1, anchors=[other, entry])
    return report


@unittest.skipUnless(sync_playwright and shutil.which('chromium'), 'requires Playwright and Chromium')
class PressureUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch(executable_path=shutil.which('chromium'))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport=dict(width=1280, height=920))
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(2400)
        errors = []
        self.page.on('pageerror', lambda error: errors.append(str(error)))
        self.addCleanup(self.assertEqual, errors, [])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'page.html'

    def report(self, data):
        viewer.render(data, self.path)
        self.page.set_content(self.path.read_text(encoding='utf-8'))

    def test_levels_independent_of_ghost_trials(self):
        p = self.page
        p.set_content(studio.studio_html('preview'))
        p.evaluate("() => { call=(op,payload)=>window.last=[op,payload] }")
        self.assertTrue(p.is_visible('[data-depth=standard][aria-pressed=true]'))
        p.click('#trial')
        for level, budget in [('off','Ghost'),('deep','32 处 × 每处 48'),
                              ('standard','16 处 × 每处 16'),('light','6 处 × 每处 6')]:
            p.click('[data-depth='+level+']')
            self.assertIn(budget, p.inner_text('#defenseBudget'))
            p.click('#go')
            op, payload = p.evaluate('window.last')
            self.assertEqual((op, payload['defense'], payload['quick']), ('scan', level, True))
        p.click('#full')
        p.click('#go')
        self.assertEqual(p.evaluate('last[1].defense'), 'light')
        self.assertFalse(p.evaluate('last[1].quick'))
        p.evaluate('data.job.running=true;paint()')
        self.assertEqual(p.locator('[data-depth]:disabled').count(), 4)

    def test_best_alternatives_and_ghost_navigation(self):
        data = synthetic_report()
        self.report(data)
        p = self.page
        p.click('#search summary')
        self.assertEqual(p.input_value('#searchEvent'), '1')
        self.assertIn('623C', p.inner_text('#searchTitle'))
        self.assertIn('提前 2 F', p.inner_text('#searchTimes'))
        self.assertIn('42 帧', p.inner_text('#searchTimes'))
        self.assertIn('-3.1', p.inner_text('#searchRows'))
        self.assertIn('+10.1', p.inner_text('#searchRows'))
        self.assertEqual(p.locator('#choices button').count(), 3)
        p.click('#choices [data-index="0"]')
        self.assertFalse(p.is_visible('#searchData'))
        self.assertIn('<img>', p.inner_text('#searchReason'))
        self.assertEqual(p.locator('#search img').count(), 0)
        p.click('#viewWinner')
        self.assertEqual(p.inner_text('#gLabel'), '试招')
        self.assertEqual(p.inner_text('#gColumn'), '试招')
        self.assertFalse(p.is_visible('#seed'))
        self.assertIn('623C', p.inner_text('#runScore'))
        p.click('#otherChoices')
        self.assertIn('623C', p.inner_text('#searchTitle'))
        p.locator('.point').filter(has_not_text='预设试招').first.click()
        self.assertTrue(p.is_visible('#seed'))
        self.assertEqual(p.inner_text('#gLabel'), 'Ghost')
        p.select_option('#searchEvent', '0')
        self.assertFalse(p.is_visible('#viewWinner'))
        self.assertIn('有取舍', p.inner_text('#searchStatus'))

    def test_no_winning_points(self):
        data = synthetic_report()
        data['points'] = []
        check = data['defense']
        check.update(checked=1, tried=2, valid=1, solutions=0, anchors=check['anchors'][:1])
        self.report(data)
        p = self.page
        self.assertTrue(p.is_visible('#empty'))
        self.assertTrue(p.is_visible('#choices'))
        for size in (320, 390, 1000, 1440):
            p.set_viewport_size(dict(width=size, height=860))
            self.assertLessEqual(p.evaluate('document.body.scrollWidth'), size)
        p.click('#choices [data-index="0"]')
        self.assertIn('校验失败', p.inner_text('#searchReason'))

    def test_no_anchors_reason(self):
        data = synthetic_report()
        data['points'] = []
        data['defense'].update(checked=0, tried=0, valid=0, solutions=0,
                               anchors=[], message='没有可核对的压制窗口')
        self.report(data)
        self.assertTrue(self.page.is_visible('#searchMessage'))
        self.assertIn('压制窗口', self.page.inner_text('#searchMessage'))
        self.assertFalse(self.page.is_visible('#searchMain'))
