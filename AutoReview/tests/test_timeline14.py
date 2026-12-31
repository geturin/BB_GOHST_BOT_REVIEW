"""Interactive timeline checks on a synthetic 35-marker report, without the game."""
import copy
import json
from pathlib import Path
import shutil
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import demo
import viewer

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def fixture():
    report = demo.showcase()
    branch, combo, probe = report['points'][0], report['points'][-2], report['points'][-1]
    points, items = [], {}
    for rank in range(1, 36):
        rd, frame, group = {1:(2,1482,'试招'), 2:(2,1488,'试招'), 3:(1,1569,'立回'),
                            4:(2,148,'压制'), 5:(1,1285,'防守'), 32:(1,531,'连段'),
                            35:(1,1719,'连段')}.get(rank, (1, 100+rank*35, '防守'))
        key = f'R{rd}-F{frame}'
        source = probe if group=='试招' else combo if group=='连段' else branch
        point = copy.deepcopy(source)
        point.update(id=key, round=rd, frame=frame, score=100-rank)
        if group == '立回':
            point.update(kind='解压反击', phase='立回')
        if rank == 32:
            point['runs'][point['representative']]['ghost']['dealt'] = 4912
            point['improved'] = 2
        points.append(point)
        items[key] = dict(group=group, phase=group, rank=rank,
                          duplicate='R2-F1482' if rank==2 else None)
    report.update(demo=False, tested=212, points=points[::-1],
                  videos=['R2-F1482','R2-F1488','R1-F531','R1-F1285'],
                  changes=[dict(id='R1-F1569', note='本次保留'),
                           dict(id='R2-F606', note='未被采样。<img>')],
                  catalog=dict(items=items, recommended=['R2-F1482','R1-F1569','R1-F531']))
    # The pressure-detail link leads to a normally collapsed alternate.
    report['defense']['anchors'][0].update(id='R2-F1488', round=2, frame=1488, event=1500)
    viewer._validate(report)
    return report


