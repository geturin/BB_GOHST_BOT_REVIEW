"""为复盘训练本地 Ghost。默认只预检。--run 才启动游戏，首次安装需按设备授权。"""
from __future__ import annotations

import argparse
import configparser
from dataclasses import dataclass, replace
import hashlib
import io
import os
import re
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

import numpy as np

import raw_inputs
import online_db
import reader
import replay_meta
import run_review as worker
from run_review import _require as check

ROOT = Path(__file__).resolve().parent
PACK = ROOT / "BBCF-IM-Train-212.zip"
PACK_SHA = "af01d76a733302fe79bf4e46db3cdfb1b3d5bc511eae52a9a705bcaad5b9dfb6"
SOURCES = {911000: "旧版样本 A", 911001: "旧版样本 B"}
DEVICES = {"cpu": 1, "cuda124": 2, "cuda128": 3}
SIZES = {"cpu": "260 MB", "cuda124": "2.7 GB", "cuda128": "3.6 GB"}
EVENTS = {"boot": "游戏已读到训练请求，正在等待主菜单", "prepare": "主菜单已就绪，正在核查训练录像",
          "install": "正在安装 IM 的独立训练工具", "record": "正在用游戏复现录像",
          "train": "正在用全部录像训练主网络", "done": "游戏已载入新模型，正在核对记录"}
ERRORS = {"wrong_opponent": "录制发现其他对手角色，已停止训练",
          "too_few": "游戏复现后有效录像低于本次训练下限，未启动网络训练", "existing_tools": "训练工具目录已存在，拒绝清空", "need_tools": "未找到完整的 IM 训练工具",
          "busy": "已有任务正在执行", "request_error": "训练清单或缓存不符合要求",
          "wrong_bot": "任务目标发生变化", "install_error": "未能安装训练工具",
          "build_error": "采集失败或可用录像少于 5 场", "train_error": "训练未完成",
          "model_error": "游戏无法载入新模型", "device_error": "实际训练设备不符，未确认训练成功"}


@dataclass(frozen=True)
class Pick:
    name: str
    side: int
    winner: int
    chars: tuple[int, int]
    raw: bytes

    def line(self):
        return f"{self.name} {self.side} {self.winner} {self.chars[0]} {self.chars[1]}"


@dataclass(frozen=True)
class Corpus:
    title: str
    player: int
    char: int
    picks: list[Pick]
    exclude: bytes

    def listing(self):
        return "".join(p.line()+"\n" for p in self.picks).encode("ascii")


def _pick(data, player, char, name=None):
    check(len(data) == 65536, "需要 64 KiB 的 Steam 录像文件")
    game = raw_inputs.decode(data)
    if player not in game.players:
        return None
    side = game.side(player)
    if game.chars[side] != char:
        return None
    check(game.netplay and all(map(replay_meta._account, game.players)) and
          len(game.rounds) <= 5 and max(game.chars) <= 35, "需要双方均有账号的联网录像")
    check(not game.flags[side] & 2 and not any(data[0x3b4:0x3b8] + data[0x420:0x424]),
          "仅支持常规的 Technical 操作与标准角色配置")
    aliases = worker._aliases(data)
    if name is None:
        name = next(a for a in aliases if a.startswith("L"))
    check(name in aliases, "缓存文件名不匹配")
    pick = Pick(name, side, game.winner if game.winner in (0, 1) else -1, game.chars, data)
    return online_db.match_key(game), pick


