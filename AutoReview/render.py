"""Optional post-scan video export. The visible game owns replay and capture."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time

import compare_video
import raw_inputs
import run_review as files
import scoring
import selection

MARKER_BYTES = 2 << 20
BATCH_SIZE = 3  # Legacy / manual captures without a Studio encoder.
MAX_POINTS = 512  # BBREVIEW parser limit, independent of the size of a video.


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _ranked(report):
    """Validate every point, including IDs outside the three recommended picks."""
    check(isinstance(report, dict), "复盘报告无效")
    rows = report.get("points")
    check(isinstance(rows, list) and len(rows) <= MAX_POINTS, "复盘点列表无效")
    selected = []
    seen = set()
    for p in rows:
        check(isinstance(p, dict) and {"round", "frame", "score", "id"} <= p.keys(), "点位字段缺失")
        r, f, score = p["round"], p["frame"], p["score"]
        check(type(r) is int and 1 <= r <= 5 and type(f) is int and 1 <= f < 14400
              and type(score) in (int, float) and 0 <= score <= 100
              and p["id"] == f"R{r}-F{f}" and p["id"] not in seen, "点位或评分无效")
        seen.add(p["id"])
        # scoring.markers serializes exactly one decimal place to the game.
        selected.append((-float(f"{score:.1f}"), r, f, p["id"]))
    return sorted(selected)


def _chronological(rows):
    return [row[3] for row in sorted(rows, key=lambda row: row[1:3])]


def _selected(ranked, ids):
    check(isinstance(ids, list) and 1 <= len(ids) <= len(ranked)
          and all(isinstance(x, str) for x in ids), '请选择报告中的有效复盘点')
    requested = set(ids)
    rows = [row for row in ranked if row[3] in requested]
    check(len(rows) == len(ids), '所选复盘点重复或不属于这份报告')
    return _chronological(rows)


def _top(report):
    """Managed installs send an explicit sheet for the recommended review points."""
    ranked = _ranked(report)
    if ranked and report.get('settings', {}).get('adaptive'):
        ids = selection.recommended(report)
        check(isinstance(ids, list) and len(ids) <= BATCH_SIZE, '推荐复盘点数量异常')
        return _selected(ranked, ids) if ids else []
    return _chronological(ranked[:BATCH_SIZE])


def _targets(report, ids):
    """An explicit empty or stale selection must never launch the default recording."""
    return _top(report) if ids is None else _selected(_ranked(report), ids)


def _environment(token):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("BBCF_IM_", "BBCF_ROLL5_"))
           and k.upper() not in {"STEAMAPPID", "STEAMGAMEID"}}
    env.update(SteamAppId="586140", SteamGameId="586140", BBCF_IM_REVIEW_VIDEO=token)
    return env


def _wait(process, path, timeout, pair=None):
    """A fresh deadline per point. Only an atomic pair rename permits encoding."""
    deadline = time.monotonic() + timeout
    while True:
        status = process.poll()
        try:
            with files._regular(path).open("rb") as f:
                data = f.read(1025)
        except (FileNotFoundError, PermissionError):
            data = b""  # Game may still hold a non-shared handle.
        check(len(data) <= 1024, "视频采集回执过长")
        if data.endswith(b"\n"):
            line = data.decode("ascii").removesuffix("\n").removesuffix("\r")
            if line == "OK":
                check(pair is None, "游戏提前报告完成，尚未录完所选点。请更新组件并检查录制日志。")
                return
            if re.fullmatch(r"ERROR [ -~]+", line):
                raise ValueError("游戏端采集失败，" + line[6:])
            raise ValueError("视频采集回执格式错误")
        check(status is None, f"游戏已退出，未收到完整采集回执，退出码 {status}")
        if pair is not None and os.path.lexists(pair):
            check(files._local(pair).is_dir(), '录制点路径异常')
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"等待采集超过 {timeout} 秒，未终止游戏。可手动检查 {path}")
        time.sleep(min(0.25, remaining))


def _close_recorder(process):
    """Request a normal close of only our completed capture. Never terminate a game."""
    if os.name != 'nt' or process.poll() is not None:
        return
    import ctypes as c
    from ctypes import wintypes as w
    api=c.windll.user32
    posted = False
    @c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    def visitor(hwnd, _):
        nonlocal posted
        handle = w.HWND(hwnd)
        pid=w.DWORD()
        api.GetWindowThreadProcessId(handle,c.byref(pid))
        # Do not close a dialog or an owner disabled by a modal prompt. A
        # confirmation that appears after WM_CLOSE is left to the player.
        cls = c.create_unicode_buffer(256)
        if (pid.value == process.pid and api.IsWindowVisible(handle)
                and api.IsWindowEnabled(handle) and not api.GetWindow(handle,4)
                and api.GetClassNameW(handle,cls,len(cls)) and cls.value != '#32770'):
            if process.poll() is None:
                posted = bool(api.PostMessageW(handle,0x0010,0,0)) # WM_CLOSE
            return False
        return True
    try:
        api.EnumWindows(visitor,0)
    except OSError:
        pass
    if not posted and process.poll() is None:
        print('未能请求关闭录制窗口，请处理弹窗并正常退出游戏。',flush=True)


def _existing(folder):
    if not os.path.lexists(folder):
        return set()
    check(files._local(folder).is_dir(), f"路径不是目录 {folder}")
    return {p.name for p in folder.iterdir() if not p.name.startswith(".")}


def _sheet(report, ids, context=False):
    # A retry must not ask the game to visit points that have already been rescued.
    if context:
        return selection.context_sheet(report, ids)
    return scoring.markers(dict(report, points=[p for p in report['points'] if p['id'] in ids]))


def _previous_jobs(out, review, report, targets, full, context=False):
    """Validate each saved sheet directly, even if only one point was requested.

    v1.1 submitted the full sheet, v1.4 sent up to three rows and 1.5 can
    send every selected marker. Map each exact row back to the saved report.
    """
    header, *rows = full.splitlines(keepends=True)
    ordered = sorted(report['points'], key=lambda p: (p['round'], p['frame']))
    known = {row: i for i, row in enumerate(rows)}
    extended = None
    requested = set(targets)
    for path in sorted(out.glob('capture-*.txt')):
        match = re.fullmatch(r'capture-([0-9a-f]{16})\.txt', path.name)
        if not match:
            continue
        nonce = match[1]
        name = 'job-'+nonce
        root = review/'Captures'/name
        try:
            # The note is untrusted. Derive the only permitted path from the game
            # directory and the nonce; never open a path read from the note.
            if Path(files._read(path, 4096).decode('utf8')) != root:
                continue
            marker = files._read(review/(name+'.txt'), MARKER_BYTES)
            is_extended = marker.startswith(b'BBREVIEW 3 ')
            if context and not is_extended:
                continue
            if marker == full and not is_extended:
                allowed = targets
            else:
                # Bounded split also rejects partial rows, duplicates, reordered
                # entries, changed inputs, a different replay or extra rows.
                parts = marker.split(b'\n', (MAX_POINTS if is_extended else BATCH_SIZE)+1)
                if len(parts) < 3 or parts[-1]:
                    continue
                if is_extended:
                    if extended is None:
                        ids = [p['id'] for p in ordered]
                        ext_header, *ext_rows = _sheet(report, ids, context=True).splitlines(keepends=True)
                        extended = ext_header, {row: i for i, row in enumerate(ext_rows)}
                    expected, index = extended
                else:
                    expected, index = header, known
                if parts[0]+b'\n' != expected:
                    continue
                indices = [index.get(line+b'\n', -1) for line in parts[1:-1]]
                if -1 in indices or indices != sorted(set(indices)):
                    continue
                allowed = [ordered[i]['id'] for i in indices if ordered[i]['id'] in requested]
            if not allowed or not files._local(root).is_dir():
                continue
            # The whole-batch receipt can be ERROR (v1.1 between rounds) or
            # absent (game closed). Each completed pair has its own receipt.
            receipt = review/(nonce+'.video')
            if os.path.lexists(receipt):
                line = files._read(receipt, 1024)
                if not re.fullmatch(rb'(?:OK|ERROR [ -~]+)\r?\n', line):
                    continue
        except (OSError, ValueError):
            continue
        yield root, allowed, is_extended


def _pair(report, root, point, context=None, inventory=None):
    """Require an atomically published BBPAIR, both input streams' images and no links."""
    folder = files._local(root/point)
    files._regular(folder/'pair.txt')
    for side in ('original', 'ghost'):
        files._local(folder/side)
    # Checks the replay key, both coordinates, side, window, Ghost bytes and exact frame list.
    job, = compare_video.capture_jobs(report, root, point)
    if context is not None:
        check(('context' in job) == context, f'{point} 的截图缺少对应的前后画面或回执版本不符')
    dims = set()
    for side in ('original', 'ghost'):
        for i in range(job['frame_counts'][side]):
            path = files._regular(job[side]/f'{i:04d}.bmp')
            width, height = compare_video.bmp_shape(path)
            check(width <= 1280 and height <= 720 and path.stat().st_size == 54 + 4*width*height,
                  f'{point} 的画面大小不符')
            if inventory is not None:
                inventory[path] = _identity(path)
            dims.add((width, height))
    check(len(dims) == 1, f'{point} 的画面尺寸发生变化')
    return job.get('context')


