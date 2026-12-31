"""Offline recording orchestration. Simulated games, real marker and receipt checks."""
from contextlib import redirect_stdout
import ctypes
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import install_im
import render
import scoring
import test_render


class WindowClose(unittest.TestCase):
    def test_skip_modals_and_observe_pid_before_posting(self):
        api = Mock()
        proc = Mock(pid=1234)
        proc.poll.return_value = None
        def enum(fn, _):
            for hwnd in [101,102,103,104,105,106]:
                if not fn(hwnd, 0):
                    break
        def class_name(hwnd, buf, length):
            buf.value = '#32770' if hwnd.value == 102 else 'Window'
            return len(buf.value)
        def owner(hwnd,pid):
            pid._obj.value = 7654 if hwnd.value == 101 else 1234
        api.EnumWindows.side_effect = enum
        api.GetWindowThreadProcessId.side_effect = owner
        api.IsWindowVisible.side_effect = lambda h: h.value != 103
        api.IsWindowEnabled.side_effect = lambda h: h.value != 104
        api.GetWindow.side_effect = lambda h, _: 1 if h.value == 105 else 0
        api.GetClassNameW.side_effect = class_name
        with patch.object(render, 'os', SimpleNamespace(name='nt')), \
             patch.object(ctypes, 'windll', SimpleNamespace(user32=api), create=True), \
             patch.object(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE, create=True), redirect_stdout(StringIO()):
            render._close_recorder(proc)
            api.PostMessageW.assert_called_once()
            handle, message, wparam, lparam = api.PostMessageW.call_args.args
            self.assertEqual((handle.value, message, wparam, lparam), (106,0x10,0,0))
            api.PostMessageW.reset_mock()
            api.IsWindowEnabled.side_effect = lambda h: h.value != 106 and h.value != 104
            render._close_recorder(proc)
            api.PostMessageW.assert_not_called()
        proc.kill.assert_not_called()
        proc.terminate.assert_not_called()


