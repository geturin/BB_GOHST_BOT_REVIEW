"""Single-sided offline, finite pressure-response search. Never calls the bot to choose inputs."""
from dataclasses import dataclass
import secrets
import subprocess

import adaptive
import run_review as w
from run_review import _require as check
import scoring as sc

LEVELS={'off':(0,0),'light':(6,6),'standard':(16,16),'deep':(32,48)}
HORIZON=120
LEAD=12
BATCH=512


def plan(p, rows):
    """One replay, chronologically sorted snapshots. Each row is (round,frame,words)."""
    check(1<=len(rows)<=BATCH,'抗压计划没有有效窗口或超出单批上限')
    tokens=[]; sequences=[]; last=(0,0)
    for rd,f,words in rows:
        check(1<=rd<=5 and 1<=f and f+len(words)<=14400 and (rd,f)>=last,'抗压窗口顺序或范围无效')
        check(1<=len(words)<=180 and all(type(k) is int and sc.valid(k) for k in words),'试招按键无效')
        last=rd,f
        tokens.append(f'{rd}:{f}:dfprobe:{len(words)}')
        sequences.append('probe '+bytes(words).hex())
    seat=f'seat {p.seat}' if p.seat>0 else f'seatside {-p.seat-1}'
    job='@0 '+p.name+' '+' '.join(tokens)
    check(len(job)<16000,'抗压计划超出单行限制')
    header=(f'eval {p.key} {p.char} 1 -1 {p.length}\n{seat}\n'
            f'set realbot 1\nset rewind 1\nset warm 0\nset seed {p.seed}\n')
    body=(header+job+'\n'+'\n'.join(sequences)+'\n').encode('ascii')
    check(len(body)<=262144,'单批抗压计划过大')
    return body


@dataclass
class Anchor:
    rd:int
    start:int
    event:int
    kind:str
    priority:int
    group:int
    original:list
    tests:list

    def rows(self):
        yield self.rd,self.start,self.original
        for test in self.tests:
            yield self.rd,self.start,test['words']


def signals(trace):
    """Only observed guard, its immediate transitions, or loss of guard.
    No guessed defense from a held direction or a neutral hit in isolation.
    """
    last_guard=-999
    group=0
    for f in sorted(trace):
        now,prev=trace[f],trace.get(f-1)
        if now.block>0:
            if f-last_guard>18:group+=1
            last_guard=f
        if prev is None or now.dead():continue
        attacked=(adaptive.reacting(now,False) and not adaptive.reacting(prev,False))
        exposed=now.hp<prev.hp and now.block<=0 and not adaptive.reacting(prev,False)
        if now.block<=0 and (attacked or exposed) and 0<f-last_guard<=18:
            yield f,'防守失误',5,group
        elif prev.block>0 and now.block<=0 and not adaptive.reacting(now,False):
            yield f,'防御解除',4,group
        elif now.block>0 and prev.block<=0:
            yield f,'即将防御',2,group
        elif now.block>prev.block+1 and prev.block>0:
            # Reload during a string may not have a zero-blockstun tick.
            yield f,'连续防御',3,group


