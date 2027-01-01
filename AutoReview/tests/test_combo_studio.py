"""Integration checks for the library and the real workbench HTTP actions."""
from contextlib import ExitStack, redirect_stdout
from io import StringIO
from pathlib import Path
import queue
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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

    def test_book_is_local_and_read_only(self):
        ui = studio.Studio.__new__(studio.Studio)
        ui.job = dict(running=False)
        ui.game, ui.runtime = self.game, self.game/'BBCF_ReFrame'
        ui.books = studio.book_list(ui.game,ui.runtime,False)
        self.assertEqual(len(ui.books),1)
        self.assertTrue(ui.books[0]['original'])
        before = {p:p.read_bytes() for p in self.bot.iterdir()}
        with patch.object(studio, 'need_closed', side_effect=AssertionError), patch.object(studio.Studio,'run',side_effect=AssertionError):
            with self.assertRaises(ValueError):
                ui.ask(dict(action='combos',book='../../bad'))
            view = ui.ask(dict(action='combos', book=ui.books[0]['book']))
        self.assertEqual((view['games'],view['count'],view['routes'][0]['label']), (42,42,'236C > 236D'))
        self.assertEqual(before,{p:p.read_bytes() for p in self.bot.iterdir()})
        self.assertFalse(self.store.exists())

    @unittest.skipUnless(sync_playwright and shutil.which('chromium'),'requires Chromium')
    def test_real_server_read_and_search(self):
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
            p.wait_for_selector('#bookBody')
            self.assertIn('42 场录像',p.inner_text('#bookSummary'))
            self.assertIn('236C > 236D',p.inner_text('#bookRows'))
            self.assertIn('42',p.inner_text('#bookRows'))
            p.fill('#bookFind','5A')
            self.assertIn('没有匹配',p.inner_text('#bookRows'))
            for query in ('236D','VanishingAttack','236C → 236D'):
                p.fill('#bookFind',query)
                self.assertIn('236C > 236D',p.inner_text('#bookRows'))
            for w in [320,390,768,990,1400]:
                p.set_viewport_size(dict(width=w,height=880))
                self.assertLessEqual(p.evaluate('document.body.scrollWidth'),w)
            for selector in ('#routePanel','#routesOnTrain','#probeRun','#azStats'):
                self.assertEqual(p.locator(selector).count(),0)
            cmd.assert_not_called()
            p.click('#exit')
            t.join(5)
            self.assertFalse(t.is_alive())
            self.assertFalse(errors)
