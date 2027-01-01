"""Replay one *training* confirm, with the other side's original inputs.

This intentionally tests reproduction, not generalization. Normal scans still
reject training replays. Only --run may start a worker or write a report.
"""
import argparse
import configparser
import csv
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

import adaptive
from characters import CHARACTERS
import combo_library as library
import combo_studio
import install_im
import raw_inputs
import replay_meta
import run_review as files
from run_review import _require as check
import scan
import scoring
import selection
import viewer


def _cached(game, name):
    check(re.fullmatch(files.NAME, name), '无效的训练录像文件名')
    roots = [game]
    if game.name.casefold() == 'bbcf_reframe':
        # Coexistence imports do not duplicate the original IM cache.
        roots.append(game.parent)
    for root in roots:
        path = root / 'BBCF_IM' / 'ReplayAI' / 'Cache' / name
        if os.path.lexists(path):
            data = files._read(path, 65536)
            check(len(data) == 65536 and name in files._aliases(data), '训练录像内容与缓存名不符')
            return data
    raise ValueError('缺少这场训练录像的原始 .dat。请恢复 ReplayAI/Cache 中的同名文件，仍可浏览连段库。')


def _window(trace, pair, start):
    check(start in trace and adaptive.starter(trace.get(start-1), trace[start]),
          '原局重放未确认同一起手。请改选首次命中明确、无相杀的样本。')
    check(0 < start < len(pair) and all(scoring.valid(int(x)) for x in pair[start-1]),
          '起手前帧没有有效按键')
    length = 0
    for f in range(start, min(start + adaptive.MAX_FRAMES, len(pair))):
        if (f+1 not in trace or trace[f].dead()
                or not all(scoring.valid(int(x)) for x in pair[f])):
            break
        length += 1
    check(length, '起手后无完整输入，无法复测')
    return length


def _hits(trace, start, length, names, char):
    """Ordered hit-time action IDs. Never equate translated labels or a non-hit action with a hit."""
    hits = []
    for f in range(start, start + length + 1):
        s = trace[f]
        if f != start:
            p = trace[f-1]
            # A KO footer copies the previous action/counters and only updates
            # HP. Never use that synthetic row as evidence for another move.
            if s.dead() and s.ohits == p.ohits and s.enemy < p.enemy:
                raise ValueError('KO 尾帧缺少最后一击的独立动作，无法核实完整路线')
            if not (s.ohits > p.ohits or (s.ohits == p.ohits == 0 and s.ohit > p.ohit and s.enemy < p.enemy)):
                continue
            if f == start+1 and s.ohits == 1 and p.ohits == 0:
                continue  # delayed counter update on the opening hit
        name = library.action_name(names, int(s.action, 16))
        hits.append(dict(frame=f, action=name, label=library.label(name, char), key=s.action.upper()))
    return hits


def _route(hits):
    return ' → '.join(h['label'] for h in hits)


def _az(trace, pre, pair, side, start, run, names, hits):
    # Include the common prefix for buffering. A command held before the
    # takeover was already in the original replay.
    end = start + run['ghost']['scored']
    ticks = [(f, int(pair[f, side]), pre[f].face)
             for f in range(max(0, start-16), start) if f in pre]
    ticks.extend((f, run['inputs'][f-start][1], trace[f].face) for f in range(start, end))
    presses = library.motion_frames(ticks)
    moves, dashes = [], []
    previous = ''
    for f in range(start, end + 1):
        action = library.action_name(names, int(trace[f].action, 16))
        if action != previous:
            if action in ('VanishingAttack', 'VanishingAttack_Tame'):
                moves.append(f)
            if action in ('BoostDashStart', 'BoostDash'):
                dashes.append(f)
        previous = action
    connected = [h['frame'] for h in hits if h['action'] in ('VanishingAttack', 'VanishingAttack_Tame')]
    return dict(presses=presses, moves=moves, connected=connected, dashes=dashes)


def _verdict(original, ghost, end):
    a = [h['key'] for h in original]
    b = [h['key'] for h in ghost]
    if len(a) == 1:
        if len(b) > 1:
            return 'extended', f"F{ghost[1]['frame']} 续上 {ghost[1]['label']}，共 {len(b)} 击。", None
        return 'single', '此次只有起手命中，未观察到后续连击。', None
    if a == b:
        return 'matched', '连击结束前的命中动作及顺序与原局一致。', None
    if a[:len(b)] == b:
        move = original[len(b)]
        return ('drop', f"前 {len(b)} 击与原局一致，F{end} 连段结算。"
                f"原局第 {len(b)+1} 击为 F{move['frame']} {move['label']}。", end)
    if b[:len(a)] == a:
        return 'different', f'完整命中原路线后又追加 {len(b)-len(a)} 击。', None
    i = next(i for i, (x, y) in enumerate(zip(a, b)) if x != y)
    return ('different', f"第 {i+1} 击起路线不同。原局 F{original[i]['frame']} {original[i]['label']}，"
            f"Ghost F{ghost[i]['frame']} {ghost[i]['label']}。", None)


