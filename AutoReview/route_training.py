"""Run BB IM's route, step-edge and held-out tests on an existing RE:FRAME bot.

BotPipeline normally builds model_test.bin before model.bin. Here model.bin
already exists and remains untouched. Only the ancillary models are installed.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np

import ghost_setup as gs
import install_im
import raw_inputs
import reader
import replay_meta
import run_review as w
from run_review import _require as check

# RCDATA is contiguous in both supported PE builds. Read the bundled sources as
# bytes, never load the DLL or execute unverified scripts left by another mod.
# Exact hashes from native/resource-hashes.json (9.0.1 + RE:FRAME patch).
_SCRIPTS = {
    "train": (b'"""Trains a replay bot', 42772, "6778dca440803ec4739fd124e25a65f44a06b797e7aa8bc89649687a617dd3bf"),
    "eval": (b'"""Whole-exchange test', 24873, "f789b4d5fd85be8d8d662379ae5711f294d5f41739267137ccbbbd86052b87aa"),
    "scorecard": (b'"""Scorecard of a Replay', 64253, "fa80242ae373e830bca8f5d9f808bb793c93d74d281cff45aae09e053269ce96"),
    "routes": (b'"""Route models of a Replay', 6758, "59d27161e20dede38a70a79d846b584bca451c4dd7484de22e441b60f42798db"),
    "pickscore": (b'"""Pick scorer for a Replay', 8706, "72c0997a8ef3d154c24b7ca9d70edd45c4054177d35e5199cb45b55ee29b6b2e"),
    "stepedges": (b'"""Step edges (Kam', 11708, "ba0f015103053c09bc0f7323f52e436ceb667ebda7d8973c19c15f7e5f59ac7d"),
}
_MIN_ROUTES = 100
_ROUTERS = tuple("routescore" + test + suffix + ".bin" for test in ("", "_test")
                 for suffix in ("", "_1", "_2", "_3", "_4"))
_AUX = ("model_test.bin", "stepedges.tsv", "scorecard.txt") + _ROUTERS
_INPUTS = ("frames.bin", "bot.ini", "actions.txt", "replays.txt", "model.bin")


def _log(*args):
    print(*args, flush=True)


def _extract(dll, workspace):
    scripts = {}
    for name, (prefix, size, digest) in _SCRIPTS.items():
        offset = dll.find(prefix)
        data = dll[offset:offset + size]
        check(offset >= 0 and hashlib.sha256(data).hexdigest() == digest,
              f"复盘 DLL 的 {name} 脚本与发布版本不符，请先更新复盘组件")
        path = workspace / f"replayai_{name}.py"
        with path.open("xb") as f:
            f.write(data)
        scripts[name] = path
    return scripts


def _environment(ai, device, gpu_index):
    if device == "auto":
        device = gs._installed_device(ai / "Trainer")
        if not device:
            device = next((d for d in gs.DEVICES if gs.tools_ready(ai, d)), None)
    check(device in gs.DEVICES and gs.tools_ready(ai, device),
          "未找到所选设备的训练工具，请先在此复盘安装中完成一次基础训练")
    check(gpu_index is None or (device != "cpu" and type(gpu_index) is int and 0 <= gpu_index < 64),
          "所选显卡无效")
    trainer = gs.trainer_path(ai, device)
    python = w._regular(trainer / "python" / "python.exe")
    env = {k: v for k, v in gs._env(1, device, False, gpu_index).items()
           if not k.upper().startswith(("BBCF_IM_", "PICK_"))
           and k.upper() not in {"SC_OUT", "SETS", "HOLDOUT_MOD", "OPP_CHAR", "MAX_HELD"}}
    # Upstream's tiny CPU route MLP can spend more time scheduling threads than fitting.
    env.update(OMP_NUM_THREADS="2", MKL_NUM_THREADS="2")
    return python, device, env


def _capture(path):
    if not os.path.lexists(path):
        return None
    s = w._regular(path).stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def _snapshot(folder):
    return {name: _capture(folder / name) for name in (*_INPUTS, *_AUX)}