class BatchVideo(unittest.TestCase):
    capture = test_render.Render.capture
    previous_job = test_render.Render.previous_job

    def setUp(self):
        test_render.Render.setUp(self)
        self.real_popen = subprocess.Popen
        self.real_encode = render.compare_video.main
        self.manifest = self.game/'BBCF_AutoReview.install.json'
        self.manifest.touch()
        # Browser order in the reported match. Simulated pairs are only two frames long.
        coords = [(2,1482), (2,1488), (1,1569), (2,1430), (2,354), (2,288), (1,1593),
                  (2,1323), (2,1340), (2,1401), (2,468), (2,496), (2,1208), (2,543),
                  (2,530), (2,329), (2,1011), (1,1608), (2,1307), (2,639), (1,1224),
                  (1,1067), (1,3047), (1,2013), (1,1787), (2,1405), (2,320), (1,932),
                  (2,555), (2,1378), (1,527), (1,531), (2,874), (2,201), (1,1719)]
        shared = self.report['points'][0]
        self.report['points'] = [dict(shared, id=f'R{r}-F{f}', round=r, frame=f, score=98-i)
                                 for i, (r,f) in enumerate(coords)]
        self.all_ids = [p['id'] for p in self.report['points']]
        self.order = [f'R{r}-F{f}' for r,f in sorted(coords)]
        self.snapshot = json.dumps(self.report).encode('utf8')
        self.report_path.write_bytes(self.snapshot)
        self.marker.write_bytes(scoring.markers(self.report))
        self.jobs = []
        self.processes = []
        self.fail_at = self.hang_at = None
        self.force_legacy_pair = False
        self.published = []
        self.acknowledged = []
        self.on_publish = None
        self.break_after = None
        self.early_ok = False
        self.counter = 0
        def start(obj, name, **kwargs):
            mock = patch.object(obj, name, **kwargs)
            self.addCleanup(mock.stop)
            return mock.start()
        start(install_im, 'game_exe', return_value=self.exe)
        start(shutil, 'which', return_value='mock')
        self.space = start(shutil, 'disk_usage', return_value=Mock(free=200<<30))
        start(render.secrets, 'token_hex', side_effect=self.nonce_for_game)
        self.launch = start(subprocess, 'Popen', side_effect=self.simulate)
        self.closed = start(render, '_close_recorder')
        self.encoder = start(render.compare_video, 'main', side_effect=self.encode)

    def nonce_for_game(self, n):
        self.assertEqual(n, 8)
        self.counter += 1
        return f'{self.counter:016x}'

    def encode(self, args):
        dest = Path(args[3])
        dest.mkdir(exist_ok=True)
        with (dest/(args[-1]+'.mp4')).open('xb') as fp:
            fp.write(b'synthetic recording')

    def simulate(self, command, cwd, env, **kwargs):
        self.assertEqual(command, [str(self.exe)])
        self.assertEqual(cwd, self.game)
        nonce = env['BBCF_IM_REVIEW_VIDEO'][-16:]
        self.assertEqual(env['BBCF_IM_REVIEW_STORE'], '1')
        marker = (self.review/f'job-{nonce}.txt').read_bytes()
        rows = [row.split() for row in marker.decode().splitlines()[1:]]
        ids = [f'R{r[0]}-F{r[1]}' for r in rows]
        extended = marker.startswith(b'BBREVIEW 3 ')
        self.assertEqual(marker, render._sheet(self.report, ids, context=extended))
        self.jobs.append(ids)
        self.captures = self.review/'Captures'/('job-'+nonce)
        proc = Mock()
        proc.wait.return_value = 0
        self.processes.append(proc)
        receipt = self.review/(nonce+'.video')
        if extended:
            self.assertEqual(env.get('BBCF_IM_REVIEW_STREAM'), '1')
            self.assertTrue(1 <= len(ids) <= 512)
            proc.poll.side_effect = self.stream_poll(receipt, rows)
        else:
            self.assertNotIn('BBCF_IM_REVIEW_STREAM', env)
            self.assertTrue(1 <= len(ids) <= 3)
            error = len(self.jobs) == self.fail_at
            for key in (ids[:1] if error else ids):
                self.capture(key)
            receipt.write_bytes(b'ERROR interrupted\n' if error else b'OK\n')
            proc.poll.return_value = None
            if len(self.jobs) == self.hang_at:
                proc.wait.side_effect = subprocess.TimeoutExpired(command, 60)
        return proc

    def stream_poll(self, receipt, rows):
        """Publish one pair per acknowledgement, including a barrier before final OK."""
        self.assertTrue(all(len(row) == 9 for row in rows))
        rows = sorted(rows,key=lambda r:(int(r[0]), int(r[1])-int(r[6]), int(r[1])))
        ids = [f'R{r[0]}-F{r[1]}' for r in rows]
        captures = self.captures
        completed = 0
        waiting = None
        idle = 0

        def poll():
            nonlocal waiting, completed, idle
            if receipt.exists() or (captures/'.stop').exists():
                return None
            captures.mkdir(parents=True, exist_ok=True)
            if waiting is not None:
                key, original_pair = waiting
                ack = captures/('.ok-'+key)
                if not ack.exists():
                    idle += 1
                    self.assertLess(idle, 50, f'No acknowledgement for {key}')
                    return None
                self.assertEqual(ack.read_bytes(),b'')
                self.assertEqual((captures/key/'pair.txt').read_bytes(), original_pair)
                self.assertFalse(list((captures/key).rglob('*.bmp')), 'frame cleanup must precede ACK')
                # The game may proceed only once that exact video, report and
                # actual context lengths have a valid persistent receipt.
                render._stamp(self.snapshot, self.out/'videos-context'/(key+'.mp4'))
                self.acknowledged.append(key)
                completed += 1
                waiting = None
                idle = 0
            if self.break_after == completed:
                receipt.write_bytes(b'ERROR interrupted\n')
            elif completed == len(ids) or self.early_ok:
                receipt.write_bytes(b'OK\n')
            else:
                key = ids[completed]
                self.assertFalse((captures/('.ok-'+key)).exists())
                self.capture(key)
                if not self.force_legacy_pair:
                    self.extend_pair(key)
                self.published.append(key)
                if self.on_publish:
                    self.on_publish(captures/key)
                waiting = key, (captures/key/'pair.txt').read_bytes()
            return None
        return poll

    def setup_context(self, coords=None):
        if coords:
            points = []
            for frame, first in coords:
                run = dict(self.report['points'][0]['runs'][0], first=first, length=first+2,
                           original_length=first+2, inputs=[[5,5,3]]*first+[[5,21,3],[5,85,3]])
                points.append(dict(round=1,frame=frame,id=f'R1-F{frame}',score=50,
                                   representative=0,runs=[run]))
            self.report['points'] = points
        else:
            for p in self.report['points']:
                p['runs'][0]['first'] = 0
        self.snapshot = json.dumps(self.report).encode('utf8')
        self.report_path.write_bytes(self.snapshot)
        self.marker.write_bytes(scoring.markers(self.report))

    def extend_pair(self, ident):
        p = next(p for p in self.report['points'] if p['id']==ident)
        lead, a, b = render.selection.context_lengths(self.report,p)
        # Simulate tails cut short by KO. The viewer needs recorded, not planned, tails.
        a, b = min(a,1), min(b,2)
        run = p['runs'][0]
        inputs = bytes(x[1] for x in run['inputs']).hex()
        n = run['length']
        folder = self.captures/ident
        (folder/'pair.txt').write_text(f'BBPAIR 3 {self.key}\n'
            f'{p["round"]} {p["frame"]} 2 {n} {n} {lead} {a} {b}\n{inputs}\n',encoding='ascii')
        for side,tail in [('original',a),('ghost',b)]:
            source = (folder/side/'0001.bmp').read_bytes()
            for i in range(2,lead+n+tail):
                (folder/side/f'{i:04}.bmp').write_bytes(source)

    def extended(self, ids, **kwargs):
        with redirect_stdout(StringIO()):
            return render.run(self.game, self.out, self.report, self.cache_name,
                              ids=ids, context=True, **kwargs)

    def execute(self, ids, recover=False):
        with redirect_stdout(StringIO()):
            result = render.run(self.game, self.out, self.report, self.cache_name,
                                ids=ids, recover_only=recover)
        return [p.stem for p in result]

    def test_legacy_all_35_then_resume_across_new_selection(self):
        previous = [self.all_ids[i] for i in (0,1,31)]
        self.assertEqual(self.execute(previous), [self.order[i] for i in range(35)
                                                 if self.order[i] in previous])
        self.assertEqual(len(self.jobs), 1)
        self.processes.clear()  # simulate closing the game between user requests
        self.assertEqual(self.execute(self.all_ids), self.order)
        self.assertEqual(len(self.jobs), 12)
        self.assertEqual([p for job in self.jobs[1:] for p in job],
                         [k for k in self.order if k not in previous])
        for p in self.processes[:-1]:
            p.wait.assert_called_once_with(timeout=60)
            p.terminate.assert_not_called()
            p.kill.assert_not_called()
        self.processes[-1].wait.assert_not_called()
        self.assertEqual(self.closed.call_count, 12)
        self.assertEqual(self.encoder.call_count, 35)
        self.assertEqual([p.stem for p in render.completed(self.out, self.report)], self.order)
        self.assertEqual(self.execute([self.all_ids[33]]), [self.all_ids[33]])
        self.assertEqual(self.execute(self.all_ids), self.order)
        self.assertEqual(len(self.jobs), 12)
        self.assertEqual(self.report_path.read_bytes(), self.snapshot)
        self.assertEqual(self.marker.read_bytes(), scoring.markers(self.report))

    def test_stale_and_invalid_selection_never_launches(self):
        point = self.all_ids[0]
        for ids in [[],[point,point],['R2-F22'],[True],['../../R1-F531'],[[point]],point,
                    (point,),{point},{point:True},False]:
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.execute(ids)
        self.manifest.unlink()
        with self.assertRaisesRegex(ValueError, '安装'):
            self.execute([point])
        self.launch.assert_not_called()
        self.encoder.assert_not_called()

    def test_requested_subset_reuses_other_jobs_without_powerset(self):
        points = self.order[5:8]
        _, sheet, _ = self.previous_job(points, subset=points)
        original = sheet.read_bytes()
        rows = original.splitlines(keepends=True)
        # Validate the whole job even when the modified row is not requested.
        for bad in [original.replace(b'1555', b'2555', 1), b''.join([*rows[:2],rows[1],rows[3]]),
                    b''.join([rows[0],rows[2],rows[1],rows[3]]), original[:-1], original+b'\n',
                    render._sheet(self.report,self.order[5:9])]:
            sheet.write_bytes(bad)
            with self.assertRaisesRegex(ValueError,'没有找到'):
                self.execute([points[-1]], recover=True)
        sheet.write_bytes(original)
        with patch.object(render, '_sheet', side_effect=AssertionError('enumerated subsets')):
            self.assertEqual(self.execute([points[-1]], recover=True), [points[-1]])
            self.assertEqual(self.encoder.call_count, 1)
            self.assertEqual(self.execute(self.all_ids, recover=True), points)
            self.assertEqual(self.encoder.call_count, 3)
        self.launch.assert_not_called()

    def test_failed_second_batch_preserves_complete_pairs_then_retries_only_missing(self):
        self.fail_at = 2
        with self.assertRaisesRegex(ValueError, '已保留 4/7'):
            self.execute(self.order[:7])
        self.assertEqual(self.closed.call_count, 1)
        self.assertEqual([p.stem for p in render.completed(self.out, self.report)], self.order[:4])
        self.assertEqual(self.execute(self.order[:7]), self.order[:7])
        self.assertEqual(self.jobs, [self.order[:3], self.order[3:6], self.order[4:7]])
        self.assertEqual(self.encoder.call_count, 7)

    def test_timeout_does_not_open_second_game_or_terminate_first(self):
        self.hang_at = 1
        with self.assertRaisesRegex(TimeoutError,'正常退出'):
            self.execute(self.order[:5])
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual([p.stem for p in render.completed(self.out, self.report)], self.order[:3])
        self.processes[0].terminate.assert_not_called()
        self.processes[0].kill.assert_not_called()

    def test_reserves_all_pending_frames_and_rechecks_disk_between_games(self):
        self.space.return_value.free = render._space_needed(self.report, self.order[:3])
        with self.assertRaisesRegex(ValueError, '空间不足'):
            self.execute(self.order[:4])
        self.launch.assert_not_called()
        self.space.side_effect = [Mock(free=100<<30),Mock(free=1000)]
        with self.assertRaisesRegex(ValueError, '空间不足'):
            self.execute(self.order[:4])
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual([p.stem for p in render.completed(self.out, self.report)], self.order[:3])

    def test_context_upgrade_keeps_verified_classic_and_returns_mixed_paths(self):
        self.setup_context()
        a,b,c = self.order[:3]
        self.execute([a,b])
        old = self.out/'videos'
        new = self.out/'videos-context'
        classic = {p:p.read_bytes() for p in old.iterdir()}
        paths = self.extended([c,b,a], force_ids=[b])
        self.assertEqual(self.jobs, [[a,b],[b,c]])
        self.assertEqual([p.parent for p in paths],[old,new,new])
        self.assertEqual([render.is_context(p) for p in paths],[False,True,True])
        self.assertEqual({p:p.read_bytes() for p in old.iterdir()},classic)
        self.assertEqual(render.completed(self.out,self.report), paths)
        self.assertEqual(self.extended([a,b,c], force_ids={b,c}),paths)
        self.assertEqual(len(self.jobs),2)
        timing = self.out/f'clip-time-{b}.json'
        self.assertEqual(json.loads(timing.read_bytes()), [60,1,2])
        timing.write_text('[60,2,1]')
        self.assertEqual(render.completed(self.out,self.report), [paths[0],old/paths[1].name,paths[2]])
        with self.assertRaisesRegex(ValueError,'已有同名视频'):
            self.extended([b],force_ids=[b])
        self.assertEqual(self.report_path.read_bytes(), self.snapshot)

    def test_seek_order_with_equal_start_in_one_stream(self):
        self.setup_context([(20,0),(40,0),(100,40),(106,0)])
        ids = [p['id'] for p in self.report['points']]
        a,b,c,d = ids
        self.assertEqual([p.stem for p in self.extended(ids)], ids)
        self.assertEqual(self.jobs, [ids])
        self.assertEqual(self.published,[a,b,d,c])
        self.assertEqual(self.acknowledged, self.published)
        self.assertEqual(json.loads((self.out/f'clip-time-{c}.json').read_bytes()), [20,1,2])
        self.assertEqual(json.loads((self.out/f'clip-time-{a}.json').read_bytes()), [19,1,2])

    def test_context_recovery_rejects_classic_pair_wrong_plan_and_missing_tail(self):
        self.setup_context()
        a,b = self.order[:2]
        _, sheet, _ = self.previous_job([a,b],subset=[a,b])
        with self.assertRaisesRegex(ValueError,'没有找到'):
            self.extended([a],recover_only=True)
        body = render._sheet(self.report,[a,b],context=True)
        sheet.write_bytes(body)
        with self.assertRaisesRegex(ValueError,'没有找到'):
            self.extended([a],recover_only=True)
        self.extend_pair(a)
        sheet.write_bytes(body.replace(b' 60 60 60\n',b' 60 59 60\n'))
        with self.assertRaisesRegex(ValueError,'没有找到'):
            self.extended([a],recover_only=True)
        sheet.write_bytes(body)
        last = self.captures/a/'ghost'/'0063.bmp'
        frame = last.read_bytes()
        last.unlink()
        with self.assertRaisesRegex(ValueError,'没有找到'):
            self.extended([a],recover_only=True)
        last.write_bytes(frame)
        paths = self.extended([a],recover_only=True)
        self.assertEqual([p.stem for p in paths],[a])
        self.assertTrue(render.is_context(paths[0]))
        self.assertTrue(last.is_file())  # A v1.4 job retains ownership of its screenshots.
        self.assertEqual(self.encoder.call_count,1)
        self.launch.assert_not_called()

    def test_context_budget_counts_both_leads_and_rejects_old_dll_pair(self):
        self.setup_context()
        ids = self.order[:1]
        per_frame = 1280*720*4+4096
        expected = render._space_needed(self.report,ids)+240*per_frame
        self.assertEqual(render._space_needed(self.report, ids, context=True),expected)
        self.space.return_value.free = expected-1
        with self.assertRaisesRegex(ValueError,'空间不足'):
            self.extended(ids)
        self.launch.assert_not_called()
        self.space.return_value.free = expected
        self.force_legacy_pair=True
        with self.assertRaisesRegex(ValueError, '版本不符'):
            self.extended(ids)
        self.encoder.assert_not_called()

    def test_stream_all_35_uses_one_launch_and_cleans_only_owned_frames(self):
        self.setup_context()
        # Space for just one pair, plus the recording reserve.
        self.space.return_value.free = render._space_needed(self.report,self.order[:1],context=True)
        old_frame = self.review/'Captures'/'archived'/'0000.bmp'
        old_frame.parent.mkdir(parents=True)
        old_frame.write_bytes(b'archived')
        def preserve_note(folder):
            (folder/'original'/'my-note.txt').write_bytes(b'keep')
        self.on_publish = preserve_note
        clips = self.extended(self.all_ids)
        self.assertEqual([p.stem for p in clips],self.order)
        self.assertEqual(self.jobs,[self.order])
        self.assertEqual(self.published,self.order)
        self.assertEqual(self.acknowledged,self.order)
        self.assertFalse(list(self.captures.rglob('*.bmp')))
        self.assertEqual(old_frame.read_bytes(),b'archived')
        for key in self.order:
            self.assertEqual((self.captures/key/'original'/'my-note.txt').read_bytes(),b'keep')
        self.assertEqual(len(list(self.captures.rglob('pair.txt'))),35)
        self.assertEqual(self.encoder.call_count,35)
        self.closed.assert_called_once_with(self.processes[0])
        self.assertEqual(self.extended(self.all_ids),clips)
        self.assertEqual(len(self.jobs),1)

    def test_stream_preflight_reserves_largest_not_first_or_total_pair(self):
        self.setup_context([(10,0),(98,0),(208,0),(408,0)])
        ids=[p['id'] for p in self.report['points']]
        peak = (128 << 20) + (2*(60+2+60))*(1280*720*4+4096)
        self.space.return_value.free = peak-1
        with self.assertRaisesRegex(ValueError,'空间不足'):
            self.extended(ids)
        self.launch.assert_not_called()
        self.space.return_value.free = peak
        self.assertEqual([p.stem for p in self.extended(ids)],ids)
        self.assertEqual(self.jobs,[ids])

    def test_bad_pair_stops_game_without_ack_preserves_partial_and_retries(self):
        self.setup_context()
        ids=self.order[:6]
        def corrupt(folder):
            if folder.name == ids[2]:
                pair=folder/'pair.txt'
                pair.write_bytes(pair.read_bytes().replace(b'1555',b'1515'))
        self.on_publish=corrupt
        with self.assertRaises((ValueError, OSError)):
            self.extended(ids)
        self.assertEqual(self.acknowledged,ids[:2])
        self.assertEqual(self.published,ids[:3])
        self.assertEqual([p.stem for p in render.completed(self.out,self.report)],ids[:2])
        failed = self.captures/ids[2]
        self.assertTrue((failed/'original'/'0000.bmp').is_file())
        self.assertFalse((self.captures/('.ok-'+ids[2])).exists())
        self.assertEqual((self.captures/'.stop').read_bytes(),b'')
        self.processes[0].kill.assert_not_called()
        self.processes[0].terminate.assert_not_called()
        self.on_publish=None
        self.assertEqual([p.stem for p in self.extended(ids)],ids)
        self.assertEqual(self.jobs,[ids,ids[2:]])
        self.assertEqual(self.acknowledged, ids)
        self.assertTrue((failed/'original'/'0000.bmp').is_file())

    def test_encoder_error_keeps_unacknowledged_pair_for_recovery(self):
        self.setup_context()
        ids=self.order[:8]
        def fail_encoding(args):
            if args[-1] == ids[1]:
                raise ValueError('mock encoder failed')
            self.encode(args)
        self.encoder.side_effect=fail_encoding
        with self.assertRaisesRegex(ValueError,'mock encoder failed'):
            self.extended(ids)
        self.assertEqual(self.acknowledged,ids[:1])
        self.assertEqual(self.published,ids[:2])
        self.assertEqual((self.captures/'.stop').read_bytes(),b'')
        self.assertFalse((self.captures/('.ok-'+ids[1])).exists())
        self.assertTrue((self.captures/ids[1]/'ghost'/'0063.bmp').is_file())
        self.encoder.side_effect=self.encode
        self.assertEqual([p.stem for p in self.extended(ids,recover_only=True)],ids[:2])
        self.assertFalse(list((self.captures/ids[1]).rglob('*.bmp')))
        self.assertTrue((self.captures/ids[1]/'pair.txt').is_file())
        self.assertEqual(self.jobs,[ids])
        self.assertEqual([p.stem for p in self.extended(ids)],ids)
        self.assertEqual(self.jobs,[ids,ids[2:]])

    def test_stream_failure_after_three_acks_has_resumable_verified_clips(self):
        self.setup_context()
        ids=self.order[:7]
        self.break_after=3
        with self.assertRaisesRegex(ValueError,'interrupted'):
            self.extended(ids)
        self.assertEqual(self.acknowledged,ids[:3])
        self.assertEqual([p.stem for p in render.completed(self.out,self.report)],ids[:3])
        self.break_after=None
        self.assertEqual([p.stem for p in self.extended(ids)],ids)
        self.assertEqual(self.jobs,[ids,ids[3:]])
        self.assertEqual(self.encoder.call_count,len(ids))

    def test_stream_premature_ok_is_not_a_valid_session(self):
        self.setup_context()
        self.early_ok=True
        with self.assertRaises((ValueError,OSError)):
            self.extended(self.order[:4],timeout=2)
        self.assertEqual(self.acknowledged,[])
        self.encoder.assert_not_called()
        self.assertEqual(render.completed(self.out,self.report),[])

    def test_changed_frame_during_encoding_aborts_before_any_cleanup(self):
        self.setup_context()
        key=self.order[0]
        def swap_frame(args):
            self.encode(args)
            (self.captures/key/'ghost'/'0063.bmp').write_bytes(b'changed frame')
        self.encoder.side_effect=swap_frame
        with self.assertRaises((ValueError,OSError)):
            self.extended([key],timeout=2)
        self.assertEqual((self.captures/'.stop').read_bytes(),b'')
        self.assertFalse((self.captures/('.ok-'+key)).exists())
        self.assertEqual(len(list((self.captures/key).rglob('*.bmp'))),127)
        self.assertEqual((self.captures/key/'ghost'/'0063.bmp').read_bytes(),b'changed frame')
        self.assertEqual(render.completed(self.out,self.report),[])

    def test_stream_rechecks_free_space_before_requesting_another_pair(self):
        self.setup_context()
        ids=self.order[:4]
        self.space.side_effect=[Mock(free=100<<30),Mock(free=0)]
        with self.assertRaises((ValueError,OSError)):
            self.extended(ids,timeout=2)
        self.assertEqual(self.published,ids[:1])
        self.assertEqual(self.acknowledged,[])
        self.assertEqual((self.captures/'.stop').read_bytes(),b'')
        self.assertFalse((self.captures/('.ok-'+ids[0])).exists())
        self.assertEqual([p.stem for p in render.completed(self.out,self.report)],ids[:1])

    @unittest.skipIf(sys.platform=='win32','Windows symlink creation may require additional privileges')
    def test_stream_never_consumes_or_removes_linked_image(self):
        self.setup_context()
        key = self.order[0]
        unrelated = self.root/'unrelated.bmp'
        def replace_image(folder):
            source=folder/'original'/'0000.bmp'
            source.rename(unrelated)
            source.symlink_to(unrelated)
        self.on_publish=replace_image
        with self.assertRaises((ValueError,OSError)):
            self.extended([key], timeout=2)
        self.assertEqual((self.captures/'.stop').read_bytes(),b'')
        self.assertEqual(self.acknowledged,[])
        self.assertTrue((self.captures/key/'original'/'0000.bmp').is_symlink())
        self.assertTrue(unrelated.is_file())
        self.encoder.assert_not_called()

    def test_stream_rejects_stale_ack_before_launch(self):
        self.setup_context()
        key=self.order[0]
        stale=self.review/'Captures'/'job-0000000000000001'
        stale.mkdir(parents=True)
        (stale/('.ok-'+key)).write_bytes(b'')
        (stale/'saved.bmp').write_bytes(b'unrelated')
        with self.assertRaises((ValueError,OSError)):
            self.extended([key],timeout=2)
        self.launch.assert_not_called()
        self.assertEqual((stale/'saved.bmp').read_bytes(),b'unrelated')
        self.assertFalse((stale/'.stop').exists())

    def test_long_v3_sheet_checked_in_full_before_partial_recovery(self):
        self.setup_context()
        ids=self.order[:12]
        active=ids[7]
        _, sheet, _ = self.previous_job([active],subset=ids)
        self.extend_pair(active)
        marker=render._sheet(self.report,ids,context=True)
        rows=marker.splitlines(keepends=True)
        for bad in [marker.replace(b' 60 60 60\n',b' 60 59 60\n',1), marker+rows[-1],
                    b''.join(rows[:-2]+rows[-2:][::-1]), marker[:-1]]:
            sheet.write_bytes(bad)
            with self.assertRaisesRegex(ValueError, '没有找到'):
                self.extended([active],recover_only=True)
        sheet.write_bytes(marker)
        self.assertEqual([p.stem for p in self.extended([active],recover_only=True)],[active])
        self.launch.assert_not_called()

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs FFmpeg')
    def test_recover_context_real_encoder_and_reopen_without_bmps(self):
        self.setup_context()
        a = self.order[0]
        _, sheet, _ = self.previous_job([a],subset=[a])
        sheet.write_bytes(render._sheet(self.report,[a],context=True))
        self.extend_pair(a)
        with patch.object(subprocess, 'Popen', self.real_popen), \
             patch.object(render.compare_video, 'main', self.real_encode):
            path, = self.extended([a], recover_only=True)
            stream, = render.compare_video.probe(path,'-count_frames','-show_streams')['streams']
        self.assertEqual(int(stream['nb_read_frames']), 64)  # 60 lead + 2 core + 2 tail
        self.assertEqual(path, self.out/'videos-context'/(a+'.mp4'))
        self.assertEqual(json.loads((self.out/f'clip-time-{a}.json').read_bytes()), [60,1,2])
        shutil.rmtree(self.captures)
        self.assertEqual(self.extended([a],force_ids=[a]), [path])
        self.assertEqual(render.completed(self.out,self.report), [path])
        path.rename(self.out/'other.mp4')
        self.assertEqual(render.completed(self.out,self.report), [])
        self.launch.assert_not_called()
        self.encoder.assert_not_called()

    def test_force_ids_require_context_and_request_membership(self):
        a,b = self.order[:2]
        for ids in [[a,a], a, [b], [True], {'wrong'}]:
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError,'重录点'):
                self.extended([a],force_ids=ids)
        with self.assertRaisesRegex(ValueError,'重录点'):
            render.run(self.game,self.out,self.report,self.cache_name,ids=[a],force_ids=[a])
        self.launch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
