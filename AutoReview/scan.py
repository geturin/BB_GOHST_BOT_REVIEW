"""Offline replay review. Generate immutable plans here, execute only with --run."""
import argparse, csv, hashlib, json, os, re, secrets, subprocess, sys
from pathlib import Path
from dataclasses import dataclass
import adaptive as flow
import selection
from collections import Counter
import raw_inputs, replay_meta, run_review as w, scoring as sc, viewer
from run_review import _require as check

def plan(p, windows, trials, ref=False, adaptive=False):
    kind = ('ref' if ref else 'cf')+('auto' if adaptive else 'scan')
    tokens = ' '.join(f'{r}:{f}:{kind}:{n}' for r,f,n in windows)
    check(tokens and len(tokens)<16000,'窗口列表为空或超过 IM 单行长度')
    seat=f'seat {p.seat}' if p.seat>0 else f'seatside {-p.seat-1}'
    header = (f'eval {p.key} {p.char} 1 -1 {p.length}\n{seat}\n'
              f'set realbot 1\nset rewind 1\nset warm 0\nset seed {p.seed}\n')
    return (header+''.join(f'@{j} {p.name} {tokens}\n' for j in range(trials))).encode('ascii')

def receipt(private,pid,jobs,rewinds,adaptive=False,probe=False):
    done = w._read(w._sidecar(private,'.done'),256).decode('ascii').split()
    check(len(done)==9 and done[:6]==[str(jobs),str(jobs),'pid',str(pid),'end','BBPROBE1' if probe else 'BBSCAN2' if adaptive else 'BBSCAN1'],
          '运行未完成、进程号不符或 DLL 版本错误')
    restored,bad,net = map(int,done[6:])
    check(restored==rewinds and not bad and net>0,
          f'快照或模型检查未通过，已还原 {restored}/{rewinds}，异常 {bad}，网络版本 {net}')
    check(w._regular(w._sidecar(private,'.out.csv')).stat().st_size>0,'没有评估日志')
    return net

def execute(game,out,p,raw,q,training,exe,windows,trials,ref,timeout,adaptive=False):
    target=out/('baseline.plan' if ref else 'branches.plan')
    data=plan(p,windows,trials,ref,adaptive)
    with target.open('xb') as fp:fp.write(data)
    worker=secrets.randbelow(900000)+100000
    im=game/'BBCF_IM'
    job=w.Checked(exe,im/f'replayai_worker_{worker}.txt',worker,target,data,p,raw,
                  im/'ReplayAI'/'Cache'/p.name,q.rounds,training)
    net=w._run(job,timeout,lambda private,pid,job:receipt(private,pid,trials,0 if ref else len(windows)*trials,adaptive))
    return w._sidecar(target,'.out.csv'),net

@dataclass
class Tick:
    state:sc.State
    active:int
    decision:int
    used:int
    prev:int
    barrier:int|None=None

def stream(path,name,windows,trials,training,ref,adaptive=False,probe=False):
    # Process one window at a time, including overlapping and early KO windows.
    prev=None
    with path.open('r',encoding='ascii',newline='') as file:
        rows=csv.DictReader(file)
        check(rows.fieldnames==(w.HEADER+(','+flow.COLUMNS if adaptive else '')+(',self_barrier' if probe else '')).split(','),'评估日志列名不符')
        for d in rows:
            check(None not in d and None not in d.values(),'评估日志列数异常')
            job,i,r,f=[int(d[k]) for k in ('job','window','round','frame')]
            key=(job,i)
            check(0<=job<trials and 0<=i<len(windows) and d['file']==name and
                  d['kind']==('dfprobe' if probe else ('ref' if ref else 'cf')+('auto' if adaptive else 'scan')),'任务或录像不符')
            rd,start,n=windows[i]
            check(r==rd and max(0,start-10)<=f<=start+n,'回合或帧超出计划')
            if prev!=key:
                if prev is not None:
                    check(prev<key,'评估顺序异常')
                    yield prev,frames
                frames={};prev=key
            check(f not in frames and (not frames or f>next(reversed(frames))),'重复帧或倒序帧')
            check(not d['src_file'] or d['src_file'] in training,'使用了不在训练清单中的片段')
            h=[int(d[k]) for k in ('self_hp','opp_hp','self_hitstun','opp_hitstun','self_blockstun',
                'opp_blockstun','self_heat','opp_heat','self_od','opp_od','self_x','self_y',
                'opp_x','opp_y','self_facing_left')]
            check(h[-1] in (0,1) and all(re.fullmatch('[a-fA-F0-9]{8}',d[k]) for k in
                  ('self_action','opp_action')),'动作或朝向无效')
            s=sc.State(*h,d['self_action'],d['opp_action'],int(d['self_atime']),int(d['opp_atime']),
                *([int(d[k]) for k in flow.COLUMNS.split(',')] if adaptive else []))
            if adaptive:
                check(s.flags in (0,1,2,4,8,16) and s.oflags in (0,1,2,4,8,16),'非法受击状态')
            frames[f]=Tick(s,*[int(d[k]) for k in ('bot','bot_input','used_input','table_prev')],
                           barrier=int(d['self_barrier']) if probe else None)
        if prev is not None:yield prev,frames

