import unittest,sys,tempfile,struct,hashlib
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import scoring as sc, scan, demo, raw_inputs
from scoring import State as S

class Rules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw=(root/'sample.dat').read_bytes()
        cls.q=raw_inputs.decode(cls.raw)
        cls.report=demo.report()

    def test_demo(self):
        r=self.report
        self.assertEqual(sc.identity(self.q),'56e8e96a2400cfa3')
        self.assertEqual(len(r['points']),6)
        top=r['points'][0]
        self.assertEqual((top['id'],top['kind'],top['improved']),('R2-F683','解压反击',3))
        self.assertFalse(set(['R3-F2471','R2-F711']) & set(p['id'] for p in r['points']))
        with self.assertRaises(ValueError):sc.markers(r)
        for p in r['points']:
            for run in p['runs']:
                a,b=p['frame'],p['round']
                self.assertEqual([[x,y] for x,_,y in run['inputs']],self.q.rounds[b-1][a:a+run['length']].tolist())
            self.assertEqual(sorted(x['score'] for x in p['runs'])[1],p['runs'][p['representative']]['score'])

    def test_inputs(self):
        a=S(10000,10000);b=replace(a,enemy=9200)
        self.assertEqual(sc.score([a,a],[a,a],[[5,5,2]],1)['score'],0)
        for ref,bot,keys in [([a,a],[b,a],[[5,6,2]]),([a,a],[a,b],[[5,5,2]]),
                             ([a,a,b],[a,b,b],[[5,5,2],[2,6,5]])]:
            with self.assertRaises(ValueError):sc.score(ref,bot,keys,1)

    def test_score(self):
        a=S(700,550,od=100000,heat=5000)
        b=replace(a,enemy=500,oblock=4,heat=0,od=0)
        v=sc.score([a,a],[a,b],[[5,6,5]],1)
        self.assertEqual((v['parts']['od'],v['parts']['heat']),(-8,-9))
        self.assertFalse(v['ghost']['hit_first'])
        ko=replace(a,hp=0)
        self.assertLess(sc.score([a,a],[a,ko],[[5,2,5]],1)['score'],0)
        with self.assertRaises(ValueError):sc.score([a,a,a],[a,ko,a],[[5,6,5]]*2,1)

    def test_pick(self):
        a=S(9000,9000)
        ref={i:{j:a for j in range(1,len(pair))} for i,pair in enumerate(self.q.rounds,1)}
        for f in range(610,670):ref[2][f]=replace(a,block=4)
        ref[1].update({i:replace(a,hit=17) for i in range(300,388)})
        allwins=sc.candidates(ref,self.q,stride=45,horizon=120,limit=512)
        self.assertIn((2,600,120),allwins)
        self.assertFalse(any(rd==1 and 300<=f<=370 for rd,f,n in allwins))
        points=sc.candidates(ref,self.q,limit=12)
        self.assertEqual({r for r,f,n in points},{1,2,3})
        self.assertEqual(len(points),12)

    def test_plan(self):
        q=self.q
        for offline in (False,True):
            for s in (0,1):
                re=replace(q,players=(0,0),netplay=False) if offline else q
                p=scan.bot_plan('76561198123456789_'+str(q.chars[s]),re,s,self.raw,42,120)
                text=scan.plan(p,[(2,683,120),(3,399,120)],3).decode()
                self.assertIn(f'seatside {s}' if offline else f'seat {q.players[s]}',text)
                self.assertEqual(text.count('cfscan'),6)
                self.assertNotIn('refscan',text)
                self.assertEqual(len({scan.window_seed(j,i,42) for j in range(3) for i in range(2)}),6)

    def test_compatible(self):
        self.assertFalse(scan.compatible(b''))
        for use_sum in (False,True):
            img=bytearray(4097)
            nt=128;off=nt+88
            img[:2]=b'MZ';img[nt:nt+4]=b'PE\0\0';img[-1]=29
            struct.pack_into('<I',img,60,nt)
            if use_sum:struct.pack_into('<I',img,off,scan.checksum(img,off))
            with patch.object(scan.w,'EXE_SHA256',hashlib.sha256(img).hexdigest()):
                self.assertTrue(scan.compatible(img))
                img[nt+22]|=32
                if use_sum:struct.pack_into('<I',img,off,scan.checksum(img,off))
                self.assertTrue(scan.compatible(bytes(img)))
                img[123]^=1
                self.assertFalse(scan.compatible(img))

    def test_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/'test.plan'
            scan.w._sidecar(file,'.out.csv').write_text('header')
            scan.w._sidecar(file,'.done').write_text('3 3 pid 456 end\nBBSCAN1 60 0 6\n')
            self.assertEqual(scan.receipt(file,456,3,60),6)
            for args in [(456,3,59),(789,3,60),(456,1,60)]:
                with self.assertRaises(ValueError):scan.receipt(file,*args)
