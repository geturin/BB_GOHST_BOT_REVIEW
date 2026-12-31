"""Generate the self-contained example. The outcomes and the Ghost input are synthetic."""
import sys
from pathlib import Path
import raw_inputs, scoring as sc, viewer

def example_bytes(seed=0, *, players=(0x110000100000001, 0x110000100000002), chars=(0, 1)):
    """Synthetic input fixture for the parser and the UI. Never play this in BBCF."""
    import struct
    buf = bytearray(raw_inputs.MAX_FILE)
    def put(offset, value):
        struct.pack_into('<I', buf, offset, value)

    for offset in (0x10, 0x304, 0x31c):
        put(offset, 1)
    for offset, player in zip((0x9c, 0x166), players):
        struct.pack_into('<Q', buf, offset, player)
    for offset, char in zip((0x230, 0x234, 0x3b0, 0x41c), chars * 2):
        put(offset, char)
    put(0x18, 1700000000 + seed)
    put(0x840, 3)
    pos = raw_inputs.RLE
    for r, size in enumerate((3539, 5475, 4325, 0, 0, 0)):
        put(0x488 + 0xa0 * r, size)
        put(0x48c + 0xa0 * r, int(r == 1))
        for side in (0, 1):
            words = ((5, 6, 5, 6, 22, 2, 3, 38, 5, 4, 1, 4, 5, 9, 69),
                     (4, 5, 4, 17, 4, 5, 6, 3, 2, 1, 4, 36, 5, 7, 133))[side]
            remaining = size
            k = 0
            while remaining or not k:
                count = min(remaining, 3 + (seed + (seed >> (k % 8)) + k * 7 + r + side) % 15)
                raw_inputs.PAIR.pack_into(buf, pos, words[(k + r + seed) % len(words)], count)
                remaining -= count
                pos += 4
                k += 1
    struct.pack_into('<H', buf, 8, -sum(struct.unpack_from('<456H', buf, 8)) % 65535)
    return bytes(buf)


def report():
    q=raw_inputs.decode(example_bytes())
    def trajectory(hp,damage,taken,pressure,cost):
        return [sc.State(hp-taken*(i>=37),10000-damage*(i>=31),
                  hit=14 if taken and 37<=i<51 else 0,
                  ohit=12 if damage and 31<=i<43 else 0,block=1 if 11<=i<11+pressure else 0,
                  heat=6000-cost*100*(i>=21),od=100000) for i in range(121)]
    # They are synthetic examples, not game data logged at these frames.
    examples=[
      (1,507,11000,(0,1570,19,0),[(0,0,22,0),(0,0,18,0),(0,1100,30,0)]),
      (1,1826,9100,(510,0,0,0),[(2390,0,0,25),(2600,0,0,25),(2340,0,0,0)]),
      (1,2450,8900,(0,0,47,0),[(0,0,9,0),(0,0,5,0),(0,0,10,0)]),
      (2,683,10240,(0,1850,46,0),[(1660,0,8,0),(1330,0,14,25),(1280,0,10,25)]),
      (2,711,10240,(0,1850,39,0),[(1020,0,4,0),(800,0,6,50),(330,0,0,50)]),
      (2,2830,6000,(0,0,91,0),[(0,0,10,0),(0,0,2,0),(0,0,19,0)]),
      (2,4420,860,(0,860,0,0),[(0,0,28,0),(0,0,31,0),(0,0,39,0)]),
      (3,1247,7300,(0,0,53,50),[(0,0,11,0),(0,0,13,0),(0,0,7,0)]),
      (3,2471,5400,(0,680,21,0),[(0,1120,18,0),(2180,0,5,0),(0,1350,9,0)]),
      (3,3666,1800,(0,790,29,0),[(860,0,8,50),(1320,0,18,50),(0,790,27,0)])]
    groups=[]
    for rd,f,hp,original,variants in examples:
        runs=[]
        for j,outcome in enumerate(variants):
            sequence=[1,4,6,2,3,0x23,0x23,5,5,5,6,5][:]
            if not outcome[0]:sequence=[4,1,1,1,4,4,1,7,7,4,1,4]
            keys=[]
            for k,(a,b) in enumerate(q.rounds[rd-1][f:f+120].tolist()):
                g=a if k<j+2 else sequence[k-j-2] if k<j+14 else 5 if k<60 else a
                keys.append([a,g,b])
            ref=trajectory(hp,*original);test=trajectory(hp,*outcome)
            n=next((k for k,t in enumerate(ref) if t.dead() or test[k].dead()),120)
            runs.append(sc.score(ref[:n+1],test[:n+1],keys[:n],42+j))
        groups.append(sc.aggregate(rd,f,runs))
    return dict(demo=True,title='Ghost 复盘实验室',replay_id=sc.identity(q),side=1,
          matchup='Ragna  /  Jin',bot='模拟分支',rounds=list(map(len,q.rounds)),
          tested=len(groups),rejected=0,points=sc.shortlist(groups))
