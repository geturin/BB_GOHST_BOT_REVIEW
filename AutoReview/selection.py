"""Recording plans are independent of scoring. Never renumber the original report."""
import json
import re
from pathlib import Path

import run_review as files

SCOPES=('unique','all','smart')
FOLDER=re.compile(r'review-\d{8}-\d{6}-\d{6}')


def ranked(report):
    # Match the order in timeline.html even for reports written in frame order.
    return sorted(report['points'],key=lambda p:(-p['score'],p['round'],p['frame']))


def _rep(point):
    runs=point.get('runs') or []
    return runs[point.get('representative',0)] if runs else {}


def _phase(p):
    if p.get('defense'):return '试招','防守'
    if p.get('combo') or p.get('route'):return '连段','命中确认'
    phase=p.get('phase') or _rep(p).get('phase')
    if phase=='命中确认':return '连段',phase
    if phase in ('立回','防守','压制'):return phase,phase
    # A label about the result does not tell us which state the player started in.
    return '其他','未记录'


def _similar(a,b):
    """Collapse nearby, overlapping attempts of the same command within a round.
    Never merge different types of analysis, or chain A~B~C into one long episode.
    """
    if not a.get('defense') or not b.get('defense') or a['round']!=b['round']:return False
    x,y=_rep(a),_rep(b)
    command=x.get('command')
    if not command or command!=y.get('command'):return False
    if abs(a['frame']-b['frame'])>30:return False
    # Prefer absolute first differing input over the start of a saved snapshot.
    t=a['frame']+(x.get('first') or 0)
    u=b['frame']+(y.get('first') or 0)
    if abs(t-u)>30:return False
    an,bn=x.get('length',120),y.get('length',120)
    overlap=min(a['frame']+an,b['frame']+bn)-max(a['frame'],b['frame'])
    return 2*overlap>=min(an,bn)


def catalog(report):
    items={}; keep=[]; trials=[]
    for rank,p in enumerate(ranked(report),1):
        group,phase=_phase(p)
        same=next((other['id'] for other in trials if _similar(p,other)),None) if p.get('defense') else None
        items[p['id']]=dict(rank=rank,group=group,phase=phase,duplicate=same)
        if same is None:
            keep.append(p)
            if p.get('defense'):trials.append(p)
    picks=[]
    if report.get('settings',{}).get('adaptive') or trials:
        # A slot per source. Starting state and eventual outcome are different.
        for choose in (lambda p:p.get('route'),lambda p:p.get('defense'),
                       lambda p:items[p['id']]['group']=='立回',
                       lambda p:not (p.get('defense') or p.get('combo') or p.get('route'))):
            if len(picks)==3:break
            if any(choose(p) for p in picks):continue
            candidate=next((p for p in keep if choose(p)),None)
            if candidate:picks.append(candidate)
    for p in keep:
        if len(picks)==3:break
        if p not in picks:picks.append(p)
    return dict(items=items,recommended=[p['id'] for p in sorted(picks,key=lambda p:(p['round'],p['frame']))])


def recommended(report):
    return catalog(report)['recommended']


def target_ids(index,scope='unique'):
    if scope not in SCOPES:raise ValueError('无效的录制范围')
    if scope=='smart':return list(index['recommended'])
    return [k for k,v in index['items'].items() if scope=='all' or v['duplicate'] is None]


def scope_for(report):
    return report.get('settings',{}).get('video_scope','unique')


def _older(out,report):
    if report.get('probe') or not FOLDER.fullmatch(out.name):return
    for old in sorted(out.parent.glob('review-*'),reverse=True):
        if old.name>=out.name or not FOLDER.fullmatch(old.name):continue
        try:
            prior=json.loads(files._read(old/'report.json',64<<20))
            if prior.get('probe') or prior.get('demo') is not False or not prior.get('points'):continue
            if not all(prior.get(k)==report.get(k) for k in ('replay_id','side')):continue
            if prior.get('model_sha256') and report.get('model_sha256'):
                if prior['model_sha256']!=report['model_sha256']:continue
            elif prior.get('bot')!=report.get('bot'):continue
            return prior
        except (OSError,ValueError,AttributeError,TypeError):continue


