"""BB IM 9.0.1 ReplayDB v2. Read-only HTTPS. Call from a background thread.

ReplayStatsView.cpp::DirectoryPath ranks players by matching games, not MMR.
ReplayDb.cpp::V2Params uses opponent_character here, unlike the directory.
No game files or local account information are sent to the replay service.
"""
from __future__ import annotations

from datetime import date
import gzip
import hashlib
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import re
import tarfile
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zlib

import raw_inputs
import replay_meta
import run_review as files
from run_review import _require as check

BASE = "https://replays.blazqueue.com/api/v2/"
FILENAME = re.compile(r"[a-f0-9]{25}\.dat")
MAX_COUNT = 2000
_SIZE = 65536


class InsufficientMatches(ValueError):
    """No destination is created when the training set would be too small."""

    def __init__(self, requested, minimum, usable=None, *, duplicates=0, held_out=0, invalid=0):
        self.requested, self.minimum, self.usable = requested, minimum, usable
        self.duplicates, self.held_out, self.invalid = duplicates, held_out, invalid
        if usable is None:
            why = f"只请求了 {requested} 场"
        else:
            why = (f"请求 {requested} 场，实际可用 {usable} 场"
                   f"（重复 {duplicates} 场，待复盘录像 {held_out} 场，不兼容 {invalid} 场）")
        super().__init__(f"{why}。至少需要 {minimum} 场不同的有效对局，未保存录像。")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _unzip(data, limit):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        result = stream.read(limit+1)
    check(0 < len(result) <= limit, "录像库返回的解压数据大小异常")
    return result


def _request(route, **params):
    # Fixed official host, no redirects, account login, alternative mirrors or uploads.
    request = Request(BASE + route + ("?" + urlencode(params, safe=",") if params else ""),
                      headers={"User-Agent": "BBCF-AutoReview/1.0 offline replay review",
                               "Accept-Encoding": "identity"})
    limit = (8 if route == "bundle" else 2) << 20
    for attempt in range(2):
        try:
            with build_opener(_NoRedirect()).open(request, timeout=40) as response:
                check(response.status == 200, "录像库未返回完整数据")
                body = response.read(limit+1)
                check(0 < len(body) <= limit, "录像库返回的文件大小异常")
                encoding = response.headers.get("Content-Encoding", "identity").lower()
                check(encoding in ("identity", "gzip"), "录像库使用了不支持的压缩格式")
                return _unzip(body, limit) if encoding == "gzip" else body
        except HTTPError as err:
            err.close()
            if err.code not in (502, 503, 504) or attempt:
                reason = {401: "访问未获授权", 403: "服务拒绝此次访问", 404: "没有相应的公开数据",
                          429: "已触发服务频率限制，请稍后重试"}.get(err.code, "请稍后重试")
                raise ValueError(f"录像库 HTTP {err.code}，{reason}") from None
        except (OSError, HTTPException, EOFError, zlib.error):
            if attempt:
                raise OSError("无法读取公开录像库，请检查网络或稍后重试") from None
        time.sleep(1)


def _json(route, **params):
    body = _request(route, **params)
    try:
        response = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("录像库未返回有效 JSON") from None
    check(isinstance(response, dict) and not response.get("error"), "录像库拒绝查询或返回格式错误")
    return response


def _id(value):
    check(isinstance(value, (str, int)) and re.fullmatch(r"[0-9]{17}", str(value))
          and replay_meta._account(int(value)), "需要有效的 17 位 Steam 账号")
    return str(value)  # Always a string across the JS boundary.


def _filters(character, opponent):
    check(type(character) is int and 0 <= character <= 35, "角色编号必须是 0 至 35")
    check(opponent is None or type(opponent) is int and -1 <= opponent <= 35, "对手角色编号无效")
    return None if opponent == -1 else opponent


