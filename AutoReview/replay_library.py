"""Local index for explicitly downloaded BB IM collections. No account or user uploads."""
from pathlib import Path
import json
import re
import secrets

import run_review as files
from characters import CHARACTERS

ROOT = Path(__file__).resolve().parent / 'downloads'
PAGE = 20
BATCH = r'db-[0-9a-f]{16}'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def get(key,exclude_key=None):
    require(isinstance(key, str) and re.fullmatch(BATCH, key), '请重新选择录像组')
    folder = files._local(ROOT / key)
    data = json.loads(files._read(folder/'library.json',4096))
    if not isinstance(data,dict):
        raise ValueError('录像组记录格式错误')
    player, char, opp = data['player'], data['character'], data['opponent']
    require(isinstance(player,str) and re.fullmatch(r'[0-9]{17}',player) and
            type(char) is int and char in range(36) and type(opp) is int and -1 <= opp <= 35 and
            isinstance(data['name'],str) and 0 < len(data['name']) <= 100, '录像组角色或选手无效')
    count=sum(1 for p in folder.glob('*.dat') if p.is_file() and not p.is_symlink())
    minimum=data.get('minimum',5)
    require(type(minimum) is int and 5<=minimum<=2000,'训练下限无效')
    usable=count
    if (folder/'index.json').exists():
        index=json.loads(files._read(folder/'index.json',512<<10))
        require(isinstance(index,dict),'已下载录像索引无效')
        identities={digest for name,digest in index.items() if isinstance(digest,str) and
                    re.fullmatch(r'[0-9a-f]{25}\.dat',name) and (folder/name).is_file()}
        identities.discard(exclude_key)
        usable=len(identities)
    return dict(key=key, minimum=minimum, usable=usable, player=player, character=char, opponent=opp, name=data['name'], count=count,
                role=CHARACTERS[char], rival=CHARACTERS[opp] if opp>=0 else '全部对手')


def saved(exclude_key=None):
    if not ROOT.is_dir():return []
    result=[]
    try:
        items=sorted(files._local(ROOT).glob('db-*'),key=lambda d:d.stat().st_mtime_ns,reverse=True)
    except (OSError,ValueError):
        return []
    for item in items:
        try:result.append(get(item.name,exclude_key))
        except (OSError,ValueError,TypeError,KeyError):continue
    return result


def search(body):
    import online_db
    char, opp, offset = body.get('character'), body.get('opponent',-1), body.get('offset',0)
    q=body.get('query','')
    require(type(char) is int and char in range(36) and type(opp) is int and -1<=opp<=35, '请选择角色')
    require(type(offset) is int and 0<=offset<=10000 and offset%PAGE==0, '页码无效')
    require(isinstance(q,str) and len(q)<=64, '请输入至多 64 字的选手名或 Steam ID')
    rows=online_db.players(char,query=q.strip(),opponent=opp,limit=PAGE,offset=offset)
    return dict(players=rows['players'], total=rows['total'], offset=offset, perPage=PAGE,
                query=q.strip(),character=char,opponent=opp, ticket=secrets.token_hex(8))



def person_for(result,body):
    require(result and body.get('ticket')==result.get('ticket'), '请先查询选手，或刷新已过期的名单')
    person=next((p for p in result['players'] if p['id']==body.get('player')),None)
    require(person and person['allowed'], '选手未出现在当前名单中或未允许用于训练')
    return person


def browse(directory, body, cache):
    """Only the server may resolve a replay name into a downloadable record."""
    import online_db
    person=person_for(directory,body)
    char,opp=directory['character'],directory['opponent']
    offset,won=body.get('offset',0),body.get('won')
    start,end,other=body.get('from',''),body.get('to',''),body.get('other','')
    require(type(offset) is int and 0<=offset<=10000 and offset%PAGE==0, '页码无效')
    require(all(isinstance(v,str) for v in (start,end,other)) and
            (won is None or type(won) is bool),'筛选条件无效')
    criteria=(directory['ticket'],person['id'],won,start,end,other)
    resp=online_db.replays(person['id'],char,opponent=opp,offset=offset,limit=PAGE,won=won,
                           from_date=start,to_date=end,opponent_query=other)
    if cache.get('filters')!=criteria:
        cache.clear()
        cache.update(filters=criteria, token=secrets.token_hex(8), rows={})
    for row in resp['replays']:
        cache['rows'][row['filename']]=row
    rows=[{k:row.get(k) for k in ('filename','p1','p2','p1_toon','p2_toon','datetime','winner',
             'side','match_frames','rounds','p1_level','p2_level')} for row in resp['replays']]
    return dict(rows=rows,more=resp['more'] and offset+PAGE<=10000,total=resp.get('total'),offset=offset,perPage=PAGE,
                player=person['id'],name=person['name'],ticket=directory['ticket'],token=cache['token'],
                won=won,start=start,end=end,other=other)


