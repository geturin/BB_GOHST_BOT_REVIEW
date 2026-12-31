"""Scoring is a review priority heuristic; it is not a calibrated value function."""
from dataclasses import dataclass
from statistics import median
from collections import Counter
import struct

def identity(q):
    data=bytearray(struct.pack('<III',*q.chars,len(q.rounds)))
    for pair in q.rounds:
        data.extend(struct.pack('<I',len(pair)))
        for s in (0,1):data.extend(pair[:,s].astype('<u2').tobytes())
    h=14695981039346656037
    for b in data:h=(h^b)*1099511628211&0xffffffffffffffff
    return f'{h:016x}'

@dataclass(frozen=True)
class State:
    hp:int
    enemy:int
    hit:int=0
    ohit:int=0
    block:int=0
    oblock:int=0
    heat:int=0
    oheat:int=0
    od:int=0
    ood:int=0
    x:int=0
    y:int=0
    ox:int=0
    oy:int=0
    face:int=0
    action:str=''
    oaction:str=''
    clock:int=0
    oclock:int=0
    flags:int=0
    oflags:int=0
    hits:int=0
    ohits:int=0
    combo_damage:int=0
    ocombo_damage:int=0
    def locked(self):return (self.hit>0 and self.flags not in (2,4,8)) or self.block>0
    def dead(self):return self.hp<=0 or self.enemy<=0

def valid(w):return 0<=w<=255 and 1<=w&15<=9