def player_allows_bots(record, prefix=""):
    """ReplayDb.cpp::PlayerAllowsBots defaults to true in 9.0.1.

    Today's public v2 API has no consent field. Keep the decision in one place
    and fail closed if the server explicitly restricts bots or gives an unknown value.
    """
    flags = {prefix+k: v for k, v in (
        ("playerAllowsBots", True), ("player_allows_bots", True), ("allows_bots", True),
        ("allow_bots", True), ("allow_bot_training", True), ("bot_opt_out", False))}
    for field, expected in flags.items():
        if field in record:
            value = record[field]
            if type(value) not in (bool, int) or value != expected:
                return False
    return True


def players(character: int, query: str = "", opponent: int | None = None,
            limit: int = 25, offset: int = 0) -> dict:
    """Player directory. Counts precede Technical, replay-integrity and duplicate filters."""
    opponent = _filters(character, opponent)
    check(type(limit) is int and 1 <= limit <= 50 and type(offset) is int and 0 <= offset <= 10000,
          "每页 1 至 50 人，起始偏移量 0 至 10000")
    check(isinstance(query, str), "请输入玩家名或 Steam 账号")
    query = query.strip()
    check(not query or 2 <= len(query.encode()) and len(query) <= 64 and query.isprintable(),
          "玩家名至少两个英文字母或一个汉字，最多 64 个字符")
    params = dict(limit=limit, offset=offset, sort="games", order="desc", character=character)
    if opponent is not None:
        params["opponent"] = opponent
    if re.fullmatch(r"[0-9]{17}", query):
        params["steam"] = _id(query)
    elif query:
        params["q"] = query
    data = _json("directory", **params)
    rows, total = data.get("players"), data.get("total")
    check(isinstance(rows, list) and len(rows) <= limit and type(total) is int and total >= 0
          and data.get("offset") == offset, "录像库玩家列表分页格式异常")
    output = []
    for row in rows:
        check(isinstance(row, dict), "录像库玩家信息格式异常")
        account = _id(row.get("steamid64"))
        check(account == params.get("steam", account), "录像库返回了其他账号")
        games, wins, level = row.get("games"), row.get("wins"), row.get("max_level")
        check(type(games) is int and type(wins) is int and games >= wins >= 0
              and (level is None or type(level) is int), "录像库对局统计格式异常")
        name = row.get("name") or "未命名"
        check(isinstance(name, str), "录像库玩家名格式异常")
        output.append(dict(id=account, name="".join(c for c in name[:80] if c.isprintable()),
                           games=games, wins=wins, level=level,
                           allowed=player_allows_bots(data) and player_allows_bots(row)))
    return dict(players=output, total=total, offset=offset)


def _candidate(row, player, character, opponent):
    """Verify the exact seats even for mirror matches and two recordings of one fight."""
    check(isinstance(row, dict), "录像条目格式异常")
    name = row.get("filename")
    check(isinstance(name, str) and FILENAME.fullmatch(name), "录像库返回了非法文件名")
    ids = tuple(str(row.get(s+"_steamid64")) for s in ("p1", "p2"))
    if ids.count(player) != 1 or row.get("netplay") != 1:
        return None
    side = ids.index(player)
    prefix = ("p1_", "p2_")[side]
    chars = row.get("p1_toon"), row.get("p2_toon")
    if (any(type(c) is not int or not 0 <= c <= 35 for c in chars)
            or chars[side] != character or opponent is not None and chars[1-side] != opponent
            or row.get(prefix+"stylish") not in (False, 0)):
        return None
    check(player_allows_bots(row) and player_allows_bots(row, prefix),
          "该玩家或录像不允许训练")
    return name, (ids, chars, side)


def _params(player, character, opponent):
    params = dict(player=player, character=character, netplay=1, stylish=0)
    if opponent is not None:
        params["opponent_character"] = opponent
    return params


def _day(value):
    check(isinstance(value, str), "日期格式应为 YYYY-MM-DD")
    if value:
        try:
            check(date.fromisoformat(value).isoformat() == value, "日期格式应为 YYYY-MM-DD")
        except ValueError:
            raise ValueError("日期无效，请按 YYYY-MM-DD 填写") from None


