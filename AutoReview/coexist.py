"""A separate local BBCF directory for ReFrame. No injection or DLL switching."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import tempfile

import install_im as im
import run_review as w
from run_review import _require as check

NAME = "BBCF_ReFrame"
MARK = "ReFrame.instance.json"
STEAM = "steam_api.dll"
APPID = "steam_appid.txt"
BACKUPS = ("BBCF.exe.backup", "BBCF.exe.bak", "BBCF.exe.bak.exe", "BBCF.exe.bbcfim-old", "BBCF_original.exe",
           "BBCF.exe.orig", "BBCF.exe.old", "BBCF.exe.original", "BBCF.exe.bak4gb", "BBCF_IM_4GB.exe", im.COPY)
ASSETS = {".pac", ".wmv", ".abc", ".hip", ".txt"}
MUSIC_TREES = (("sound", "bgm"), ("sound", "bgm_end"))
MUSIC = {"custom", "bbcfim_music", "bbcfim_shared", "bbcfim_volume"}


def original_root(folder):
    if folder and folder.name.casefold() == NAME.casefold() and os.path.lexists(folder / MARK):
        return folder.parent
    return folder


def _image(path):
    """Accept stock and standard IM LAA. Normalize an added, valid PE checksum only
    when undoing those two fields produces the exact known stock SHA-256."""
    import scan
    data = w._read(path, im._LIMIT[im.COPY])
    nt = im._build_header(data)
    if scan.compatible(data):
        return data
    off = nt + 88
    actual = int.from_bytes(data[off:off+4], "little")
    if actual and actual == scan.checksum(data, off):
        plain = bytearray(data)
        plain[nt+22] &= ~32
        plain[off:off+4] = bytes(4)
        if im._hash(plain) == w.EXE_SHA256:
            return bytes(plain)
    raise ValueError("游戏版本标识匹配，但 EXE 内容校验未通过")


def _choose(game, backup=None):
    # The installed game's build must match too. Don't mix versions of the game assets.
    im._build_header(w._read(game / im.ORIGINAL, im._LIMIT[im.COPY]))
    if backup is not None:
        return backup.name, _image(backup)
    old = sorted(p.name for p in game.iterdir()
                 if re.fullmatch(r"BBCF\.exe\.bbcfim-old\.[0-9]{1,10}", p.name, re.I))
    for name in (im.ORIGINAL, *BACKUPS, *old[:16]):
        if os.path.lexists(game / name):
            try:
                return ("" if name == im.ORIGINAL else name), _image(game / name)
            except (OSError, ValueError):
                continue
    raise ValueError("版本标识匹配，但 BBCF.exe 内容校验失败。请选择同版本原版 EXE 备份，原件将保留。")


LOCAL_FORMAT = "ReFrame-local-1"
PROFILE = Path(os.environ.get("LOCALAPPDATA") or Path.home())


def _check_layout(data):
    """Check basic image/section bounds as well as the IM build identity.
    Matching this layout cannot establish behavior or provenance."""
    nt = im._build_header(data)
    count = struct.unpack_from("<H", data, nt+6)[0]
    opt, flags = struct.unpack_from("<HH", data, nt+20)
    image_size, head_size = struct.unpack_from("<II", data, nt+80)
    entry = struct.unpack_from("<I", data, nt+40)[0]
    table = nt + 24 + opt
    check(1 <= count <= 96 and opt >= 96 and flags & 2 and
          table + count*40 <= head_size <= len(data),
          "EXE 节表不完整，请选择原版备份")
    entry_ok = False
    for n in range(count):
        offset = table + 40*n
        size, addr, length, start = struct.unpack_from("<4I", data, offset+8)
        characteristics = struct.unpack_from("<I", data, offset+36)[0]
        check(addr + size <= image_size and
              (not length or head_size <= start and start + length <= len(data)),
              "EXE 节区越界，文件可能不完整，请选择原版备份")
        if addr <= entry < addr + length and characteristics & 0x20000000:
            entry_ok = True
    check(entry_ok, "EXE 的入口不在可执行节内，请选择原版备份")
    return nt


def _approval_file(raw, create=False):
    folder = w._local(PROFILE)
    for part in ("BBCF-ReFrame", "Approved"):
        folder = folder / part
        if create:
            folder.mkdir(exist_ok=True)
        w._local(folder)
    return folder / (im._hash(raw) + ".json")


def _approve(raw):
    path = _approval_file(raw, create=True)
    if not os.path.lexists(path):
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            src = Path(temp) / "approval"
            src.write_bytes(raw)
            w._publish(src, path)
    check(w._read(path,1024) == raw, "本机授权记录与副本不符")


def _marker(runtime):
    raw = w._read(runtime / MARK, 1024)
    try:
        receipt = json.loads(raw)
    except (ValueError,RecursionError) as exc:
        raise ValueError("独立目录标记损坏") from exc
    check(isinstance(receipt,dict), "独立目录标记格式错误")
    local = receipt.get("format") == LOCAL_FORMAT
    keys = {"format","exe","steam","assets"}
    if local:
        keys.add("source")
    check(set(receipt) == keys and (local or receipt["format"] == "ReFrame-1")
          and all(isinstance(receipt[k],str) and re.fullmatch("[0-9a-f]{64}", receipt[k])
                  for k in keys - {"format"}) and im._encode(receipt) == raw,
          "独立目录标记异常，请保留该目录并检查")
    if local:
        try:
            pinned = w._read(_approval_file(raw), 1024)
        except (OSError,ValueError) as exc:
            raise ValueError("本机没有这份副本的确认记录，请检查 Windows 账户和独立目录") from exc
        check(pinned == raw, "本机确认记录与独立目录不符")
    return receipt


def approved_image(runtime, data):
    receipt = _marker(runtime)
    if receipt["format"] != LOCAL_FORMAT:
        return False
    check(runtime.name == NAME and im._hash(data) == receipt["exe"], "确认过的本机 EXE 副本已变化")
    nt = _check_layout(data)
    check(data[nt+22] & 32, "本机复盘副本缺少 4 GB 标记")
    return True


def _steam(folder):
    data = w._read(folder / STEAM, 8 << 20)
    im._header(data, is_dll=True)
    return data


def _plain(item):
    info = item.stat(follow_symlinks=False)
    check(not stat.S_ISLNK(info.st_mode) and
          not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
          f"游戏资源中有链接或重解析点，无法安全建立独立目录：{item.name}")
    return info


def _assets(folder, target=None):
    # Use ordinary directories throughout. Only static archives and video are
    # shared. Copy the music tree since IM can replace music and create sidecars.
    digest = hashlib.sha256()
    count = 0

    def visit(path, parts):
        nonlocal count
        with os.scandir(path) as stream:
            entries = sorted(stream, key=lambda item: item.name)
        for entry in entries:
            name = entry.name
            if parts in MUSIC_TREES and name.casefold() in MUSIC:
                continue
            info = _plain(entry)
            dest = target / Path(entry.path).relative_to(folder) if target else None
            if stat.S_ISDIR(info.st_mode):
                if dest:
                    dest.mkdir()
                visit(entry.path, (*parts, name.casefold()))
                continue
            ext = os.path.splitext(name)[1].casefold()
            if ext not in ASSETS or not stat.S_ISREG(info.st_mode):
                continue
            shared = ext in {".pac", ".wmv"} and parts[:2] not in MUSIC_TREES
            if dest:
                # Avoid inheriting a read-only Windows attribute that would also
                # block removing our link on a failed installation.
                readonly = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY
                if shared and readonly:
                    shutil.copyfile(entry.path, dest)
                    os.utime(dest, ns=(info.st_atime_ns, info.st_mtime_ns))
                elif shared:
                    try:
                        os.link(entry.path, dest)
                    except OSError as error:
                        raise ValueError(f"无法建立资源硬链接，请使用可写的 NTFS 游戏目录。{error}") from error
                else:
                    shutil.copyfile(entry.path, dest)
            if shared:
                count += 1
                digest.update(json.dumps([*parts, name, info.st_size, info.st_mtime_ns]).encode("ascii"))
    visit(w._local(folder), ())
    check(count, "未找到可共享的游戏 data 资源，请检查游戏目录")
    return digest.hexdigest()


def _saves(game, dest):
    for old, new, pattern in (
        (game / "Save", dest / "Save", r"(?:bbsave|bbrd|replay_list)\.dat"),
        (game / "Save" / "Replay", dest / "Save" / "Replay", r"replay[0-9]+\.dat"),
    ):
        new.mkdir()
        if not os.path.lexists(old):
            continue
        for src in w._local(old).iterdir():
            if re.fullmatch(pattern, src.name, re.I):
                shutil.copyfile(w._regular(src), new / src.name)


def _validate(game, runtime, *, deep=False):
    receipt = _marker(runtime)
    check(im._hash(w._read(runtime / im.ORIGINAL, im._LIMIT[im.COPY])) == receipt["exe"]
          and im._hash(_steam(game)) == im._hash(_steam(runtime)) == receipt["steam"]
          and w._read(runtime / APPID, 20) == b"586140",
          "独立目录或 Steam 游戏文件已更改，请退出游戏并检查")
    for name in ("data", "BBCF_IM", "Save"):
        check(w._local(runtime / name).is_dir(), f"独立目录缺少 {name}")
    if deep:
        check(receipt["assets"] == _assets(runtime / "data") == _assets(game / "data"),
              "独立目录与游戏资源不再匹配，已停止启动。请备份并移出 BBCF_ReFrame 后重新安装共存版。")
    return receipt


def inspect(game, backup=None):
    state = im.inspect_game(game)
    runtime = game / NAME
    private = os.path.lexists(runtime)
    status = state.get("status")
    state.update(isolated=False, runtime=str(game), can_isolate=status == "clean",
                 need_backup=False, backup="", importable=0, can_local=False, local_active=False, local_sha256="",
                 local_backup=False, local_path="")
    if not private and status not in ("external", "incompatible", "modified"):
        return state
    if not private and status == "modified" and state.get("can_uninstall"):
        return state  # Recover a damaged legacy installation via its own receipt.
    state.update(isolated=True, runtime=str(runtime), can_install=False, installed=False,
                 compatible=False, can_uninstall=False, can_isolate=False)
    try:
        game = w._local(game)
        current = w._read(game / im.ORIGINAL, im._LIMIT[im.COPY])
        im._build_header(current)
        if private:
            receipt = _validate(game, runtime)
            state["local_active"] = receipt["format"] == LOCAL_FORMAT
            inner = im.inspect_game(runtime)
            state.update(inner)
            state["message"] = ("共存版已安装，原游戏目录中的组件保持原样。" if inner["installed"]
                                else "独立目录 · " + inner["message"])
            state["can_isolate"] = inner["can_install"]
            return state
        state["need_backup"] = True
        state["local_backup"] = backup is not None
        try:
            name, data = _choose(game, backup)
        except ValueError:
            # Non-stock backups are opt-in only: never auto-select a modified
            # file from a directory listing, and never run the backup in place.
            path = backup if backup is not None else game / im.ORIGINAL
            selected = w._read(path, im._LIMIT[im.COPY]) if backup is not None else current
            _check_layout(selected)
            label = "所选备份" if backup is not None else "当前 EXE"
            state.update(can_local=True, local_sha256=im._hash(selected), status="local",
                         local_path=str(path), message=f"版本标识与 BB IM 匹配。{label}和 Steam 原版文件有差异。")
            return state
        state.update(compatible=True, can_install=True, can_isolate=True, backup=name, need_backup=False, local_backup=False,
                     status="external", exe_sha256=im._hash(data), laa=bool(data[im._header(data)+22] & 32),
                     message=("已验证原版 EXE 备份。" if name else "已验证游戏文件。")
                             + "可独立安装复盘组件，保留原有 BB IM 和其他 MOD。")
    except (OSError, ValueError, RecursionError) as exc:
        state.update(status="incompatible", message=("独立目录检查失败，未改动现有文件。" if private else "") + str(exc))
    return state


def verify(game, runtime):
    check(runtime == game / NAME, "共存目录不匹配")
    im._build_header(w._read(game / im.ORIGINAL, im._LIMIT[im.COPY]))
    _validate(game, runtime, deep=True)


def install(game, dll, backup=None, *, local_sha256=None):
    game = w._local(game)
    runtime = game / NAME
    state = inspect(game, backup)
    if local_sha256 is not None:
        check(state["can_local"] and state["local_sha256"] == local_sha256
              and not os.path.lexists(runtime), "本机游戏或安装状态已变化，请重新检查并确认")
        source = backup if backup is not None else game / im.ORIGINAL
        original = w._read(source, im._LIMIT[im.COPY])
        nt = _check_layout(original)
        check(im._hash(original) == local_sha256, "游戏文件在确认后发生变化，请重新检查")
        data = original if original[nt+22] & 32 else im._with_laa(original, nt)
    else:
        check(state["can_isolate"], state["message"])
        if os.path.lexists(runtime):
            verify(game, runtime)
            return im.install(runtime, dll)
        name, data = _choose(game, backup)
        check(name == state["backup"] and im._hash(data) == state["exe_sha256"], "EXE 已变化，请重新选择")
    steam = _steam(game)
    # Publish once, after all resources and both executables have been checked.
    with tempfile.TemporaryDirectory(prefix=".rf-", dir=game) as temp:
        stage = Path(temp) / NAME
        stage.mkdir()
        (stage / "BBCF_IM").mkdir()
        (stage / "data").mkdir()
        (stage / "slots").mkdir()
        (stage / im.ORIGINAL).write_bytes(data)
        (stage / STEAM).write_bytes(steam)
        (stage / APPID).write_bytes(b"586140")
        _saves(game, stage)
        assets = _assets(game / "data", stage / "data")
        receipt = dict(format="ReFrame-1", exe=im._hash(data), steam=im._hash(steam), assets=assets)
        if local_sha256 is not None:
            check(im._hash(w._read(source, im._LIMIT[im.COPY])) == local_sha256,
                  "游戏文件在创建副本时发生变化，请重新检查")
            receipt.update(format=LOCAL_FORMAT, source=local_sha256)
        raw = im._encode(receipt)
        (stage / MARK).write_bytes(raw)
        if local_sha256 is not None:
            _approve(raw)
        im.install(stage, dll)
        _validate(game, stage, deep=True)
        check(not os.path.lexists(runtime), "独立目录已存在，未写入")
        stage.rename(runtime)
    return "已安装共存版，原版 BB IM 保持不变。"
