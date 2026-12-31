"""只读核对一份 BB IM v9.0.1 跨玩家复盘计划。仅 Windows 下的 --run 启动游戏。"""

import argparse
import configparser
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.dont_write_bytecode = True

import raw_inputs
import reader
import replay_meta

# src/Core/SupportedGameBuild.h, Steam build 11073075
EXE_SHA256 = "9a94ac4003cc8dc77226cadc7496a0eb112f69ccc92e50ded27262ed80551f25"
NAME = r"(?:[0-9a-f]{25}|L[0-9a-f]{16})\.dat"
PLAN = re.compile(
    r"eval ([1-9][0-9]{0,19}) (0|[1-9][0-9]?) 1 -1 ([1-9][0-9]{0,2})\n"
    r"seat ([1-9][0-9]{0,19})\nset realbot 1\nset rewind 1\nset warm 0\n"
    r"set seed ([1-9][0-9]{0,7})\n@0 (" + NAME + r") ([1-6]):([1-9][0-9]{0,4}):review:\3\n?"
)
# BotEval.cpp:1155-1157. All columns are unquoted in the upstream log.
HEADER = ("job,file,window,kind,round,frame,bot,self_action,opp_action,self_hp,opp_hp,self_x,opp_x,self_y,opp_y,"
          "self_hitstun,opp_hitstun,self_blockstun,opp_blockstun,used_input,table_prev,bot_input,self_od,opp_od,cost,switched,"
          "self_heat,opp_heat,own_obj,own_obj_flags,plan,pick_next,obj_x,obj_y,obj_count,self_facing_left,src_file,src_frame,"
          "src_case,route_left,opp_atime,opp_hitstop,own_obj_dx,own_obj_hp,own_helper_dx,own_helper_dy,gauge0,gauge1,self_atime")


@dataclass(frozen=True)
class Plan:
    key: int = field(repr=False)
    char: int
    length: int
    seat: int = field(repr=False)
    seed: int
    name: str
    round: int
    start: int

    @property
    def bot(self):
        variant, steam = divmod(self.key, 1 << 58)
        return f"{steam}_{self.char}" + (f"_v{variant}" if variant else "")


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _local(path):
    """Reject network/device paths and links before traversing them."""
    raw = os.fspath(path)
    _require(not raw.replace("\\", "/").startswith("//") and not re.search(r"[\r\n\0]", raw),
             "不接受网络、设备或换行路径")
    path = Path(os.path.abspath(raw))
    if os.name == "nt":
        import ctypes
        _require(re.fullmatch("[A-Za-z]:", path.drive) and
                 ctypes.windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3),
                 "仅接受本地磁盘，不能使用映射网络盘")
        _require(all(not (part.endswith((" ", ".")) or ":" in part or PureWindowsPath(part).is_reserved())
                     for part in path.parts[1:]), "不支持此 Windows 文件名")
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        _require(not stat.S_ISLNK(info.st_mode) and
                 not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                 "路径含符号链接或重解析点")
    return path


def _regular(path):
    path = _local(path)
    _require(path.is_file(), "输入或输出不是普通文件")
    return path


def _read(path, limit):
    with _regular(path).open("rb") as f:
        data = f.read(limit + 1)
    _require(0 < len(data) <= limit, "文件为空或超过预期大小")
    return data


def _parse(data):
    m = PLAN.fullmatch(data.decode("ascii").replace("\r\n", "\n"))
    _require(m, "仅接受一份格式严格的七行 review 计划")
    p = Plan(*(int(w) if i != 5 else w for i, w in enumerate(m.groups())))
    variant, base = divmod(p.key, 1 << 58)
    _require(variant < 60 and (replay_meta._account(base) or 1000 <= base < 1_000_000),
             "不支持此玩家、列表或变体编号")
    _require(p.char <= 35 and replay_meta._account(p.seat), "角色或被替换的账号无效")
    _require(p.seed <= 16777215 and p.length <= 600 and p.start + p.length <= raw_inputs.MAX_ROUND,
             "种子或复盘窗口越界")
    return p


