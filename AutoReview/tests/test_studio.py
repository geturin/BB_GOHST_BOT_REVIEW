"""Local live HTTP/UI with simulated game, drivers and process dispatch."""
from pathlib import Path
import sys, tempfile, hashlib, shutil, threading, queue, unittest, urllib.request, urllib.error
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
import studio, hardware
from test_install import image
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright=None

class StudioTest(unittest.TestCase):
    def test_devices(self):
        def dev(cc,v,mem):
            return dict(name='GPU',capability=cc,api=v,mem=mem,index=0)
        self.assertEqual(hardware.choice([])['preferred'],'cpu')
        self.assertEqual(hardware.choice([dev(120,12060,32)])['preferred'],'cpu')
        self.assertEqual(hardware.choice([dev(86,12040,8)])['preferred'],'cuda124')
        self.assertEqual(hardware.choice([dev(86,12040,8),dev(120,13000,32)])['preferred'],'cuda128')
        self.assertEqual(hardware.choice([dev(61,12080,16)])['preferred'],'cpu')
        self.assertEqual(hardware.choice([dev(89,12010,8)])['preferred'],'cpu')
        self.assertEqual(hardware.choice([dev(89,13000,8),dev(120,12040,24)])['gpu']['mem'],8)

    def test_cmd(self):
        cpu=studio.ghost_cmd(Path('g'),'911000',consent=True)
        self.assertNotIn('--gpu-index',cpu)
        self.assertIn('--install-cpu',cpu)
        gpu=studio.ghost_cmd(Path('g'),'911001',consent=False,device='cuda128',gpu_index=2,exclude='sample.dat')
        self.assertNotIn('--install-gpu',gpu)
        self.assertEqual(gpu[-2:],['--exclude','sample.dat'])
        self.assertEqual(gpu[gpu.index('--gpu-index')+1],'2')
        self.assertRaises(ValueError,studio.ghost_cmd,Path('g'),'999')
        self.assertRaises(ValueError,studio.ghost_cmd,Path('g'),'911001',device='gpu')

    @unittest.skipUnless(sync_playwright and shutil.which('chromium'),'requires playwright and chromium')
    def test_live(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);game=base/'游戏 文件';game.mkdir()
            original=image();(game/'BBCF.exe').write_bytes(original)
            dll=base/'dinput8.dll';dll.write_bytes(image(dll=True))
            gpu=[dict(name='Demo GPU',capability=120,api=12080,version='12.8',mem=12,index=1)]
            session=queue.Queue()
            with patch.multiple(studio,DLL=dll,STORE=base/'reviews',CONFIG=base/'config',NATIVE=False), \
                 patch.object(studio.files,'EXE_SHA256',hashlib.sha256(original).hexdigest()), \
                 patch.object(hardware,'query',return_value=gpu),patch.object(studio,'discover',return_value=None), \
                 patch.object(studio.webbrowser,'open',session.put),patch.object(studio,'pick',return_value=game/'BBCF.exe'), \
                 patch.object(studio.Studio,'run') as run,redirect_stdout(StringIO()):
                t=threading.Thread(target=studio.serve,daemon=True);t.start()
                url=session.get(timeout=10)
                with self.assertRaises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(url.split('#')[0]+'action',data=b'{}')
                self.assertEqual(e.exception.code,403)
                with sync_playwright() as pw:
                    b=pw.chromium.launch(executable_path=shutil.which('chromium'))
                    p=b.new_page();p.set_default_timeout(6000)
                    errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
                    p.on('dialog',lambda d:d.accept())
                    p.goto(url)
                    p.click('#first');p.click('#install')
                    p.wait_for_selector('#trainbox')
                    self.assertEqual(p.locator('#device').input_value(),'cuda128')
                    self.assertTrue(p.locator('#build').is_disabled())
                    p.click('[data-tab=work]');p.click('#fixture')
                    p.get_by_text('sample.dat',exact=True).first.wait_for()
                    p.click('#samepair');p.select_option('#minimum','5')
                    p.click('[data-tab=train]')
                    self.assertIn('8 / 106',p.locator('#player option:checked').inner_text())
                    p.check('#consent')
                    with p.expect_response(lambda r:r.url.endswith('/action') and r.request.post_data_json.get('action')=='train'):p.click('#build')
                    args=run.call_args[0][1]
                    self.assertIn('--install-gpu',args);self.assertIn('cuda128',args)
                    path=game/'BBCF_IM/ReplayAI/Bots/911100_0';path.mkdir(parents=True)
                    (path/'bot.ini').write_text('[Bot]\nSteamId=911100\nCharacter=0\nName=demo\nReplays=106\n')
                    self.assertEqual(args[args.index('--opponent')+1],'1')
                    import reader
                    (path/'model.bin').write_bytes(b'model')
                    def segment(i,opp):
                        return reader._HEADER.pack(reader._MAGIC,8,0,opp,200,1,f'{i:025x}.dat'.encode(),0)+b'x'
                    frames=b''.join(segment(i,1) for i in range(8))
                    (path/'frames.bin').write_bytes(frames+segment(8,3))
                    self.assertEqual(studio.list_models(game),[])
                    (path/'frames.bin').write_bytes(frames)
                    self.assertEqual(studio.list_models(game)[0]['versus'],1)
                    p.click('[data-tab=work]');p.click('#clearReplay')
                    p.click('#fixture')
                    p.get_by_text('sample.dat',exact=True).first.wait_for()
                    p.click('#p2');self.assertTrue(p.is_disabled('#go'))
                    p.click('#p1');p.click('#trial')
                    self.assertEqual(p.locator('#ghost').input_value(),'911100_0')
                    with p.expect_response(lambda r:r.url.endswith('/action') and r.request.post_data_json.get('action')=='scan'):p.click('#go')
                    cmd=run.call_args[0][1]
                    self.assertEqual(cmd[0],'scan.py')
                    self.assertIn('--video',cmd)
                    for key,val in [('--limit','12'),('--trials','1'),('--side','1'),('--defense','standard')]:self.assertEqual(cmd[cmd.index(key)+1],val)
                    p.click('[data-tab=setup]');p.click('#uninstall');p.wait_for_selector('#install')
                    self.assertEqual((game/'BBCF.exe').read_bytes(),original)
                    self.assertFalse((game/'dinput8.dll').exists())
                    self.assertFalse(errors)
                    p.click('#exit');p.get_by_text('工作台已关闭',exact=False).wait_for()
                    b.close()
                t.join(5);self.assertFalse(t.is_alive())