def _text(value):
    return "".join(c for c in value[:80] if c.isprintable()) if isinstance(value, str) else ""


def replays(player: str | int, character: int, opponent: int | None = -1, offset: int = 0,
            limit: int = 20, *, won: bool | None = None, from_date: str = "",
            to_date: str = "", opponent_query: str = "") -> dict:
    """One page of individual uploads. The database date can be the recorder's local clock.

    Preserve these rows server-side. The UI selects filenames from this list and does
    not supply its own metadata to download_selected.
    """
    player = _id(player)
    opponent = _filters(character, opponent)
    check(type(limit) is int and 1 <= limit <= 50 and type(offset) is int and 0 <= offset <= 10000,
          "每页 1 至 50 场，起始偏移量 0 至 10000")
    check(won is None or type(won) is bool, "胜负筛选无效")
    _day(from_date)
    _day(to_date)
    check(not (from_date and to_date and from_date > to_date), "开始日期晚于结束日期")
    params = _params(player, character, opponent)
    if won is not None:
        params["result"] = "win" if won else "loss"
    if from_date:
        params["from"] = from_date
    if to_date:
        params["to"] = to_date + " 23:59:59"
    check(isinstance(opponent_query, str), "请输入对手名或 Steam 账号")
    query = opponent_query.strip()
    if re.fullmatch(r"[0-9]{17}", query):
        params["opponent"] = _id(query)
        check(query != player, "对手账号不能与选手相同")
    elif query:
        check(2 <= len(query) <= 64 and query.isprintable(), "对手名应为 2 至 64 个字符")
        # ReplayDb::RecordedName: preserve at most 14 UTF-16 code units without splitting pairs.
        params["opponent_name"] = query.encode("utf-16le")[:28].decode("utf-16le", "ignore")
    page = _json("replays", limit=limit, offset=offset, count=1, **params)
    check(player_allows_bots(page), "录像库不允许用这些对局训练")
    rows = page.get("replays")
    check(isinstance(rows, list) and len(rows) <= limit, "录像目录返回格式异常")
    total = None if page.get("count_capped") else page.get("count")
    check(total is None or type(total) is int and total >= 0, "录像库返回的场数无效")
    output = []
    for row in rows:
        match = _candidate(row, player, character, opponent)
        if not match:
            continue
        name, (ids, chars, side) = match
        if "opponent" in params and ids[1-side] != params["opponent"]:
            continue
        winner = row.get("winner")
        if type(winner) is not int or winner not in (0, 1):
            winner = -1
        if won is not None and winner != (side if won else 1-side):
            continue
        played = _text(row.get("datetime_"))
        if (from_date and played[:10] < from_date) or (to_date and played[:10] > to_date):
            continue
        result = dict(filename=name, side=side, datetime=played, winner=winner, netplay=1,
                      rounds=_text(row.get("rounds")))
        for i, prefix in enumerate(("p1", "p2")):
            result[prefix] = _text(row.get(prefix)) or "未命名"
            result[prefix+"_steamid64"] = _id(ids[i])
            result[prefix+"_toon"] = chars[i]
            stylish = row.get(prefix+"_stylish")
            result[prefix+"_stylish"] = bool(stylish) if stylish in (0, 1) else None
        for k in ("p1_level", "p2_level", "match_frames", "recorder_tz", "rounds_to_win", "stage"):
            result[k] = row.get(k) if type(row.get(k)) is int else None
        output.append(result)
    more = bool(page.get("next_cursor")) if total is None else offset + limit < total
    return dict(replays=output, total=total, offset=offset, more=more and offset+limit <= 10000)