def corpus(*, pack=PACK, source=911000, replays=None, player=None, character=None, exclude=None, opponent=-1, minimum=5):
    """Read only validated entries. Never extract ZIP member paths to the game folder."""
    holdout = worker._read(exclude, 65536) if exclude is not None else b""
    check(type(minimum) is int and 5 <= minimum <= 2000, "训练下限需在 5 到 2000 场之间")
    check(type(opponent) is int and -1 <= opponent < 36, "对手选择无效")
    reserved = online_db.match_key(raw_inputs.decode(holdout)) if holdout else None
    seen, rows = set(), []

    def add(pair):
        if pair and opponent != -1 and pair[1].chars[1-pair[1].side] != opponent:
            return
        if pair and pair[0] != reserved and pair[0] not in seen:
            seen.add(pair[0])
            rows.append(pair[1])
            check(len(rows) <= 10000, "单个任务最多收录 10000 场")

    if replays is None:
        check(source in SOURCES and player is None and character is None, "自选账号需要同时指定 --replays")
        title = SOURCES[source]
        character = 0
        data = worker._read(pack, 2 << 20)
        check(hashlib.sha256(data).hexdigest() == PACK_SHA, "训练包内容与旧版 212 场原包不符")
        base = "im-staging/BBCF_IM/ReplayAI/"
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            lines = z.read(base + f"Bots/{source}_0/list.txt").decode("ascii").splitlines()
            check(len(lines) == 106, "训练包清单不全")
            for line in lines:
                name = line.split()[0]
                raw = z.read(base+"Cache/"+name)
                if player is None:
                    player = raw_inputs.decode(raw).players[int(line.split()[1])]
                pair = _pick(raw, player, character, name)
                check(pair and pair[1].line() == line, "训练清单的账号、角色或座位与录像不一致")
                add(pair)
    else:
        check(player and replay_meta._account(player) and character in range(36),
              "自选数据需要 --player Steam64账号 --character 角色编号")
        title = "Local " + str(player)[-6:]
        root = worker._local(replays)
        check(root.is_dir(), "--replays 需要一个本地目录")
        rejected = []
        for f in sorted(root.iterdir()):
            if f.suffix.lower() == ".dat":
                try:
                    pair = _pick(worker._read(f, 65536), player, character)
                except (OSError, ValueError) as ex:
                    rejected.append(f"{f.name}。{ex}")
                    continue
                add(pair)
        if rejected:
            print(f"已跳过 {len(rejected)} 个不兼容或无法读取的文件。首例为 {rejected[0]}", flush=True)
    check(len(rows) >= minimum, f"按所选对局过滤、去重和排除待复盘录像后，有效 {len(rows)} 场。本次下限为 {minimum} 场，IM 训练器最低需要 5 场")
    check(len({item.name for item in rows}) == len(rows), "候选文件的缓存名发生冲突")
    return Corpus(title, player, character, rows, holdout)


def _path(path):
    if os.path.lexists(path):
        check(worker._local(path).is_dir(), f"{path.name} 必须是普通目录")
    return path


def _installed_device(folder):
    _path(folder)
    if not folder.exists():
        return None
    check((folder/"installed.ini").is_file() and (folder/"python"/"python.exe").is_file(),
          "检测到未完整安装的 Trainer 目录，为避免原生安装程序清空它，已停止")
    for f in (folder/"installed.ini", folder/"python"/"python.exe", folder/"replayai_train.py"):
        if os.path.lexists(f):
            worker._regular(f)
            check(f.stat().st_nlink == 1, "现有训练器文件不应是硬链接")
    temporary = _path(folder/"tmp")
    check(not temporary.exists() or not any(temporary.iterdir()), "Trainer/tmp 目录中已有文件，避免与现有任务冲突")
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read_string(worker._read(folder/"installed.ini", 65536).decode("utf-8-sig"))
        marker = cfg["Trainer"]
    except (configparser.Error, KeyError):
        raise ValueError("训练工具的 installed.ini 不符合 IM 格式") from None
    build = marker.get("Build", "").lower()
    if build == "cpu":
        return "cpu"
    check(build == "gpu", "无法识别现有 IM 训练器类型，未覆盖")
    version = marker.get("Check", "").lower()
    if "+cu128" in version:
        return "cuda128"
    if "+cu124" in version:
        return "cuda124"
    raise ValueError("无法从 installed.ini 确认现有 GPU 训练器版本，未覆盖")


def _resolve(ai, device="auto", install_cpu=False, install_gpu=False):
    check(not (install_cpu and install_gpu), "CPU、GPU 首次安装选项只能指定一项")
    if device == "auto":
        if install_gpu:
            device = "cuda128"
        elif install_cpu:
            device = "cpu"
        else:
            device = _installed_device(ai/"Trainer") or "cpu"
    check(device in DEVICES, "训练设备需为 cpu、cuda124 或 cuda128")
    check(not (install_cpu and device != "cpu" or install_gpu and device == "cpu"), "安装授权与训练设备不符")
    return device


