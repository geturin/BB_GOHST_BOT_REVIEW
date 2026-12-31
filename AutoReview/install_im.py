"""管理本机的 AutoReview。BBCF.exe 始终只读，不接管其他工具安装的文件。"""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import tempfile

import run_review as w
from run_review import _require as check

MANIFEST = "BBCF_AutoReview.install.json"
COPY = "BBCF_AutoReview_4GB.exe"
DLL = "dinput8.dll"
ORIGINAL = "BBCF.exe"
BUILD = "6442636E-0160C000-003A557A"  # src/Core/SupportedGameBuild.h
_LIMIT = {MANIFEST: 2048, COPY: 256 << 20, DLL: 96 << 20}
_FORMAT = "BBCF-AutoReview-1"


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _header(data, is_dll=False):
    nt = int.from_bytes(data[60:64], "little")
    check(data[:2] == b"MZ" and nt >= 64 and not nt % 2 and nt + 248 <= len(data)
          and data[nt:nt + 6] == b"PE\0\0\x4c\x01" and data[nt+24:nt+26] == b"\x0b\x01"
          and bool(data[nt+23] & 0x20) == is_dll, "需要 32 位 x86 PE 文件")
    return nt


def _build_header(data):
    nt = _header(data)
    # GameBuildGuard.cpp reads TimeDateStamp, SizeOfImage and AddressOfEntryPoint.
    build = "-".join(f"{struct.unpack_from('<I', data, nt+i)[0]:08X}" for i in (8, 80, 40))
    check(build == BUILD, f"游戏版本不符，需要 Steam build 11073075（当前 {build}）")
    return nt


def _game_header(data):
    from scan import compatible
    nt = _build_header(data)
    check(compatible(data), "游戏版本标识匹配，但 BBCF.exe 的文件校验未通过")
    return nt


def _instance_header(game, data):
    # Additional local builds are only valid in the independently installed
    # instance, and only when its full hash matches a separate user decision.
    from coexist import NAME, MARK, approved_image
    if game.name == NAME and os.path.lexists(game / MARK) and approved_image(game, data):
        return _build_header(data)
    return _game_header(data)


def _with_laa(data, nt):
    from scan import checksum
    # LaaExeFlag::Apply, exclusively on the independent copy. Leave zero checksums zero.
    image = bytearray(data)
    image[nt+22] |= 0x20
    off = nt + 88
    if any(image[off:off+4]):
        struct.pack_into("<I", image, off, checksum(image, off))
    return image


def _laa_copy(data, nt):
    image = _with_laa(data, nt)
    _game_header(image)
    return image


def _check_dll(data):
    _header(data, is_dll=True)
    # Early scanner builds also contained BBSCAN1, but could still run stock IM's
    # update and in-place LAA logic. Only install the opt-in Studio variant.
    check(b"BBSCAN1" in data and "BBCF_IM_REVIEW_MANUAL".encode("utf-16le") in data,
          "请使用本项目构建的 AutoReview Studio DLL")