def is_context(path):
    """Use on a clip returned by completed() or run() to select its viewer path."""
    return Path(path).parent.name == 'videos-context'


def _clip(out, point, context):
    return out / ('videos-context' if context else 'videos') / (point+'.mp4')


def _stamp(snapshot, path, create=False):
    """Only this report's exact, previously verified MP4 may be reused."""
    h = hashlib.sha256()
    with files._regular(path).open('rb') as fp:
        check(0 < os.fstat(fp.fileno()).st_size <= 512 << 20, f'视频大小异常 {path}')
        for block in iter(lambda: fp.read(1 << 20), b''):
            h.update(block)
    # Distinguish editions even if a user copies a classic MP4 into the new
    # folder. Old receipts and files stay byte-for-byte intact.
    version, prefix = (2, 'clip-context') if is_context(path) else (1, 'clip')
    timing = ''
    if version == 2:
        body = files._read(path.parent.parent/f'clip-time-{path.stem}.json', 128)
        timing = ' ' + hashlib.sha256(body).hexdigest()
    data = f'BBCLIP {version} {path.stem} {hashlib.sha256(snapshot).hexdigest()} {h.hexdigest()}{timing}\n'.encode('ascii')
    stamp = path.parent.parent/f'{prefix}-{path.stem}-{h.hexdigest()[:16]}.txt'
    if create and not os.path.lexists(stamp):
        with stamp.open('xb') as fp:
            fp.write(data)
    check(os.path.lexists(stamp) and files._read(stamp, 512) == data,
          f'已有同名视频，无法确认它属于这份报告。请先移走 {path}')