def trainer_path(ai, device):
    """Reuse only the exact matching IM installation. Never convert a different build."""
    ai = Path(ai)
    device = _resolve(ai, device)
    primary = ai/"Trainer"
    native = _installed_device(primary)
    if native == device:
        return primary
    fallback = ai/("Trainer"+device.upper())
    if native is not None or os.path.lexists(fallback):
        check(_installed_device(fallback) in (None, device), f"{fallback.name} 已存在不同版本，未覆盖")
        return fallback
    return primary


def tools_ready(ai, device):
    return trainer_path(ai, device).is_dir()


def _cache(ai, items):
    return [(item, ai/"Cache"/item.name) for item in items]


def _preflight(game, data, device="auto"):
    from install_im import game_exe
    exe = game_exe(game)
    dll = worker._read(game/"dinput8.dll", 96 << 20)
    check(all(mark in dll for mark in (b'BBTRAIN1', b'BBSCAN1', b'BBDEVICE ')), "需要支持设备确认的 AutoReview DLL")
    check(b"ReFrame-Progress-v2" in dll, "请用新版工作台的“更新复盘组件”更换游戏目录中的旧版 DLL")
    ai = _path(_path(game/"BBCF_IM")/"ReplayAI")
    _path(ai/"Bots")
    _path(ai/"Cache")
    check(not os.path.lexists(_path(ai/"Pool")/"start.txt"), "IM 已有等待中的公共模型训练任务")
    ready = tools_ready(ai, device)
    cache = _cache(ai, data.picks)
    for item, target in cache:
        if os.path.lexists(target):
            check(worker._read(target, 65536) == item.raw, f"已有同名缓存内容不同，未覆盖 {target.name}")
    base = _path(ai/"Base")/f"{data.char}.bin"
    if os.path.lexists(base):
        worker._regular(base)
        print(f"检测到角色基础模型 {base.name}。原生训练器在不足 600 场时会尝试从它继续学习。", flush=True)
    return exe, ai, ready


def _stage(ai, data, key):
    for parent in (ai.parent, ai, ai/"Cache", ai/"Bots"):
        parent.mkdir(exist_ok=True)
        _path(parent)
    folder = ai/"Bots"/f"{key}_{data.char}"
    folder.mkdir()  # Never adopt an existing model, even an unfinished one.
    for item, target in _cache(ai, data.picks):
        if not os.path.lexists(target):
            with tempfile.TemporaryDirectory(dir=target.parent, prefix="ar_") as tmp:
                src = Path(tmp)/"new.dat"
                src.write_bytes(item.raw)
                worker._publish(src, target)
        check(worker._read(target, 65536) == item.raw, f"现有缓存与来源不符 {target.name}")
    with (folder/"list.txt").open("xb") as output:
        output.write(data.listing())
    with (folder/"custom.ini").open("xb") as output:
        output.write(f"[Bot]\r\nTitle={data.title} [Review]\r\n".encode("utf-16"))
    return folder


def _env(number, device, separate, gpu_index, minimum=5, opponent=None):
    env = {k: v for k, v in worker._env(number).items()
           if not k.upper().startswith(("PYTHON", "PIP_", "VIRTUAL_ENV", "CONDA_"))}
    env.update(BBCF_IM_REVIEW_MINIMUM=str(minimum), BBCF_IM_REVIEW_TRAIN=str(number), BBCF_IM_REVIEW_DEVICE=str(DEVICES[device]),
               BBCF_IM_REVIEW_SEPARATE=str(int(separate)))
    env.pop("BBCF_IM_REVIEW_OPPONENT", None)
    if opponent is not None:
        check(type(opponent) is int and opponent in range(36), "对手角色无效")
        env["BBCF_IM_REVIEW_OPPONENT"] = str(opponent)
    if device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = "-1"
    elif gpu_index is not None:
        # CUDA enumerates only the visible list. The workstation's selected ordinal
        # is relative to that list and may identify a UUID rather than a physical ID.
        visible = env.get("CUDA_VISIBLE_DEVICES")
        if visible is None:
            env["CUDA_VISIBLE_DEVICES"] = str(gpu_index)
        else:
            ids = [token.strip() for token in visible.split(",")]
            check(gpu_index < len(ids) and ids[gpu_index] not in ("", "-1"), "所选显卡当前不可见")
            env["CUDA_VISIBLE_DEVICES"] = ids[gpu_index]
    return env


