"""Private, session-scoped index. No sample paths or frame numbers supplied by the browser."""
from __future__ import annotations

from hashlib import sha256
import json
import os
import re
from pathlib import Path

import run_review as files
from run_review import _require as check
import selection

PAGE_SIZE = 12
SAMPLES = 40


def _signature(bot):
    parts = []
    for name in ('frames.bin', 'replays.txt', 'actions.txt', 'bot.ini'):
        path = bot / name
        if name in ('frames.bin', 'bot.ini') or os.path.lexists(path):
            info = files._regular(path).stat()
            parts.append((name, info.st_size, info.st_mtime_ns, info.st_ino))
    return (bot, tuple(parts))


def fingerprint(bot: Path) -> str:
    """Differentiate re-trained Ghosts and changes to the route scorers when showing results."""
    bot = Path(bot)
    h = sha256(bot.name.encode('ascii'))
    for name in ('model.bin', 'stepedges.tsv', 'mech.bin', 'pickscore.bin', 'tunables.txt',
                 'routescore.bin', *(f'routescore_{i}.bin' for i in range(1, 8))):
        path = bot / name
        if name == 'model.bin' or os.path.lexists(path):
            with files._regular(path).open('rb') as stream:
                h.update(name.encode('ascii') + b'\0')
                h.update(os.fstat(stream.fileno()).st_size.to_bytes(8, 'little'))
                for block in iter(lambda: stream.read(1 << 20), b''):
                    h.update(block)
    return h.hexdigest()


def _probes(store, bot, digest):
    results = {}
    for path in sorted(store.glob('review-*/probe.json'), reverse=True):
        if not selection.FOLDER.fullmatch(path.parent.name):
            continue
        try:
            p = json.loads(files._read(path, 2 << 20))
            if p['bot'] != bot.name or p['fingerprint'] != digest:
                continue
            key = (p['source'], p['round'], p['frame'])
            if key in results or not (path.parent/'report.html').is_file():
                continue
            ok = p['continued'] if p['mode'] == 'continue' else p['matched']
            if not (type(ok) is type(p['valid']) is int and 0 <= ok <= p['valid'] <= 9):
                continue
            results[key] = dict(key=path.parent.name, ok=ok, valid=p['valid'], mode=p['mode'])
        except (ValueError, TypeError, OSError, KeyError):
            continue
    return results


def _measurements(bot):
    """Optional IM aggregates. Unknown or older layouts must not prevent browsing."""
    import combo_library
    edges = {}
    names = combo_library.action_names(bot)
    try:
        lines = files._read(bot/'stepedges.tsv', 8 << 20).decode('ascii').splitlines()
        if not lines[0].startswith('# from\tto\tair\t'):
            return edges
        for line in lines[1:]:
            row = line.split('\t')
            if len(row) != 14 or row[2] not in ('0','1'):
                continue
            a, b = [combo_library.action_name(names, int(v,16)) for v in row[:2]]
            near, far, late, n, _, _, _, _, up, down, wall = map(int, row[3:])
            if n > 0:
                edges[a,b,row[2]=='1'] = dict(near=near,far=far,late=late,measured=n,up=up,down=down,wall=wall)
    except (OSError, ValueError, IndexError):
        return {}
    return edges


def _offset(val, total, size):
    check(type(val) is int and val >= 0, '页码无效')
    return min(val // size, max(0, total - 1) // size) * size


def _sample_key(s):
    return s['file'], s['round'], s['frame']


def _filter(s, kind, condition):
    if kind == 'combo' and s['hits'] < 2 or kind == 'single' and s['hits'] != 1:
        return False
    if kind == 'miss' and s['hits'] != 0 or kind == 'az' and not s.get('az'):
        return False
    if condition == 'corner':
        return 0 <= s['wall'] <= 120
    if condition == 'mid':
        return s['wall'] > 120
    return condition == 'any' or bool(s.get(condition))


def _text(text):
    return re.sub(r'[\s>→＞·]+|派生|终段', '', text.casefold())


class Library:
    def __init__(self, bot, store, log=print):
        import combo_library
        self.bot = files._local(bot)
        signature = _signature(self.bot)
        self.data = combo_library.build(self.bot, log=log)
        self.signature = signature
        self.check(self.bot)
        self.samples = {s['id']: s for r in self.data['routes'] for s in r['samples']}
        check(len(self.samples) == sum(len(r['samples']) for r in self.data['routes']), '连段样本编号重复')
        self.refresh(store)

    def refresh(self, store):
        self.edges = _measurements(self.bot)
        self.digest = fingerprint(self.bot)
        self.results = _probes(store, self.bot, self.digest)

    def check(self, bot):
        check(bot == self.bot and _signature(bot) == self.signature, '模型或录像数据已变化，请重新读取连段库')

    def sample(self, sample_id):
        check(type(sample_id) is str and sample_id in self.samples, '没有这条样本，请刷新连段库')
        return self.samples[sample_id]

    def page(self, body):
        import combo_library
        q = _text(str(body.get('find', ''))[:100])
        kind = body.get('kind', 'combo')
        condition = body.get('condition', 'any')
        sort = body.get('sort', 'count')
        check(kind in ('combo', 'single', 'all', 'miss', 'az') and sort in ('count', 'damage', 'hits')
              and condition in ('any', 'mid', 'corner', 'ch', 'fc', 'od', 'cached'), '筛选条件无效')
        rows, groups, total = [], {}, 0
        for route in self.data['routes']:
            if q and q not in _text(route['label']) and q not in _text(' '.join(route['samples'][0]['actions'])):
                continue
            examples = [s for s in route['samples'] if _filter(s, kind, condition)]
            if not examples:
                continue
            total += len(examples)
            groups[route['id']] = examples
            results = [self.results[_sample_key(s)] for s in examples if _sample_key(s) in self.results]
            rows.append(dict(id=route['id'], label=route['label'], count=len(examples),
                             damage=round(sum(s['damage'] for s in examples) / len(examples)),
                             games=len({s['file'] for s in examples}), hits=max(s['hits'] for s in examples),
                             valid=sum(t['valid'] for t in results), ok=sum(t['ok'] for t in results),
                             tested=len(results), modes=sorted({t['mode'] for t in results})))
        rows.sort(key=lambda r: (-r[sort], -r['count'], r['label']))
        offset = _offset(body.get('offset', 0), len(rows), PAGE_SIZE)
        page = rows[offset:offset+PAGE_SIZE]
        result = dict(bot=self.bot.name, total=total, games=self.data['games'], az=self.data.get('az'),
                      offset=offset, size=PAGE_SIZE, count=len(rows), routes=page)
        if not page:
            return result
        route = next((r for r in page if r['id'] == body.get('route')), page[0])
        examples = groups[route['id']]
        index = _offset(body.get('index', 0), len(examples), SAMPLES)
        choices = examples[index:index+SAMPLES]
        sample = next((s for s in choices if s['id'] == body.get('sample')), choices[0])
        result.update(route=route['id'], index=index, batch=SAMPLES, samples=choices, sample=sample['id'],
                      detail=combo_library.detail(self.bot, sample), probe=self.results.get(_sample_key(sample)))
        hits = [t for t in result['detail']['steps'] if t['hit']]
        result['edges'] = []
        for a,b in zip(hits,hits[1:]):
            key = (a['action'], b['action'], a['air'])
            if key in self.edges and b['frame']-a['frame'] >= (12 if key[0]==key[1] else 3):
                result['edges'].append(dict(label=a['label']+' → '+b['label'],air=a['air'],**self.edges[key]))
        return result
