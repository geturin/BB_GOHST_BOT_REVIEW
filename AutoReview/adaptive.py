"""Decision boundaries for BBSCAN2. State at t precedes the input at t."""
from dataclasses import dataclass

NEUTRAL, PRESSURE, PRESSURE_CAP, MAX_FRAMES = 60, 120, 180, 900
COMBO_GAIN = 100
# Flags in BotEval::ReviewFlags; never infer a tech from a timer alone.
HIT, TECH, GUARD, ESCAPE, THROW = 1, 2, 4, 8, 16
COLUMNS='self_reaction,opp_reaction,self_hits,opp_hits,self_combo_damage,opp_combo_damage'


def target(s, enemy):
    return (s.oflags,s.ohit,s.ohits,s.enemy) if enemy else (s.flags,s.hit,s.hits,s.hp)


def reacting(s,enemy):
    flags,stun,hits,hp=target(s,enemy)
    return flags==THROW or (flags==HIT and (stun>0 or hits>0))


def starter(prev,s):
    # First confirmed frame after the common strike. No trade, tech or stale counter.
    return (prev is not None and not s.dead() and s.oflags==HIT and s.ohit>0
            and not reacting(prev,True) and not reacting(s,False)
            and not s.oblock and (s.ohits==1 or (s.ohits==0 and s.enemy<prev.enemy))
            and s.enemy <= prev.enemy and s.hp>=prev.hp)