def _spawn(exe, number, device, separate, gpu_index, minimum=5, opponent=None):
    check(os.name == "nt", "启动游戏需要 Windows")
    env = _env(number, device, separate, gpu_index, minimum, opponent)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    return subprocess.Popen([str(exe)], cwd=exe.parent, env=env,
                            startupinfo=startup, stdin=subprocess.DEVNULL)


def _event(progress, pid, key, char, device="cpu"):
    if not progress.exists():
        return None
    raw = worker._read(progress, 8 << 20)
    complete = raw.rpartition(b"\n")[0]
    if not complete:
        return None
    fields = complete.rsplit(b"\n", 1)[-1].decode("utf-8", "replace").split(maxsplit=10)
    check(len(fields) >= 10 and fields[:4] == ["BBTRAIN1", str(pid), str(key), str(char)],
          "工作进程回执与本次请求不符")
    code = fields[4]
    if code == "train_error" and len(fields)==11 and "review_too_few " in fields[10]:
        raise ValueError("训练器排除挂机或过短录像后场数不足，请增加同一对局的录像。有效 / 下限 " + fields[10].split("review_too_few ")[-1])
    if code in ERRORS:
        raise ValueError(ERRORS[code] + ("。"+fields[10] if len(fields) > 10 else ""))
    check(code in EVENTS, "无法识别工作进程回执")
    if code == "done":
        check(len(fields) == 11 and fields[10].startswith(device+" "), "回执未确认指定设备，训练结果未采信")
        print(f"训练进程已验证设备 {fields[10]}", flush=True)
    return code, *map(int, fields[5:10])


def _failure(progress, ended, last):
    phase = last[0] if last else ""
    code = ended & 0xffffffff
    msg = f"游戏进程退出，代码 0x{code:08X}（{ended}）。"
    if last:
        msg += f"最后阶段为{EVENTS.get(phase, phase)}，进度 {last[1]}%。"
    else:
        msg += "未收到首条游戏回执，无法确认是否进入主菜单。"
    if code == 0xC0000409:
        msg += "Windows 快速失败。请先核对已更新组件，不能据此判断显卡故障。"
    elif phase == "install":
        msg += "请检查训练工具下载、磁盘与驱动。"
    elif phase == "train":
        msg += "请检查训练器日志与显存占用。"
    return msg + "请查看本次任务上方列出的日志。"


def _wait(proc, progress, key, char, timeout, device="cpu", minimum=5):
    last, started = None, time.monotonic()
    try:
        while True:
            ended = proc.poll()
            if progress.exists() and progress.stat().st_size and (not last or last[0] != "done"):
                event = _event(progress, proc.pid, key, char, device)
                if event and event != last:
                    phase, percent, recorded, skipped, partial, frames = event
                    print(f"{EVENTS[phase]} {percent}% · 已收录 {recorded} 场，跳过 {skipped} 场，部分可用 {partial} 场", flush=True)
                    last = event
            if ended is not None:
                check(ended == 0 and last and last[0] == "done" and last[1] == 100 and last[2] >= minimum and last[-1] > 0,
                      _failure(progress, ended, last))
                return last
            elapsed = time.monotonic()-started
            check((last and last[0] != "boot") or elapsed < 600, "游戏启动后十分钟仍未进入主菜单。请检查 Steam 登录与游戏启动状态")
            check(elapsed < timeout, f"训练超过 {timeout} 秒，已停止本次工作进程")
            time.sleep(1)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()