def downloaded_file(key,name):
    get(key)
    require(isinstance(name,str) and re.fullmatch(r'[0-9a-f]{25}\.dat',name),'录像名无效')
    return files._regular(ROOT/key/name)


def contents(key):
    row=get(key)
    directory=files._local(ROOT/key)
    matches=[]
    meta=directory/'matches.json'
    if meta.is_file():
        for item in json.loads(files._read(meta,4<<20)):
            if isinstance(item,dict) and isinstance(item.get('filename'),str):
                name=item['filename']
                if re.fullmatch(r'[0-9a-f]{25}\.dat',name) and (directory/name).is_file():
                    matches.append([name, '{}   {} vs {}'.format(item.get('datetime',''),item.get('p1',''),item.get('p2',''))])
    else:
        matches=[[p.name,p.name] for p in sorted(directory.glob('*.dat')) if re.fullmatch(r'[0-9a-f]{25}\.dat',p.name)]
    return dict(key=key,name=row['name'],files=matches)


def download(result,body,progress,cache=None,exclude=None):
    import online_db
    person=person_for(result,body)
    count=body.get('count')
    minimum=body.get('minimum',30)
    require(type(minimum) is int and 5<=minimum<=2000, '训练下限必须是 5 至 2000 的整数')
    require(person.get('games',0)>=minimum, f'该选手的目录场数未达 {minimum} 场，请选择其他选手')
    selected=None
    if body.get('action')=='pick_download':
        keys=body.get('filenames')
        require(cache and cache.get('token')==body.get('token') and
                cache['filters'][:2]==(result['ticket'],person['id']), '录像列表已过期，请重新查询')
        require(isinstance(keys,list) and minimum<=len(keys)<=2000 and
                all(isinstance(k,str) and k in cache['rows'] for k in keys) and
                len(keys)==len(set(keys)), f'请勾选这次查询中的 {minimum} 到 2000 场不同录像')
        selected=[cache['rows'][k] for k in keys]
    else:
        require(type(count) is int and minimum<=count<=2000, f'下载数量需在 {minimum} 到 2000 之间')
    ROOT.mkdir(exist_ok=True)
    folder=files._local(ROOT)/('db-'+secrets.token_hex(8))
    player=person['id']
    char,opp=result['character'],result['opponent']
    if selected:
        number=online_db.download_selected(folder,player,char,selected,opponent=opp,progress=progress,minimum=minimum,exclude=exclude)
        require(len(selected)==number,'未能完整下载勾选的录像')
        with (files._local(folder)/'matches.json').open('x',encoding='utf8') as fp:
            json.dump([{k:r.get(k) for k in ('filename','datetime','p1','p2')} for r in selected],fp,ensure_ascii=False)
    else:
        number=online_db.download(folder,player,char,count,opponent=opp,progress=progress,minimum=minimum,exclude=exclude)
    require(number>0, '未获得合格录像，请放宽对手筛选')
    import raw_inputs
    index={}
    for file in folder.glob('*.dat'):
        match=raw_inputs.decode(files._read(file,65536))
        seat=match.side(int(player),char)
        require(opp==-1 or match.chars[1-seat]==opp,'下载录像的对手与所选对局不符')
        index[file.name]=online_db.match_key(match).hex()
    excluded=online_db.match_key(raw_inputs.decode(exclude)).hex() if exclude else None
    usable=len(set(index.values())-{excluded})
    require(usable>=minimum,f'去重并排除待复盘录像后仅有 {usable} 场，未达到 {minimum} 场下限')
    with (folder/'index.json').open('x',encoding='utf8') as stream: json.dump(index,stream)
    meta=dict(minimum=minimum,player=player,name=(person['name'] or player)[:100],character=char,opponent=opp)
    with (files._local(folder)/'library.json').open('x',encoding='utf-8') as f:
        json.dump(meta,f,ensure_ascii=False)
    row=get(folder.name, excluded)
    require(row['count']==number, '录像落盘数量不符，请检查下载目录')
    return row