def _encode(out, snapshot, root, point, managed, timing=None):
    dest = _clip(out, point, timing is not None)
    videos = dest.parent
    if os.path.lexists(videos):
        check(files._local(videos).is_dir(), f'视频输出路径不是本地目录 {videos}')
    path = out/'report.json'
    check(files._read(path, compare_video.REPORT_BYTES) == snapshot, '采集期间报告发生变化')
    check(not os.path.lexists(dest), f'已有同名结果，请先移走 {dest}')
    if timing is not None:
        # Actual KO tails may be shorter than planned. Keep the exact BBPAIR
        # values alongside the MP4 so the viewer can align even without BMPs.
        meta = out/f'clip-time-{point}.json'
        payload = json.dumps(timing, separators=(',', ':')).encode('ascii')
        check(not os.path.lexists(meta) or files._read(meta,128) == payload,
              f'已有另一组视频时长记录，请先移走 {meta}')
    # compare_video publishes only to an unused name after checking frame count,
    # timing and stream format. Leave any existing unrelated videos untouched.
    compare_video.main(['capture', str(path), str(root), str(videos), '--only', point])
    check(files._regular(dest).stat().st_size > 0, f'编码结果为空 {dest}')
    if timing is not None:
        if not os.path.lexists(meta):
            with meta.open('xb') as fp:
                fp.write(payload)
        check(files._read(meta,128) == payload, '编码期间视频时长记录发生变化')
    if managed:
        _stamp(snapshot, dest, create=True)
    print(f'已保存对比视频 {dest}', flush=True)
    return dest