def _model(path):
    """Independent check of the exact v6 layout from BotNet::Load and replayai_train.py."""
    blob = worker._read(path, 512 << 20)
    check(len(blob) >= 24, "模型头截断")
    magic, version, actions, h, numeric, vocab = struct.unpack_from("<6I", blob)
    check(magic == 0x4E4E4242 and version == 6 and 1 < actions < 4096 and actions == vocab + 1
          and 0 < h <= 1024 and 228 < numeric < 512, "需要 IM v6 的 BBNN 模型")
    floats = (2*(42+22) + actions*112 + 9*8 + h*(184+numeric) + h
              + 2*(6*h*h+6*h) + actions*(h+1+16) + 9*(h+16+1) + 16*(h+16+9+1))
    check(len(blob) == 24+4*(vocab+floats), "模型权重长度不符")
    check(np.isfinite(np.frombuffer(blob, dtype="<f4", offset=24+4*vocab)).all(), "模型权重含无效数值")
    return hashlib.sha256(blob).hexdigest()


def _validate(folder, key, data, event):
    check(worker._read(folder/"list.txt", 1 << 20) == data.listing(), "训练清单已变更")
    picks = {p.name: p for p in data.picks}
    plan = worker.Plan(key, data.char, 120, data.player, 42, "", 1, 1)
    names = worker._training(folder, plan, data.exclude)
    check(names <= picks.keys() and len(names) == event[2], "记录的场数或录像名与训练请求不符")
    with (folder/"frames.bin").open("rb") as f:
        index = reader._index(f, None)
        check(sum(row[3] for row in index) == event[-1], "训练帧数与回执不符")
        for _, offset, _, _, name, opponent in index:
            p = picks[name]
            f.seek(offset-reader._HEADER.size+6)
            check(f.read(1) == bytes([p.side]) and opponent == p.chars[1-p.side], "训练记录的座位或对手不符")
            check(worker._read(folder.parent.parent/"Cache"/name, 65536) == p.raw, "训练期间缓存发生变动")
    return _model(folder/"model.bin")


def _number():
    return secrets.randbelow(900000)+100000


def build(game, data, *, run=False, install_cpu=False, install_gpu=False, device="auto",
          gpu_index=None, timeout=21600, minimum=5):
    check(5 <= minimum <= 2000 and len(data.picks) >= minimum, "有效录像未达到训练下限")
    game = worker._local(game)
    device = _resolve(game/"BBCF_IM"/"ReplayAI", device, install_cpu, install_gpu)
    check(gpu_index is None or (device != "cpu" and 0 <= gpu_index < 64), "请为 CUDA 选择有效的 GPU 编号")
    exe, ai, ready = _preflight(game, data, device)
    tools = trainer_path(ai, device)
    from characters import CHARACTERS
    print(f"{data.title} · {CHARACTERS[data.char]} · {len(data.picks)} 场不同录像 · 下限 {minimum} 场", flush=True)
    print(f"请求设备 {device} · 工具目录 {tools.name}", flush=True)
    if not ready:
        consent = "--install-cpu" if device == "cpu" else "--install-gpu"
        accepted = install_cpu or install_gpu
        note = "已允许 IM 首次联网安装" if accepted else f"首次需用 {consent} 允许 IM 下载"
        print(f"{note}独立的 Python 3.11、NumPy 与 PyTorch，约 {SIZES[device]}。", flush=True)
    if not run:
        return None
    rivals={p.chars[1-p.side] for p in data.picks}
    check(len(rivals)==1, "只能用同一选手、同一角色和同一对手角色训练")
    opponent=next(iter(rivals))
    check(os.name == "nt", "--run 仅支持 Windows")
    check(ready or install_cpu or install_gpu, "未授权安装当前设备的训练工具，未启动游戏")
    check(timeout > 0, "超时时间须为正数")
    key, number = _number(), _number()
    im = ai.parent
    im.mkdir(exist_ok=True)
    _path(im)
    slot = im/f"review_train_{number}.txt"
    progress = worker._sidecar(slot, ".progress")
    check(not any(os.path.lexists(p) for p in (slot, progress, im/f"replayai_worker_{number}.txt",
                                               im/f"DEBUG_worker{number}.txt")), "工作编号冲突，请重试")
    request = (f"BBTRAIN1 {number} {key} {data.char} {len(data.picks)} {data.player} "
               f"{0 if ready else DEVICES[device]}\n").encode("ascii")
    with worker._claim(im/"review_train.lock"), worker._claim(slot, request):
        check(trainer_path(ai, device) == tools and tools.is_dir() == ready, "训练工具状态已变，请重试")
        folder = _stage(ai, data, key)
        print(f"启动专用训练进程，模型目录 {folder.name}。请保持启动器开启。", flush=True)
        print(f"进度文件 {progress}。游戏另有可选的 DEBUG_worker{number}.txt，默认可能关闭。", flush=True)
        proc = _spawn(exe, number, device, tools.name != "Trainer", gpu_index, minimum, opponent)
        event = _wait(proc, progress, key, data.char, timeout, device, minimum)
        digest = _validate(folder, key, data, event)
        with (folder/"review-opponent.txt").open("x",encoding="ascii") as marker:
            marker.write(str(opponent))
        print(f"已验证 v6 模型和 {event[-1]} 帧训练记录。SHA-256 {digest}", flush=True)
        # Keep the same training lock and device through all IM phases. The
        # workbench must not select a partially trained bot as a finished job.
        _complete(exe, folder, key, data, device, gpu_index, timeout)
        print("GHOST_READY", folder.name, flush=True)
        return folder.name