@unittest.skipUnless(sync_playwright and shutil.which('chromium'), 'requires Playwright and Chromium')
class Timeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch(executable_path=shutil.which('chromium'))
        cls.addClassCleanup(cls.browser.close)

    def show(self, data=None):
        data = data or fixture()
        p = self.browser.new_page(viewport=dict(width=1440,height=920))
        self.addCleanup(p.close)
        p.set_default_timeout(3000)
        errors = []
        p.on('pageerror', lambda e:errors.append(str(e)))
        self.addCleanup(self.assertEqual, errors, [])
        html = (ROOT/'timeline.html').read_text(encoding='utf8')
        p.set_content(html.replace('/*REPORT_JSON*/',json.dumps(data).replace('<',r'\u003c')))
        return p

    def test_preserve_rank_and_filter_video(self):
        p = self.show()
        self.assertEqual(p.locator('.point:visible').count(),34)
        self.assertEqual(p.locator('.marker:visible').count(),34)
        self.assertIn('已折叠 1', p.inner_text('#filterStats'))
        self.assertIn('全场已录 4',p.inner_text('#filterStats'))
        self.assertEqual(p.locator('.point:visible .rank').nth(1).inner_text(),'03')
        p.select_option('#videoFilter','recorded')
        self.assertEqual(p.locator('.point:visible .rank').all_inner_texts(),['01','02','05','32'])
        p.locator('.point:visible').nth(1).click()
        self.assertIn('01',p.inner_text('#jumpSimilar'))
        self.assertEqual(p.inner_text('#anchor'),'R2 · F1488')
        p.click('#jumpSimilar')
        self.assertEqual(p.inner_text('#frame'),'F1482')
        p.select_option('#videoFilter','recommended')
        self.assertEqual(p.locator('.point:visible .rank').all_inner_texts(),['01','03','32'])
        p.select_option('#videoFilter','analysis')
        self.assertEqual(p.locator('.point:visible').count(),31)
        self.assertEqual(p.inner_text('#ordinal'),'NO. 03')
        self.assertIn('仅分析',p.inner_text('#clipState'))
        self.assertIn('选点录制',p.inner_text('#recordHint'))
        self.assertIn('R1-F1569',p.inner_text('#recordHint'))

    def test_context_clip_sync_and_reverse_seek(self):
        report = fixture()
        report['context_videos'] = {'R2-F1482': dict(
            lead=50, trim=0, shift=50, branch=60, frames=190,
            core_ends=[170,170], ends=[190,180])}
        p = self.show(report)
        p.set_input_files('#file',dict(name='R2-F1482.mp4',mimeType='video/mp4',buffer=b''))
        p.eval_on_selector('#clip', """v=>{
            Object.defineProperties(v,{
                currentTime:{value:0,writable:true},
                readyState:{value:1},
                duration:{value:190/60}
            });
            v.dispatchEvent(new Event('loadedmetadata'));
        }""")
        self.assertEqual(p.inner_text('#frame'),'F1432')
        self.assertEqual(p.inner_text('#offset'),'原局铺垫')
        for t,f,label in [(49,1481,'原局铺垫'),(50,1482,'+0f'),(60,1492,'+10f'),
                          (170,1602,'结算后续播'),(189,1621,'结算后续播'),(50,1482,'+0f')]:
            p.eval_on_selector('#clip',"""(v,t)=>{
                v.currentTime=t/60;
                v.dispatchEvent(new Event('timeupdate'));
            }""",t)
            self.assertEqual(p.inner_text('#frame'),f'F{f}')
            self.assertEqual(p.inner_text('#offset'),label)
            if not label.startswith('+'):
                for field in ('#aNow','#gNow','#bNow','#diffNow'):
                    self.assertEqual(p.inner_text(field),'—')
        p.click('#next')
        self.assertAlmostEqual(p.eval_on_selector('#clip','v=>v.currentTime*60'),51)

    def test_phase_and_kind_are_independent(self):
        p = self.show()
        p.click('[data-group="立回"]')
        self.assertEqual(p.locator('.point:visible').count(),1)
        self.assertIn('立回',p.inner_text('#phaseLabel'))
        self.assertEqual(p.inner_text('#kind'),'解压反击')
        p.select_option('#videoFilter','recorded')
        self.assertTrue(p.is_hidden('#layout'))
        self.assertTrue(p.is_visible('#noMatch'))
        self.assertFalse(p.locator('[aria-current=true]').count())
        p.keyboard.press('ArrowRight')
        p.click('#showAll')
        self.assertEqual(p.locator('.point:visible').count(),35)
        self.assertEqual(p.inner_text('#ordinal'),'NO. 01')
        p.click('[data-group="连段"]')
        self.assertEqual(p.inner_text('#ordinal'),'NO. 32')
        self.assertIn('1,912',p.inner_text('#reason'))
        self.assertIn('每 55 HP',p.inner_text('#rankInfo'))

    def test_query_old_markers_and_pressure_link(self):
        p = self.show()
        for query, rank in [('R2-F1488','02'), ('r2 · f148','04'), ('F1569','03'), ('32','32')]:
            p.fill('#findPoint',query)
            self.assertEqual(p.locator('.point:visible').count(),1)
            self.assertEqual(p.inner_text('#ordinal'),'NO. '+rank)
        p.fill('#findPoint','R2-F606')
        self.assertIn('旧标记去向',p.inner_text('#noMatchText'))
        p.click('#changes summary')
        self.assertIn('<img>',p.inner_text('#changeList'))
        self.assertEqual(p.locator('#changes img').count(),0)
        p.click('#changeList button')
        self.assertEqual(p.inner_text('#ordinal'),'NO. 03')
        p.click('[data-group="立回"]')
        p.click('#search summary')
        p.click('#viewWinner')
        self.assertEqual(p.inner_text('#ordinal'),'NO. 02')
        self.assertEqual(p.locator('.marker:visible[aria-current=true]').inner_text(),'02')
        self.assertIn('相似',p.inner_text('#jumpSimilar'))

    def test_compact_width_and_no_videos(self):
        p = self.show(dict(fixture(),videos=[]))
        for width in (320,390,768,1024,1440):
            p.set_viewport_size(dict(width=width,height=844))
            p.click('#resetFilters')
            p.check('#similar')
            self.assertEqual(p.locator('.point:visible').count(),35)
            self.assertLessEqual(p.evaluate('document.body.scrollWidth'),width)
            p.select_option('#videoFilter','recorded')
            self.assertIn('还没有录制',p.inner_text('#noMatchText'))
            self.assertLessEqual(p.evaluate('document.body.scrollWidth'),width)

    def test_empty_new_report_can_explain_old_points(self):
        p = self.show(dict(fixture(),points=[],videos=[]))
        self.assertTrue(p.is_visible('#empty'))
        self.assertTrue(p.is_hidden('#filters'))
        p.click('#changes summary')
        self.assertFalse(p.locator('#changeList button').count())
        self.assertIn('R2-F606',p.inner_text('#changeList'))