def _encode(receipt):
    return (json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _receipt(game):
    raw = w._read(game / MANIFEST, _LIMIT[MANIFEST])
    try:
        data = json.loads(raw.decode("ascii"))
    except (ValueError, RecursionError) as error:
        raise ValueError("安装清单损坏") from error
    keys = {"format", "original_sha256", "copy_sha256", "dll_sha256"}
    check(isinstance(data, dict) and set(data) == keys and data["format"] == _FORMAT
          and all(isinstance(data[k], str) and re.fullmatch("[0-9a-f]{64}", data[k])
                  for k in keys - {"format"} if k != "copy_sha256" or data[k] is not None)
          and (data["copy_sha256"] is None or data["original_sha256"] == w.EXE_SHA256)
          and raw == _encode(data), "安装清单格式或内容异常")
    return data


def _owned(game, receipt):
    """Only fixed basenames can be removed. A missing file can follow a partial uninstall."""
    files = {}
    for name, digest in ((DLL, receipt["dll_sha256"]), (COPY, receipt["copy_sha256"])):
        if digest is None or not os.path.lexists(game / name):
            continue
        data = w._read(game / name, _LIMIT[name])
        check(_hash(data) == digest, f"{name} 已被替换或修改，已停止操作")
        if name == DLL:
            _check_dll(data)
        else:
            check(data[_game_header(data)+22] & 0x20, "专用副本没有 4 GB 标志")
        files[name] = digest
    files[MANIFEST] = _hash(_encode(receipt))
    return files


def inspect_game(game: Path) -> dict:
    """只读检查。laa 表示 BBCF.exe 原件的标志，sha256 是受管 DLL 的摘要。"""
    result = dict(status="invalid", compatible=False, installed=False, can_install=False,
                  can_uninstall=False, laa=False, sha256="", exe_sha256="", message="")
    try:
        game = w._local(game)
        check(game.is_dir(), "请选择含 BBCF.exe 的游戏目录")
        receipt = None
        if os.path.lexists(game / MANIFEST):
            result["status"] = "modified"
            receipt = _receipt(game)
            files = _owned(game, receipt)
            result["can_uninstall"] = True
            check(DLL in files and (receipt["copy_sha256"] is None or COPY in files),
                  "安装文件不完整，请卸载后重新安装")
            result["sha256"] = files[DLL]
        data = w._read(game / ORIGINAL, _LIMIT[COPY])
        if not receipt:
            result["status"] = "incompatible"
        nt = _instance_header(game, data)
        laa = bool(data[nt+22] & 0x20)
        result.update(compatible=True, laa=laa, exe_sha256=_hash(data))
        if receipt:
            check(result["exe_sha256"] == receipt["original_sha256"]
                  and laa == (receipt["copy_sha256"] is None), "游戏文件已变化，请卸载后重新安装")
            result.update(status="installed", installed=True,
                          message="已安装，使用" + ("游戏原有的 4 GB 模式" if laa else "独立 4 GB 副本"))
        else:
            # Check case-insensitively even on a case-sensitive Windows game folder.
            reserved = {name.casefold() for name in _LIMIT}
            conflict = next((p for p in game.iterdir() if p.name.casefold() in reserved), None)
            if conflict:
                result.update(status="external",
                              message=f"已有未受本工具管理的 {conflict.name}，不会覆盖或删除")
            else:
                result.update(status="clean", can_install=True,
                              message="游戏版本兼容，可安装" + ("" if laa else "（将创建独立 4 GB 副本）"))
    except (OSError, ValueError) as error:
        result["message"] = str(error)
    return result


def game_exe(game: Path) -> Path:
    """返回与安装清单匹配的本机可执行文件。未受管安装不走此入口。"""
    game = w._local(game)
    state = inspect_game(game)
    check(state["installed"], state["message"])
    return game / (ORIGINAL if state["laa"] else COPY)


def _remove(path, digest):
    check(_hash(w._read(path, _LIMIT[path.name])) == digest,
          f"{path.name} 在操作过程中发生变化，已保留")
    path.unlink()


def install(game: Path, dll: Path) -> str:
    game = w._local(game)
    state = inspect_game(game)
    check(state["can_install"] or state["installed"], state["message"])
    source = w._read(dll, _LIMIT[DLL])
    _check_dll(source)
    if state["installed"]:
        check(state["sha256"] == _hash(source), "已安装不同版本，请先卸载")
        return state["message"]
    original = w._read(game / ORIGINAL, _LIMIT[COPY])
    check(_hash(original) == state["exe_sha256"], "游戏在安装过程中发生变化，请重试")
    copy = None if state["laa"] else _laa_copy(original, _header(original))
    receipt = dict(format=_FORMAT, original_sha256=state["exe_sha256"],
                   dll_sha256=_hash(source), copy_sha256=_hash(copy) if copy is not None else None)
    contents = {MANIFEST: _encode(receipt)}
    if copy is not None:
        contents[COPY] = copy
    contents[DLL] = source  # Publish last, after the receipt and executable are ready.
    published = []
    with tempfile.TemporaryDirectory(prefix=".autoreview-", dir=game) as temp:
        for name, data in contents.items():
            (Path(temp) / name).write_bytes(data)
        try:
            for name in contents:
                w._publish(Path(temp) / name, game / name)
                published.append(name)
            state = inspect_game(game)
            check(state["installed"], state["message"])
        except BaseException:
            for name in reversed(published):
                _remove(game / name, _hash(contents[name]))
            raise
    return state["message"] + "。未修改 BBCF.exe。"


def uninstall(game: Path) -> str:
    game = w._local(game)
    check(os.path.lexists(game / MANIFEST), "没有本工具的安装清单，不会删除任何文件")
    # Check every owned file before deleting anything. Keep the receipt until the end
    # so a locked file can be retried even after a game update.
    files = _owned(game, _receipt(game))
    for name, digest in files.items():
        _remove(game / name, digest)
    return "已卸载复盘组件。保留游戏原件、设置、模型、录像和报告。"


def upgrade(game: Path, dll: Path) -> str:
    """Replace only a verified received DLL and its receipt. Preserve the LAA copy and user data."""
    game = w._local(game)
    state = inspect_game(game)
    check(state.get("installed"), state["message"])
    old = _receipt(game)
    _owned(game, old)
    check(state["sha256"] == old["dll_sha256"], "安装清单刚刚发生变化，请重试")
    source = w._read(dll, _LIMIT[DLL])
    _check_dll(source)
    check(b"ReFrame-Progress-v2" in source, "新包中没有修复版复盘组件")
    current = _hash(source)
    if old["dll_sha256"] == current:
        return "已经是本包版本"
    receipt = dict(old, dll_sha256=current)
    # Stage the new pair on the same disk. A failure publishing the second
    # file must leave a working original pair, including its original hashes.
    with tempfile.TemporaryDirectory(prefix=".review-update-", dir=game) as tmp:
        stage = Path(tmp)
        new_dll, new_manifest = stage / "new.dll", stage / "new.json"
        new_dll.write_bytes(source)
        new_manifest.write_bytes(_encode(receipt))
        prior = w._read(game / DLL, _LIMIT[DLL])
        check(_hash(prior) == old["dll_sha256"] and _receipt(game) == old, "检测到并发变更，已停止更新")
        back = stage / "old.dll"
        back.write_bytes(prior)
        os.replace(new_dll, game / DLL)
        try:
            check(_receipt(game) == old, "安装清单已变化")
            os.replace(new_manifest, game / MANIFEST)
        except BaseException:
            if _hash(w._read(game / DLL, _LIMIT[DLL])) == current:
                os.replace(back, game / DLL)
            raise
    result = inspect_game(game)
    check(result.get("installed") and result.get("sha256") == current, "组件更新后校验失败")
    return "复盘组件已更新，录像、训练器与模型均已保留"
