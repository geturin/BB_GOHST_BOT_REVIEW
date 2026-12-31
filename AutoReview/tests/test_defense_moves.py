"""Only the intent of the generated inputs is tested here, not BBCF move execution."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import defense_moves as dm
from characters import CHARACTERS


def cases(name='Ragna', left=False, heat=5000, od=100000, original=None, event=12,
          kind='防御解除', limit=48):
    return dm.generate(CHARACTERS.index(name), left, heat, od,
                       original if original is not None else [0x31]*120,
                       event, kind, limit)


def find(options, cmd):
    return next(o for o in options if o['command']==cmd)


class ProbeInputs(unittest.TestCase):
    def test_all_characters_limits_diversity_and_prefixes(self):
        base=[0x31]*47+[4]*73
        for name in CHARACTERS:
            moves=cases(name,original=base)
            self.assertEqual(len(moves),48)
            self.assertEqual(cases(name,original=base,limit=16),moves[:16])
            self.assertEqual(cases(name,original=base,limit=6),moves[:6])
            self.assertEqual(len({bytes(m['words']) for m in moves}),48)
            cmds={m['command'] for m in moves[:16]}
            self.assertTrue({'1','4','7','1AB','4AB','5→1','5→4','5A','2A','44','5BC',
                             '6AB','5ABCD'}<=cmds)
            for move in moves:
                start=12+move['offset']
                words=move['words']
                self.assertEqual(len(words),120)
                self.assertEqual(words[:start],base[:start])
                self.assertNotEqual(words,base)
                self.assertTrue(all(type(w) is int and 0<w<256 and 1<=(w&15)<=9 for w in words))
        self.assertEqual(base,[0x31]*47+[4]*73)

    def test_ragna_and_jin_press_timing(self):
        for name in ('Ragna','Jin'):
            moves=cases(name)
            m=find(moves[:6],'623C')
            self.assertEqual(m['offset'],-2)
            self.assertEqual(m['words'][10:18],[6,2]+[0x43]*5+[1])
            shifts={m['offset']+2 for m in moves if m['command']=='623C'}
            self.assertTrue(set(range(-5,3))<=shifts)
            self.assertTrue(any(m['words'][10:14]==[6,2,0x43,1] for m in moves))
            pre=cases(name,kind='连续防御')
            self.assertEqual(find(pre[:6],'623C')['offset'],-5)
            self.assertIn('5→1→623C',[m['command'] for m in pre])
            self.assertEqual(find(pre,'5→4→623C')['words'][9:23],[5,5]+[4]*9+[6,2,0x43])

    def test_relative_commands_and_mirroring(self):
        # Each command's prefix stays in the recorded absolute coordinates.
        m=find(cases(left=True,original=[0x33]*120),'623C')
        self.assertEqual(m['words'][:10],[0x33]*10)
        self.assertEqual(m['words'][10:18],[4,2]+[0x41]*5+[3])
        self.assertEqual(find(cases('Lambda',left=True),'22D')['words'][10:13],[2,5,0x82])
        self.assertEqual(find(cases('Nine',left=True),'214D')['words'][10:13],[2,3,0x86])
        for name in CHARACTERS:
            a=cases(name,original=[0x31]*120)
            b=cases(name,original=[0x33]*120,left=True)
            self.assertEqual([(m['name'],m['command'],m['offset']) for m in a],
                             [(m['name'],m['command'],m['offset']) for m in b])
            for x,y in zip(a,b):
                self.assertEqual([dm._mirror(w) for w in x['words']],y['words'])

    def test_resources_chord_edges_and_release(self):
        for heat,od in ((4999,99999),(4999,100000),(5000,99999),(5000,100000)):
            opts=cases(heat=heat,od=od,limit=16)
            commands={m['command'] for m in opts}
            self.assertEqual('6AB' in commands,heat>=5000)
            self.assertEqual('5ABCD' in commands,od>=100000)
        ca=find(cases(),'6AB')
        self.assertEqual(ca['offset'],-4)
        self.assertEqual(ca['words'][8:13],[1,0x36,0x36,0x36,1])
        burst=find(cases(),'5ABCD')
        self.assertEqual(burst['offset'],-1)
        self.assertEqual(burst['words'][11:17],[1,0xf5,0xf5,0xf5,0xf5,1])
        # No repeated press from holding the first 4 of a backdash.
        self.assertEqual(find(cases(original=[4]*120),'44')['words'][9:14],[5,4,5,4,4])

    def test_timed_sequence(self):
        self.assertEqual(dm.sequence([4,2,0x41,0x41,3],True),[[6,1],[2,1],[0x43,2],[1,1]])
        self.assertEqual(dm.sequence([0x31]*3+[4]*19,False),[[0x31,3],[4,19]])

    def test_bounds_and_validation(self):
        self.assertEqual(cases(limit=0),[])
        self.assertEqual(find(cases(event=0,limit=6),'623C')['offset'],0)
        for n in (1,2,5,20,30):
            for event in (0,n-1):
                opts=cases(original=[5]*n,event=event)
                self.assertTrue(all(len(m['words'])==n and 0<=event+m['offset']<n for m in opts))
                self.assertEqual(len({bytes(m['words']) for m in opts}),len(opts))
        for kwargs in [dict(original=[0]*30),dict(original=[0x105]*30),
                       dict(original=[15]*20),dict(event=-1),dict(event=120),dict(limit=49)]:
            with self.assertRaises(ValueError):
                cases(**kwargs)

if __name__=='__main__':
    unittest.main()
