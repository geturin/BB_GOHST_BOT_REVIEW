import unittest,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import adaptive as flow,scoring as sc,scan,viewer,render,raw_inputs,demo
from dataclasses import replace
S=sc.State
normal=S(10500,10000,heat=5000)
def route(total=3200,tech=289,cap=400):
    out=[]
    for t in range(cap+1):
        damage=600 if t<50 else 1500 if t<tech-10 else total
        out.append(replace(normal,enemy=10000-damage,oflags=flow.HIT if t<tech else flow.TECH,
                           ohit=10,ohits=(1 if t<50 else 2 if t<tech-10 else 3) if t<tech else 0,
                           ocombo_damage=damage if t<tech else 0))
    return out

def compare(ref,bot,prev=normal,at=20):
    return flow.compare(ref,bot,[[5,21 if t>=at else 5,5] for t in range(len(bot)-1)],1,prev)

class Dynamic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q=raw_inputs.read(ROOT/'sample.dat')

    def test_direct_anchor_also_when_ragna_heals(self):
        pre=replace(normal,hp=9700)
        self.assertTrue(flow.starter(pre,route()[0]))
        self.assertFalse(flow.starter(normal,replace(route()[0],hp=9000)))
        s={i:normal for i in range(1700)}
        s.update({i+72:v for i,v in enumerate(route())})
        wins=flow.candidates({1:s},self.q,limit=12)
        self.assertIn((1,72,900),wins)
        self.assertFalse(any(72<f<361 for _,f,_ in wins))
        self.assertTrue(all(n<=900 and n+f<1700 for _,f,n in wins))

    def test_neutral_guard_and_late_confirm(self):
        self.assertEqual(flow.endpoint([normal]*901).length,60)
        guard=replace(normal,block=6)
        self.assertEqual(flow.endpoint([guard]*35+[normal]*100).length,52)
        self.assertEqual(flow.endpoint([guard]*700).length,180)
        self.assertEqual(flow.endpoint([guard]*112+route()).length,401)
        self.assertEqual(flow.endpoint([normal]*60+route()).length,349)
        self.assertEqual(flow.endpoint([normal]*61+route()).length,60)
        self.assertEqual(flow.endpoint([normal]*60+[replace(normal,hp=0)]).reason,'KO')

    def test_direct_routes_and_threshold(self):
        orig=route(3000,186)
        good=compare(orig,route(3200,289))
        self.assertEqual((good['length'],good['original_length']),(289,186))
        self.assertEqual((good['swing'],good['original']['dealt'],good['ghost']['dealt']),(200,3000,3200))
        self.assertEqual(good['ghost']['end'],'受身')
        self.assertTrue(good['combo'])
        neutral=compare(orig,orig)
        group=sc.aggregate(1,110,[good,good,neutral])
        flow.route_group(group)
        self.assertEqual((group['kind'],group['better'],group['score']),('连段增伤',2,2.2))
        self.assertEqual(sc.shortlist([group]),[group])
        worse=compare(orig,[replace(v,heat=0) if i>=50 else v for i,v in enumerate(route())])
        for runs in ([good,neutral,neutral],[worse,worse,good]):
            bad=sc.aggregate(1,110,runs)
            flow.route_group(bad)
            self.assertFalse(sc.shortlist([bad]))
        self.assertFalse(compare(orig,route(),prev=None)['combo'])
        self.assertTrue(flow.starter(replace(normal,enemy=9400,ohits=1,ocombo_damage=600),orig[0]))

    def test_no_reset_damage_or_delayed_ko(self):
        common=route(3000,250)
        for t in range(200,250):
            common[t]=replace(common[199],ohit=0,ohits=0)
        self.assertEqual(flow.endpoint(common).scored,200)
        common[250]=replace(common[249],oflags=flow.TECH)
        r=compare(common,common)
        self.assertEqual((r['length'],r['ghost']['scored'],r['ghost']['dealt']),(250,200,1500))
        for hp in [850,0]:
            changed=common.copy()
            changed[220]=replace(common[219],enemy=hp,ohit=18,ohits=1)
            r=compare(common,changed)
            self.assertEqual((r['length'],r['ghost']['dealt'],r['ghost']['ko']),(219,1500,'无'))
        no_diff=compare(common,common,at=215)
        self.assertEqual(no_diff['score'],0)

    def test_incomplete_and_prefix(self):
        with self.assertRaisesRegex(ValueError,'截断'):
            compare(route(),route(3800,1000,900))
        with self.assertRaisesRegex(ValueError,'截断'):
            compare(route(),route(3000,380,340))
        with self.assertRaisesRegex(ValueError,'状态不同'):
            compare(route(),[replace(s,x=i) for i,s in enumerate(route())])
        r=compare(route(),route(3000,900,900))
        self.assertEqual(r['length'],900)
        both=route(3000,350)
        both[120]=replace(both[119],oflags=flow.GUARD)
        self.assertEqual(flow.endpoint(both).length,120)
        both[120]=replace(both[119],oflags=flow.ESCAPE)
        self.assertEqual(flow.endpoint(both).length,120)

    def test_full_branch_both_orientations_and_side(self):
        for side in [0,1]:
            pair=self.q.rounds[0]
            for original,bot in [(186,290),(290,186)]:
                f=960
                trace={f-1:normal}
                trace.update({i+f:s for i,s in enumerate(route(3000,original))})
                frames={}
                prev=int(pair[f-1,side])
                for i,state in enumerate(route(3200,bot)[:bot+1]):
                    decision=int(pair[f+i,side])^16 if i<bot else -1
                    frames[i+f]=scan.Tick(state,int(i<bot),decision,prev,prev)
                    prev=decision
                r=scan.branch(trace,pair,side,f,400,frames,8,True)
                self.assertEqual((r['length'],r['original_length'],r['swing']),(bot,original,200))
                self.assertEqual(len(r.get('original_tail',[])),max(0,original-bot))
                self.assertEqual(r['inputs'][6][2],int(pair[f+6,1-side]))
                frames[f+4].used=0
                with self.assertRaises(ValueError):scan.branch(trace,pair,side,f,400,frames,8,True)

    def test_neutral_fill_must_be_confirmed_and_in_stun(self):
        pair=self.q.rounds[0];f=955
        table={f+i:normal for i in range(61)}
        def tick(i):
            s=normal if not 8<=i<=20 else replace(normal,hit=8,flags=1,hits=1)
            previous=5 if i else int(pair[f-1,0])
            return scan.Tick(s,int(i<60),-1 if i in (9,60) else 5,previous,previous)
        frames={f+i:tick(i) for i in range(61)}
        self.assertEqual(scan.branch(table,pair,0,f,60,frames,10,True)['fallback'],1)
        frames[f+7].decision=-1
        with self.assertRaises(ValueError):scan.branch(table,pair,0,f,60,frames,10,True)

    def test_v2_video_slot_marker_and_report(self):
        page=demo.dynamic_report()
        viewer._validate(page)
        p=page['points'][-1]
        self.assertEqual((p['better'],p['route']),(2,True))
        page.update(demo=False,settings=dict(adaptive=True))
        self.assertIn(p['id'],render._top(page))
        subset=render._sheet(page,[p['id']])
        self.assertTrue(subset.startswith(b'BBREVIEW 2 '))
        self.assertEqual(len(subset.splitlines()[1].split()[4]),574)
        self.assertEqual(subset.split()[-1],b'186')
        del p['runs'][2]['original_tail']
        with self.assertRaises(ValueError):viewer._validate(page)