def _replay(folder, p):
    _regular(folder / p.name)
    data = replay_meta._read_dat(folder, p.name)
    q = raw_inputs.decode(data)
    _require(q.netplay and all(map(replay_meta._account, q.players)) and q.players[0] != q.players[1],
             "仅支持有两个不同 Steam 账号的联网录像")
    _require(data[0x3b4:0x3b8] == data[0x420:0x424] == bytes(4), "不支持特殊角色配置")
    side = q.side(p.seat, p.char)
    _require(not q.flags[side] & 2, "被替换方需为 Technical 操作")
    _require(p.round <= len(q.rounds) and p.start + p.length <= len(q.rounds[p.round - 1]),
             "回合或窗口超出录像")
    pair = q.rounds[p.round - 1]
    words = pair[p.start - 1:p.start + p.length]
    _require(all(int(w) < 256 and 1 <= (int(w) & 15) <= 9 for w in words.flat),
             "窗口或上一帧有空白、扩展或非法方向输入")
    return data, pair[:, side]


def _aliases(data):
    # Same cache keys as replay_meta._read_dat. A database and local copy may have different names.
    fields = data[0x230:0x238] + data[0x9c:0xa4] + data[0x166:0x16e] + data[0x8d0:]
    h = 1469598103934665603
    for b in data:
        h = (h ^ b) * 1099511628211 & 0xffffffffffffffff
    return {hashlib.md5(fields, usedforsecurity=False).hexdigest()[:25] + ".dat", f"L{h:016x}.dat"}


def _training(folder, p, data):
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read_string(_read(folder / "bot.ini", 65536).decode("utf-8-sig"))
        bot = cfg["Bot"]
        _require(int(bot["SteamId"]) == p.key % (1 << 58) and int(bot["Character"]) == p.char,
                 "bot.ini 账号或角色不匹配")
    except (configparser.Error, KeyError):
        raise ValueError("无效的 bot.ini") from None
    banned = _aliases(data)
    listing = folder / "replays.txt"
    names = set()
    with _regular(folder / "frames.bin").open("rb") as stream:
        if os.path.lexists(listing):
            with _regular(listing).open("rb") as manifest:
                index = reader._index(stream, manifest)
        else:
            index = reader._index(stream, None)
        # _index skips flagged test/foreign/augmented data. Reject such a mixed file
        # rather than accidentally skipping a derived copy in the training audit.
        _require(index and sum(reader._HEADER.size + row[2] for row in index) == stream.tell(),
                 "需要只含普通训练录像的 v8 frames.bin，不能含隐藏、外援或增强片段")
        for number, offset, size, count, name, opp in index:
            _require(re.fullmatch(NAME, name) and name not in banned, "训练集含待复盘录像或不可审计的缓存名")
            stream.seek(offset - reader._HEADER.size)
            header = stream.read(reader._HEADER.size)
            _require(opp <= 35 and header[19] in (0, p.char + 1)
                     and header[20:51].split(b"\0", 1)[0] == name.encode("ascii"),
                     "训练记录角色或录像名不一致")
            reader._decode(stream, number, size, count)
            names.add(name)
    _require(int(bot.get("Replays", len(names))) == len(names), "bot.ini 的场数与训练记录不符")
    for filename in ("model.bin", "routescore.bin", "tunables.txt", "actions.txt", "mech.bin"):
        path = folder / filename
        if os.path.lexists(path):
            _regular(path)
    return names


def _sidecar(plan, suffix):
    return plan.with_name(plan.name + suffix)


def _vacant(plan, slot):
    paths = [_sidecar(plan, s) for s in (".out.csv", ".done", ".stop", ".lock")]
    paths.extend((slot, slot.with_name("DEBUG_worker" + slot.stem.rsplit("_", 1)[1] + ".txt")))
    _require(not any(os.path.lexists(p) for p in paths), "计划输出、锁、停止标记、worker 请求或日志已存在")
    sample = plan.parent / "review_00000000" / "job.plan"
    _require(len(str(sample).encode("utf-8")) + 1 <= 598, "计划目录路径过长")


@dataclass(frozen=True, repr=False)
class Checked:
    exe: Path
    slot: Path
    worker: int
    plan: Path
    source: bytes
    p: Plan
    raw: bytes
    cache: Path
    inputs: object
    training: set[str]