def _publish(folder, stage, names, snapshot):
    """Save any previous versions, then replace verified sidecars; undo on error."""
    check(set(names) <= set(_AUX), "附加文件清单不符")
    check(snapshot == _snapshot(folder), "补训期间源模型或训练记录已改变，已停止写入")
    previous = [name for name in names if snapshot[name] is not None]
    if previous:
        backups = folder.parent.parent / "RouteBackups"
        backups.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(dir=w._local(backups), prefix=folder.name + "-"))
        for name in previous:
            shutil.copy2(w._regular(folder / name), backup / name)
        _log("旧版附加文件已备份到", backup)
    installed = []
    try:
        for name in names:
            target = folder / name
            check(_capture(target) == snapshot[name], f"{name} 已改变，停止写入")
            if name in previous:
                os.replace(stage / name, target)
            else:
                w._publish(stage / name, target)
            installed.append(name)
    except BaseException:
        for name in reversed(installed):
            if name in previous:
                os.replace(backup / name, folder / name)
            else:
                (folder / name).unlink()
        raise


def _prepare(folder, stage, account, char):
    # Use the same checks as an ordinary scan, with no target replay reserved.
    names = w._training(folder, w.Plan(account, char, 240, 0, 0, "", 1, 1), b"")
    check(5 <= len(names) <= 10000, "补训需要 5 至 10000 场训练记录")
    gs._model(folder / "model.bin")
    shutil.copyfile(w._regular(folder / "frames.bin"), stage / "frames.bin")
    actions = w._read(folder / "actions.txt", 4 << 20)
    (stage / "actions.txt").write_bytes(actions)
    with (stage / "frames.bin").open("rb") as f:
        index = reader._index(f, None)
        check({r[4] for r in index} == names and len({r[5] for r in index}) == 1,
              "仅支持相同对手角色的完整训练记录")
        # Preserve the exact segment order: the folds use index % 5.
        positions = {}
        for _, offset, size, count, name, opponent in index:
            f.seek(offset - reader._HEADER.size + 6)
            positions[name] = (f.read(1)[0], char, opponent)
    (stage / "replays.txt").write_text("".join(n + "\n" for n in positions), encoding="ascii")
    (stage / "bot.ini").write_text(
        f"[Bot]\nSteamId={stage.name.split('_')[0]}\nCharacter={char}\nReplays={len(names)}\n", encoding="ascii")
    return positions


def _opponent(folder, stage, positions, exclude):
    """Expose only a compatible local opponent to IM's optional route_o planner.

    The planner ranks by the line count of replays.txt and tests frames.bin
    for existence only. The game reads the real opponent in Bots, never this
    temporary directory. No opponent recordings are added to the trainee.
    """
    _, char, rival = next(iter(positions.values()))
    best = None
    for other in sorted(folder.parent.glob(f"*_{rival}")):
        m = re.fullmatch(r"([1-9][0-9]{0,17})_[0-9]+", other.name)
        if (not m or int(m[1]) >= 1 << 58 or other == folder or
                m[1] in (stage.name.split("_")[0], folder.name.split("_")[0])):
            continue
        try:
            with w._regular(other / "frames.bin").open("rb") as stream:
                index = reader._index(stream, None)
            if (len(index) < 5 or (best and len(index) <= best[0])
                    or {r[5] for r in index} != {char}):
                continue
            listed = w._read(other / "replays.txt", 1 << 20)
            w._training(other, w.Plan(int(m[1]), rival, 240, 0, 0, "", 1, 1), exclude)
            gs._model(other / "model.bin")
            best = len(index), other.name, listed
        except (ValueError, OSError, KeyError):
            continue
    if best:
        peer = stage.parent / best[1]
        peer.mkdir()
        (peer / "replays.txt").write_bytes(best[2])
        (peer / "frames.bin").touch()
        return best[1].replace("_", " ")


def _jobs(plan, stage, positions, opponent=None):
    """Accept only generated, local plans with reviewed replay identifiers."""
    lines = w._read(plan, 8 << 20).decode("ascii").splitlines()
    key, char = stage.name.split("_")
    check(lines and lines[0].split()[:3] == ["eval", key, char], "补训计划目标不符")
    start = 1
    if opponent is not None:
        check(len(lines) > 1 and lines[1] == "opp " + opponent, "路线计划对手不匹配")
        start = 2
    jobs = []
    reordered = False
    for i, line in enumerate(lines[start:], start):
        fields = line.split()
        if not fields:
            continue
        if fields[0] in ("set", "envaxis"):
            continue
        check(len(line) < 16382 and fields[0] in positions and len(fields) >= 2 and
              all(re.fullmatch(r"[1-6]:[0-9]{1,5}:[a-z]+(?::[0-9]{1,4})?", v)
                  for v in fields[1:]), "补训计划包含无法核对的窗口")
        if plan.name == "stepedges.txt":
            # IM groups these windows by move. The engine only rewinds to
            # the current hit, so an earlier round cannot be tested later.
            windows = sorted(fields[1:], key=lambda x: tuple(map(int, x.split(":")[:2])))
            if windows != fields[1:]:
                lines[i] = " ".join([fields[0], *windows])
                reordered = True
        jobs.append(fields[0])
    if reordered:
        plan.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    return jobs