def _complete(exe, folder, key, data, device, gpu_index, timeout):
    try:
        import route_training
        route_training.finish_locked(exe, folder, key, data.char, device, gpu_index, timeout,
                                     exclude=data.exclude)
    except Exception as exc:
        raise ValueError(f"主模型 {folder.name} 已保留。后续步骤未全部完成。{exc}") from exc


def clean_title(name):
    # The custom.ini title and bot.ini name must be one unquoted line.
    name = re.sub(r'[^\w .+@#()-]', ' ', name)
    return ' '.join(name.split())[:30].strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("game", type=Path)
    parser.add_argument("--run", action="store_true", help="运行专用游戏进程并训练")
    parser.add_argument("--device", choices=("auto", *DEVICES), default="auto",
                        help="auto 复用原生环境。RTX 50 系请选 cuda128，GPU 模式不回退到 CPU")
    parser.add_argument("--gpu-index", type=int, help="CUDA 可见设备编号，默认使用首张可见卡")
    setup = parser.add_mutually_exclusive_group()
    setup.add_argument("--install-cpu", action="store_true", help="允许 IM 首次下载独立 CPU 训练器")
    setup.add_argument("--install-gpu", action="store_true", help="允许首次下载所选 CUDA 训练器。未指定版本时用 cuda128")
    parser.add_argument("--timeout", type=int, default=21600, help="整个任务的最长秒数，默认 6 小时")
    parser.add_argument("--exclude", type=Path, help="排除待复盘录像，按双方完整输入去重")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--source", type=int, choices=SOURCES, help="旧版自备样本包中的编号")
    choice.add_argument("--replays", type=Path, help="自选本地 .dat 所在目录，需提供账号与角色")
    parser.add_argument("--player", type=int, help="Steam64 数字账号")
    parser.add_argument("--opponent", type=int, required=True, choices=range(36), help="限制训练对局的对手角色编号")
    parser.add_argument("--minimum", type=int, default=5, help="同一选手满足条件的最低不同录像数")
    parser.add_argument("--display-name", help="录像库中的选手名称")
    parser.add_argument("--character", type=int, choices=range(36), help="角色编号")
    parser.add_argument("--pack", type=Path, default=PACK, help="原版 BBCF-IM-Train-212.zip 的路径")
    args = parser.parse_args(argv)
    data = corpus(pack=args.pack, source=args.source or 911000, replays=args.replays, player=args.player,
                  character=args.character, exclude=args.exclude, opponent=args.opponent, minimum=args.minimum)
    if args.display_name and args.replays:
        title = clean_title(args.display_name)
        if title:
            data = replace(data, title=title)
    if args.opponent != -1:
        from characters import CHARACTERS
        data=replace(data,title=data.title+' vs '+CHARACTERS[args.opponent])
    build(args.game, data, run=args.run, install_cpu=args.install_cpu, install_gpu=args.install_gpu,
          device=args.device, gpu_index=args.gpu_index, timeout=args.timeout, minimum=args.minimum)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        sys.exit(f"训练未完成。{exc}")
