"""Integration checks for the library and the real workbench HTTP actions."""
from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import queue
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import combo_studio
import selection
import studio
import test_combo_library as samples
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


class BookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name)
        self.store = self.game / 'reviews'
        self.bot = self.game / 'BBCF_IM' / 'ReplayAI' / 'Bots' / '111111_22'
        self.bot.mkdir(parents=True)
        (self.bot/'bot.ini').write_text('[Bot]\nName=Test Ghost\nCharacter=22\nSteamId=111111\nReplays=42\n')
        (self.bot/'model.bin').write_bytes(b'mock')
        (self.bot/'actions.txt').write_text(''.join(f'{i:08x}\t{v}\n' for i,v in enumerate(samples.NAMES)))
        data = samples.empty()
        fr = data[0]
        fr['s']['action'][6:17] = 1
        fr['s']['action'][17:31] = 3
        samples.hit(data, 10, 20)
        samples.hit(data, 20, 30, 2)
        for i in range(42):
            samples.ComboLibrary.add(self, data, i)
        cache = self.bot.parent.parent/'Cache'
        cache.mkdir()
        (cache/samples.key(0)).write_bytes(bytes(65536))

    def test_page_selection_and_integrity(self):
        book = combo_studio.Library(self.bot, self.store)
        first = book.page(dict(find='236C → 236D', condition='corner'))
        self.assertEqual(first['total'], 42)
        self.assertEqual(first['az']['moves'], 42)
        self.assertEqual(first['detail']['frame'], 110)
        self.assertTrue(first['detail']['cached'])
        self.assertEqual(len(book.page(dict(index=40))['samples']), 2)
        self.assertEqual(book.page(dict(condition='cached'))['total'], 1)
        self.assertFalse(book.page(dict(condition='mid'))['count'])
        with self.assertRaises(ValueError):
            book.sample('../../a.dat')
        with self.assertRaises(ValueError):
            book.page(dict(index=-1))
        (self.bot/'actions.txt').write_bytes(b'x')
        with self.assertRaises(ValueError):
            book.check(self.bot)

    def test_measurements_only_for_matching_ground_or_air(self):
        (self.bot/'stepedges.tsv').write_text('# from\tto\tair\t...\n1\t3\t0\t80\t140\t2\t8\t90\t150\t-1\t-1\t3\t4\t5\n'
                                              '1\t3\t1\t0\t190\t5\t9\t10\t150\t-1\t-1\t1\t2\t3\n')
        view = combo_studio.Library(self.bot,self.store).page({})
        edge, = view['edges']
        self.assertEqual((edge['label'],edge['near'],edge['late']), ('236C → 236D',80,2))

    def test_previous_probe_requires_same_model_and_is_not_a_review(self):
        book = combo_studio.Library(self.bot, self.store)
        old = self.store/'review-20270101-130000-000000'
        old.mkdir(parents=True)
        probe = dict(fingerprint=book.digest, bot=self.bot.name, source=samples.key(0),
                     round=1,frame=110,mode='route',matched=2,valid=3)
        (old/'probe.json').write_text(json.dumps(probe))
        normal = dict(demo=False, points=[{}], replay_id='demo', side=2, bot='test')
        (old/'report.json').write_text(json.dumps(dict(**normal, probe=probe)))
        (old/'report.html').touch()
        self.assertIsNone(selection._older(self.store/'review-20270101-131000-000000',normal))
        book.refresh(self.store)
        view = book.page({})
        self.assertEqual((view['routes'][0]['ok'],view['routes'][0]['valid']), (2,3))
        (self.bot/'routescore.bin').write_bytes(b'new weights')
        book.refresh(self.store)
        self.assertIsNone(book.page({})['probe'])

    def test_original_im_read_only(self):
        books = studio.book_list(self.game, self.game/'BBCF_ReFrame', False, [])
        self.assertEqual(len(books),1)
        self.assertTrue(books[0]['original'])
        self.assertFalse(books[0]['playable'])

    @unittest.skipUnless(sync_playwright and shutil.which('chromium'),'requires Chromium')
    def test_real_server_read_filter_probe_and_train(self):
        session = queue.Queue()
        with ExitStack() as stack:
            stack.enter_context(patch.multiple(studio, STORE=self.store, NATIVE=False, DLL=self.game/'none'))
            stack.enter_context(patch.object(studio, 'discover',return_value=self.game))
            stack.enter_context(patch.object(studio.webbrowser, 'open', session.put))
            stack.enter_context(patch.object(studio.coexist, 'inspect',return_value=dict(
                installed=True,sha256='',runtime=str(self.game),message='OK')))
            stack.enter_context(patch.object(studio.install_im, 'game_exe',return_value=self.game/'mock.exe'))
            stack.enter_context(patch('ghost_setup.tools_ready',return_value=True))
            cmd = stack.enter_context(patch.object(studio.Studio, 'run'))
            stack.enter_context(redirect_stdout(StringIO()))
            t = threading.Thread(target=studio.serve,daemon=True)
            t.start()
            url = session.get(timeout=8)
            pw = stack.enter_context(sync_playwright())
            b = pw.chromium.launch(executable_path=shutil.which('chromium'))
            stack.callback(b.close)
            p = b.new_page()
            errors = []
            p.on('pageerror',lambda e: errors.append(str(e)))
            p.on('dialog',lambda dialog: dialog.accept())
            p.set_default_timeout(6500)
            p.goto(url)
            p.wait_for_selector('#workbox')
            p.click('nav [data-tab=combo]')
            p.click('#readBook')
            p.wait_for_selector('#routeDetail')
            self.assertIn('42 次',p.inner_text('#caseCount'))
            self.assertIn('236D',p.inner_text('#routeLabel'))
            p.click('#inputFold summary')
            self.assertGreater(p.locator('#inputData tr').count(), 3)
            p.fill('#routeFind','VanishingAttack')
            p.select_option('#routeCondition','cached')
            p.click('#routeSearch')
            p.get_by_text('42 场录像 · 筛选出 1 次',exact=True).wait_for()
            for w in [320,390,768,990,1400]:
                p.set_viewport_size(dict(width=w,height=880))
                self.assertLessEqual(p.evaluate('document.body.scrollWidth'),w)
            p.select_option('#probeTrials','5')
            with p.expect_response(lambda r:r.url.endswith('/action') and r.request.post_data_json['action']=='combo_probe'):
                p.click('#probeRun')
            args = cmd.call_args.args[1]
            self.assertEqual(args[0],'combo_probe.py')
            self.assertEqual(args[args.index('--source')+1],samples.key(0))
            self.assertEqual(args[args.index('--frame')+1],'110')
            self.assertEqual(args[args.index('--trials')+1],'5')
            p.click('#routePanel summary')
            with p.expect_response(lambda r:r.url.endswith('/action') and r.request.post_data_json['action']=='routes'):
                p.click('#retrain')
            self.assertEqual(cmd.call_args.args[1][0],'route_training.py')
            self.assertIn(self.bot.name,cmd.call_args.args[1])
            p.click('#exit')
            t.join(5)
            self.assertFalse(t.is_alive())
            self.assertFalse(errors)