def _listed(player, character, opponent, count):
    params = _params(player, character, opponent)
    names, cursors = set(), set()
    # Continue beyond duplicate uploads and held-out matches until the caller has
    # enough, the server runs out, or its cursor stops making progress.
    limit = min(count, 200)
    while True:
        page = _json("replays", limit=limit, **params)
        check(player_allows_bots(page), "录像库不允许用这些对局训练")
        rows = page.get("replays")
        check(isinstance(rows, list) and len(rows) <= limit, "录像目录返回格式异常")
        for row in rows:
            match = _candidate(row, player, character, opponent)
            if match and match[0] not in names:
                names.add(match[0])
                yield match
        cursor = page.get("next_cursor")
        if not cursor or not rows:
            return
        check(isinstance(cursor, str) and len(cursor) <= 256 and cursor not in cursors,
              "录像库重复返回相同分页或分页格式异常")
        cursors.add(cursor)
        params["cursor"] = cursor


def _bundle(body, wanted):
    """Read only ordinary .dat.gz members, never extract archive paths or links."""
    members = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:") as archive:
            for member in archive:
                name = member.name.removesuffix(".gz")
                check(member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not member.issparse()
                      and member.name.endswith(".gz") and FILENAME.fullmatch(name)
                      and name in wanted and name not in members and 0 < member.size <= 100000,
                      "录像压缩包包含未请求的文件或非法条目")
                with archive.extractfile(member) as stream:
                    members[name] = _unzip(stream.read(), _SIZE)
    except (OSError, EOFError, tarfile.TarError, zlib.error, RecursionError):
        raise ValueError("录像压缩包不完整或无法解压") from None
    check(set(members) == set(wanted), "录像库未返回全部请求的文件，请稍后重试")
    return members


def _validated(raw, name, listed, selected=None):
    ids, chars, side = listed
    game = raw_inputs.decode(raw)  # Decode before padding to detect truncated input streams.
    check(game.netplay and tuple(map(str, game.players)) == ids and game.chars == chars
          and all(map(replay_meta._account, game.players)), "录像与玩家或角色不匹配")
    check(len(game.rounds) <= 5 and not game.flags[side] & 2
          and not any(raw[0x3b4:0x3b8] + raw[0x420:0x424]), "录像的角色或操作模式不受支持")
    data = raw.ljust(_SIZE, b"\0")
    check(name in files._aliases(data), "录像内容与数据库文件名不匹配")
    if selected is not None:
        for i, key in enumerate(("p1_stylish", "p2_stylish")):
            expected = selected.get(key)
            check(expected is None or expected == bool(game.flags[i] & 2), "录像操作模式与所选条目不符")
        check(selected.get("winner", -1) in (-1, game.winner), "录像胜者与所选条目不符")
    return data, match_key(game)


def match_key(game: raw_inputs.Replay) -> bytes:
    """Group opposite uploads by low-byte inputs and lengths, ignoring intro and tail drift."""
    core = hashlib.sha256()
    for pair in game.rounds:
        pair = pair[180:-60] if len(pair) > 240 else pair
        core.update(len(pair).to_bytes(4, "little"))
        core.update((pair & 255).tobytes())
    return core.digest()


def _minimum(count, minimum, exclude):
    check(type(minimum) is int and 1 <= minimum <= MAX_COUNT,
          f"最低可用场数范围为 1 至 {MAX_COUNT}")
    if count < minimum:
        raise InsufficientMatches(count, minimum)
    if exclude is None:
        return None
    check(isinstance(exclude, bytes) and len(exclude) == _SIZE, "待复盘录像需要完整的 64 KiB 文件内容")
    return match_key(raw_inputs.decode(exclude))


def download(directory: Path, player: str | int, character: int, count: int = 100,
             opponent: int | None = None, progress=None, *, minimum: int = 1,
             exclude: bytes | None = None) -> int:
    """Autofill up to count distinct training games, excluding uploads of the held-out game."""
    player = _id(player)
    opponent = _filters(character, opponent)
    check(type(count) is int and 1 <= count <= MAX_COUNT, f"下载场数范围为 1 至 {MAX_COUNT}")
    reserved = _minimum(count, minimum, exclude)
    feed = _listed(player, character, opponent, count)
    return _download(directory, player, character, opponent, count, progress, feed, minimum, reserved)