def _verify_cache(game, positions, names):
    ai = game / "BBCF_IM" / "ReplayAI"
    cache = ai / "Cache"
    cache.mkdir(exist_ok=True)
    w._local(cache)
    for name in names:
        path = cache / name
        # Imports from an existing IM installation don't copy the original cache.
        if not os.path.lexists(path) and game.name == "BBCF_ReFrame":
            origin = game.parent / "BBCF_IM" / "ReplayAI" / "Cache" / name
            if os.path.lexists(origin):
                w._regular(origin)
                raw = replay_meta._read_dat(origin.parent, name)
                with tempfile.TemporaryDirectory(dir=cache, prefix="ar_") as tmp:
                    src = Path(tmp) / name
                    src.write_bytes(raw)
                    w._publish(src, path)
        check(os.path.lexists(path), f"补训需原录像，缺少 {path}。请恢复对应的 Cache 文件后重试")
        w._regular(path)
        q = raw_inputs.decode(replay_meta._read_dat(cache, name))
        side, char, opp = positions[name]
        check(q.chars[side] == char and q.chars[1 - side] == opp, f"缓存座位或角色不符 {name}")


def _remaining(end):
    left = end - time.monotonic()
    check(left > 0, "路线补训超时")
    return left


def _play(exe, plan, total, end):
    """One hidden IM worker per plan. Verify its own PID and completion count."""
    worker = gs._number()
    im = exe.parent / "BBCF_IM"
    slot = im / f"replayai_worker_{worker}.txt"
    w._vacant(plan, slot)
    done = w._sidecar(plan, ".done")
    with w._claim(slot, (str(plan) + "\n").encode("utf-8")):
        proc = w._start(exe, worker)
        last = None
        try:
            while proc.poll() is None:
                try:
                    proc.wait(timeout=min(5, _remaining(end)))
                except subprocess.TimeoutExpired:
                    try:
                        fields = w._read(done, 256).split()
                    except (OSError, ValueError):
                        continue  # updated in place while the test runs
                    if fields[:1] and fields[0].isdigit() and fields[0] != last:
                        last = fields[0]
                        _log(f"{plan.stem} · 已结算 {int(last)}/{total} 场")
            check(proc.returncode == 0, f"{plan.stem} 后台评测退出码 {proc.returncode}，查看 DEBUG_worker{worker}.txt")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()
    fields = w._read(done, 256).split()
    check(fields == f"{total} {total} pid {proc.pid} end".encode().split(),
          f"{plan.stem} 评测未完整结算，查看 DEBUG_worker{worker}.txt")
    with w._regular(w._sidecar(plan, ".out.csv")).open("rb") as csv:
        check(csv.readline() and csv.readline(), f"{plan.stem} 游戏未写评测数据")
        if plan.name == "stepedges.txt":
            csv.seek(0)
            check(any(line.split(b",", 4)[3:4] == [b"envrun"] for line in csv),
                  "衔接任务缺少实际测试记录")


def _validate_model(path):
    blob = w._read(path, 2 << 20)
    # BotRuntime::PickScorer / replayai_pickscore.save, version 2.
    n, h = 93, 64
    count = 2*n + n*h + h + h*h + h + h + 1
    check(blob[:16] == struct.pack("<4I", 0x43534B50, 2, n, h) and len(blob) == 16 + 4*count,
          f"路线评分模型不完整 {path.name}")
    values = np.frombuffer(blob, dtype="<f4", offset=16)
    check(np.isfinite(values).all() and (values[n:2*n] > 0).all(), "路线评分参数无效，未安装")


def _validate_edges(path):
    rows = w._read(path, 8 << 20).decode("ascii").splitlines()
    check(rows and rows[0].startswith("# from\tto\tair\t"), "衔接数据格式错误")
    for line in rows[1:]:
        row = line.split("\t")
        check(len(row) == 14 and all(re.fullmatch(r"[\da-fA-F]{1,8}", s) for s in row[:2])
              and row[2] in ("0", "1") and all(re.fullmatch("-?[0-9]+", s) for s in row[3:])
              and int(row[6]) > 0, "衔接数据损坏")
    return len(rows) - 1


