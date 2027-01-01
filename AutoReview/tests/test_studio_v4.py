"""Managed update, persistent ReplayDB rows, and studio control flow. Offline by default."""
from pathlib import Path
import sys, tempfile, unittest, os, hashlib, shutil, json, threading, queue, contextlib, io
from unittest.mock import patch
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
from test_install import image
from test_online_db import PLAYER, sample
import ghost_setup, install_im, online_db, replay_library, studio
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright=None

class NewStudio(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.game=self.root/'本地游戏'
        self.game.mkdir()
        self.exe=self.game/'BBCF.exe'
        self.exe.write_bytes(image())
        self.original=self.root/'v1.dll'
        self.original.write_bytes(image(dll=True))
        self.updated=self.root/'v2.dll'
        self.updated.write_bytes(image(dll=True)+b'ReFrame-Progress-v2')
        self.stack=contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(studio.files,'EXE_SHA256',hashlib.sha256(image()).hexdigest()))
        self.stack.enter_context(patch.object(replay_library,'ROOT',self.root/'downloads'))
        self.stack.enter_context(patch.multiple(studio,DLL=self.updated,STORE=self.root/'reviews',CONFIG=self.root/'config',NATIVE=False))
        self.stack.enter_context(patch.object(studio,'discover',return_value=self.game))
        install_im.install(self.game,self.original)

    def test_upgrade(self):
        data=self.game/'BBCF_IM'/'ReplayAI'/'Bots'/'100001_0'
        data.mkdir(parents=True)
        (data/'list.txt').write_bytes(b'test')
        ui=studio.Studio()
        self.assertTrue(ui.check['outdated'])
        self.assertRaises(ValueError,ui.ask,{'action':'train'})
        self.assertRaises(ValueError,ui.ask,{'action':'upgrade'})
        ui.ask({'action':'upgrade','confirm':True})
        self.assertFalse(ui.check['outdated'])
        self.assertEqual((self.game/install_im.DLL).read_bytes(),self.updated.read_bytes())
        self.assertEqual((data/'list.txt').read_bytes(),b'test')
        install_im.uninstall(self.game)
        self.assertEqual(self.exe.read_bytes(),image())

    def test_interrupted_update(self):
        replace=os.replace
        def blocked(a,b):
            if Path(b).name==install_im.MANIFEST:raise PermissionError
            replace(a,b)
        with patch.object(os,'replace',blocked),self.assertRaises(PermissionError):
            install_im.upgrade(self.game,self.updated)
        self.assertTrue(install_im.inspect_game(self.game)['installed'])
        self.assertEqual((self.game/install_im.DLL).read_bytes(),self.original.read_bytes())
        (self.game/install_im.DLL).write_bytes(b'changed')
        self.assertRaises(ValueError,install_im.upgrade,self.game,self.updated)
        self.assertEqual((self.game/install_im.DLL).read_bytes(),b'changed')

    def test_download_restrict(self):
        self.assertRaises(ValueError,replay_library.get,'../../elsewhere')
        self.assertRaises(ValueError,replay_library.download,None,{},print)
        self.assertRaises(ValueError,replay_library.search,dict(character=-1))
        row=dict(ticket='valid',players=[dict(id=PLAYER,allowed=False)])
        self.assertRaises(ValueError,replay_library.download,row,dict(player=PLAYER,ticket='valid',count=30),print)
        self.assertRaises(ValueError,replay_library.download,row,dict(player=PLAYER,ticket='old',count=30),print)
        self.assertEqual(ghost_setup.clean_title('ab\n[Bot]\nName=user'), 'ab Bot Name user')

    @unittest.skipUnless(sync_playwright and shutil.which('chromium'),'needs chromium + playwright')
    def test_click_path(self):
        def get(char,query,opponent,limit,offset):
            self.assertEqual((char,query,opponent,limit,offset),(1,'test',0,20,0))
            return dict(players=[dict(id=PLAYER,name='Test 1',games=12,wins=6,level=33,allowed=True)],offset=0,total=1)
        def download(folder,player,char,count,opponent,progress,**kwargs):
            self.assertEqual((player,char,count,opponent),(PLAYER,1,6,0))
            folder.mkdir()
            for i in range(1,7):
                entry,raw=sample(i)
                (folder/entry['filename']).write_bytes(raw.ljust(65536,b'\0'))
            progress('6 games verified')
            return 6
        with patch.object(online_db,'players',get),patch.object(online_db,'download',download):
            self.browse('test')

    @unittest.skipUnless(sync_playwright and shutil.which('chromium'),'needs chromium + playwright')
    def test_pick_path(self):
        def get(char,query,opponent,limit,offset):
            return dict(players=[dict(id=PLAYER,name='Test 1',games=28,wins=25,level=33,allowed=True)],offset=0,total=1)
        def matches(player,char,opponent,offset,limit,**filters):
            rows=[]
            for n in range(1,7):
                r,raw=sample(n+offset)
                rows.append(dict(r,datetime='2026-02-10 10:00:00',winner=1,p1='RG',p2='Test 1',side=1,match_frames=300))
            return dict(replays=rows,total=28,more=offset==0)
        def get_selected(folder,player,char,rows,opponent,progress,**kwargs):
            folder.mkdir()
            for n,entry in enumerate(rows):
                (folder/entry['filename']).write_bytes(sample(n+1)[1].ljust(65536,b'\0'))
            return len(rows)
        with patch.object(online_db,'players',get),patch.object(online_db,'replays',matches),patch.object(online_db,'download_selected',get_selected):
            self.browse('test',manual=True)

    def browse(self,query,screenshot=None,manual=False):
        link=queue.Queue()
        with patch.object(studio.webbrowser,'open',link.put),patch.object(studio.Studio,'run') as run,contextlib.redirect_stdout(io.StringIO()):
            t=threading.Thread(target=studio.serve,daemon=True)
            t.start();url=link.get(timeout=10)
            with sync_playwright() as pw:
                b=pw.chromium.launch(executable_path=shutil.which('chromium'))
                p=b.new_page(viewport={'width':1440,'height':960})
                p.set_default_timeout(60000 if screenshot else 8500)
                errors=[]
                p.on('pageerror',lambda e:errors.append(str(e)))
                p.on('dialog',lambda d:d.accept())
                p.goto(url)
                p.wait_for_selector('#upgrade')
                p.click('#upgrade')
                p.wait_for_selector('#trainbox')
                p.click('[data-tab=work]')
                p.click('#fixture')
                p.locator('#filename').get_by_text('sample.dat',exact=True).wait_for()
                p.click('#samepair')
                self.assertEqual(p.input_value('#dbchar'),'0');self.assertEqual(p.input_value('#dbopp'),'1')
                self.assertTrue(p.is_disabled('#dbchar'));self.assertTrue(p.is_disabled('#dbopp'))
                p.click('[data-tab=work]');p.click('#p2');p.click('#samepair')
                self.assertEqual(p.input_value('#dbchar'),'1');self.assertEqual(p.input_value('#dbopp'),'0')
                self.assertEqual(p.input_value('#minimum'),'30')
                if not screenshot:p.select_option('#minimum','5')
                self.assertEqual(p.locator('#dbchar option').count(),36)

                p.fill('#dbquery',query);p.press('#dbquery','Enter')
                p.locator('.person').first.click()
                if not manual:
                    p.fill('#dbcount','4');self.assertTrue(p.is_disabled('#dbget'))
                    p.fill('#dbcount','30' if screenshot else '6')
                if screenshot:
                    p.emulate_media(reduced_motion='reduce')
                    for width in [1440,390,320,768,1024]:
                        p.set_viewport_size(dict(width=width,height=920))
                        self.assertLessEqual(p.evaluate('document.body.scrollWidth'),width)
                        p.screenshot(path=str(screenshot/f'ReFrame-DB-{width}.png'),full_page=True)
                    p.set_viewport_size(dict(width=1440,height=950))
                if manual:
                    p.click('#btnmatches')
                    p.wait_for_selector('#matchlist input:not(:disabled)')
                    p.select_option('#outcome','W')
                    p.fill('#since','2026-01-01')
                    p.fill('#until','2026-12-31')
                    p.click('#narrow')
                    p.wait_for_selector('#matchlist input:not(:disabled)')
                    boxes=p.locator('#matchlist input')
                    self.assertGreaterEqual(boxes.count(),3)
                    p.check('#allrows')
                    self.assertGreaterEqual(p.locator('#matchlist input:checked').count(),3)
                    p.click('#unpick')
                    boxes.nth(0).check();boxes.nth(2).check()
                    picked=[boxes.nth(i).input_value() for i in (0,2)]
                    self.assertTrue(p.is_disabled('#selectedGet'))
                    if screenshot:
                        p.check('#allrows')
                        picked=boxes.evaluate_all('elements=>elements.map(e=>e.value)')
                        for width in (1440,390,320,768,1024):
                            p.set_viewport_size(dict(width=width,height=930))
                            self.assertLessEqual(p.evaluate('document.body.scrollWidth'),width)
                            p.screenshot(path=str(screenshot/f'ReFrame-Select-{width}.png'),full_page=True)
                        p.set_viewport_size(dict(width=1440,height=950))
                    p.click('#nextgames')
                    p.locator('#whichgames').get_by_text('第 2 页').wait_for()
                    for i in range(16 if screenshot else 4):
                        boxes.nth(i).check();picked.append(boxes.nth(i).input_value())
                    self.assertIn('下载已选',p.inner_text('#selectedGet'))
                    if screenshot:
                        p.screenshot(path=str(screenshot/'ReFrame-Choose.png'),full_page=True)
                    p.click('#selectedGet')
                    p.wait_for_selector('#localgames #loadgame:not(:disabled)')
                    downloaded=studio.Studio().collections[0]
                    self.assertEqual(downloaded['count'],len(picked))
                    self.assertEqual({f.name for f in (replay_library.ROOT/downloaded['key']).glob('*.dat')},set(picked))
                    p.select_option('#localfile',picked[2])
                    p.click('#loadgame');p.locator('#filename').get_by_text(picked[2],exact=True).wait_for()
                    self.assertFalse(errors)
                    p.click('#exit');p.get_by_text('工作台已关闭',exact=False).wait_for()
                    b.close();t.join(5);self.assertFalse(t.is_alive());return
                p.click('#dbget');p.click('#useNew')
                self.assertIn('Jin',p.locator('#player option:checked').inner_text())
                self.assertTrue(p.locator('#player').input_value().startswith('db-'))
                p.check('#consent')
                with p.expect_response(lambda r:r.url.endswith('/action') and r.request.post_data_json.get('action')=='train'):p.click('#build')
                args=run.call_args[0][1]
                self.assertIn('--replays',args)
                self.assertEqual(args[args.index('--character')+1],'1')
                corpus=ghost_setup.corpus(replays=Path(args[args.index('--replays')+1]),player=int(args[args.index('--player')+1]),character=1)
                self.assertEqual(len(corpus.picks),30 if screenshot else 6)
                self.assertTrue(all(entry.chars[1-entry.side]==0 for entry in corpus.picks))
                self.assertEqual(studio.Studio().collections[0]['count'],30 if screenshot else 6)
                self.assertIn('--routes',args)
                with patch.object(ghost_setup,'build',return_value='123456_1') as worker, patch('route_training.train') as supplement:
                    ghost_setup.main(args[1:])
                    self.assertEqual(supplement.call_args.args[1],'123456_1')
                    self.assertEqual(supplement.call_args.kwargs['device'],args[args.index('--device')+1])
                    self.assertEqual(len(worker.call_args.args[1].picks),30 if screenshot else 6)
                    self.assertTrue(all(g.chars[1-g.side]==0 for g in worker.call_args.args[1].picks))
                self.assertEqual(args[args.index('--opponent')+1],'0')
                self.assertEqual(args[args.index('--minimum')+1],'30' if screenshot else '5')
                self.assertFalse(errors)
                if screenshot:
                    p.screenshot(path=str(screenshot/'ReFrame-Training-DB.png'),full_page=True)
                p.click('#exit');p.get_by_text('工作台已关闭',exact=False).wait_for()
                b.close()
            t.join(5)
            self.assertFalse(t.is_alive())

if __name__=='__main__' and '--live' in sys.argv:
    for manual in (True,False):
        test=NewStudio('test_click_path')
        test.setUp()
        try:
            test.browse('snowwolf',HERE.parent,manual=manual)
            print('PASS: selected exact rows across pages, opened one as review input.' if manual else 'PASS: 30 verified Jin vs Ragna replays entered corpus, training dispatch simulated.')
        finally:test.doCleanups()