def dynamic_report():
    """A reproducible 3000 vs 3200 teaching example. All inputs and outcomes are synthetic."""
    import adaptive
    from dataclasses import replace
    page=report()
    replay=raw_inputs.decode(example_bytes())
    f=960
    pre=sc.State(10500,10000,heat=5000)
    def series(total,tech):
        rows=[]
        for i in range(401):
            damage=600 if i<55 else 2000 if i<tech-25 else total
            rows.append(replace(pre,enemy=10000-damage,oflags=1 if i<tech else 2,
                         ohit=8,ohits=(1 if i<55 else 2 if i<tech-25 else 3) if i<tech else 0,
                         ocombo_damage=damage if i<tech else 0))
        return rows
    original=series(3000,186)
    runs=[]
    for j,(damage,tech) in enumerate(((3200,287),(3200,263),(3000,164))):
        keys=[[a,a if i<12 else (a^16 if i==12 else [2,3,6,22,5][(i+j)%5]),b]
              for i,(a,b) in enumerate(replay.rounds[0][f:f+400].tolist())]
        r=adaptive.compare(original,series(damage,tech),keys,90+j,pre)
        if r['length']<r['original_length']:
            r['original_tail']=[[a,b] for a,_,b in keys[r['length']:r['original_length']]]
        runs.append(r)
    group=sc.aggregate(1,f,runs)
    adaptive.route_group(group)
    page['points'].append(group)
    page['tested']+=1
    return page

def showcase():
    """Two synthetic pressure tests, scored and verified by the production pipeline.

    The input sequences and combat states below are invented
    for the UI demonstration, including the deliberately incomplete capture.
    """
    import defense
    import defense_moves
    from scan import Tick

    page=dynamic_report()
    # These synthetic trajectories begin before any guard or hit reaction.
    for p in page['points']:
        if not p.get('combo'):p['phase']='立回'
    replay=raw_inputs.decode(example_bytes())
    data=page['defense']=dict(level='standard',events=2,checked=0,tried=0,
                              valid=0,solutions=0,message='',anchors=[])
    lead=defense.LEAD
    n=defense.HORIZON
    for rd,start in ((1,1644),(3,688)):
        pair=replay.rounds[rd-1]
        original=pair[start:start+n,0].tolist()
        kind='防御解除'
        tests=defense_moves.generate(int(replay.chars[0]),False,6000,100000,
                                     original,lead,kind,defense.LEVELS[data['level']][1])
        anchor=defense.Anchor(rd,start,start+lead,kind,4,1,original,tests)

        def ticks(words,taken=0,dealt=0,guard=0,heat=0,od=0,barrier=0):
            frames={}
            prev=int(pair[start-1,0])
            for i in range(n+1):
                contact=i>=lead+7
                state=sc.State(8800-taken*contact,9200-dealt*contact,
                    block=max(0,lead-i)+max(0,lead+7+guard-i)*contact,
                    hit=max(0,lead+41-i) if taken and contact else 0,
                    ohit=max(0,lead+25-i) if dealt and contact else 0,
                    heat=6000-heat*contact,od=100000-od*contact)
                frames[start+i]=Tick(state,int(i<n),words[i] if i<n else -1,
                                     prev,prev,8600-barrier*contact)
                if i<n:prev=words[i]
            return frames

        # At the first event a reversal can beat a follow-up. At the second
        # the player already defended well and the search finds no winner.
        control=ticks(original,taken=1600) if rd==1 else ticks(original,guard=22)
        trace={f:t.state for f,t in control.items()}
        captures=[control]
        for test in tests:
            key,words=test['command'],test['words']
            if key=='623C' and rd==1:
                frames=ticks(words,dealt=1000)
            elif key in ('1','1AB','5→1','4→1'):
                frames=ticks(words,guard=22,barrier=900 if key=='1AB' else 0)
            elif key=='6AB':
                frames=ticks(words,dealt=350,heat=5000)
            elif key=='5ABCD':
                frames=ticks(words,od=100000)
            else:
                frames=ticks(words,taken=1900 if key in ('2A','5A','623C') else 1600)
            if key=='5BC':del frames[start+lead+10]
            captures.append(frames)
        entry,point=defense.summarize(anchor,trace,pair,0,captures)
        data['anchors'].append(entry)
        data['checked']+=1
        data['tried']+=len(entry['options'])
        data['valid']+=sum(o['status']!='invalid' for o in entry['options'])
        if point:
            data['solutions']+=1
            page['points'].append(point)
    page['tested']+=data['checked']
    return page

if __name__=='__main__':
    data=showcase()
    print([(x['id'],x['score'],x['kind']) for x in data['points']])
    viewer.render(data,Path(sys.argv[1]))
