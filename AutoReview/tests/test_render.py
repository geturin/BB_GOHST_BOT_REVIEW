"""Synthetic render handoff, never launches a game. Only FFmpeg is executed."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import render
import scoring


class Render(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = self.root / 'game'
        self.out = self.root / 'out'
        self.ai = self.game / 'BBCF_IM/ReplayAI'
        self.review = self.ai / 'AutoReview'
        self.review.mkdir(parents=True)
        self.exe = self.game / 'BBCF.exe'
        self.exe.touch()
        self.out.mkdir()
        self.cache = self.ai / 'Cache'
        self.cache.mkdir()
        import demo
        raw = demo.example_bytes()
        self.cache_name = next(n for n in render.files._aliases(raw) if n.startswith('L'))
        (self.cache / self.cache_name).write_bytes(raw)
        self.key = scoring.identity(render.raw_inputs.decode(raw))
        self.captures = self.review / 'Captures' / self.key
        self.marker = self.review / (self.key + '.txt')
        self.nonce = '1234567890abcdef'
        self.done = self.review / (self.nonce + '.video')
        self.process = Mock()
        self.process.poll.return_value = None
        self.report_path = self.out / 'report.json'
        self.expected = ['R1-F200', 'R2-F100', 'R3-F300']
        result = dict(seed=8, length=2, inputs=[[5, 21, 5], [5, 85, 5]],
                      original=dict(dealt=0, taken=180), ghost=dict(dealt=0, taken=0))
        points = [dict(id=f'R{r}-F{f}', round=r, frame=f, score=s, representative=0, runs=[result])
                  for r, f, s in [(3, 450, 80), (2, 100, 87), (1, 200, 80), (3, 300, 91)]]
        self.report = dict(demo=False, replay_id=self.key, side=2, points=points)
        self.report_path.write_text(json.dumps(self.report), encoding='utf-8')
        self.marker.write_bytes(scoring.markers(self.report))
        fixed = patch.object(render.secrets, 'token_hex', return_value=self.nonce)
        fixed.start()
        self.addCleanup(fixed.stop)

    def test_pressure_and_combo_each_get_video_slot(self):
        points=self.report['points']
        points[0].update(defense=True,score=13)
        points[2].update(route=True,score=16)
        self.report['settings']={'adaptive':True}
        self.assertEqual(render._top(self.report),['R1-F200','R3-F300','R3-F450'])
        self.report['settings']={}
        self.assertEqual(render._top(self.report),['R1-F200','R2-F100','R3-F300'])

    def execute(self, report=None):
        with redirect_stdout(StringIO()):
            return render.run(self.game, self.out, self.report if report is None else report, self.cache_name)

    def capture(self, key):
        r, f = key[1:].split('-F')
        folder = self.captures / key
        folder.mkdir(parents=True)
        (folder / 'pair.txt').write_text(f'BBPAIR 1 {self.key}\n{r} {f} 2 2\n1555\n', encoding='ascii')
        for side, rgb in (('original', 64), ('ghost', 192)):
            (folder / side).mkdir()
            for i in range(2):
                header = struct.pack('<2sI4xIIiiHHII16x', b'BM', 54+64, 54, 40, 4, -4, 1, 32, 0, 64)
                (folder / side / f'{i:04d}.bmp').write_bytes(header + bytes([rgb])*64)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs FFmpeg')
    def test_visible_game_to_three_real_mp4s(self):
        real_popen = subprocess.Popen
        launched = []
        (self.captures / 'R2-F999').mkdir(parents=True)  # unrelated folder stays intact
        def launch(command, *args, **kw):
            if command[0] in ('ffmpeg', 'ffprobe'):
                return real_popen(command, *args, **kw)
            self.assertEqual(command, [str(self.exe)])
            self.assertEqual(kw['cwd'], self.game)
            for channel in ('stdin', 'stdout', 'stderr'):
                self.assertEqual(kw[channel], subprocess.DEVNULL)
            env = kw['env']
            self.assertFalse({'bbcf_im_worker', 'BBCF_ROLL5_Data', 'steamappid'} & env.keys())
            self.assertEqual((env['SteamAppId'], env['SteamGameId']), ('586140', '586140'))
            launched.append(env['BBCF_IM_REVIEW_VIDEO'])
            for point in self.expected:
                self.capture(point)
            self.done.write_bytes(b'O')  # pause part way through writing
            return self.process
        def complete(_):
            self.done.write_bytes(b'OK\n')
        stale = {'bbcf_im_worker': '2', 'BBCF_ROLL5_Data': 'test', 'steamappid': 'bad'}
        with patch.dict(os.environ, stale), patch.object(subprocess, 'Popen', launch), \
             patch.object(render.time, 'sleep', complete):
            results = self.execute()
        self.assertEqual(launched, [self.key + self.cache_name[1:17].lower() + self.nonce])
        self.assertEqual([p.stem for p in results], self.expected)
        self.assertTrue(all(p.parent == self.out / 'videos' and p.stat().st_size for p in results))
        self.assertTrue((self.captures / 'R2-F999').is_dir())
        self.assertEqual(json.loads(self.report_path.read_bytes()), self.report)
        self.process.kill.assert_not_called()
        self.process.terminate.assert_not_called()

    def test_managed_build_separate_marker(self):
        import install_im
        (self.game / "BBCF_AutoReview.install.json").touch()
        self.marker.write_bytes(b"old replay marker")
        self.captures = self.review/"Captures"/("job-"+self.nonce)
        def invoke(cmd,**kwargs):
            self.assertEqual(kwargs["env"]["BBCF_IM_REVIEW_STORE"],"1")
            self.assertEqual(cmd,[str(self.game/"copy.exe")])
            for point in self.expected:self.capture(point)
            self.done.write_bytes(b"OK\n")
            return self.process
        def encode(args):
            path=Path(args[3]);path.mkdir(exist_ok=True)
            (path/(args[-1]+".mp4")).write_bytes(b"test")
        with patch.object(install_im,"game_exe",return_value=self.game/"copy.exe"), \
             patch.object(subprocess,"Popen",invoke),patch.object(shutil,"which",return_value=True), \
             patch.object(render.compare_video,"main",encode),patch.object(render,"_close_recorder") as close:
            self.assertEqual(len(self.execute()),3)
            close.assert_called_once_with(self.process)
        self.assertEqual(self.marker.read_bytes(),b"old replay marker")
        self.assertEqual((self.review/("job-"+self.nonce+".txt")).read_bytes(),
                         scoring.markers(dict(self.report,points=self.report["points"][1:])))

    def test_adaptive_pair_checks_the_longer_side(self):
        point = self.expected[0]
        self.capture(point)
        run = self.report['points'][2]['runs'][0]
        run.update(original_length=1, first=0)
        folder = self.captures/point
        (folder/'original'/'0001.bmp').unlink()
        (folder/'pair.txt').write_text(f'BBPAIR 2 {self.key}\n1 200 2 2 1\n1555\n', encoding='ascii')
        render._pair(self.report, self.captures, point)
        (folder/'ghost'/'0001.bmp').write_bytes(b'bad')
        with self.assertRaises(ValueError):
            render._pair(self.report, self.captures, point)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs FFmpeg')
    def test_recover_adaptive_subset_without_space_for_a_new_capture(self):
        point = self.expected[0]
        run = self.report['points'][2]['runs'][0]
        run.update(original_length=3, first=0)
        self.report_path.write_text(json.dumps(self.report), encoding='utf8')
        _, marker, _ = self.previous_job([point], subset=[point])
        folder = self.captures/point
        shutil.copyfile(folder/'original'/'0001.bmp', folder/'original'/'0002.bmp')
        (folder/'pair.txt').write_text(f'BBPAIR 2 {self.key}\n1 200 2 2 3\n1555\n', encoding='ascii')
        with patch.object(shutil,'disk_usage',side_effect=AssertionError), redirect_stdout(StringIO()):
            recovered = render.run(self.game,self.out,self.report,self.cache_name,recover_only=True)
            self.assertEqual([p.stem for p in recovered],[point])
            self.assertEqual(render.completed(self.out,self.report), recovered)
            self.assertEqual(marker.read_text().splitlines(),[f'BBREVIEW 2 {self.key}','1 200 1 80.0 1555 3'])

    def test_disk_estimate_only_counts_pending_sides(self):
        per_frame = 1280*720*4 + 4096
        reserve = 128 << 20
        with patch.object(subprocess, 'Popen') as launch, patch.object(shutil,'which',return_value=True), \
             patch.object(shutil,'disk_usage',return_value=Mock(free=1)):
            with self.assertRaisesRegex(ValueError, '空间不足'):
                self.execute()
            launch.assert_not_called()
        self.assertEqual(render._space_needed(self.report,self.expected), reserve + 12*per_frame)
        run = self.report['points'][2]['runs'][0]
        run.update(original_length=880)
        self.assertEqual(render._space_needed(self.report,self.expected[:1]), reserve + 882*per_frame)
        run.update(original_length=900,length=900)
        self.assertLess(render._space_needed(self.report,self.expected),20<<30)

    def test_preflight_never_launches(self):
        with patch.object(subprocess, 'Popen') as launch:
            self.assertEqual(self.execute(dict(self.report, points=[])), [])
            for overrides in ({'demo': True}, {'replay_id': '0'*16}, {'replay_id': 'abc'},
                              {'side': 0}, {'points': [dict(self.report['points'][0], score=float('nan'))]}):
                with self.assertRaises(ValueError):
                    self.execute(dict(self.report, **overrides))
            self.marker.write_bytes(b'wrong marker')
            with self.assertRaisesRegex(ValueError, '标记'):
                self.execute()
            self.marker.write_bytes(scoring.markers(self.report))
            for path in (self.done, self.captures / self.expected[0],
                         self.out / 'videos' / (self.expected[2] + '.mp4')):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'old')
                with self.assertRaises(ValueError):
                    self.execute()
                self.assertEqual(path.read_bytes(), b'old')
                path.unlink()
            with patch.object(shutil, 'which', side_effect=['ffmpeg', None]):
                with self.assertRaisesRegex(ValueError, 'ffprobe'):
                    self.execute()
            self.cache_name = '../L123456789abcdef0.dat'
            with self.assertRaises(ValueError):
                self.execute()
            launch.assert_not_called()

    def test_receipt_errors_and_timeout_leave_game_running(self):
        for value in (b'ERROR stopped\n', b'OK\nOK\n', b'yes\n', b'x'*1025):
            self.done.write_bytes(value)
            with self.assertRaises(ValueError):
                render._wait(self.process, self.done, 1)
        self.done.write_bytes(b'OK')
        with patch.object(render.time, 'monotonic', side_effect=[0, 1]):
            with self.assertRaises(TimeoutError):
                render._wait(self.process, self.done, 1)
        self.process.poll.return_value = 1
        with self.assertRaisesRegex(ValueError, '退出'):
            render._wait(self.process, self.done, 1)
        self.process.kill.assert_not_called()
        self.process.terminate.assert_not_called()

    def test_well_formed_receipt_but_wrong_top_three(self):
        def launch(*args, **kwargs):
            for key in ('R1-F200', 'R2-F100', 'R3-F450'):
                self.capture(key)
            self.done.write_bytes(b'OK\n')
            return self.process
        with patch.object(subprocess, 'Popen', launch), patch.object(shutil, 'which', return_value='mock'), \
             patch.object(render.compare_video, 'main') as encode:
            with self.assertRaisesRegex(ValueError, '评分'):
                self.execute()
            encode.assert_not_called()
        self.assertFalse((self.out / 'videos').exists())


    def previous_job(self, points, nonce='abababababababab', subset=None):
        (self.game / 'BBCF_AutoReview.install.json').touch()
        self.captures = self.review / 'Captures' / ('job-'+nonce)
        marker = scoring.markers(self.report) if subset is None else render._sheet(self.report, subset)
        note = self.out/('capture-'+nonce+'.txt')
        note.write_text(str(self.captures), encoding='utf8')
        sheet = self.review/('job-'+nonce+'.txt')
        sheet.write_bytes(marker)
        receipt = self.review/(nonce+'.video')
        receipt.write_bytes(b'ERROR Replay changed. Capture cancelled.\n')
        for point in points:
            self.capture(point)
        return note, sheet, receipt

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs FFmpeg')
    def test_v11_black_screen_recover_two_then_request_only_round_two(self):
        # The user's 1.1 control flow. Synthetic frames, same round/frame selection.
        import install_im
        for point, (r, f) in zip(self.report['points'], [(1,1742), (2,606), (1,1569), (3,300)]):
            point.update(id=f'R{r}-F{f}', round=r, frame=f)
        self.report['points'][-1]['score'] = 45
        snapshot = json.dumps(self.report)
        self.report_path.write_text(snapshot, encoding='utf8')
        self.expected = ['R1-F1569','R1-F1742','R2-F606']
        note, sheet, receipt = self.previous_job(self.expected[:2])
        archived = (self.cache/self.cache_name).rename(self.out/self.cache_name)
        self.cache.rmdir()
        (self.captures/'.partial-R2-F606-1-1').mkdir()
        unrelated = self.out/'videos'/'my-clip.mp4'
        unrelated.parent.mkdir()
        unrelated.write_bytes(b'user')
        real = subprocess.Popen
        invoked = []
        def launch(command, *args, **kwargs):
            if command[0] in ('ffmpeg', 'ffprobe'):
                return real(command, *args, **kwargs)
            invoked.append(command)
            self.assertEqual(command, [str(self.exe)])
            self.assertEqual((self.cache/self.cache_name).read_bytes(), archived.read_bytes())
            self.assertEqual(kwargs['env']['BBCF_IM_REVIEW_VIDEO'][-16:], self.nonce)
            current = self.review/('job-'+self.nonce+'.txt')
            self.assertEqual(current.read_bytes(), scoring.markers(dict(self.report, points=[self.report['points'][1]])))
            self.captures = self.review/'Captures'/('job-'+self.nonce)
            self.capture(self.expected[-1])
            self.done.write_bytes(b'OK\n')
            return self.process
        with patch.object(install_im,'game_exe',return_value=self.exe), patch.object(subprocess, 'Popen',launch), \
             patch.object(render,'_close_recorder') as close, redirect_stdout(StringIO()):
            old = render.run(self.game,self.out,self.report,self.cache_name,recover_only=True)
            self.assertEqual([p.stem for p in old],self.expected[:2])
            self.assertFalse(invoked)
            self.assertFalse(self.cache.exists())
            self.assertTrue(all(p.stat().st_size > 100 for p in old))
            saved = [p.read_bytes() for p in old]
            results = self.execute()
            self.assertEqual([p.stem for p in results],self.expected)
            self.assertEqual([p.read_bytes() for p in old],saved)
            shutil.rmtree(self.review/'Captures')
            self.assertEqual(self.execute(),results)
            self.assertEqual(len(invoked),1)
            close.assert_called_once_with(self.process)
        self.assertEqual(self.report_path.read_text(),snapshot)
        self.assertEqual(unrelated.read_bytes(),b'user')
        self.assertEqual(sheet.read_bytes(),scoring.markers(self.report))
        self.assertTrue(note.exists() and receipt.exists())

    def test_recovery_never_overwrites_conflicting_cache(self):
        import install_im
        (self.game/'BBCF_AutoReview.install.json').touch()
        slot = self.cache/self.cache_name
        archived = slot.rename(self.out/self.cache_name)
        slot.write_bytes(b'other replay')
        with patch.object(install_im,'game_exe',return_value=self.exe), patch.object(subprocess,'Popen') as launch, \
             patch.object(shutil,'which',return_value=True):
            with self.assertRaisesRegex(ValueError,'未覆盖'):
                self.execute()
            self.assertEqual(slot.read_bytes(),b'other replay')
            slot.unlink()
            publish = render.files._publish
            def conflict(src, dest):
                self.assertEqual(src.read_bytes(),archived.read_bytes())
                dest.write_bytes(b'concurrent replay')
                publish(src, dest)
            with patch.object(render.files,'_publish',conflict), self.assertRaises(FileExistsError):
                self.execute()
            self.assertEqual(slot.read_bytes(),b'concurrent replay')
            self.assertEqual(list(self.cache.iterdir()),[slot])
            launch.assert_not_called()

    def test_aborted_batch_keeps_completed_pair_but_not_stage(self):
        import install_im
        (self.game/'BBCF_AutoReview.install.json').touch()
        self.captures = self.review/'Captures'/('job-'+self.nonce)
        def invoke(command,**kwargs):
            self.capture(self.expected[0])
            self.capture(self.expected[1])
            (self.captures/self.expected[1]).rename(self.captures/'.partial-R2-F100-1-1')
            self.done.write_bytes(b'ERROR Replay changed. Capture cancelled.\n')
            return self.process
        def encode(args):
            path=Path(args[3]);path.mkdir(exist_ok=True)
            (path/(args[-1]+'.mp4')).write_bytes(b'known')
        with patch.object(install_im,'game_exe',return_value=self.exe), patch.object(subprocess,'Popen',invoke), \
             patch.object(render.compare_video,'main',encode),patch.object(shutil,'which',return_value=True), \
             patch.object(render,'_close_recorder') as close:
            with self.assertRaisesRegex(ValueError, r'已保留 1/3'):
                self.execute()
            close.assert_not_called()
            self.assertEqual([p.stem for p in (self.out/'videos').glob('*.mp4')],self.expected[:1])
            target = self.out/'videos'/(self.expected[0]+'.mp4')
            target.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError,'已有同名视频'):
                self.execute()
            self.assertEqual(target.read_bytes(),b'other')

    def test_recovery_rejects_changed_job_marker_pair_image_and_report(self):
        note, sheet, receipt = self.previous_job(self.expected[:1])
        point = self.captures/self.expected[0]
        pair = point/'pair.txt'
        bmp = point/'ghost'/'0001.bmp'
        with patch.object(subprocess,'Popen') as invoke, patch.object(render.compare_video,'main') as encode, \
             patch.object(shutil,'which',return_value=True),redirect_stdout(StringIO()):
            for path, bad in ((note,b'../../different'),(sheet,sheet.read_bytes().replace(b'1555',b'5555')),
                              (receipt,b'OK\nOK\n'),(pair,pair.read_bytes().replace(b'1555',b'1556')),
                              (pair,pair.read_bytes().replace(self.key.encode(),b'0'*16)),
                              (bmp,bmp.read_bytes()[:-1]),(self.report_path,b'{}')):
                original=path.read_bytes()
                path.write_bytes(bad)
                with self.subTest(bad=path):
                    with self.assertRaises(ValueError):
                        render.run(self.game,self.out,self.report,self.cache_name,recover_only=True)
                path.write_bytes(original)
            self.assertFalse((self.out/'videos').exists())
            invoke.assert_not_called()
            encode.assert_not_called()

    def test_singleton_retry_sheet_and_archived_replay_without_cache(self):
        _,_,receipt = self.previous_job(self.expected[-1:],subset=self.expected[-1:])
        receipt.unlink()
        (self.cache/self.cache_name).rename(self.out/self.cache_name)
        self.exe.unlink()
        def encode(args):
            path=Path(args[3]);path.mkdir(exist_ok=True)
            (path/(args[-1]+'.mp4')).write_bytes(b'known')
        with patch.object(subprocess,'Popen') as invoke, patch.object(render.compare_video,'main',encode), \
             patch.object(shutil,'which',return_value=True),redirect_stdout(StringIO()):
            recovered=render.run(self.game,self.out,self.report,self.cache_name,recover_only=True)
            self.assertEqual([p.stem for p in recovered],self.expected[-1:])
            invoke.assert_not_called()
            report = dict(self.report, bot='a different model')
            self.report_path.write_text(json.dumps(report),encoding='utf8')
            with self.assertRaisesRegex(ValueError,'已有同名视频'):
                render.run(self.game,self.out,report,self.cache_name,recover_only=True)

    @unittest.skipIf(os.name=='nt','Windows symlink creation requires privileges')
    def test_rescue_rejects_linked_folder_and_linked_frames(self):
        self.previous_job(self.expected[:1])
        point = self.captures/self.expected[0]
        with patch.object(subprocess,'Popen') as invoke,patch.object(shutil,'which',return_value=True), \
             patch.object(render.compare_video,'main') as encode, redirect_stdout(StringIO()):
            for path in (point, point/'original', point/'ghost'/'0000.bmp',point/'pair.txt'):
                tmp=path.rename(self.root/'untrusted')
                path.symlink_to(tmp,target_is_directory=tmp.is_dir())
                with self.assertRaises(ValueError):
                    render.run(self.game,self.out,self.report,self.cache_name,recover_only=True)
                path.unlink()
                tmp.rename(path)
            invoke.assert_not_called()
            encode.assert_not_called()


if __name__ == '__main__':
    unittest.main()