def verify_input(t,expected):
    check(t.prev==expected and 0<=t.used<=65535 and t.used&255==expected&255,
          '录像表或实际上一帧输入不匹配')

def baseline(path,p,q,side,windows,training,adaptive=False):
    states={}
    for (_,i),frames in stream(path,p.name,windows,1,training,True,adaptive):
        rd=windows[i][0]; pair=q.rounds[rd-1]; ticks=states[rd]={}
        for f,t in frames.items():
            check(not t.active and t.decision==-1,'原录像意外被接管')
            if not t.state.dead() and 0<f<=len(pair) and sc.valid(int(pair[f-1,side])):
                verify_input(t,int(pair[f-1,side]))
            ticks[f]=t.state
            if t.state.dead():break
    check(len(states)==len(q.rounds) and all(states.values()),'原录像未覆盖所有回合')
    return states

def window_seed(job,i,seed):
    return ((job*2654435761 ^ i*0x85EBCA6B ^ seed*0x27D4EB2D ^ 0x9E3779B9)&0xffffffff) or 1

def branch(ref,pair,side,start,n,frames,seed,adaptive=False):
    a=[];b=[];inputs=[];neutral=[]
    for f in range(start,start+n+1):
        check(f in ref and f in frames,'窗口缺帧')
        t=frames[f]
        a.append(ref[f]);b.append(t.state)
        # A WriteKoRow footer clones the preceding input. Only its HP is new.
        if t.state.dead():
            check(f>start,'接管时已 KO')
            break
        verify_input(t,inputs[-1][1] if inputs else int(pair[f-1,side]))
        if f==start+n or (adaptive and not t.active):
            if adaptive and f<start+n:
                check(f==max(frames) and f-start>=flow.NEUTRAL,'异常的提前结束')
                # The DLL may stop only after the soft horizon and outside a hit reaction.
                check(not ((t.state.flags|t.state.oflags)&(flow.HIT|flow.THROW)), '受击期间意外中止')
                check(f-start>=flow.PRESSURE or not any(s.block>0 or s.oblock>0 for s in b),'压制期间意外中止')
                check(f-start>=flow.PRESSURE_CAP or max(t.state.block,t.state.oblock)<=0,'防御中意外中止')
            check(t.active==0 and t.decision==-1,'接管没有按计划结束')
            break
        decision=t.decision
        if adaptive and t.active==1 and decision==-1:
            # BotEval itself writes 5 on a miss. The next tick must confirm it.
            neutral.append(f-start)
            decision=5
        check(t.active==1 and sc.valid(decision),'缺少有效 Ghost 输入')
        inputs.append([int(pair[f,side]),decision,int(pair[f,1-side])])
    if adaptive:
        # The engine may already have rewound a short Ghost. Original playback
        # remains independently available all the way to the recorded boundary.
        a=[ref[i] for i in range(start,start+n+1)]
        result=flow.compare(a,b,inputs,seed,ref.get(start-1))
        misses=[k for k in neutral if k<result['length']]
        check(len(misses)<result['length'] and all(flow.reacting(b[k],False) and not b[k+1].dead()
              for k in misses),'可行动时 Ghost 未给出决策，或中立回填无法核对')
        result['fallback']=len(misses)
        if result['original_length']>result['length']:
            result['original_tail']=[[int(pair[i,side]),int(pair[i,1-side])]
                for i in range(start+result['length'],start+result['original_length'])]
        return result
    return sc.score(a,b,inputs,seed)