def completed(out,report):
    """Only use clips whose receipt matches the JSON and every encoded byte."""
    snapshot=files._read(out/'report.json',compare_video.REPORT_BYTES)
    check(json.loads(snapshot)==report,'原报告发生变化')
    verified=[]
    for point in _chronological(_ranked(report)):
        for context in (True, False):
            path = _clip(out, point, context)
            if not os.path.lexists(path):continue
            try:_stamp(snapshot,path)
            except (OSError,ValueError):continue
            verified.append(path)
            break
    return verified


def _identity(path):
    info = path.lstat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _release(out, snapshot, root, point, inventory, dest):
    """Release only known, unmodified images after the published MP4 verifies."""
    check(inventory and dest == _clip(out,point,True), '没有可核验的临时帧')
    check(files._read(out/'report.json', compare_video.REPORT_BYTES) == snapshot,
          '报告发生变化，保留截图')
    # Do a full pass before unlinking anything. Ignore unrelated files and keep
    # pair.txt, the report, both video editions and all receipt files.
    for path, identity in inventory.items():
        check(files._regular(path).parent in (root/point/'original', root/point/'ghost')
              and re.fullmatch(r'[0-9]{4}\.bmp', path.name) and _identity(path)==identity,
              f'编码期间截图发生变化，保留现场 {path}')
    # A modified input must not yield a reusable video receipt on retry.
    _stamp(snapshot,dest,create=True)
    _stamp(snapshot,dest)
    for path, identity in inventory.items():
        # Antivirus/indexers may briefly hold a just-read Windows file.
        for attempt in range(6):
            try:
                check(_identity(files._regular(path)) == identity, f'临时帧已变更 {path}')
                path.unlink()
                break
            except PermissionError:
                if attempt == 5:raise
                time.sleep(.1)
    print(f'{point} 视频已核验，已清理 {len(inventory)} 张临时截图。',flush=True)


def _stream_tag(snapshot,root):
    return f'BBSTREAM 1 {root.name} {hashlib.sha256(snapshot).hexdigest()}\n'.encode('ascii')


def _resume(out, review, report, snapshot, targets, full, context=False, force_ids=()):
    ready = {}
    for point in targets:
        for extended in ((True,) if point in force_ids else (True, False)):
            dest = _clip(out, point, extended)
            if not os.path.lexists(dest):
                continue
            _stamp(snapshot, dest)
            ready[point] = dest
            print(f'已核对现有视频 {point}，跳过重录。', flush=True)
            break
    if len(ready) == len(targets):
        return ready
    for root, allowed, extended in _previous_jobs(out, review, report, targets, full, context):
        for point in allowed:
            if point in ready or not os.path.lexists(root/point):
                continue
            try:
                # v1.4 and older recovery never takes ownership of users' BMPs.
                tag = out/('capture-'+root.name[4:]+'.stream')
                cleanup = (extended and os.path.lexists(tag) and
                           files._read(tag,256)==_stream_tag(snapshot,root))
                inventory = {} if cleanup else None
                timing = _pair(report, root, point, context=extended, inventory=inventory)
            except (OSError, ValueError) as exc:
                print(f'忽略不完整或不匹配的旧采集 {point}。{exc}', flush=True)
                continue
            print(f'从已完成的双路截图恢复 {point}，无需重录。', flush=True)
            ready[point] = _encode(out, snapshot, root, point, not cleanup, timing=timing)
            if cleanup:
                _release(out,snapshot,root,point,inventory,ready[point])
        if len(ready) == len(targets):
            break
    return ready