def download_selected(directory: Path, player: str | int, character: int, rows,
                      opponent: int | None = -1, progress=None, *, minimum: int = 1,
                      exclude: bytes | None = None) -> int:
    """Keep every selected file if enough distinct non-held-out games remain for training."""
    player = _id(player)
    opponent = _filters(character, opponent)
    check(isinstance(rows, (list, tuple)) and 1 <= len(rows) <= MAX_COUNT,
          f"请选择 1 至 {MAX_COUNT} 场录像")
    reserved = _minimum(len(rows), minimum, exclude)
    selected, feed = {}, []
    for row in rows:
        entry = _candidate(row, player, character, opponent)
        check(entry and type(row.get("side")) is int and row["side"] == entry[1][2],
              "所选录像与选手、角色或操作模式不符，请重新查询")
        name, (ids, _, side) = entry
        _id(ids[1-side])
        check(name not in selected, "同一录像文件只能勾选一次")
        selected[name] = dict(row)
        feed.append(entry)
    return _download(directory, player, character, opponent, len(feed), progress, iter(feed),
                     minimum, reserved, selected)


def _download(directory, player, character, opponent, count, progress, feed, minimum, reserved,
              selected=None):
    from itertools import islice

    directory = Path(directory)
    parent = files._local(directory.parent)
    dest = parent / directory.name
    check(not os.path.lexists(dest), "请选择尚未创建的新录像目录")
    note = progress or (lambda message: None)
    note("正在向 BB IM 公开录像库核对玩家和角色…")
    entries = players(character, player, opponent, limit=1)["players"]
    check(entries and entries[0]["allowed"], "没有匹配的公开对局，或该玩家不允许训练")
    profile = _json("players/" + player)
    check(_id(profile.get("steamid64")) == player and player_allows_bots(profile),
          "未能核实玩家或玩家不允许训练")
    written, usable = set(), set()
    invalid = duplicates = held_out = 0
    with tempfile.TemporaryDirectory(dir=parent, prefix=".replaydb-") as tmp:
        stage = Path(tmp) / "verified"
        stage.mkdir()
        while len(written) < count:
            batch = dict(islice(feed, min(40, count-len(written))))
            if not batch:
                break
            note(f"正在下载并核对录像，已收录 {len(written)}/{count} 场，可用于训练 {len(usable)} 场…")
            payload = _bundle(_request("bundle", files=",".join(batch)), batch)
            for name, listed in batch.items():
                try:
                    data, digest = _validated(payload[name], name, listed,
                                              selected[name] if selected is not None else None)
                except ValueError as error:
                    if selected is not None:
                        raise ValueError(f"已停止下载，所选录像 {name} 无效。{error}") from error
                    invalid += 1
                    continue
                if digest == reserved:
                    held_out += 1
                    if selected is None:
                        continue
                elif digest in usable:
                    duplicates += 1
                    if selected is None:
                        continue
                else:
                    usable.add(digest)
                with (stage / name).open("xb") as f:
                    f.write(data)
                written.add(name)
            if len(written) < count:
                time.sleep(0.35)
        check(selected is None or written == set(selected), "未获得全部勾选的录像")
        if len(usable) < minimum:
            raise InsufficientMatches(count, minimum, len(usable), duplicates=duplicates,
                                      held_out=held_out, invalid=invalid)
        if os.name == "nt":
            # One operation on the same volume. Windows refuses an existing destination.
            os.rename(stage, dest)
        else:
            # POSIX rename would replace an unrelated empty directory.
            dest.mkdir()
            files._local(dest)
            for item in stage.iterdir():
                files._publish(item, dest/item.name)
    note(f"已保存所选的 {len(written)} 场录像，其中 {len(usable)} 场可用于训练。" if selected is not None else
         f"已保存 {len(written)} 场，跳过 {duplicates + held_out + invalid} 场重复、待复盘或不兼容录像。")
    return len(written)