def _validate_score(path):
    rows = w._read(path, 4 << 20).decode("utf-8").splitlines()
    score = next((float(s.split("\t")[1]) for s in rows if s.startswith("overall\t")), -1)
    check(rows and rows[0] == "scorecard\t1" and 0 <= score <= 100
          and any(re.fullmatch(r"meta\twindows\t[1-9][0-9]*", s) for s in rows),
          "没有足够的有效留出窗口生成评分卡")
    return score


def _script(command, workspace, env, end):
    """Collect output without blocking a full pipe or losing training progress."""
    log = workspace / "trainer.log"
    with log.open("wb") as out, log.open("rb") as stream:
        proc = subprocess.Popen(command, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT)
        last = -1
        try:
            while proc.poll() is None:
                try:
                    proc.wait(timeout=min(5, _remaining(end)))
                except subprocess.TimeoutExpired:
                    values = re.findall(rb"^PROGRESS (0\.\d+|1\.0+) ", stream.read(), re.M)
                    if values:
                        percent = int(float(values[-1]) * 100)
                        if last != percent:
                            _log(f"留出网络训练 {percent}%")
                            last = percent
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()
    return proc.returncode, log.read_text("utf-8", errors="replace")


@contextmanager
def _mounted(stage, bots):
    # Only expose the temporary bot to BB IM while it runs an evaluation.
    live = bots / stage.name
    check(not os.path.lexists(live), "临时模型编号冲突，请重试")
    os.rename(stage, live)
    try:
        yield
    finally:
        os.rename(live, stage)


def _pipeline(exe, folder, stage, scripts, positions, python, device, env, end, *, exclude=b""):
    workspace = stage.parent
    snapshot_files = ["model_test.bin"]

    def run(tool, *params):
        command = [str(python), "-B", "-X", "utf8", "-u", str(scripts[tool]), *map(str, params)]
        code, log = _script(command, workspace, dict(env, MAX_HELD="100" if tool == "routes" else "120"), end)
        if (code and tool == "scorecard" and params[0] == "score"
                and ("no usable windows" in log or "ZeroDivisionError" in log)):
            # The original scorer divides by the count of action changes.
            # A tiny held-out set can have none. Don't invent an overall score.
            _log("留出窗口或有效动作变化不足，本次未生成评分卡。")
            return False
        if code and tool == "train" and "too little recorded fighting" in log:
            raise ValueError("留出录像后剩余有效帧不足，请用更多或更长的录像训练。")
        check(code == 0, f"{tool} 失败，退出码 {code}。{log.strip()[-480:]}")
        if tool == "train":
            check("DONE " in log and ("(processor)" if device == "cpu" else "(graphics card)") in log,
                  "未能确认留出网络的训练设备")
        for line in log.splitlines():
            if "route options" in line or "steps seen" in line or "replay plays" in line:
                _log(line)
        return True

    def evaluate(plan, opponent=None):
        jobs = _jobs(plan, stage, positions, opponent)
        if not jobs:
            _log(plan.stem, "未找到符合条件的窗口")
            return False
        _verify_cache(exe.parent, positions, set(jobs))
        _log(f"{plan.stem} · 开始后台评测 {len(jobs)} 场")
        with _mounted(stage, folder.parent):
            _play(exe, plan, len(jobs), end)
        return True

    _log(f"1/4 · 用 {device} 训练留出网络，每 5 场留 1 场。原 model.bin 保留。")
    base = gs._path(folder.parent.parent / "Base")
    character_base = base / (stage.name.split("_")[1] + ".bin")
    if os.path.lexists(character_base):
        w._regular(character_base)
    run("train", stage, "--holdout", 5, "--out", stage / "model_test.bin", "--base-auto", base)
    gs._model(stage / "model_test.bin")
    routes = 0
    if len(positions) >= _MIN_ROUTES:
        _log("2/4 · 分三组从同一快照测试候选路线，按真连伤害训练评分模型")
        opponent = _opponent(folder, stage, positions, exclude)
        run("routes", "plan", stage, workspace / "route")
        plans = []
        for suffix in ("s", "o", "x1", "x2"):
            plan = workspace / f"route_{suffix}.txt"
            if suffix == "o":
                if not plan.exists():
                    continue
                check(opponent is not None, "没有匹配该计划的对手模型")
                _log("IM 追加对手 Ghost 路线测试", opponent.replace(" ", "_"))
            if evaluate(plan, opponent if suffix == "o" else None):
                size = w._regular(w._sidecar(plan, ".picks.bin")).stat().st_size
                check(size % 4928 == 0, "路线分支记录截断")
                if size:
                    plans.append(plan)
                w._sidecar(plan, ".out.csv").unlink()
        if plans:
            run("routes", "train", stage, *plans)
            for name in _ROUTERS:
                _validate_model(stage / name)
            routes = 5
            snapshot_files.extend(_ROUTERS)
        else:
            _log("没有可用的路线分支，无法训练路线评分。继续测量常用衔接。")
    else:
        _log(f"2/4 · {len(positions)} 场，未达到原版 100 场路线评分门槛，继续衔接测试")

    _log("3/4 · 测量常用衔接的间距、延迟、对手高度与版边容差")
    edge = workspace / "stepedges.txt"
    run("stepedges", "plan", stage, edge)
    evaluate(edge)
    run("stepedges", "export", stage, edge)
    edges = _validate_edges(stage / "stepedges.tsv")
    _log(f"本次测得 {edges} 组衔接。每组需至少出现 8 次才进入测试。")
    if edges or not (folder / "stepedges.tsv").exists():
        snapshot_files.append("stepedges.tsv")
    else:
        _log("保留旧衔接数据")

    _log("4/4 · 在留出的录像中运行 IM 原版评测")
    card = workspace / "scorecard.txt"
    score = None
    issue = ""
    try:
        run("scorecard", "plan", stage, card)
        if evaluate(card) and run("scorecard", "score", stage, card):
            score = _validate_score(stage / "scorecard.txt")
            snapshot_files.append("scorecard.txt")
            _log(f"IM 留出评测相似度 {score:.1f} / 100")
        else:
            _log("本次未生成评分卡")
    except (ValueError, OSError) as exc:
        # Exam errors do not invalidate the already verified playing models.
        issue = f"留出评测失败。{exc}"
    if len(positions) >= _MIN_ROUTES and not routes:
        issue = "路线评分缺少可用的连段分支。" + issue
    return dict(routes=routes, edges=edges, score=score, issue=issue), snapshot_files