def _space_needed(report, pending, context=False):
    # Managed context captures pause for cleanup. Only the largest pair needs
    # scratch space. Legacy capture keeps all pairs until the batch completes.
    frames = 0
    for point in report['points']:
        if point['id'] in pending:
            run = compare_video.representative(point)
            n = sum(compare_video.capture_lengths(run))
            if context:
                lead, tail_a, tail_b = selection.context_lengths(report, point)
                frames = max(frames,n + 2*lead + tail_a + tail_b)
            else:
                frames += n
    return frames * (1280*720*4 + 4096) + (128 << 20)


def _replay(path, cache_name, key):
    raw = files._read(path, 65536)
    check(len(raw) == 65536 and cache_name.lower() in {name.lower() for name in files._aliases(raw)}
          and scoring.identity(raw_inputs.decode(raw)) == key, "录像与报告不符")
    return raw


def run(game: Path, out: Path, report: dict, cache_name: str, timeout: int = 600, *,
        recover_only=False, ids=None, context=False, force_ids=None):
    """Return chronological clips. force_ids upgrades a classic clip without overwriting it."""
    check(isinstance(report, dict) and report.get("demo") is False, "演示数据不能启动视频采集")
    key = report.get("replay_id")
    check(isinstance(key, str) and re.fullmatch("[0-9a-f]{16}", key) and int(key, 16),
          "录像标识无效")
    check(isinstance(cache_name, str) and re.fullmatch(r"L[0-9a-fA-F]{16}\.dat", cache_name),
          "缓存文件名无效")
    check(type(timeout) is int and timeout > 0, "等待时长必须为正整数秒")
    game, out = files._local(game), files._local(out)
    private = os.path.lexists(game/'BBCF_AutoReview.install.json')
    check(type(context) is bool, '前后画面选项无效')
    check(private or (ids is None and not context), '选择点位录制需要先在工作台安装复盘组件')
    # Unmanaged installations read the full permanent sheet. Their game chooses
    # the highest scores itself, so we must mirror that older selection exactly.
    targets = _targets(report, ids) if private else _chronological(_ranked(report)[:BATCH_SIZE])
    if force_ids is None:
        force_ids = []
    check(isinstance(force_ids, (list, set)) and all(type(k) is str for k in force_ids)
          and len(set(force_ids)) == len(force_ids) and set(force_ids) <= set(targets)
          and (not force_ids or context), '重录点必须属于本次前后画面录制范围')
    force_ids = set(force_ids)
    if not targets:
        check(not recover_only, '报告没有可恢复的标记')
        print("无候选点，跳过视频采集。", flush=True)
        return []
    check(type(report.get("side")) is int and report["side"] in (1, 2), "接管方无效")
    ai = game / "BBCF_IM" / "ReplayAI"
    review = files._local(ai / "AutoReview")
    videos = out / ('videos-context' if context else 'videos')
    report_path = out / "report.json"
    snapshot = files._read(report_path, compare_video.REPORT_BYTES)
    check(json.loads(snapshot) == report, "已保存的报告与本次扫描不一致")
    try:
        full = scoring.markers(report)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("报告缺少有效的代表分支") from exc
    cache = ai/'Cache'/cache_name
    archive = out/cache_name
    source = archive if os.path.lexists(archive) else cache
    raw = _replay(source, cache_name, key)
    if os.path.lexists(review/'Captures'):
        files._local(review/'Captures')
    for tool in ("ffmpeg", "ffprobe"):
        check(shutil.which(tool), f"找不到 {tool}，请先将完整的 FFmpeg 加入 PATH")

    ready = (_resume(out, review, report, snapshot, targets, full, context, force_ids)
             if private or recover_only else {})
    pending = [k for k in targets if k not in ready]
    if recover_only or not pending:
        check(ready, '没有找到与报告匹配的完整双路截图或已核验视频。可选择补录缺失片段。')
        print(f'已核验 {len(ready)}/{len(targets)} 段视频，无需启动游戏。', flush=True)
        return [ready[p] for p in targets if p in ready]

    if context:
        # Capture starts before the scored frame. Stable ties keep the original
        # chronological order, including two points with the same seek frame.
        by_id = {p['id']: p for p in report['points']}
        def seek(ident):
            point = by_id[ident]
            lead = selection.context_lengths(report, point)[0]
            return point['round'], point['frame'] - lead, point['frame']
        pending.sort(key=seek)
    size = len(pending) if context else BATCH_SIZE
    batches = range(0, len(pending), size)
    for number, start in enumerate(batches, 1):
        batch = pending[start:start+size]
        needed = _space_needed(report, set(pending[start:]), context=context)
        free = shutil.disk_usage(review).free
        mode = (f'单次启动录制 {len(batch)} 处。临时截图峰值含预留空间' if context else
                f'旧版录制第 {number}/{len(batches)} 批，游戏盘预计需要')
        print(f'{mode} {needed/(1<<30):.2f} GiB，可用 {free/(1<<30):.2f} GiB。成片另占报告盘空间。', flush=True)
        check(free >= needed, f'游戏盘空间不足。待录片段预计需要 {needed/(1<<30):.2f} GiB，现有视频和截图会保留。')
        check(files._read(report_path, compare_video.REPORT_BYTES) == snapshot, '采集前报告发生变化')
        exe = files._regular(game / "BBCF.exe")
        if private:
            from install_im import game_exe
            exe = game_exe(game)
        if private and source == archive and not os.path.lexists(cache):
            cache.parent.mkdir(exist_ok=True)
            files._local(cache.parent)
            with tempfile.TemporaryDirectory(dir=cache.parent, prefix='review_') as tmp:
                copy = Path(tmp)/cache_name
                copy.write_bytes(raw)
                files._publish(copy, cache)
            print('已从报告内的原始录像恢复游戏缓存。', flush=True)
        check(files._read(cache, 65536) == raw, '游戏缓存与报告内录像不符，未覆盖原文件')
        process = _capture(exe, review, out, report, cache_name, snapshot, full, private,
                           batch, targets, timeout, context, force_ids)
        ready.update((point, _clip(out, point, context)) for point in batch)
        if number < len(batches):
            # The next process cannot share Steam or game state with the old
            # one. The completed batch is encoded and stamped before waiting.
            if process.poll() is None:
                print('正在等待上一批游戏进程退出。如有退出确认窗口，请正常关闭游戏。', flush=True)
            try:
                status = process.wait(timeout=min(60, timeout))
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError('上一批游戏窗口仍在运行。已保留视频，请正常退出游戏后继续补录。') from exc
            check(status == 0, f'上一批游戏进程异常退出，退出码 {status}。已保留视频，可继续补录。')
    print("视频已保存至", videos, flush=True)
    return [ready[p] for p in targets]