def evaluate(path,p,q,side,windows,trials,training,states,adaptive=False):
    results=[{} for _ in windows];errors=[{} for _ in windows]
    for (j,i),frames in stream(path,p.name,windows,trials,training,False,adaptive):
        r,start,n=windows[i]
        try:
            results[i][j]=branch(states[r],q.rounds[r-1],side,start,n,frames,window_seed(j,i,p.seed),adaptive)
        except ValueError as ex:errors[i][j]=str(ex)
    groups=[];audit=[]
    for i,(r,f,n) in enumerate(windows):
        runs=results[i]
        bad={j:errors[i].get(j,'无此分支') for j in range(trials) if j not in runs}
        entry={'round':r,'frame':f,'frames':n,'failed':bad,
               'runs':[{k:v for k,v in t.items() if k not in ('inputs','original_tail')} for t in runs.values()]}
        if not bad:
            group=sc.aggregate(r,f,list(runs.values()))
            if adaptive:
                group['phase']=group['runs'][0]['phase']
                flow.route_group(group)
                entry['phase']=group['phase']
                entry['route']=group.get('route',False)
            groups.append(group)
            entry['priority']=group['score']
        audit.append(entry)
    return groups,audit

def save_json(filename,data):
    with filename.open('x',encoding='utf-8') as fp:json.dump(data,fp,ensure_ascii=False,allow_nan=False)

def install(ai,filename,body):
    dest=ai/'AutoReview';dest.mkdir(exist_ok=True);w._local(dest)
    dst=dest/filename
    if os.path.lexists(dst):
        if w._read(dst,2<<20)==body:return
        print(f'已有另一组标记。已保留游戏内旧版，需要换用新结果时请先移走 {dst} 再复制新文件。',flush=True)
        return
    import tempfile
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        temp=Path(folder)/filename;temp.write_bytes(body);w._publish(temp,dst)
    print('已安装标记',dst,flush=True)

def bot_plan(folder,q,side,raw,seed,length):
    m=re.fullmatch(r'([1-9][0-9]{0,17})_([0-9]{1,2})(?:_v([1-9][0-9]?))?',folder)
    check(m,'请使用 Bots 下的目录名，如 76561198000000000_0')
    account,char,v=int(m[1]),int(m[2]),int(m[3] or 0)
    check(account<1<<58 and v<64 and char==q.chars[side],'Ghost 目录或角色不匹配')
    name=next(k for k in w._aliases(raw) if k.startswith('L'))
    p=w.Plan((v<<58)|account,char,length,q.players[side] or -1-side,seed,name,1,1)
    check(p.bot==folder,'模型目录名格式错误')
    return p

