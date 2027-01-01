"""Exercise real protocol files, v8 decoding and report rendering with a synthetic worker."""
import csv
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import adaptive
import combo_probe as probe
import combo_studio
import demo
import raw_inputs
import reader
import render
import run_review as files
import scan
import scoring

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def hash_action(action):
    # BotData::HashAction, same 32-bit value in v8, actions.txt and BBSCAN2.
    h = 2166136261
    for byte in action.encode('ascii')[:32]:
        h = ((h ^ byte) * 16777619) & 0xffffffff
    return h


ACTIONS = ['AZcombo1', 'VanishingAttack', 'NmlAtk5B']


def packed(array):
    columns = array.view('u1').reshape(len(array), -1).T
    delta = columns.copy()
    delta[:, 1:] -= columns[:, :-1]
    return delta.tobytes()


def write_frames(bot, source, single=False):
    n = 101
    fr = np.zeros(n, dtype=reader.frame_dt)
    combo = np.zeros(n, dtype=reader.combo_dt)
    fr['round'] = 1
    fr['frame'] = np.arange(n)
    fr['sin'] = fr['oin'] = 5
    fr['s']['hp'] = 10000
    fr['s']['action'] = hash_action(ACTIONS[0])
    fr['o']['hp'] = 10000
    fr['o']['hp'][10:] = 9500
    fr['o']['hitstun'][10:40] = 10
    combo['o']['hits'][10:40] = 1
    if not single:
        fr['s']['action'][18:] = hash_action(ACTIONS[1])
        fr['o']['hp'][20:] = 9300
        combo['o']['hits'][20:40] = 2
    data = zlib.compress(packed(fr)+bytes(n*(49+84+96))+packed(combo)+bytes(n*(80+96)))
    header = reader._HEADER.pack(reader._MAGIC, 8, 1, 0, n, len(data), source.encode(), 0)
    (bot/'frames.bin').write_bytes(header + data)