def _capture(exe, review, out, report, cache_name, snapshot, full, private, pending, targets,
             timeout, context, force_ids):
    """The Studio sends the full selection once and acknowledges each pair."""
    stream = private and context
    check(1 <= len(pending) <= (MAX_POINTS if stream else BATCH_SIZE), '单次所选复盘点数量无效')
    key = report['replay_id']
    videos = out / ('videos-context' if context else 'videos')
    report_path = out / 'report.json'
    nonce = secrets.token_hex(8)
    store = 'job-'+nonce if private else key
    captures = review / "Captures" / store
    if stream:
        check(not os.path.lexists(captures), '本次临时目录已存在，拒绝复用')
    old = _existing(captures)
    previous = _existing(videos)
    for root, names, suffix in ((captures, old, ""), (videos, previous, ".mp4")):
        occupied = {name.casefold() for name in names}
        for point in pending:
            name = point + suffix
            check(name.casefold() not in occupied, f"已有同名结果，请先移走 {root / name}")
    receipt = review / (nonce + ".video")
    check(not os.path.lexists(receipt), "同名采集回执已存在，拒绝复用")
    marker = _sheet(report, pending, context=context) if private else full
    check(len(marker) <= MARKER_BYTES, '标记数据超过 2 MiB')
    sheet = review/(store+'.txt')
    if private:
        with sheet.open('xb') as fp:
            fp.write(marker)
    check(files._read(sheet, MARKER_BYTES) == marker,
          "已安装的标记与本次报告不符，跳过视频采集")
    token = key + cache_name[1:17].lower() + nonce
    print("启动可见游戏采集", ", ".join(pending), "，请勿操作回放。", flush=True)
    env = _environment(token)
    if private:
        env['BBCF_IM_REVIEW_STORE'] = '1'
        with (out/('capture-'+nonce+'.txt')).open('x', encoding='utf8') as fp:
            fp.write(str(captures))
    if stream:
        env['BBCF_IM_REVIEW_STREAM']='1'
        with (out/('capture-'+nonce+'.stream')).open('xb') as fp:
            fp.write(_stream_tag(snapshot,captures))
    process = subprocess.Popen([str(exe)], cwd=exe.parent, env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if stream:
        try:
            _consume(process, receipt, captures, out, report, snapshot, sheet, marker, pending, timeout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            try:
                if files._local(captures).is_dir():
                    (captures/'.stop').touch(exist_ok=False)
            except (ValueError,OSError):
                pass
            raise ValueError(f'{exc} 已完成的视频会保留。请退出游戏后从原报告继续补录。') from exc
        _close_recorder(process)
        return process
    try:
        _wait(process, receipt, min(600, timeout))
    except (OSError, ValueError) as exc:
        if private and files._read(report_path, compare_video.REPORT_BYTES) == snapshot:
            # A round transition can fail after the preceding pairs were published.
            # Never terminate a failed recording instance or import a .partial directory.
            ready = _resume(out, review, report, snapshot, targets, full, context, force_ids)
            if ready:
                raise ValueError(f'{exc} 已保留 {len(ready)}/{len(targets)} 段视频，可继续补录。') from exc
        raise

    check(files._read(report_path, compare_video.REPORT_BYTES) == snapshot, "采集期间报告发生变化")
    check(files._read(sheet, MARKER_BYTES) == marker, "采集期间标记发生变化")
    check(_existing(captures) - old == set(pending),
          ("采集结果与所选点位不符，应为 " if private else "采集结果与评分排名不符，应为 ") + ", ".join(pending))
    check(_existing(videos) == previous, "采集期间输出目录发生变化")
    timings = {p: _pair(report, captures, p, context=context) for p in pending}
    if private:
        _close_recorder(process)
    for point in pending:
        _encode(out, snapshot, captures, point, private, timing=timings[point])
    return process

def _consume(process, receipt, root, out, report, snapshot, sheet, marker, pending, timeout):
    """The game stays paused until its current pair has been durably accepted."""
    completed_ids=set()
    count=len(pending)
    for index, point in enumerate(pending, 1):
        progress=f'[{index}/{count}] {point}'
        print(f'{progress} 等待原局和接管画面…',flush=True)
        _wait(process,receipt,timeout,pair=root/point)
        completed_ids.add(point)
        check(_existing(root)==completed_ids, '采集结果与所选点位或顺序不符')
        check(files._read(sheet,MARKER_BYTES)==marker, '采集期间标记发生变化')
        check(files._read(out/'report.json',compare_video.REPORT_BYTES)==snapshot,'采集期间报告发生变化')
        inventory={}
        timing=_pair(report,root,point,context=True,inventory=inventory)
        print(f'{progress} 正在合成并核验 MP4…',flush=True)
        dest=_encode(out,snapshot,root,point,False,timing=timing)
        check(files._read(sheet,MARKER_BYTES)==marker, '编码期间标记发生变化，保留截图')
        _release(out,snapshot,root,point,inventory,dest)
        if index<count:
            needed=_space_needed(report,{pending[index]},context=True)
            check(shutil.disk_usage(root).free>=needed,
                  f'游戏盘空间不足，下一处预计需要 {needed/(1<<30):.2f} GiB。')
        # Atomic exclusive creation. No new pair is written until this exact
        # signal arrives, including before the final game receipt.
        (files._local(root)/('.ok-'+point)).touch(exist_ok=False)
        print(f'{progress} 已完成。',flush=True)
    _wait(process,receipt,timeout)
    check(_existing(root)==completed_ids, '录制结束时发现未请求的采集结果')