def _why(p,report,entry,has_audit):
    settings=report.get('settings',{})
    if p.get('defense'):
        probes=report.get('defense',{})
        if not probes:return '这次没有抗压搜索记录'
        same=next((a for a in probes.get('anchors',[]) if a['id']==p['id']),None)
        if same:
            if not any(o.get('result') for o in same.get('options',[])):return '本次试招未通过校验'
            return '此处试招没有产生达标的改善'
        return '本次试招未覆盖相同起点，可能选了相邻时机'
    if not has_audit:return '缺少本次 audit.json，无法确认原因'
    if entry is None:return '本次 Ghost 未采样这一帧'
    if entry.get('failed'):
        return '分支校验未通过，'+str(next(iter(entry['failed'].values())))[:90]
    runs=entry.get('runs',[])
    if not runs or 'priority' not in entry:return '没有完整评分记录'
    threshold=settings.get('threshold',20)
    good=sum(r['score']>=15 for r in runs)
    why=[]
    if entry['priority']<threshold:why.append(f"评分 {entry['priority']:g} 低于门槛 {threshold:g}")
    if good*2<=len(runs):why.append(f"达标 {good}/{len(runs)}，未过半")
    if why and not entry.get('route'):return '，'.join(why)
    if entry.get('phase')!='命中确认' and not entry.get('route'):
        near=next((q for q in ranked(report) if not (q.get('combo') or q.get('defense')) and
                   p['round']==q['round'] and abs(p['frame']-q['frame'])<settings.get('gap',90)
                   and q['score']>=entry['priority']),None)
        if near:return f"同一段优先保留了 {near['id']}"
    return '有评分但未进入本次标记，详见 audit.json'


def changes(out,report,index):
    """Explain the nearest earlier comparable report from saved evidence only."""
    original=_older(Path(out),report)
    if not original:return []
    try:
        audit=json.loads(files._read(Path(out)/'audit.json',64<<20))
        entries={(row['round'],row['frame']):row for row in audit}
        has_audit=True
    except (OSError,ValueError,KeyError,TypeError):
        entries={};has_audit=False
    notes=[]
    try:
        now={p['id']:p for p in report['points']}
        for p in ranked(original):
            ident=p['id']
            point=now.get(ident)
            same=point and bool(point.get('defense'))==bool(p.get('defense'))
            if same:
                row=index['items'][ident]
                note=f"仍保留，现为第 {row['rank']} 项"
                if row['duplicate']:note+='，与 '+row['duplicate']+' 相似'
            else:
                note=_why(p,report,entries.get((p['round'],p['frame'])),has_audit)
                if point:note+='。当前同帧来自另一类分析'
            notes.append(dict(id=ident,note=note))
    except (KeyError,IndexError,ValueError,AttributeError,TypeError):return []
    return notes


def context_lengths(report, point):
    """Keep the score immutable. Extra ticks replay both original input tracks."""
    from compare_video import capture_lengths
    run=_rep(point)
    a,b=capture_lengths(run)
    first=run.get('first')
    if first is not None and (type(first) is not int or not 0<=first<b):
        raise ValueError('首次分歧不在有效范围')
    f=point['frame']
    r=point['round']
    rounds=report.get('rounds') or [14400]*5
    if not (1<=r<=len(rounds) and 1<=f and f+max(a,b)<=rounds[r-1]<=14400):
        raise ValueError('录制点不在本回合内')
    # Use the first observed fight tick when present. Older reports only
    # supply the recorded round boundaries.
    limits=report.get('settings',{}).get('fight_starts',[])
    start=max(1,limits[r-1]) if len(limits)>=r else 1
    lead=max(0,min(60-(first or 0),f-start))
    def tail(n,who):
        result=run.get(who,{})
        if result.get('end')=='KO' or result.get('ko','无')!='无':return 0
        # Do not step onto the replay manager's next-round cursor.
        return max(0,min(60,rounds[r-1]-f-n-1))
    return lead,tail(a,'original'),tail(b,'ghost')


def context_sheet(report,ids):
    """v3 keeps the original anchor, scored bytes and both comparison lengths."""
    import scoring
    selected=set(ids)
    points=sorted((p for p in report['points'] if p['id'] in selected),key=lambda p:(p['round'],p['frame']))
    if len(selected)!=len(ids) or len(points)!=len(ids) or not points:
        raise ValueError('录制点重复或缺失')
    rows=scoring.markers(dict(report,points=points)).decode('ascii').splitlines()
    result=['BBREVIEW 3 '+report['replay_id']]
    v1=rows[0].startswith('BBREVIEW 1 ')
    for row,point in zip(rows[1:],points,strict=True):
        if v1:row+=' '+str(_rep(point)['length'])
        result.append(row+' '+' '.join(map(str,context_lengths(report,point))))
    return ('\n'.join(result)+'\n').encode('ascii')



def video_data(report,paths):
    """Only use paths validated by the recorder, with the captured tail lengths."""
    import compare_video,render
    points={p['id']:p for p in report['points']}
    timing={}
    for path in paths:
        if not render.is_context(path):continue
        actual=json.loads(files._read(path.parent.parent/f'clip-time-{path.stem}.json',128))
        info=compare_video.context_timing(_rep(points[path.stem]),actual)
        info.update(lead=actual[0],shift=actual[0]-info['trim'])
        timing[path.stem]=info
    return dict(videos=[p.stem for p in paths],context_videos=timing)