def _switches(path):
    switches = {}
    with path.open(encoding='ascii', newline='') as fp:
        rows = csv.DictReader(fp)
        check(rows.fieldnames == (files.HEADER+','+adaptive.COLUMNS).split(','), '评估日志列名不符')
        for row in rows:
            check(row['switched'] in ('0', '1'), '切换标记无效')
            if row['bot'] == '1' and row['switched'] == '1':
                switches.setdefault(int(row['job']), []).append(int(row['frame']))
    return switches


def _original(trace, sample, names, length, char):
    start = sample['frame']
    original_end = adaptive.endpoint([trace[start+i] for i in range(length+1)])
    check(not original_end.incomplete, '原局连段在录像边界或 900 帧上限前未完整结算')
    original = _hits(trace, start, original_end.scored, names, char)
    check([h['action'] for h in original] == sample['hit_actions']
          and [h['frame'] for h in original] == [step['frame'] for step in sample['steps'] if step['hit']],
          '原局引擎结算与连段库的命中动作序列不一致。已排除该样本，避免把重置或受身算作掉连。')
    return original


def _evaluate(path, p, q, training, trace, sample, names, length, trials, original):
    start, side, rd = sample['frame'], sample['side'], sample['round']
    pair = q.rounds[rd-1]
    windows = [(rd, start, length)]
    switches = _switches(path)
    details, runs = [], []
    for j in range(trials):
        details.append(dict(seed=scan.window_seed(j, 0, p.seed), status='invalid',
                            diagnosis='本次没有分支记录', ghost_route='', damage=None,
                            drop_frame=None, switched=[], representative=False))
    for (j, _), frames in scan.stream(path, p.name, windows, trials, training, False, adaptive=True):
        entry = details[j]
        try:
            run = scan.branch(trace, pair, side, start, length, frames, entry['seed'], adaptive=True)
            check(run['combo'], '起手不同')
            ghost = {f: t.state for f, t in frames.items()}
            n = run['ghost']['scored']
            hits = _hits(ghost, start, n, names, p.char)
            status, info, dropped = _verdict(original, hits, start + n)
            if p.char == CHARACTERS.index('Azrael'):
                entry['az'] = _az(ghost, trace, pair, side, start, run, names, hits)
            entry.update(status=status, diagnosis=info, ghost_route=_route(hits),
                         damage=run['ghost']['dealt'], drop_frame=dropped, hits=hits,
                         switched=[f for f in switches.get(j, []) if start < f < start + n])
            runs.append(run)
        except ValueError as exc:
            entry['diagnosis'] = str(exc)

    valid = [row for row in details if row['status'] != 'invalid']
    check(runs, '没有通过核验的种子。' + details[0]['diagnosis'])
    point = scoring.aggregate(rd, start, runs)
    valid[point['representative']]['representative'] = True
    probe = dict(bot=p.bot, source=sample['file'], round=rd, frame=start, original_hits=original,
                 original_route=_route(original), original_damage=runs[0]['original']['dealt'],
                 trials=trials, valid=len(valid), matched=sum(row['status'] == 'matched' for row in valid),
                 continued=sum(len(row['hits']) > 1 for row in valid),
                 mode='continue' if len(original) == 1 else 'route', runs=details)
    point.update(combo=True, phase='命中确认', kind='单发续击测试' if len(original) == 1 else '连段复现测试',
                 reason='训练样本复测。对手沿用原录像输入。')
    return point, probe


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for arg in ('game', 'out'):
        parser.add_argument('--'+arg, type=Path, required=True)
    for arg in ('bot', 'source'):
        parser.add_argument('--'+arg, required=True)
    parser.add_argument('--round', type=int, choices=range(1, 6), required=True)
    parser.add_argument('--frame', type=int, required=True)
    parser.add_argument('--trials', type=int, choices=range(1, 10), default=3)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--video', action='store_true')
    a = parser.parse_args(argv)
    check(not a.video or a.run, '录制需要 --run')
    check(re.fullmatch(r'[1-9][0-9]{0,17}_[0-9]{1,2}(?:_v[1-9][0-9]?)?', a.bot),
          '模型目录名格式有误')
    game = files._local(a.game)
    exe = install_im.game_exe(game)
    dll = files._read(game / 'dinput8.dll', 96 << 20)
    check(b'BBSCAN2' in dll, '请先更新复盘组件')
    folder = files._local(game / 'BBCF_IM' / 'ReplayAI' / 'Bots' / a.bot)
    before = combo_studio._signature(folder)
    fingerprint = combo_studio.fingerprint(folder)
    digest = hashlib.sha256(files._read(folder / 'model.bin', 512 << 20)).hexdigest()
    raw = _cached(game, a.source)
    q = raw_inputs.decode(raw)
    check(q.netplay and len(q.rounds) <= 5 and len(set(q.players)) == 2
          and all(map(replay_meta._account, q.players)) and max(q.chars) < len(CHARACTERS),
          '需要双方有不同账号的标准联网录像')
    sample = library.lookup(folder, a.source, a.round, a.frame)
    side = sample['side']
    check(sample['hits'] > 0, '此样本未命中，请选择首击命中的记录')
    check(a.round <= len(q.rounds) and 0 < a.frame < len(q.rounds[a.round-1])
          and q.chars[1-side] == sample['opp'] and not q.flags[side] & 2
          and not any(raw[0x3b4:0x3b8] + raw[0x420:0x424]), '样本与录像座位、回合或角色不一致')
    p = scan.bot_plan(a.bot, q, side, raw, 42, adaptive.MAX_FRAMES)
    # Deliberately permit only a selected training replay. The usual scanner
    # still passes the real hold-out bytes to _training to prevent leakage.
    training = files._training(folder, p, b'')
    check(a.source in training, '样本已不在训练集中')
    names = library.action_names(folder)
    print(f'复测训练样本 R{a.round} · F{a.frame} · P{side+1}，不用于评价新对局的泛化能力。', flush=True)
    if not a.run:
        return
    check(os.name == 'nt', '后台游戏进程仅支持 Windows')
    out = files._local(a.out.parent) / a.out.name
    check(game != out and game not in out.parents, '请在游戏目录外选择新的报告目录')
    out.mkdir()
    out = files._local(out)
    # Deferred recording from history also uses this directory. Keep the
    # permanent marker sheet untouched even when this is the first review.
    review = folder.parent.parent / 'AutoReview'
    review.mkdir(exist_ok=True)
    files._local(review)
    (out / p.name).write_bytes(raw)

    def execute(windows, trials, ref):
        check(before == combo_studio._signature(folder) and fingerprint == combo_studio.fingerprint(folder), '模型或训练数据已更改，请重新选择样本')
        return scan.execute(game, out, p, raw, q, training, exe, windows, trials, ref, 3600, adaptive=True)

    print('1/3 正在核验原录像、起手和输入…', flush=True)
    refs = [(i, 0, len(pair)) for i, pair in enumerate(q.rounds, 1)]
    baseline, net = execute(refs, 1, True)
    states = scan.baseline(baseline, p, q, side, refs, training, adaptive=True)
    trace = states[a.round]
    length = _window(trace, q.rounds[a.round-1], a.frame)
    original = _original(trace, sample, names, length, p.char)
    print(f'2/3 在同一首击状态测试 {a.trials} 个随机种子，对手保留原按键…', flush=True)
    path, version = execute([(a.round, a.frame, length)], a.trials, False)
    check(version == net and before == combo_studio._signature(folder)
          and fingerprint == combo_studio.fingerprint(folder),
          '测试期间模型或训练数据已改变')
    print('3/3 正在比较连续命中动作、检查分支…', flush=True)
    point, probe = _evaluate(path, p, q, training, trace, sample, names, length, a.trials, original)
    probe['fingerprint'] = fingerprint
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(folder / 'bot.ini', encoding='utf-8-sig')
    bot_name = cfg.get('Bot', 'Name', fallback='').strip()[:60] or digest[:8]
    report = dict(demo=False, title=point['kind'], replay_id=scoring.identity(q), side=side+1,
                  matchup=' / '.join(CHARACTERS[c] for c in q.chars), bot=bot_name, points=[point],
                  rounds=list(map(len, q.rounds)), tested=a.trials, rejected=a.trials-probe['valid'],
                  model_sha256=digest, network_version=net, probe=probe,
                  settings=dict(adaptive=True, trials=a.trials, horizon=adaptive.MAX_FRAMES,
                                video_scope='all', fight_starts=[min(states[i]) for i in range(1, len(states)+1)]))
    viewer._validate(report)
    scan.save_json(out / 'probe.json', probe)
    scan.save_json(out / 'report.json', report)
    title, count = ('续击', probe['continued']) if probe['mode'] == 'continue' else ('命中序列复现', probe['matched'])
    print(f"{title} {count}/{probe['valid']} 次。校验失败 {report['rejected']} 次。", flush=True)
    for d in probe['runs']:
        print(f"种子 {d['seed']} · {d['diagnosis']}", flush=True)
    if a.video:
        import render
        try:
            videos = render.run(game, out, report, p.name, ids=[point['id']], context=True)
            report.update(selection.video_data(report, videos))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print('测试已完成，代表种子视频导出遇到问题。', exc, flush=True)
            (out / 'export-error.txt').write_text(str(exc), encoding='utf-8')
    viewer.render(report, out / 'report.html')
    print('连段复测报告', out / 'report.html', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError, configparser.Error) as err:
        print('复测中止。', err, file=sys.stderr)
        sys.exit(1)
