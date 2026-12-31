"""Opt-in import of local single-matchup Ghost data, independent of the Steam copy."""
import os
from pathlib import Path
import shutil
import tempfile

import run_review as files
from run_review import _require as check


# BotPackage::kFiles, plus the per-bot files read by BotRuntime and Studio.
# Never recurse into a bot, copy a Trainer or import global settings / plugins.
_REQUIRED = ("bot.ini", "frames.bin", "model.bin")
_FILES = _REQUIRED + (
    "custom.ini", "review-opponent.txt", "replays.txt", "actions.txt", "list.txt",
    "rejected.txt", "scorecard.txt", "mech.bin", "dates.tsv", "colours.tsv",
    "stepedges.tsv", "envelope.tsv", "tunables.txt", "pickscore.bin", "routescore.bin",
) + tuple(f"routescore_{i}.bin" for i in range(1, 8))


def _bots(root, create=False):
    # Check each parent before creating anything below it, including on Windows.
    path = files._local(root)
    for name in ("BBCF_IM", "ReplayAI", "Bots"):
        path = path / name
        if create:
            path.mkdir(exist_ok=True)
        elif not os.path.lexists(path):
            return None
        check(files._local(path).is_dir(), f"{path} 不是本地目录")
    return path


def _occupied(bots):
    # Include files, broken links and junctions, even on case-sensitive volumes.
    return {p.name.casefold() for p in bots.iterdir()} if bots else set()


def _snapshot(folder):
    result = {}
    for name in _FILES:
        path = folder / name
        if name in _REQUIRED or os.path.lexists(path):
            info = files._regular(path).stat()
            result[name] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return result


def _plan(source, runtime):
    from studio import list_models

    source = files._local(source)
    runtime = Path(os.path.abspath(runtime))
    check(runtime == source / "BBCF_ReFrame", "复盘目录与所选游戏不匹配")
    origin = _bots(source)
    if origin is None:
        return []
    occupied = _occupied(_bots(runtime)) if os.path.lexists(runtime) else set()
    selected = []
    for model in list_models(source):
        key = model["key"]
        if key.casefold() in occupied:
            continue
        folder = origin / key
        try:
            snapshot = _snapshot(folder)
        except (OSError, ValueError):
            # An optional file which is actually a link makes the bot ineligible.
            continue
        selected.append((model, folder, snapshot))
    return selected


def candidates(source: Path, runtime: Path) -> list[dict]:
    """Read-only preview. A clean game may have no Bots or runtime folder yet."""
    try:
        return [model for model, _, _ in _plan(source, runtime)]
    except (OSError, ValueError):
        return []


def _copy(path, dest, expected):
    # Stream only the unnamed data, without carrying over NTFS alternate streams,
    # hard links or ACLs. BotRuntime checks dates relative to frames.bin.
    with files._regular(path).open("rb") as src, dest.open("xb") as dst:
        info = os.fstat(src.fileno())
        check((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) == expected,
              f"复制前源文件已改变，请重试 {path}")
        shutil.copyfileobj(src, dst, length=1 << 20)
        check(dst.tell() == info.st_size, f"复制时源文件长度改变，请重试 {path}")
    os.utime(dest, ns=(info.st_atime_ns, info.st_mtime_ns))


def import_all(source: Path, runtime: Path) -> int:
    """After explicit user confirmation, publish each complete Ghost separately."""
    from studio import list_models

    runtime = files._local(runtime)
    plan = _plan(source, runtime)
    if not plan:
        return 0
    total = sum(info[2] for _, _, snapshot in plan for info in snapshot.values())
    check(shutil.disk_usage(runtime).free >= total,
          f"复盘盘符空间不足，复制模型至少需要 {total / (1 << 20):.1f} MiB")
    target = _bots(runtime, create=True)
    count = 0
    with tempfile.TemporaryDirectory(dir=runtime, prefix=".ghost-") as temp:
        stage = _bots(Path(temp), create=True)
        for model, folder, snapshot in plan:
            key = model["key"]
            if key.casefold() in _occupied(files._local(target)):
                continue
            staged = stage / key
            staged.mkdir()
            for name, expected in snapshot.items():
                _copy(folder / name, staged / name, expected)
            check(snapshot == _snapshot(folder) and list_models(Path(temp)) == [model],
                  f"复制期间 Ghost {key} 发生变化，请重试")
            check(key.casefold() not in _occupied(files._local(target)),
                  f"目标已有 {key}，已保留，请重试")
            # On Windows rename fails if the destination exists, even when empty.
            os.rename(staged, target / key)
            count += 1
    return count