class Probe(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.game = root / '游戏' / 'BBCF_ReFrame'
        self.out = root / '复测报告'
        self.ai = self.game / 'BBCF_IM' / 'ReplayAI'
        self.bot = self.ai / 'Bots' / '12345_22'
        self.bot.mkdir(parents=True)
        (self.game / 'dinput8.dll').write_bytes(b'BBSCAN2')
        (self.bot / 'bot.ini').write_text('[Bot]\nName=AZ\nCharacter=22\nSteamId=12345\nReplays=1\n')
        (self.bot / 'model.bin').write_bytes(b'weight')
        (self.bot / 'actions.txt').write_text(''.join(f'{hash_action(a):08X}\t{a}\n' for a in ACTIONS))
        self.raw = demo.example_bytes(chars=(0, 22))
        self.q = raw_inputs.decode(self.raw)
        self.source = next(s for s in files._aliases(self.raw) if not s.startswith('L'))
        self.cache = self.game.parent / 'BBCF_IM' / 'ReplayAI' / 'Cache'
        self.cache.mkdir(parents=True)
        (self.cache / self.source).write_bytes(self.raw)
        write_frames(self.bot, self.source)
        self.single = False
        self.calls = []

    def worker(self, exe, worker):
        path = Path((self.ai.parent / f'replayai_worker_{worker}.txt').read_text(encoding='utf8').strip())
        plan = path.read_text()
        self.assertNotIn('defend', plan)
        self.assertIn(f'seat {self.q.players[1]}\n', plan)
        tasks = [line.split() for line in plan.splitlines() if line.startswith('@')]
        self.calls.append(len(tasks))
        restores = 0
        with files._sidecar(path, '.out.csv').open('w', newline='') as stream:
            rows = csv.writer(stream)
            columns = (files.HEADER + ',' + adaptive.COLUMNS).split(',')
            rows.writerow(columns)
            for index, name, *windows in tasks:
                j = int(index[1:])
                for i, token in enumerate(windows):
                    rd, start, kind, size = token.split(':')
                    rd, start, size = int(rd), int(start), int(size)
                    active = kind == 'cfauto'
                    restores += active
                    pair = self.q.rounds[rd-1]
                    prev = int(pair[start-1, 1]) if start else 0
                    end = start+60 if active else 100
                    if active:
                        self.assertEqual((rd, start, size), (1, 10, 90))
                    for f in range(start, end+1):
                        bot = active and f < end
                        decision = {11: 2, 12: 3, 13: 134}.get(f, 5) if bot else -1
                        hit = 10 <= f < 40
                        second = (j != 1 if active else not self.single)
                        action = (3 if active and j == 2 else 2) if f >= 18 and second else 1
                        hp = 10000 if f < 10 else 9300 if second and f >= 20 else 9500
                        valid = 0 if active and j == 3 and f == 11 else prev
                        values = dict(job=j, file=name, window=i, kind=kind, round=rd, frame=f,
                                      bot=int(bot), self_hp=10000, opp_hp=hp,
                                      self_action=f'{hash_action(ACTIONS[action-1]):08X}', opp_action='00000004',
                                      opp_reaction=1 if hit else 0, opp_hitstun=10 if hit else 0,
                                      opp_hits=int(hit) + int(hit and second and f >= 20),
                                      used_input=valid, table_prev=prev, bot_input=decision,
                                      switched=int(bot and f in (10, 15, 48)), src_file=self.source)
                        rows.writerow([values.get(k, 0) for k in columns])
                        prev = decision if bot else int(pair[f, 1])
        files._sidecar(path, '.done').write_text(f'{len(tasks)} {len(tasks)} pid 35 end BBSCAN2 {restores} 0 6\n')
        return SimpleNamespace(pid=35, poll=lambda: 0, wait=lambda timeout: 0)

    def exercise(self, video=False):
        args = ['--game', str(self.game), '--bot', self.bot.name, '--out', str(self.out),
                '--source', self.source, '--frame', '10', '--round', '1', '--trials', '4', '--run']
        if video:
            args.append('--video')
        with patch.object(probe.install_im, 'game_exe', return_value=self.game/'BBCF.exe'), \
             patch.object(probe, 'os', SimpleNamespace(name='nt', path=os.path)), \
             patch.object(files, '_start', self.worker):
            probe.main(args)
        self.assertEqual(self.calls, [1, 4])
        report = json.loads((self.out / 'report.json').read_text(encoding='utf8'))
        self.assertEqual(report['probe'], json.loads((self.out / 'probe.json').read_text(encoding='utf8')))
        self.assertEqual(report['probe']['fingerprint'], combo_studio.fingerprint(self.bot))
        self.assertTrue((self.out / 'report.html').exists())
        self.assertEqual(list((self.ai / 'AutoReview').iterdir()), [])
        self.assertTrue(scoring.markers(report).startswith(b'BBREVIEW 2'))
        self.assertEqual(len(list((self.ai / 'Cache').glob('L*.dat'))), 1)
        self.assertEqual((self.cache / self.source).read_bytes(), self.raw)
        return report

    def test_roundtrip_and_validation(self):
        report = self.exercise()
        d = report['probe']
        self.assertEqual((report['side'], d['trials'], d['valid'], d['matched']), (2, 4, 3, 1))
        self.assertEqual([row['status'] for row in d['runs']], ['matched', 'drop', 'different', 'invalid'])
        self.assertEqual(sum(row['representative'] for row in d['runs']), 1)
        self.assertEqual(d['original_route'], '236C → 236D')
        self.assertEqual([(h['frame'], h['key']) for h in d['original_hits']],
                         [(10, f'{hash_action(ACTIONS[0]):08X}'), (20, f'{hash_action(ACTIONS[1]):08X}')])
        self.assertEqual(d['runs'][0]['az']['presses'], [13])
        self.assertEqual(d['runs'][0]['az']['moves'], [18])
        self.assertEqual(d['runs'][0]['az']['connected'], [20])
        self.assertEqual(d['runs'][0]['switched'], [15])
        self.assertEqual(d['runs'][1]['drop_frame'], 40)
        self.assertEqual(d['runs'][2]['ghost_route'], '236C → 5B')
        for run in report['points'][0]['runs']:
            for i, (own, _, opp) in enumerate(run['inputs']):
                self.assertEqual((opp, own), tuple(self.q.rounds[0][i+10]))
        # The ordinary scanner still rejects in-sample review.
        p = scan.bot_plan(self.bot.name, self.q, 1, self.raw, 42, 900)
        with self.assertRaisesRegex(ValueError, '训练集含待复盘录像'):
            files._training(self.bot, p, self.raw)

    def test_single_and_video_failure(self):
        write_frames(self.bot, self.source, single=True)
        self.single = True
        with patch.object(render, 'run', side_effect=OSError('no video')) as video:
            report = self.exercise(True)
        self.assertEqual(video.call_args.kwargs, {'ids':['R1-F10'], 'context':True})
        self.assertTrue((self.out / 'export-error.txt').exists())
        d = report['probe']
        self.assertEqual((d['mode'], d['continued'], d['matched']), ('continue', 2, 0))
        self.assertEqual([row['status'] for row in d['runs']], ['extended', 'single', 'extended', 'invalid'])

    def test_cache_rejects_mismatches_before_launch(self):
        with self.assertRaises(ValueError):
            probe._cached(self.game, '../other.dat')
        (self.cache / self.source).write_bytes(b'X' * 65536)
        with self.assertRaisesRegex(ValueError, '缓存名不符'):
            self.exercise()
        self.assertEqual(self.calls, [])

    @unittest.skipUnless(sync_playwright and shutil.which('chromium'), 'requires playwright and chromium')
    def test_viewer(self):
        self.exercise()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which('chromium'))
            page = browser.new_page(viewport={'width': 1240, 'height': 850})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.set_default_timeout(3000)
            page.set_content((self.out / 'report.html').read_text(encoding='utf8'))
            self.assertIn('33.3', page.inner_text('#score'))
            self.assertNotIn('改善达标', page.inner_text('body'))
            self.assertIn('236D', page.inner_text('#probeRoute'))
            page.locator('#probeQueue button').nth(1).click()
            self.assertIn('F40', page.inner_text('#reason'))
            self.assertIn('未见', page.inner_text('#probeRoute'))
            page.locator('#probeRoute button').nth(1).click()
            self.assertEqual(page.inner_text('#frame'), 'F20')
            self.assertTrue(page.locator('#probeQueue button').nth(3).is_disabled())
            page.set_viewport_size({'width': 350, 'height': 770})
            self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
            self.assertFalse(errors)
            browser.close()


if __name__ == '__main__':
    unittest.main()