def check(game, plan, worker=9177):
    _require(1 <= worker <= 9999999, "worker 须为 1 至 7 位正整数")
    game, plan = _local(game), _regular(plan)
    _require(plan.suffix == ".plan" and game not in plan.parents, "请使用游戏目录外的 .plan")
    exe = _regular(game / "BBCF.exe")
    h = hashlib.sha256()
    with exe.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    _require(h.hexdigest() == EXE_SHA256, "BBCF.exe 与 Steam build 11073075 不符")
    _require(_regular(game / "dinput8.dll").stat().st_size, "IM DLL 为空")
    im = _local(game / "BBCF_IM")
    ai = _local(im / "ReplayAI")
    slot = im / f"replayai_worker_{worker}.txt"
    _vacant(plan, slot)
    source = _read(plan, 1024)
    p = _parse(source)
    raw, inputs = _replay(plan.parent, p)
    cache = ai / "Cache" / p.name
    if os.path.lexists(cache.parent):
        _require(_local(cache.parent).is_dir(), "Cache 不是文件夹")
        if os.path.lexists(cache):
            _require(_read(cache, 65536) == raw, "游戏缓存与输入不同，拒绝覆盖")
    training = _training(ai / "Bots" / p.bot, p, raw)
    return Checked(exe, slot, worker, plan, source, p, raw, cache, inputs, training)


def _results(private, pid, checked):
    done = _read(_sidecar(private, ".done"), 128)
    _require(done.split() == f"1 1 pid {pid} end".encode().split(), "完成标志计数或 PID 不匹配")
    lines = _read(_sidecar(private, ".out.csv"), 2 ** 20).decode("ascii").splitlines()
    p = checked.p
    _require(lines and lines[0] == HEADER and 2 <= len(lines) <= p.length + 12,
             "BotEval CSV 表头或行数无效")
    previous, prev_frame, decided = None, -1, False
    end = p.start + p.length
    for index, line in enumerate(lines[1:], start=1):
        row = line.split(",")
        _require(len(row) == len(HEADER.split(",")) and row[:5] == ["0", p.name, "0", "review", str(p.round)],
                 "CSV 任务、录像、窗口或回合不符")
        frame = int(row[5])
        _require(max(0, p.start - 10) <= frame <= end and
                 (frame == prev_frame + 1 if previous else frame <= p.start),
                 "CSV 帧号越界或不连续")
        _require(not row[36] or row[36] in checked.training, "CSV 命中未审计的训练录像")
        _require(row[35] in ("0", "1") and row[25] in ("0", "1") and
                 all(re.fullmatch("[0-9A-Fa-f]{8}", row[i]) for i in (7, 8, 28, 30, 31)),
                 "朝向、切换或动作字段无效")
        _require(all(re.fullmatch(r"-?[0-9]{1,11}", s) for i, s in enumerate(row)
                     if i not in (1, 3, 7, 8, 24, 28, 30, 31, 36)), "数值列无效")
        ko = min(map(int, row[9:11])) <= 0
        if ko:
            _require(frame > p.start and index == len(lines) - 1, "KO 位置异常")
            # WriteKoRow clones the preceding row, increments frame and changes HP only.
            if previous and all(a == b for i, (a, b) in enumerate(zip(previous, row)) if i not in (5, 9, 10)):
                prev_frame = frame
                break
        active = p.start <= frame < end
        used, table, decision = map(int, row[19:22])
        _require(row[6] == str(int(active)) and 0 <= used <= 65535 and 0 <= table <= 65535
                 and (decision == -1 or (active and 1 <= decision <= 255 and 1 <= decision & 15 <= 9)),
                 "接管标记或输入范围异常")
        if frame > 0:
            expected = int(checked.inputs[frame - 1]) if frame <= p.start else int(previous[21])
            if expected < 0:
                expected = 5
            _require(table == expected and (used & 255) == (expected & 255),
                     "输入表、实用输入与录像或上一帧决策不符")
        decided |= decision >= 0
        previous, prev_frame = row, frame
    _require(decided and (prev_frame == end or ko), "没有有效决策，或窗口未完整执行")
    return prev_frame - p.start


def _env(worker):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("BBCF_IM_", "BBCF_ROLL5_"))
           and k.upper() not in {"STEAMAPPID", "STEAMGAMEID"}}
    env.update(BBCF_IM_WORKER=str(worker), BBCF_IM_WORKER_PARENT=str(os.getpid()),
               BBCF_IM_WORKER_HIDE="1", SteamAppId="586140", SteamGameId="586140")
    return env