def train(game, bot, *, device="auto", gpu_index=None, timeout=21600):
    check(os.name == "nt", "路线补训需要 Windows 和已安装的复盘组件")
    match = re.fullmatch(r"([1-9][0-9]{0,17})_([0-9]|[12][0-9]|3[0-5])(?:_v([1-9]|[1-5][0-9]|60))?", bot)
    check(match and int(match[1]) < 1 << 58 and timeout > 0, "模型目录或超时参数无效")
    game = w._local(game)
    exe = install_im.game_exe(game)
    im = game / "BBCF_IM"
    ai = w._local(im / "ReplayAI")
    folder = w._local(ai / "Bots" / bot)
    account, char = int(match[1]), int(match[2])
    with w._claim(im / "review_train.lock"):
        return finish_locked(exe, folder, account, char, device, gpu_index, timeout)


def finish_locked(exe, folder, account, char, device, gpu_index, timeout, *, exclude=b""):
    """Main network is ready. Caller owns review_train.lock for this game."""
    game = exe.parent
    ai = folder.parent.parent
    python, device, env = _environment(ai, device, gpu_index)
    end = time.monotonic() + timeout
    check(not any(os.path.lexists(folder / f"routescore{test}_{i}.bin")
                  for test in ("", "_test") for i in (5, 6, 7)), "检测到自定义路线模型，已保留，未执行覆盖")
    with tempfile.TemporaryDirectory(dir=ai, prefix=".route-") as tmp:
        workspace = Path(tmp)
        snapshot = _snapshot(folder)
        check(shutil.disk_usage(ai).free > w._regular(folder / "frames.bin").stat().st_size + (512 << 20),
              "临时空间不足，请为训练记录副本和评测结果腾出空间")
        scripts = _extract(w._read(game / "dinput8.dll", 96 << 20), workspace)
        stage = workspace / f"{gs._number()}_{char}"
        stage.mkdir()
        positions = _prepare(folder, stage, account, char)
        result, files = _pipeline(exe, folder, stage, scripts, positions, python, device, env, end,
                                  exclude=exclude)
        _publish(folder, stage, files, snapshot)
        _log(f"已保存 · {result['routes']} 个正式路线评分模型，{result['edges']} 组衔接。主模型未改动。")
        check(not result["issue"], result["issue"] + "已通过校验的文件已保留。")
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--bot", required=True)
    parser.add_argument("--device", choices=["auto", *gs.DEVICES], default="auto")
    parser.add_argument("--gpu-index", type=int)
    parser.add_argument("--timeout", type=int, default=21600)
    args = parser.parse_args()
    try:
        train(args.game, args.bot, device=args.device, gpu_index=args.gpu_index, timeout=args.timeout)
    except (ValueError, OSError) as error:
        sys.exit(f"路线补训未完成。{error}")
