"""Strict matchup pipeline. Optional full trainer smoke uses synthetic v8 segments, never game output."""
import importlib.util, os, struct, sys, tempfile, unittest, subprocess, zlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import ghost_setup as gs, studio
MOD=ROOT.parent/'mod'
if not MOD.is_dir(): MOD=ROOT.parent/'ghost/mod'

class SingleMatchup(unittest.TestCase):
    def test_no_other_roles(self):
        for src in (911000,911001):
            with self.assertRaisesRegex(ValueError,'有效 8 场'):
                gs.corpus(source=src,opponent=1,minimum=30)
            c=gs.corpus(source=src,opponent=1,minimum=5)
            self.assertEqual(len(c.picks),8)
            self.assertTrue(all(p.chars[1-p.side]==1 for p in c.picks))
            with tempfile.TemporaryDirectory() as tmp:
                excluded=Path(tmp)/'holdout.dat'
                excluded.write_bytes(c.picks[0].raw)
                with self.assertRaisesRegex(ValueError,'有效 7 场'):
                    gs.corpus(source=src,opponent=1,minimum=8,exclude=excluded)
                for i,p in enumerate(c.picks):
                    (Path(tmp)/f'{i}.dat').write_bytes(p.raw)
                groups=studio.sources(Path(tmp),by_pair=True)
                self.assertIn((str(c.player),0,'Ragna',8,1),groups)
        env=gs._env(123456,'cpu',False,None,5,0)
        self.assertEqual(env['BBCF_IM_REVIEW_OPPONENT'],'0')
        self.assertEqual(env['BBCF_IM_REVIEW_MINIMUM'],'5')

    @unittest.skipUnless(importlib.util.find_spec('torch'),'requires PyTorch')
    def test_trainer(self):
        script=MOD/'resource/replayai/replayai_train.py'
        if not script.is_file(): self.skipTest("requires patched BB IM trainer")
        def seg(i,opp=1,n=3600,away=False):
            # v8 delta by byte column; neutral held with same action triggers the idle filter.
            columns=bytearray(n*503)
            for f in range(1,n):
                columns[2*n+f]=1
                if f%256==0:columns[3*n+f]=1
                if not away and f%60==0: columns[16*n+f]=1
            if away:columns[4*n]=5
            body=zlib.compress(columns,1)
            return gs.reader._HEADER.pack(gs.reader._MAGIC,8,i%2,opp,n,len(body),f'L{i:016x}.dat'.encode(),0)+body
        with tempfile.TemporaryDirectory() as tmp:
            bot=Path(tmp)/'100123_0';bot.mkdir()
            (Path(tmp)/'0.bin').write_bytes(b'invalid pooled base must be ignored')
            def start(payload,minimum):
                (bot/'frames.bin').write_bytes(payload)
                env=dict(os.environ,**dict(BBCF_IM_REVIEW_MINIMUM=str(minimum),BBCF_IM_REVIEW_OPPONENT='1',
                    BBCF_IM_REVIEW_TRAIN='123456',CUDA_VISIBLE_DEVICES='-1'))
                cmd=[sys.executable,'-B','-c',"import os,sys,runpy;os.cpu_count=lambda:3;runpy.run_path(sys.argv.pop(1),run_name='__main__')",str(script),str(bot),'--epochs','1','--hidden','16','--base-auto',tmp]
                r=subprocess.run(cmd,capture_output=True,env=env,text=True,timeout=120)
                return r.returncode,r.stdout+r.stderr
            five=b''.join(seg(i) for i in range(5))
            for last,why in [(seg(5,2),'wrong_opponent'),(seg(5,n=128),'review_too_few 5/6'),(seg(5,away=True),'review_too_few 5/6')]:
                code,msg=start(five+last,6)
                self.assertIn(why,msg)
                self.assertNotEqual(code,0)
                self.assertFalse((bot/'model.bin').exists())
            code,msg=start(five+seg(5),6)
            self.assertEqual(code,0,msg)
            self.assertIn('DONE trained on 6 replays',msg)
            self.assertTrue(gs._model(bot/'model.bin'))

if __name__=='__main__': unittest.main()