def pick(states,q,side,level,occupied=()):
    """Round-robin across rounds and pressure sequences, then fill alternative timings."""
    from defense_moves import generate
    cap,breadth=LEVELS[level]
    reserved=set(occupied); count=0; episodes={}
    for rd,trace in sorted(states.items()):
        pair=q.rounds[rd-1]; last=min(max(trace),len(pair))
        for event,kind,priority,group in signals(trace):
            count+=1
            # Never displace a scored Ghost or combo on the same marker. A
            # slightly earlier save still examines exactly the same event.
            start=next((event-lead for lead in (12,13,14,15,11,10,9,8)
                        if event-lead>=1 and event-lead in trace and (rd,event-lead) not in reserved),None)
            if start is None:continue
            stop=min(start+HORIZON,last)
            if stop-event<30 and not (stop>event+4 and trace.get(stop) and trace[stop].dead()):continue
            if any(k not in trace for k in range(start,stop+1)):continue
            st=trace[start]
            if any(trace[k].face!=st.face for k in range(start,event+1)):continue
            if adaptive.reacting(st,False) or adaptive.reacting(st,True):continue
            if not all(sc.valid(int(x)) for x in pair[start-1:stop].flat):continue
            anchor=Anchor(rd,start,event,kind,priority,group,
                          [int(x) for x in pair[start:stop,side]],[])
            episodes.setdefault(rd,{}).setdefault(group,[]).append(anchor)
    # One high-value event per episode before revisiting it. Spread small
    # budgets across the round instead of always picking its first exchange.
    queues={}
    for rd,groups in episodes.items():
        for events in groups.values():
            events.sort(key=lambda x:(-x.priority,x.event))
        queues[rd]=[]
        # Limit work even on a dense log. Once the queue contains enough
        # mutually spaced entries, later candidates cannot make the shortlist.
        distinct=[]
        for depth in range(max(map(len,groups.values()))):
            if len(distinct)>=cap:break
            layer=[g[depth] for g in groups.values() if len(g)>depth]
            while layer and len(distinct)<cap:
                # Sample the center, then farthest uncovered times.
                previous=queues[rd]
                chosen=max(layer,key=lambda a:(a.priority,min((abs(a.event-p.event) for p in previous),
                                                               default=-abs(a.event-len(q.rounds[rd-1])//2))))
                queues[rd].append(chosen);layer.remove(chosen)
                if all(abs(chosen.event-f)>=6 for f in distinct):distinct.append(chosen.event)
    picked=[]
    while len(picked)<cap and any(queues.values()):
        for rd,pool in queues.items():
            if len(picked)>=cap:break
            while pool:
                a=pool.pop(0)
                if (rd,a.start) in reserved or any(b.rd==rd and abs(b.event-a.event)<6 for b in picked):continue
                s=states[rd][a.start]
                a.tests=generate(int(q.chars[side]),bool(s.face),s.heat,s.od,a.original,
                                 a.event-a.start,a.kind,breadth)
                if not a.tests:continue
                check(len(a.tests)<=breadth and all(len(t['words'])==len(a.original) for t in a.tests),
                      '抗压输入长度与计划不符')
                unique={tuple(a.original)}|{tuple(t['words']) for t in a.tests}
                check(len(unique)==len(a.tests)+1,'抗压搜索存在重复输入')
                reserved.add((rd,a.start))
                picked.append(a);break
    return count,sorted(picked,key=lambda a:(a.rd,a.start))


def batches(anchors):
    current=[];total=0
    for a in anchors:
        n=1+len(a.tests)
        if current and total+n>BATCH:
            yield current
            current=[];total=0
        current.append(a);total+=n
    if current:yield current


def verify(anchor,words,frames,ref,pair,side,control=None):
    """Require exact applied words and an identical trajectory before divergence."""
    import scan
    start=anchor.start
    first=next((i for i,(a,b) in enumerate(zip(anchor.original,words)) if a!=b),len(words))
    ticks=[];end=max(frames,default=-1)
    check(start<end<=start+len(words),'抗压窗口缺少终点')
    for i in range(end-start+1):
        f=start+i
        check(f in frames and f in ref,'抗压窗口中途缺帧')
        t=frames[f]
        check(t.barrier is not None,'缺少屏障槽记录')
        if i<=first or control is None:
            if t.state.dead() and ref[f].dead():
                check((t.state.hp,t.state.enemy)==(ref[f].hp,ref[f].enemy),'对照 KO 血量不同')
            else:
                check(t.state==ref[f],'原样重放或分歧前的游戏状态不一致')
            if control is not None:
                check(t.barrier==control[i].barrier,'分歧前屏障槽不同')
        if not t.state.dead():
            scan.verify_input(t,words[i-1] if i else int(pair[start-1,side]))
        if f<end:
            check(not t.state.dead() and t.active==1 and t.decision==words[i],'试招与实际按键不同')
        else:
            check(t.active==0 and t.decision==-1 and (i==len(words) or t.state.dead()),
                  '试招提前停止，无法确认结果')
        ticks.append(t)
    if control is None:
        check(len(ticks)==len(words)+1,'原样对照长度不同')
    else:
        check(first<len(ticks)-1,'实际分歧前已结束')
    return ticks


def _metrics(ticks,other,side):
    rows=[t.state for t in ticks]
    info=sc.outcome(rows)
    # Residual stun during guard, tech or escape is not an impact.
    def impact(enemy):
        for i,(prev,now) in enumerate(zip(rows,rows[1:]),1):
            flags,_,_,life=adaptive.target(now,enemy)
            if (now.oblock if enemy else now.block)>0 or flags in (adaptive.GUARD,adaptive.TECH,adaptive.ESCAPE):continue
            if life<adaptive.target(prev,enemy)[3] or (adaptive.reacting(now,enemy) and not adaptive.reacting(prev,enemy)):
                return i
    hit,taken=impact(True),impact(False)
    info.update(first_hit=hit,first_taken=taken,hit_first=hit is not None and (taken is None or hit<taken))
    info.update(barrier=round((ticks[0].barrier-ticks[-1].barrier)/100,1),
                scored=len(rows)-1,phase='防守',
                end='KO' if rows[-1].dead() else '对照结束' if other.dead() else '观察结束',
                guarded=sum(int(s.block>0) for s in rows[:-1]))
    return info


def classify(ref,alt,a,b,at,first=0):
    """Bounded first-order evidence, not proof of a gap or a forced line."""
    hp=a['taken']-b['taken']
    dmg=b['dealt']-a['dealt']
    relief=a['pressured']-b['pressured']
    tail=alt[-18:]
    stable=len(tail)==18 and all(not s.locked() and not adaptive.reacting(s,False) for s in tail)
    safe=alt[-1].hp>0
    win=safe and alt[-1].enemy<=0 and ref[-1].enemy>0
    saved=safe and ref[-1].hp<=0
    more_cost=b['heat']>a['heat'] or b['od_spent']>a['od_spent']
    hit=b['first_hit']
    hit_after=b['hit_first'] and hit is not None and hit>first and hit>=at-4
    counter=(hit_after and dmg>=100 and any(s.block>0 for s in alt[max(0,hit-30):hit]))
    # A different terminal combo in progress is not a clean escape.
    endangered=adaptive.reacting(alt[-1],False) or (alt[-1].hit>0 and alt[-1].flags not in (2,4,8))
    notes=[]
    if b['heat']>a['heat']:notes.append(f"多耗 {b['heat']-a['heat']}% 热量")
    if b['od_spent']>a['od_spent']:notes.append('额外消耗 OD')
    if b['barrier']>a['barrier']+1:notes.append(f"多损失 {b['barrier']-a['barrier']:.1f}% 屏障")
    cost='，'+'，'.join(notes) if notes else ''
    if not safe:
        return 'worse' if ref[-1].hp>0 else 'same','试招后己方 KO'+cost,False
    if win:return 'better','试招后击倒对手'+cost,counter
    if ref[-1].enemy<=0 and alt[-1].enemy>0:return 'worse','错失原局 KO'+cost,False
    if endangered:return ('trade' if hp>0 else 'worse' if hp<0 else 'same'),'结束时仍在受击'+cost,False
    if saved:return 'better','截至原局 KO 时仍存活'+cost,counter
    if hp<0:
        return ('trade' if dmg>0 else 'worse'),f'多受 {-hp} HP'+cost,False
    benefit=''
    if counter:benefit=f'防后反击，多打 {dmg} HP'
    elif hp>=100 and stable:benefit=f'少受 {hp} HP，末段未受控'
    elif relief>=12 and stable and b['first_taken'] is None:
        benefit=f'少受控 {relief} 帧，末段连续 18 帧无受控'
    elif dmg>=100 and hit_after and stable and b['first_taken'] is None:
        benefit=f'提前截击，多打 {dmg} HP'
    if benefit:
        if more_cost or dmg+hp<0:return 'trade',benefit+cost,False
        return 'better',benefit+cost,counter
    if hp>0 or relief>0 or dmg>0:return 'trade','局部改善，未满足安全脱压或反击条件'+cost,False
    if more_cost or relief<0 or dmg<0:return 'worse','受控、输出或资源不如原局'+cost,False
    return 'same','未观察到明显收益'+cost,False


def evaluate(anchor,test,control,ticks,pair,side):
    n=len(ticks)-1
    ref=[t.state for t in control[:n+1]]
    alt=[t.state for t in ticks]
    inputs=[[anchor.original[i],test['words'][i],int(pair[anchor.start+i,1-side])] for i in range(n)]
    run=sc.score(ref,alt,inputs,0)
    check(run['first'] is not None,'没有不同的按键')
    orig=_metrics(control[:n+1],alt[-1],side);trial=_metrics(ticks,ref[-1],side)
    status,reason,counter=classify(ref,alt,orig,trial,anchor.event-anchor.start,run['first'])
    # Do not count a neutral pre-emption as a guard punish. Rank candidates
    # separately from statistical three-seed scores: even a pure escape counts.
    parts=run['parts']
    parts['counter']=18*int(counter)
    parts['escape']=20 if status=='better' else 0
    parts['barrier']=round(sc.bound((orig['barrier']-trial['barrier'])*.15,8),2)
    score=round(sc.bound(sum(parts.values()),100),1)
    if alt[-1].hp<=0:score=min(score,0)
    row=dict(name=test['name'],command=test['command'],offset=test['offset'],
             status=status,reason=reason,result=trial,original=orig,score=score,length=n)
    run.update(name=row['name'],command=row['command'],offset=row['offset'],score=score,
               original=orig,ghost=trial,original_length=n,phase='抗压',turn=counter)
    return row,run


def summarize(anchor,trace,pair,side,frame_sets):
    """Verify the unmodified control before accepting any alternative at that snapshot."""
    from defense_moves import sequence
    out=dict(id=f'R{anchor.rd}-F{anchor.start}',round=anchor.rd,frame=anchor.start,
             event=anchor.event,kind=anchor.kind,length=len(anchor.original),options=[],best=None)
    ref=[trace[f] for f in range(anchor.start,anchor.start+len(anchor.original)+1)]
    out['original']=sc.outcome(ref)
    try:
        control=verify(anchor,anchor.original,frame_sets[0],trace,pair,side)
        out['original']=_metrics(control,ref[-1],side)
    except ValueError as err:
        failure='原样对照未通过。'+str(err)
        control=None
    winning=None
    for i,test in enumerate(anchor.tests):
        try:
            if control is None:raise ValueError(failure)
            ticks=verify(anchor,test['words'],frame_sets[i+1],trace,pair,side,control)
            row,run=evaluate(anchor,test,control,ticks,pair,side)
            if row['status']=='better' and (winning is None or row['score']>winning['score']):
                out['best']=i
                winning=run
        except ValueError as err:
            row=dict(name=test['name'],command=test['command'],offset=test['offset'],
                     score=None,result=None,status='invalid',reason=str(err))
        begin=anchor.event-anchor.start+test['offset']
        row['sequence']=sequence(test['words'][begin:row.get('length')],ref[0].face)
        out['options'].append(row)
    if winning is None:return out,None
    label=out['options'][out['best']]
    point=dict(id=out['id'],round=anchor.rd,frame=anchor.start,defense=True,phase='抗压',
               score=max(0,winning['score']),kind='抗压 · '+label['name'],
               reason=f"{anchor.kind} F{anchor.event}，{label['command']} 从 {label['offset']:+d}F 开始。"+label['reason'],
               attempts=1,improved=1,median=winning['swing'],representative=0,distinct=1,runs=[winning])
    return out,point


def execute(game,out,p,raw,q,training,exe,anchors,index,timeout,network):
    import scan
    rows=[row for a in anchors for row in a.rows()]
    windows=[(rd,f,len(words)) for rd,f,words in rows]
    target=out/f'defense-{index:02d}.plan'
    data=plan(p,rows)
    with target.open('xb') as fp:fp.write(data)
    worker=secrets.randbelow(900000)+100000
    im=game/'BBCF_IM'
    job=w.Checked(exe,im/f'replayai_worker_{worker}.txt',worker,target,data,p,raw,
                  im/'ReplayAI'/'Cache'/p.name,q.rounds,training)
    net=w._run(job,timeout,lambda private,pid,job:scan.receipt(private,pid,1,len(rows),True,True))
    check(net==network,'抗压测试与原局网络版本不一致')
    log=w._sidecar(target,'.out.csv')
    # Keep just one snapshot's options in memory. Bind each CSV group by its
    # actual window id so missing groups cannot slide onto another command.
    stream=scan.stream(log,p.name,windows,1,training,False,True,True)
    pending=next(stream,None)
    record=0
    for a in anchors:
        group=[]
        for _ in a.rows():
            if pending and pending[0]==(0,record):
                group.append(pending[1]);pending=next(stream,None)
            else:group.append({})
            record+=1
        yield group
    check(pending is None,'抗压窗口次序不符')


def search(level,states,game,out,p,raw,q,training,exe,side,timeout,network,points):
    """An optional search never replaces the original analysis if interrupted."""
    data=dict(level=level,events=0,checked=0,tried=0,valid=0,solutions=0,message='',anchors=[])
    winners=[]
    if level=='off':return data,winners
    count,selected=pick(states,q,side,level,{(pt['round'],pt['frame']) for pt in points})
    data['events']=count
    selected=selected[:max(0,512-len(points))]
    if not selected:
        data['message']='本场没有检测到防御硬直事件。' if not count else '本场没有满足时长、朝向与输入校验要求的防守节点。'
        print(data['message'],flush=True)
        return data,winners
    work=list(batches(selected))
    print(f"识别 {count} 个防守时机，抽取 {len(selected)} 处，计划试 {sum(len(a.tests) for a in selected)} 组输入，另做原样对照。",flush=True)
    for index,batch in enumerate(work,1):
        print(f'抗压搜索 {index}/{len(work)} · 核验原局并测试 {sum(len(a.tests) for a in batch)} 种操作与时机…',flush=True)
        try:
            stream=execute(game,out,p,raw,q,training,exe,batch,index,timeout,network)
            checked=[summarize(a,states[a.rd],q.rounds[a.rd-1],side,group)
                     for a,group in zip(batch,stream,strict=True)]
        except (ValueError,OSError,subprocess.SubprocessError) as err:
            data['message']=f'第 {index} 批试招未完成。保留已核验结果和 Ghost 报告。{err}'
            print(data['message'],flush=True)
            break
        for summary,winner in checked:
            data['anchors'].append(summary)
            data['checked']+=1
            data['tried']+=len(summary['options'])
            data['valid']+=sum(row['status']!='invalid' for row in summary['options'])
            if winner:winners.append(winner)
    data['solutions']=len(winners)
    if not data['message'] and not data['valid']:
        data['message']='没有通过对照与按键校验的试招，请查看各节点原因。'
    print(f"抗压搜索 · {data['valid']}/{data['tried']} 个有效分支，{len(winners)} 个节点有改善候选。",flush=True)
    return data,winners
