"""Two-pass file, process and report integration. A test double writes synthetic CSVs."""
import csv
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import sys
import unittest
from unittest.mock import patch
import zlib
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import reader, scan, scoring, run_review as w, raw_inputs

class TestScan(unittest.TestCase):
    def test_handoff(self):
        self.exercise(False)

    def test_adaptive_handoff(self):
        self.exercise(True)

    def test_pressure_search(self):
        self.exercise(True, 'standard')

    def test_failed_pressure_preserves_ghost(self):
        self.exercise(True, 'failure')

    def exercise(self,adaptive,depth=None):
        with tempfile.TemporaryDirectory() as t:
            game=Path(t)/'本地测试目录'
            out=Path(t)/'结果'
            im=game/'BBCF_IM'
            ai=im/'ReplayAI'
            training=ai/'Bots'/'76561198123456789_1'
            training.mkdir(parents=True)
            exe=b'SYNTHETIC'
            (game/'BBCF.exe').write_bytes(exe)
            (game/'dinput8.dll').write_bytes(b'Test BBSCAN1 BBSCAN2 BBPROBE1')
            (training/'model.bin').write_bytes(b'stub')
            (training/'bot.ini').write_text('[Bot]\nCharacter=1\nSteamId=76561198123456789\nReplays=1\n')
            z=zlib.compress(bytes(reader._WIDTH))
            header=reader._HEADER.pack(reader._MAGIC,8,1,0,1,len(z),b'L0000000000000000.dat',0)
            (training/'frames.bin').write_bytes(header+z)
            q=raw_inputs.read(root/'sample.dat')
            calls=[]
            def fake_start(exe,worker):
                path=Path((im/f'replayai_worker_{worker}.txt').read_text(encoding='utf8').strip())
                tasks=[x.split() for x in path.read_text().splitlines() if x.startswith('@')]
                attempts=[bytes.fromhex(x.split()[1]) for x in path.read_text().splitlines() if x.startswith('probe ')]
                calls.append(len(tasks))
                if attempts and depth=='failure':raise OSError('模拟读取失败')
                restores=0
                with w._sidecar(path,'.out.csv').open('w',newline='') as f:
                    log=csv.writer(f)
                    log.writerow((w.HEADER+(','+scan.flow.COLUMNS if adaptive else '')+(',self_barrier' if attempts else '')).split(','))
                    for ident,name,*windows in tasks:
                        for i,token in enumerate(windows):
                            rd,start,kind,n=token.split(':')
                            rd,start,n=map(int,(rd,start,n))
                            bot=kind in ('cfscan','cfauto')
                            probing=kind=='dfprobe'
                            restores+=bot or probing
                            pair=q.rounds[rd-1]
                            end=start+(min(60,n) if adaptive else n) if bot else len(pair)-1
                            if probing:
                                end=start+n
                                words=attempts[i]
                                diff=next((start+k for k,x in enumerate(words) if x!=int(pair[start+k,1])),end)
                            for frame in range(start,end+1):
                                row=['0']*len(w.HEADER.split(','))
                                active=bot and frame<end
                                row[:9]=[ident[1:],name,i,kind,rd,frame,int(active),'00000000','00000000']
                                row[9]=10000
                                row[10]=8500 if bot and frame>start+8 else 10000
                                row[19]=row[20]=int(pair[frame-1,1]) if frame else 0
                                if bot and frame>start:row[19]=row[20]=int(row[20])^16
                                row[21]=(int(pair[frame,1])^16) if active else -1
                                if depth and rd==1 and 900<=frame<977:
                                    row[17]=977-frame
                                if probing:
                                    if frame>diff+10:row[17]=0
                                    row[6]=int(frame<end)
                                    row[21]=words[frame-start] if frame<end else -1
                                    if frame>start:row[19]=row[20]=words[frame-start-1]
                                row[36]=''
                                if adaptive:row.extend([0]*6)
                                if probing:row.append(10000)
                                log.writerow(row)
                count=len(tasks)
                protocol='BBPROBE1' if attempts else 'BBSCAN2' if adaptive else 'BBSCAN1'
                w._sidecar(path,'.done').write_text(f'{count} {count} pid 500 end\n{protocol} {restores} 0 6\n')
                return SimpleNamespace(pid=500,poll=lambda:0,wait=lambda timeout:0)
            opts=['--game',str(game),'--out',str(out),'--replay',str(root/'sample.dat'),
                  '--bot',training.name,'--side','2','--limit','12','--run','--install']
            if depth:opts+=['--defense','standard']
            if not adaptive:opts+=['--horizon','120']
            with patch.object(w,'_start',fake_start),patch.object(w,'EXE_SHA256',hashlib.sha256(exe).hexdigest()),\
                 patch.object(scan,'os',SimpleNamespace(name='nt',path=os.path)):
                scan.main(opts)
            self.assertEqual(calls,[1,3,1] if depth else [1,3])
            report=json.loads((out/'report.json').read_text('utf8'))
            if depth:
                self.assertTrue(all(p['attempts']==3 for p in report['points'] if not p.get('defense')))
                self.assertEqual(report['settings']['defense'],'standard')
                d=report['defense']
                self.assertEqual(d['events'],2)
                if depth=='failure':
                    self.assertIn('模拟读取失败',d['message'])
                    self.assertEqual(d['solutions'],0)
                else:
                    self.assertEqual((d['checked'],d['valid'],d['tried']),(2,32,32))
                    self.assertEqual(d['solutions'],1)
                    probe,=[p for p in report['points'] if p.get('defense')]
                    self.assertEqual(probe['runs'][0]['swing'],0)
                    self.assertIn('少受控',probe['reason'])
                    self.assertEqual(report['tested'],14)
                self.assertTrue(any(not p.get('defense') for p in report['points']))
                self.assertEqual((ai/'AutoReview'/(report['replay_id']+'.txt')).read_bytes(),scoring.markers(report))
                self.assertFalse(list(im.glob('replayai_worker_*')))
                self.assertFalse(list(out.glob('*.lock')))
                return
            self.assertEqual((report['side'],report['tested'],report['rejected']),(2,12,0))
            self.assertEqual(len(report['points']),12)
            self.assertTrue(all(p['attempts']==3 and p['distinct']==1 for p in report['points']))
            if adaptive:
                self.assertTrue(scoring.markers(report).startswith(b'BBREVIEW 2 '))
                self.assertTrue(all(r['length']==60 for p in report['points'] for r in p['runs']))
            self.assertIn('Ghost', (out/'report.html').read_text('utf8'))
            self.assertEqual((ai/'AutoReview'/(report['replay_id']+'.txt')).read_bytes(),scoring.markers(report))
            self.assertFalse(list(im.glob('replayai_worker_*')))
            self.assertFalse(list(out.glob('*.lock')))