def candidates(baseline,q,stride=45,horizon=120,limit=220):
    """Use baseline fight ticks only. Add lead-ins for pressure and hit events.
    Time-based allocation avoids consuming the entire budget in round one.
    """
    picks={}
    for rd,states in sorted(baseline.items()):
        pair=q.rounds[rd-1]; ticks=sorted(states)
        if not ticks:continue
        last=min(ticks[-1],len(pair)-1)
        def add(i,priority):
            n=min(horizon,last-i)
            if i<=0 or n<min(horizon,30) or i not in states or states[i].dead():return
            # Keep the final frames of a lockout for reversals. Do not score a segment
            # in which the player is continuously in hitstun and has no immediate choice.
            if any(t not in states for t in range(i,i+n+1)):return
            if all(states[t].hit>0 for t in range(i,i+min(n,18))):return
            if not all(valid(int(x)) for x in pair[i-1:i+n].flat):return
            picks[rd,i]=(max(priority,picks.get((rd,i),(0,0))[0]),n)
        for i in ticks:
            now=states[i]; prev=states.get(i-1)
            if (i-ticks[0])%stride==0:add(i,1)
            if not prev:continue
            if (now.hit>0 and prev.hit<=0) or now.hp<prev.hp:
                add(i-18,6); add(i-6,5)
            if now.block>0 and prev.block<=0:
                add(i-10,5); add(i,3)
            if not now.locked() and prev.locked():add(i-4,5);add(i,4)
            if now.oblock>0 and prev.oblock<=0:add(i-3,2)
    # One strongest start per time band first, then further layers if budget permits.
    by={}
    for (rd,f),(priority,n) in sorted(picks.items(),key=lambda v:(-v[1][0],v[0])):
        by.setdefault((rd,f//(stride*3)),[]).append((rd,f,n))
    order=[]
    for k in range(max(map(len,by.values()),default=0)):
        layer=[v[k] for _,v in sorted(by.items()) if k<len(v)]
        if len(order)+len(layer)>limit:
            m=limit-len(order)
            layer=[layer[int((j+.5)*len(layer)/m)] for j in range(m)]
        order.extend(layer)
        if len(order)>=limit:break
    return sorted(order)

def outcome(rows):
    first,last=rows[0],rows[-1]
    hit_by=hit_them=10**6
    cost=0
    for i,(a,b) in enumerate(zip(rows,rows[1:]),1):
        if (b.hp<a.hp and b.block<=0) or b.hit>0>=a.hit:hit_by=min(hit_by,i)
        if (b.enemy<a.enemy and b.oblock<=0) or b.ohit>0>=a.ohit:hit_them=min(hit_them,i)
        cost+=max(0,a.heat-b.heat)
    return dict(dealt=first.enemy-last.enemy,taken=first.hp-last.hp,
                pressured=sum(r.locked() for r in rows[:-1]),heat=round(cost/100),
                ko='双倒' if last.enemy<=0 and last.hp<=0 else '对手倒地 KO' if last.enemy<=0 else '己方倒地 KO' if last.hp<=0 else '无',
                first_hit=hit_them if hit_them<10**6 else None,
                first_taken=hit_by if hit_by<10**6 else None,
                hit_first=hit_them<hit_by,od_spent=any(a.od-b.od>=25000 for a,b in zip(rows,rows[1:])))

def bound(x,cap):return max(-cap,min(cap,x))

def score(ref,branch,inputs,seed,*,independent=False):
    if not ((independent or len(ref)==len(branch)) and len(branch)==len(inputs)+1 and inputs and ref[0]==branch[0]):
        raise ValueError('局面或观察长度不同')
    if any(r.dead() for r in list(ref[:-1])+list(branch[:-1])):raise ValueError('KO 后仍有样本')
    original=outcome(ref);ghost=outcome(branch)
    swing=ghost['dealt']-ghost['taken']-original['dealt']+original['taken']
    relief=original['pressured']-ghost['pressured']
    turn=original['pressured']>=12 and not original['hit_first'] and ghost['hit_first']
    first=next((k for k,(a,b,_) in enumerate(inputs) if a!=b),None)
    if first is not None and ref[:first+1]!=branch[:first+1]:raise ValueError("首次按键分歧前状态不同")
    if first is None and ref!=branch: raise ValueError('输入完全相同但模拟轨迹不同')
    # KO reward is relative. Double KO ranks between win and loss.
    terminal=lambda r:int(r.enemy<=0)-int(r.hp<=0)
    parts=dict(hp=bound(swing/55,55),control=bound(relief*.35,18),counter=18*int(turn),
               heat=bound((original['heat']-ghost['heat'])*.18,15),
               od=8*(int(original['od_spent'])-int(ghost['od_spent'])),
               ko=35*(terminal(branch[-1])-terminal(ref[-1])))
    value=round(bound(sum(parts.values()),100),1)
    if first is None:value=0
    if branch[-1].hp<=0 and ref[-1].hp>0:value=min(value,0)
    return dict(seed=seed,score=value,swing=swing,turn=turn,first=first,length=len(inputs),
                original=original,ghost=ghost,inputs=inputs,parts={k:round(v,2) for k,v in parts.items()})

def aggregate(rd,f,runs):
    if not runs:raise ValueError('无有效分支')
    med=median(r['score'] for r in runs)
    good=sum(r['score']>=15 for r in runs)
    # Pick the lower middle score for even counts, never the luckiest seed.
    idx=sorted(range(len(runs)),key=lambda i:runs[i]['score'])[(len(runs)-1)//2]
    rep=runs[idx]; a,b=rep['original'],rep['ghost']
    value=round(max(0,med)*(.6+.4*good/len(runs)),1)
    seen=len({bytes(x[1] for x in r['inputs']) for r in runs})
    kind='解压反击' if rep['turn'] else '避开致命一击' if a['ko']=='己方倒地 KO' and b['ko']=='无' else '减少受压' if a['pressured']-b['pressured']>=12 else '降低受伤' if a['taken']-b['taken']>b['dealt']-a['dealt'] else '扩大回报'
    note=f"少受 {a['taken']-b['taken']:+d} HP，输出变化 {b['dealt']-a['dealt']:+d} HP，受控帧变化 {b['pressured']-a['pressured']:+d}。"
    if seen<len(runs):note+=f" {len(runs)} 次中有 {seen} 种不同按键序列。"
    return dict(id=f'R{rd}-F{f}',round=rd,frame=f,score=value,kind=kind,reason=note,
                attempts=len(runs),improved=good,median=median(r['swing'] for r in runs),
                representative=idx,distinct=seen,runs=runs)

def shortlist(groups,threshold=20,gap=90):
    out=[]
    for p in sorted(groups,key=lambda p:(-p['score'],p['round'],p['frame'])):
        if not p.get('route') and (p['score']<threshold or p['improved']*2<=p['attempts']):continue
        if any(q['round']==p['round'] and not (q.get('combo') or p.get('combo')) and abs(q['frame']-p['frame'])<gap for q in out):continue
        out.append(p)
    return out

def markers(report):
    if report['demo']:raise ValueError('禁止将演示数据发布到游戏')
    v2=any('original_length' in p['runs'][p['representative']] for p in report['points'])
    rows=[('BBREVIEW 2 ' if v2 else 'BBREVIEW 1 ')+report['replay_id']]
    for p in sorted(report['points'],key=lambda p:(p['round'],p['frame'])):
        r=p['runs'][p['representative']]
        data=bytes(x[1] for x in r['inputs'])
        if not (1<=len(data)<=(900 if v2 else 240) and len(data)==r['length'] and all(map(valid,data))):raise ValueError('分支输入无效')
        if v2 and (type(r.get('original_length')) is not int or not 1<=r['original_length']<=900):
            raise ValueError('原局时长无效')
        extra=' '+str(r['original_length']) if v2 else ''
        rows.append(f"{p['round']} {p['frame']} {report['side']-1} {p['score']:.1f} {data.hex()}{extra}")
    return ('\n'.join(rows)+'\n').encode('ascii')