def checksum(data,off):
    # Same 16-bit folding as src/Core/LaaExeFlag.h, excluding the checksum itself.
    import numpy as np
    words=np.frombuffer(data,dtype='<u2',count=len(data)//2)
    n=int(words.sum(dtype=np.uint64))-int(words[off//2])-int(words[off//2+1])
    if len(data)%2:n+=data[-1]
    while n>>16:n=(n&65535)+(n>>16)
    return n+len(data)

def compatible(data):
    # BB IM 9 changes the LAA flag on disk. Only compare the normalized bytes
    # in memory, never write the user's executable.
    if hashlib.sha256(data).hexdigest()==w.EXE_SHA256:return True
    if len(data)<128 or data[:2]!=b'MZ':return False
    nt=int.from_bytes(data[60:64],'little')
    off=nt+88
    if nt<64 or nt%2 or len(data)<off+4 or data[nt:nt+4]!=b'PE\0\0' or not data[nt+22]&32:return False
    image=bytearray(data)
    actual=int.from_bytes(image[off:off+4],'little')
    if actual and actual!=checksum(image,off):return False
    image[nt+22]&=~32
    if actual:image[off:off+4]=checksum(image,off).to_bytes(4,'little')
    return hashlib.sha256(image).hexdigest()==w.EXE_SHA256

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('game','replay','out'):parser.add_argument('--'+k,type=Path,required=True)
    parser.add_argument('--bot',required=True)
    parser.add_argument('--side',type=int,choices=(1,2),required=True)
    parser.add_argument('--horizon',type=int,choices=range(30,241),metavar='30..240',
                        help='兼容模式，强制使用固定帧数。默认根据命中和防守状态决定时长')
    for key,default,low,high in (('stride',45,1,600),('limit',180,1,512),
                                ('trials',3,1,9),('threshold',20,1,100),('gap',90,1,600),
                                ('seed',42,1,99999999),('timeout',3600,30,86400)):
        parser.add_argument('--'+key,type=int,default=default,metavar=f'{low}..{high}',choices=range(low,high+1))
    parser.add_argument('--defense',choices=('off','light','standard','deep'),default='off',
                        help='额外抗压试招，仅用于动态时长模式')
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--install',action='store_true')
    parser.add_argument('--scope',choices=selection.SCOPES,default='unique')
    parser.add_argument('--video',action='store_true')
    a=parser.parse_args(argv)
    check(not a.video or (a.run and a.install),'自动录制需一起指定 --run --install --video')
    game=w._local(a.game);exe=w._regular(game/'BBCF.exe');side=a.side-1
    if os.path.lexists(game/'BBCF_AutoReview.install.json'):
        from install_im import game_exe
        exe=game_exe(game)  # Checks build, installed image, user approval if needed, and DLL.
    else:
        check(compatible(w._read(exe,256<<20)),'游戏版本与 Steam build 11073075 不符')
    adaptive=a.horizon is None
    probing=a.defense!='off'
    check(adaptive or not probing,'抗压试招需要动态时长模式，请去掉 --horizon')
    if adaptive:a.horizon=flow.MAX_FRAMES
    dll=w._read(game/'dinput8.dll',96<<20)
    check(not a.video or (b'BBPAIR 3' in dll and 'BBCF_IM_REVIEW_STREAM'.encode('utf-16le') in dll),'请先在工作台更新复盘组件以使用单次启动录制')
    check(not probing or b'BBPROBE1' in dll,'请先在工作台更新复盘组件以启用抗压试招')
    check((b'BBSCAN2' if adaptive else b'BBSCAN1') in dll,'请先在工作台更新复盘组件')
    ai=w._local(game/'BBCF_IM'/'ReplayAI')
    raw=w._read(a.replay,65536);q=raw_inputs.decode(raw)
    offline=not q.netplay and q.players==(0,0)
    online=q.netplay and all(map(replay_meta._account,q.players)) and len(set(q.players))==2
    check(len(raw)==65536 and len(q.rounds)<=5 and (online or offline),
          '需要 64 KiB 录像，含两个不同的 Steam 账号或两个空账号（离线）')
    check(not q.flags[side]&2 and not any(raw[0x3b4:0x3b8]+raw[0x420:0x424]),'需要标准角色和 Technical 操作')
    p=bot_plan(a.bot,q,side,raw,a.seed,a.horizon)
    folder=ai/'Bots'/p.bot
    def model_hash():return hashlib.sha256(w._read(folder/'model.bin',512<<20)).hexdigest()
    digest=model_hash()
    training=w._training(folder,p,raw)
    print('前置检查通过。回合数',len(q.rounds),'训练录像',len(training),'录像标识',sc.identity(q),flush=True)
    if not a.run:return
    check(os.name=='nt','后台游戏进程仅支持 Windows')
    out=w._local(a.out.parent)/a.out.name
    check(game!=out and game not in out.parents,'请在游戏目录外选择新的报告文件夹')
    out.mkdir();out=w._local(out)
    (out/p.name).write_bytes(raw)
    refwins=[(i,0,len(pair)) for i,pair in enumerate(q.rounds,1)]
    def run(windows,trials,ref):
        return execute(game,out,p,raw,q,training,exe,windows,trials,ref,a.timeout,adaptive)
    steps=4 if probing else 3
    print(f'1/{steps} 正在后台结算原录像…',flush=True)
    refpath,net=run(refwins,1,True)
    states=baseline(refpath,p,q,side,refwins,training,adaptive)
    if adaptive:
        windows=flow.candidates(states,q,a.stride,a.limit)
        hits=sum(flow.starter(states[r].get(f-1),states[r][f]) for r,f,n in windows)
        print(f'动态时长 · {hits} 个同起手候选，立回 {flow.NEUTRAL} 帧，命中跟踪到受身或恢复。',flush=True)
    else:windows=sc.candidates(states,q,a.stride,a.horizon,a.limit)
    check(windows,'没有可比较的完整窗口，检查录像和游戏评估日志')
    print(f'2/{steps} 开始 {len(windows)} 个候选点 × {a.trials} 轮接管…',flush=True)
    path,net2=run(windows,a.trials,False)
    check(net==net2 and digest==model_hash(),'前后模型发生变化')
    print(f'3/{steps} 核对输入与起始状态，计算分差…',flush=True)
    groups,audit=evaluate(path,p,q,side,windows,a.trials,training,states,adaptive)
    save_json(out/'audit.json',audit)
    reasons=Counter(err for row in audit for err in row['failed'].values())
    if reasons:print('未通过校验的分支',dict(reasons),flush=True)
    check(groups or probing,'没有通过校验的窗口，请检查 audit.json')
    points=sc.shortlist(groups,a.threshold,a.gap)
    if probing:
        import defense
        print('4/4 抗压搜索 · 对手沿用原录像，逐个核对试招…',flush=True)
        diagnostics,winners=defense.search(a.defense,states,game,out,p,raw,q,training,exe,side,a.timeout,net,points)
        check(digest==model_hash(),'抗压搜索期间模型发生变化')
        points.extend(winners)
        points.sort(key=lambda point:(point['round'],point['frame']))
    from characters import CHARACTERS
    import configparser
    config=configparser.ConfigParser(interpolation=None)
    config.read(folder/'bot.ini',encoding='utf-8-sig')
    label=config.get('Bot','Name',fallback='').strip()[:60] or digest[:8]
    report=dict(demo=False,title='对局复盘',replay_id=sc.identity(q),side=a.side,
                matchup=f'{CHARACTERS[q.chars[0]]} / {CHARACTERS[q.chars[1]]}',bot=label,
                rounds=list(map(len,q.rounds)),tested=len(windows),rejected=len(windows)-len(groups),points=points,
                model_sha256=digest,network_version=net,
                settings={k:getattr(a,k) for k in ('horizon','stride','limit','trials','threshold','gap','seed')})
    if adaptive:
        report['settings'].update(adaptive=True,neutral=flow.NEUTRAL,pressure=flow.PRESSURE,
                                  pressure_cap=flow.PRESSURE_CAP,combo_gain=flow.COMBO_GAIN)
        print(f"同起手收益提示 {sum(bool(p.get('route')) for p in points)} 处。",flush=True)
    if probing:
        report['settings']['defense']=a.defense
        report['defense']=diagnostics
        report['tested']+=diagnostics['checked']
        report['rejected']+=sum(all(x['status']=='invalid' for x in anchor['options']) for anchor in diagnostics['anchors'])
    report['settings']['video_scope']=a.scope
    report['settings']['fight_starts']=[min(states[rd]) for rd in range(1,len(q.rounds)+1)]
    save_json(out/'report.json',report)
    body=sc.markers(report);filename=report['replay_id']+'.txt'
    (out/filename).write_bytes(body)
    print('选出',len(points),'个标记。报告',out/'report.html',flush=True)
    try:
        if a.install:install(ai,filename,body)
        if a.video and points:
            import render
            ids=selection.target_ids(selection.catalog(report),a.scope)
            print(f'录制计划 {len(ids)} / 全部 {len(points)} 处，只启动一次可见游戏，按回合和帧顺序逐段录制、核验和清理。',flush=True)
            videos=render.run(game,out,report,p.name,ids=ids,context=True)
            report.update(selection.video_data(report,videos))
            print('已导出',len(videos),'段 MP4',out/'videos-context',flush=True)
    except (OSError,ValueError,subprocess.SubprocessError) as err:
        print('扫描报告已生成，标记安装或视频导出未完成。',err,flush=True)
        (out/'export-error.txt').write_text(str(err),encoding='utf-8')
        if a.video and points:
            import render
            try:report.update(selection.video_data(report,render.completed(out,report)))
            except (OSError,ValueError):pass
    finally:
        changes=selection.changes(out,report,selection.catalog(report))
        viewer.render(dict(report,changes=changes),out/'report.html')

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,subprocess.SubprocessError) as err:
        print('扫描中止。',err,file=sys.stderr)
        sys.exit(1)