@contextmanager
def _claim(path, data=b""):
    with path.open("xb") as f:
        f.write(data)
    identity = path.lstat()
    try:
        yield
    finally:
        if (os.path.lexists(path) and os.path.samestat(identity, path.lstat())
                and path.stat().st_size == len(data) and path.read_bytes() == data):
            path.unlink()


def _publish(source, dest):
    if os.name == "nt":
        os.rename(source, dest)  # Windows rejects an existing destination.
    else:
        os.link(source, dest)    # Linux simulation in tests, also no overwrite.


def _start(exe, worker):
    _require(os.name == "nt", "--run 仅支持 Windows")
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    return subprocess.Popen([str(exe)], cwd=exe.parent, env=_env(worker),
                            startupinfo=startup, stdin=subprocess.DEVNULL)


def _run(job, timeout, validate=_results):
    _vacant(job.plan, job.slot)
    # StartEval deletes matching old logs and writes with "wb". Never give it the caller's path.
    with _claim(_sidecar(job.plan, ".lock")), tempfile.TemporaryDirectory(
            dir=job.plan.parent, prefix="review_") as tmp:
        private = Path(tmp) / "job.plan"
        private.write_bytes(job.source)
        line = str(private).encode("utf-8") + b"\n"
        _require(len(line) <= 598, "临时计划路径过长")
        _require(_read(job.plan, 262144) == job.source and
                 _read(job.plan.parent / job.p.name, 65536) == job.raw, "计划或源录像已改变")
        with _claim(job.slot, line):
            job.cache.parent.mkdir(exist_ok=True)
            _local(job.cache.parent)
            if not os.path.lexists(job.cache):
                with tempfile.TemporaryDirectory(dir=job.cache.parent, prefix="review_") as staging:
                    copy = Path(staging) / job.p.name
                    copy.write_bytes(job.raw)
                    _publish(copy, job.cache)
            _require(_read(job.cache, 65536) == job.raw, "游戏缓存与源录像不符")
            proc = _start(job.exe, job.worker)
            try:
                _require(proc.wait(timeout=timeout) == 0, "游戏子进程异常退出")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait()
        count = validate(private, proc.pid, job)
        _require(_read(job.plan, 262144) == job.source and _read(job.cache, 65536) == job.raw and
                 _read(job.plan.parent / job.p.name, 65536) == job.raw, "计划或录像在运行中改变")
        for suffix in (".out.csv", ".done"):
            _publish(_sidecar(private, suffix), _sidecar(job.plan, suffix))
        return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("game", help="含 BBCF.exe 及 v9.0.1 dinput8.dll 的本机游戏目录")
    parser.add_argument("plan", help="与原始 .dat 同目录的单窗口 .plan")
    parser.add_argument("--worker", type=int, default=9177, help="未占用的 worker 编号，默认 9177")
    parser.add_argument("--timeout", type=int, default=1800, help="超时秒数，默认 1800")
    parser.add_argument("--run", action="store_true", help="按需新增缓存，并启动 Windows 游戏子进程")
    args = parser.parse_args(argv)
    try:
        _require(0 < args.timeout <= 86400, "超时须为 1 至 86400 秒")
        _require(not args.run or os.name == "nt", "--run 仅支持 Windows")
        job = check(args.game, args.plan, args.worker)
        state = "已有相同录像" if job.cache.exists() else "运行时将新增一份录像"
        print(f"检查通过，共 {len(job.training)} 场训练录像，缓存{state}。")
        if not args.run:
            print("只读检查结束。未启动游戏、复制录像或写结果。")
            return
        count = _run(job, args.timeout)
        print(f"worker {args.worker} 已退出，已核对 {count} 帧和完成标记。")
    except subprocess.TimeoutExpired:
        parser.error("超时，已停止本次启动的子进程")
    except KeyboardInterrupt:
        parser.exit(130, "复盘已中断。\n")
    except OSError as e:
        parser.error(f"本地文件或进程操作失败（{type(e).__name__}）。请检查游戏、Bot、计划和目录权限。")
    except UnicodeError:
        parser.error("文本编码不受支持")
    except ValueError as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