def candidates(states,q,stride=45,limit=180):
    """Reserve direct post-hit anchors; spread the remaining budget in time."""
    pool={}
    for rd,trace in sorted(states.items()):
        pair=q.rounds[rd-1]
        ticks=sorted(trace)
        playable={}
        for i in reversed(ticks):
            if (0<i<len(pair) and i+1 in trace and not trace[i].dead() and
                all(1<=int(w)&15<=9 and 0<int(w)<=255 for w in pair[i])):
                playable[i]=min(MAX_FRAMES,1+playable.get(i+1,0))
        def add(f,priority):
            n=playable.get(f,0)
            if n<1 or not all(1<=int(w)&15<=9 and 0<int(w)<=255 for w in pair[f-1]):return
            s=trace[f]
            if priority<10:
                if n<min(30,NEUTRAL) and not trace[f+n].dead():return
                if reacting(s,True) or s.oflags==HIT:return
                if all(reacting(trace[k],False) for k in range(f,f+min(18,n))):return
            pool[rd,f]=(max(priority,pool.get((rd,f),(0,0))[0]),n)
        for i in ticks:
            s=trace[i]; prev=trace.get(i-1)
            if starter(prev,s):add(i,10)
            if not (i-ticks[0])%stride:add(i,1)
            if not prev:continue
            if (reacting(s,False) and not reacting(prev,False)) or s.hp<prev.hp:
                add(i-18,7);add(i-6,6)
            if s.block>0>=prev.block:add(i-10,6);add(i,5)
            if not s.locked() and prev.locked():add(i-4,4);add(i,4)
            if s.oblock>0>=prev.oblock:add(i-3,3)
    direct=[];bands={}
    for (r,f),(p,n) in sorted(pool.items(),key=lambda x:(-x[1][0],x[0])):
        if p==10:direct.append((r,f,n))
        else:bands.setdefault((r,f//(stride*3)),[]).append((r,f,n))
    remaining=sum(map(len,bands.values()))
    def spread(xs,n):
        return xs if len(xs)<=n else [xs[int((k+.5)*len(xs)/n)] for k in range(n)]
    take=min(len(direct),max((limit+1)//2,limit-remaining))
    chosen=spread(direct,take)
    # Time bands in each successive layer retain their own priority.
    for k in range(max(map(len,bands.values()),default=0)):
        if len(chosen)>=limit:break
        layer=[v[k] for _,v in sorted(bands.items()) if k<len(v)]
        chosen.extend(spread(layer,limit-len(chosen)))
    return sorted(chosen)


@dataclass(frozen=True)
class End:
    length:int
    scored:int
    reason:str
    phase:str
    incomplete:bool=False


def endpoint(rows):
    """Stop counting at first exit from continuous hit reaction, even on delayed tech.
    Video can continue through knockdown. Never roll the next hit into the old route.
    """
    pressure=False
    last_block=-1
    victim=None
    scored=None
    phase='立回'
    for i,s in enumerate(rows):
        if scored is not None and (s.hp<rows[i-1].hp or s.enemy<rows[i-1].enemy):
            return End(i-1,scored,'再次命中前',phase)
        if s.dead():
            return End(i,i if scored is None else scored,'KO',phase)
        if victim is None:
            if s.block>0 or s.oblock>0:
                last_block=i
                pressure=True
                phase='压制'
            if reacting(s,True) or reacting(s,False):
                victim=reacting(s,True)
                phase='连段' if victim else '受击'
            elif i:
                if not pressure and i>=NEUTRAL:return End(i,i,'立回观察结束',phase)
                if pressure and i>=45 and i-last_block>=18:return End(i,i,'脱离压制',phase)
                if pressure and i>=PRESSURE and i>last_block:return End(i,i,'防御硬直解除',phase)
                if pressure and i>=PRESSURE_CAP:return End(i,i,'压制观察上限',phase)
        if victim is None:continue
        flags,stun,hits,hp=target(s,victim)
        if i:
            oldflags,_,oldhits,oldhp=target(rows[i-1],victim)
            reset=oldhits>0 and hits<oldhits
            if (scored is not None or reset) and (hp<oldhp or hits>oldhits):
                # A reset (including a missed tech) belongs to a new exchange.
                return End(i-1,scored if scored is not None else i-1,'再次命中前',phase)
            if flags in (TECH,GUARD,ESCAPE) or flags not in (HIT,THROW):
                reason={TECH:'受身',GUARD:'转入防御',ESCAPE:'脱离连段'}.get(flags,'受击动作结束')
                return End(i,scored if scored is not None else i,reason,phase)
            if scored is None and (reset or (flags!=THROW and stun<=0)):
                scored=i
    # Round input ends / hard safety bound. A completed score with a truncated
    # knockdown tail is usable, an ongoing combo is not a confirmed improvement.
    n=len(rows)-1
    return End(n,scored if scored is not None else n,'安全上限' if n>=MAX_FRAMES else '录像边界',
               phase,victim is not None and scored is None)


def compare(ref,bot,inputs,seed,previous):
    import scoring
    a,b=endpoint(ref),endpoint(bot)
    if a.incomplete or b.incomplete:raise ValueError('受击仍在持续，录像边界或安全上限截断，未比较')
    if not min(a.length,b.length,a.scored,b.scored)>0:raise ValueError('没有可比较的有效输入')
    direct=starter(previous,ref[0])
    # Verify determinism over the common prefix before allowing unequal ends.
    first=next((k for k,(x,y,_) in enumerate(inputs[:b.length]) if x!=y),None)
    if first is not None and first>=min(a.scored,b.scored):
        if a.scored!=b.scored or ref[:a.scored+1]!=bot[:b.scored+1]:
            raise ValueError('分歧晚于首次结算且状态不同')
    if first is None and (a!=b or ref[:a.length+1]!=bot[:b.length+1]):
        raise ValueError('输入完全相同但模拟轨迹不同')
    # Some hits reduce HP one tick before the full hit reaction. Only
    # recover that opener if the engine still reports the first combo hit.
    opener=0
    if direct:
        opener=previous.enemy-ref[0].enemy
        if not opener and previous.ohits==1 and previous.ocombo_damage==ref[0].ocombo_damage:
            opener=max(0,ref[0].ocombo_damage)
    result=scoring.score(ref[:a.scored+1],bot[:b.scored+1],inputs[:b.scored],seed,independent=True)
    result.update(length=b.length,original_length=a.length,inputs=inputs[:b.length],first=first,
                  phase='命中确认' if direct else ('防守' if ref[0].block>0 or reacting(ref[0],False)
                  else '压制' if ref[0].oblock>0 else '立回'),combo=direct)
    for key,end,rows in [('original',a,ref),('ghost',b,bot)]:
        info=result[key]
        info.update(end=end.reason,scored=end.scored,phase=end.phase)
        if direct:
            info.update(dealt=info['dealt']+opener,
                        opener=opener,
                        hits=max(t.ohits for t in rows[:end.scored+1]))
            info['first_hit']=0
    return result


def route_group(point):
    """Keep resource-neutral, repeated same-opener gains visible on their own scale."""
    runs=point['runs']
    if not runs[0].get('combo'):return
    def gain(r):
        a,b=r['original'],r['ghost']
        return (b['dealt']-a['dealt']>=COMBO_GAIN and b['heat']<=a['heat'] and
                int(b['od_spent'])<=int(a['od_spent']) and max(0,b['taken'])<=max(0,a['taken']))
    useful=[i for i,r in enumerate(runs) if gain(r)]
    route=len(useful)*2>len(runs)
    point.update(combo=True,route=route,better=len(useful))
    if route:
        useful.sort(key=lambda i:runs[i]['swing'])
        point['representative']=useful[(len(useful)-1)//2]
    rep=runs[point['representative']]
    a,b=rep['original'],rep['ghost']
    point['kind']='连段斩杀' if b['ko']=='对手倒地 KO' and a['ko']=='无' else '连段增伤' if route else '连段对比'
    point['reason']=f"相同起手 {a['dealt']} → {b['dealt']} HP，{len(useful)}/{len(runs)} 次同等或更少消耗下增伤至少 {COMBO_GAIN} HP。"
