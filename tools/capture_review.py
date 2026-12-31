"""Offline RE:FRAME editorial stills. Requires Playwright and a local Chromium browser.

python tools/capture_review.py --output shots [--review report.html] [--point R1-F531]

Only the bundled templates run. Never open the supplied HTML in a browser, load
its scripts, embed its media, or call the studio server. The four studio views
are always marked as previews, even when the timeline comes from a real report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from base64 import b64encode
from html.parser import HTMLParser
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "AutoReview"
sys.path.insert(0, str(APP))
import viewer
from characters import CHARACTERS

DEFAULT_REPORT = APP / "demo.html"
POINT = re.compile(r"R[1-5]-F(?:0|[1-9]\d{0,4})", re.ASCII)
MAX_BYTES = 64 << 20


class EmbeddedReport(HTMLParser):
    """Read only the data island emitted by viewer.render, never active HTML."""
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.blocks = []
        self.inside = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if (tag == "script" and attributes.get("id") == "report"
                and attributes.get("type", "").lower() == "application/json"):
            self.blocks.append([])
            self.inside = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.blocks[-1].append(data)


def read_report(file):
    if not file.is_file() or file.stat().st_size > MAX_BYTES:
        raise ValueError("请选择 64 MiB 以内的本地报告。")
    source = file.read_text(encoding="utf-8-sig")
    if file.suffix.lower() in (".html", ".htm"):
        parser = EmbeddedReport()
        parser.feed(source)
        parser.close()
        if len(parser.blocks) != 1 or parser.inside:
            raise ValueError("HTML 中缺少唯一的 RE:FRAME 报告数据。")
        source = "".join(parser.blocks[0])
    elif file.suffix.lower() != ".json":
        raise ValueError("请选择报告目录、HTML 或 JSON。")
    data = json.loads(source)
    if not isinstance(data, dict) or not isinstance(data.get("points"), list):
        raise ValueError("无法识别报告结构。")
    return data


def _same_review(page, raw):
    # The studio adds catalog/status fields to the HTML after rendering.
    keys = ("demo", "side", "replay_id", "model_sha256", "rounds", "points")
    return all(page.get(k) == raw.get(k) for k in keys)


def load_review(path):
    """Honor explicit files. Prefer the latest export over an earlier scan."""
    if not path.is_dir():
        return path, read_report(path)
    raw = path / "report.json"
    baseline = None
    if raw.is_file() and not raw.is_symlink():
        try:
            baseline = read_report(raw)
        except ValueError:
            pass
    partials = [p for p in path.glob("partial-*.html")
                if re.fullmatch(r"partial-[0-9]{1,6}\.html", p.name)]
    partials.sort(key=lambda p: int(p.stem.split("-")[1]), reverse=True)
    for file in (path / "with-video.html", *partials, path / "report.html"):
        if file.is_file() and not file.is_symlink():
            try:
                page = read_report(file)
                if baseline is None or _same_review(page, baseline):
                    return file, page
            except ValueError:
                continue
    if baseline is not None:
        return raw, baseline
    raise ValueError("目录中没有有效的 RE:FRAME 报告。")


def _digest(file):
    h = hashlib.sha256()
    with file.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _receipt(folder, clip, snapshot, extended):
    """Read only. This is render._stamp's on-disk BBCLIP format, without NumPy."""
    if not snapshot:
        return False
    key = clip.stem
    digest = _digest(clip)
    extra = ""
    if extended:
        timing = folder / ("clip-time-" + key + ".json")
        if timing.is_symlink() or not timing.is_file() or timing.stat().st_size > 128:
            return False
        extra = " " + _digest(timing)
    prefix = "clip-context" if extended else "clip"
    stamp = folder / f"{prefix}-{key}-{digest[:16]}.txt"
    expected = f"BBCLIP {2 if extended else 1} {key} {snapshot} {digest}{extra}\n"
    return (not stamp.is_symlink() and stamp.is_file() and stamp.stat().st_size <= 512
            and stamp.read_bytes() == expected.encode("ascii"))


def find_clips(folder, report, ids):
    """Prefer extended footage. Never use an HTML-supplied media path."""
    files = list(folder.glob("clip-*.txt"))
    managed = any(re.fullmatch(r"clip-(?:context-)?R\d-F\d+-[a-f0-9]{16}\.txt", f.name)
                  for f in files)
    raw = folder / "report.json"
    snapshot = None
    if managed and raw.is_file() and not raw.is_symlink() and raw.stat().st_size <= MAX_BYTES:
        body = raw.read_bytes()
        try:
            baseline = json.loads(body)
        except ValueError:
            baseline = None
        if isinstance(baseline, dict) and _same_review(report, baseline):
            snapshot = hashlib.sha256(body).hexdigest()
    clips = {}
    for key in ids:
        if not POINT.fullmatch(key):
            continue
        for sub in ("videos-context", "videos"):
            file = folder / sub / (key + ".mp4")
            try:
                if (file.parent.is_symlink() or file.is_symlink() or not file.is_file()
                        or file.resolve().parent.parent != folder.resolve()
                        or not 0 < file.stat().st_size <= 512 << 20):
                    continue
                if managed and not _receipt(folder, file, snapshot, sub == "videos-context"):
                    continue
            except OSError:
                continue
            clips[key] = sub + "/" + file.name
            break
    return clips, managed


def matchup(value):
    roles = re.split(r"\s*(?:/|\bvs\.?|×)\s*", str(value), flags=re.I)
    if len(roles) == 2 and all(role in CHARACTERS for role in roles):
        return roles
    return ["P1", "P2"]


# Diagnostic messages may include a game directory, URL, address or user ID.
PRIVATE = re.compile(r"[\\@]|(?:https?|file|steam):|www\.|/(?! Burst)|\d{9,}|[<>]|\.dat\b|\.exe\b", re.I)


def redact(value):
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str) and (len(value) > 240 or PRIVATE.search(value)):
        return "已隐藏"
    return value


def prepare(path, requested=None):
    file, raw = load_review(path)
    # Keep only the analysis fields consumed by the shipped viewer. In particular
    # discard arbitrary title, player/model names, custom paths and old logs.
    data = redact({key: raw[key] for key in (
        "rounds", "side", "points", "tested", "rejected", "settings", "catalog", "defense"
    ) if key in raw})
    data.update(demo=raw.get("demo") is not False, title="对局复盘",
                matchup=" / ".join(matchup(raw.get("matchup"))),
                replay_id="已隐藏", bot="模拟分支" if raw.get("demo") is not False else "匿名模型")
    data.setdefault("tested", len(data["points"]))
    data.setdefault("rejected", 0)
    # A missing catalog is a legacy report. The client can infer categories
    # from the runs, with no dependency on the NumPy-backed replay parser.
    data.setdefault("catalog", {})
    seen = set()
    for point in data["points"]:
        key = f"R{point['round']}-F{point['frame']}"
        if not POINT.fullmatch(key) or key in seen or point.get("id", key) != key:
            raise ValueError("报告中有重复或无效的点位编号。")
        seen.add(key)
        point["id"] = key
        point.setdefault("representative", 0)
        point.setdefault("attempts", len(point["runs"]))
        point.setdefault("distinct", len(point["runs"]))
    if requested is not None and requested not in seen:
        raise ValueError("报告中没有这个点位，请核对回合和起始帧。")
    declared = raw.get("videos") or []
    clips, verified = ({}, False) if data["demo"] else find_clips(file.parent, raw, seen)
    data["videos"] = sorted(clips)
    ranking = sorted(data["points"], key=lambda p: (-p["score"], p["round"], p["frame"]))
    # Prefer an indexed, present clip, then a local legacy clip, then best score.
    if requested is None and ranking:
        requested = min((p["id"] for p in ranking),
                        key=lambda k: (k not in clips, k not in declared))
    return data, requested, clips.get(requested), verified if requested in clips else None


def studio_preview():
    # Same template substitution as studio.studio_html('preview'), without
    # importing the Windows launcher, probing GPUs or requiring its dependencies.
    html = (APP / "studio.html").read_text(encoding="utf-8")
    if "/*MODE*/" not in html:
        raise ValueError("此版本工作台缺少离线预览入口。")
    image = b64encode((APP / "stick.webp").read_bytes()).decode("ascii")
    return html.replace("/*IMAGE*/", image).replace("/*MODE*/", "preview")


# This strip remains visible when scrolling beyond the original preview notice.
# Capture a 1536x864 viewport at 125% so that the PNG is exactly 1920x1080.
STRIP = """
html {scroll-behavior:auto!important}
body {padding-top:44px!important; padding-bottom:780px!important}
*,*::before,*::after {transition:none!important; animation:none!important}
#capture-strip {position:fixed;top:0;left:0;right:0;z-index:9999;height:44px;
  display:flex;align-items:center;justify-content:space-between;padding:0 5vw;
  background:#211f1b;color:#f8f6ef;font-size:16px;letter-spacing:.05em;font-weight:700}
#capture-strip span {color:#ffd6bc}
#preview {display:none!important}
"""


def open_page(ctx, source, errors):
    p = ctx.new_page()
    p.on("pageerror", lambda exc: errors.append("页面脚本出错"))
    p.set_default_timeout(5000)
    p.set_content(source, wait_until="load")
    p.add_style_tag(content=STRIP)
    p.evaluate("""() => {
      const strip=document.createElement('div');
      strip.id='capture-strip';
      strip.append(document.createElement('b'),document.createElement('span'));
      document.body.prepend(strip);
      return document.fonts.ready
    }""")
    return p


def studio_shots(ctx, report, snap, errors):
    p = open_page(ctx, studio_preview(), errors)
    roles = matchup(report["matchup"])
    if "P1" in roles:
        roles = ["Ragna", "Jin"]
    # Local UI fixtures only. Never click a server action, submit a form or
    # display names / Steam IDs from the input. Buttons use the real UI logic.
    p.evaluate("""([roles,seat]) => {
      if(!demo)throw Error('studio preview required');
      call=()=>{throw Error('backend action disabled')};
      const chars=roles.map(x=>data.characters.indexOf(x));
      side=seat;
      const character=chars[side-1], opponent=chars[2-side];
      Object.assign(data.replay,{chars,roles,name:roles.join('_vs_')+'.dat',key:'示例对局'});
      data.models=[{key:'preview-model',name:'示例选手 A',char:character,
                    versus:opponent,role:roles[side-1],count:120}];
      data.directory={character,opponent,query:'',offset:0,perPage:20,ticket:'preview',
        total:3,players:[120,85,48].map((games,i)=>({
           name:'示例选手 '+['A','B','C'][i],id:'示例 0'+(i+1),games,
           wins:[72,51,19][i],allowed:true}))};
      data.collections=[];
      data.game='';data.history=[];
      paint();
    }""", [roles, report["side"]])
    if p.is_checked("#video"):
        p.click("#video")
    p.click("#trial")
    snap(p, "01-workbench", "对局复盘", "preview")
    p.click("#samepair")
    p.locator("#dbrows .person").first.click()
    p.fill("#dbcount", "120")
    snap(p, "02-players", "按角色和对手选择选手", "preview", anchor="#dbbox")
    p.evaluate("""() => {
      const {character,opponent}=data.directory;
      data.collections=[{key:'db-preview',name:'示例选手 A',role:data.characters[character],
        character,opponent,rival:'对 '+data.characters[opponent],usable:120,count:120,minimum:30}];
      dbView();
    }""")
    p.locator("#dbsaved .batchlinks button").filter(has_text="用这组训练").click()
    if not p.input_value("#player") or not p.is_visible("#device"):
        raise ValueError("训练预览页面缺少对局或设备设置。")
    snap(p, "03-training", "训练录像与设备设置", "preview", anchor="#trainbox")
    p.click("header [data-tab=work]")
    p.click("#full")
    if not p.is_checked("#video"):
        p.click("#video")
    if p.locator("[data-depth=deep]").count():
        p.click("[data-depth=deep]")
    if p.locator("[data-scope=unique]").count():
        p.click("[data-scope=unique]")
    snap(p, "04-analysis", "抗压搜索与导出范围", "preview", anchor="#workbox")
    p.close()


def review_shots(ctx, html, report, point, snap, errors):
    p = open_page(ctx, html, errors)
    source = "demo" if report["demo"] else "report"
    if point:
        # reveal() expands a collapsed duplicate if this particular point was requested.
        p.evaluate("""id=>{
          const i=points.findIndex(p=>p.id===id);
          if(typeof reveal==='function') reveal(i); else selectPoint(i,true);
        }""", point)
    snap(p, "05-report", "回合时间轴", source, point)
    if point:
        start = int(point.split("F")[1])
        snap(p, "06-point", "接管点与原局对照", source, point, start, "#detail")
        changed = p.is_enabled("#first")
        if changed:
            p.click("#first")
        elif p.is_enabled("#next"):
            p.click("#next")
        current = int(p.inner_text("#frame").lstrip("F"))
        snap(p, "07-inputs", "首次输入分歧" if changed else "逐帧输入",
             source, point, current, "#seedInfo")
    defense = report.get("defense") or {}
    anchors = defense.get("anchors") or []
    if anchors and p.is_visible("#search"):
        check = next((a for a in anchors if a.get("id") == point), None)
        if check is None:
            check = next((a for a in anchors if a.get("best") is not None), anchors[0])
        if not p.locator("#search").evaluate("e=>e.open"):
            p.click("#search summary")
        p.select_option("#searchEvent", str(anchors.index(check)))
        key = str(check.get("id", ""))
        event = check.get("event")
        snap(p, "08-defense", "抗压试招对照", source,
             key if POINT.fullmatch(key) else None,
             event if type(event) is int else None, "#search")
    p.close()


def capture(review, output, point=None, chromium=None):
    from playwright.sync_api import sync_playwright

    report, chosen, clip, verified = prepare(review, point)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("输出目录须为空，请另选目录以保留旧素材。")
    errors = []
    shots = []
    badges = {"preview": "工作台预览 · 示例数据", "demo": "合成演示 · 非实战结果",
              "report": "本地复盘 · 匿名显示"}

    with tempfile.TemporaryDirectory() as folder:
        stage = Path(folder)
        viewer.render(report, stage / "view.html")

        def snap(page, name, title, source, point=None, frame=None, anchor=None):
            page.evaluate("""([title,badge,anchor])=>{
              const strip=document.getElementById('capture-strip');
              strip.firstChild.textContent=title;
              strip.lastChild.textContent=badge;
              document.activeElement.blur();
              const offset=badge.startsWith('工作台')?44:68;
              const y=anchor?document.querySelector(anchor).getBoundingClientRect().top+scrollY-offset:0;
              scrollTo(0,Math.max(0,y));
            }""", [name[:2]+"   /   "+title, badges[source], anchor])
            png = page.screenshot(animations="disabled", scale="device")
            if errors or int.from_bytes(png[16:20],"big")!=1920 or int.from_bytes(png[20:24],"big")!=1080:
                raise ValueError("页面渲染或图片尺寸检查失败。")
            filename = name + ".png"
            (stage / filename).write_bytes(png)
            shots.append(dict(file=filename, label=title, source=source, point=point, frame=frame))

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=chromium or shutil.which("chromium"),
                                         headless=True, args=["--disable-background-networking"])
            try:
                ctx = browser.new_context(offline=True, service_workers="block", accept_downloads=False,
                    viewport={"width":1536,"height":864}, device_scale_factor=1.25,
                    reduced_motion="reduce", locale="zh-CN")
                ctx.route("**/*", lambda route: route.abort())
                studio_shots(ctx, report, snap, errors)
                review_shots(ctx, (stage / "view.html").read_text(encoding="utf-8"),
                             report, chosen, snap, errors)
            finally:
                browser.close()
        manifest = dict(width=1920, height=1080, point=chosen, video=clip,
                        video_verified=verified, demo=report["demo"], shots=shots)
        output.mkdir(parents=True, exist_ok=True)
        for shot in shots:
            with (output / shot["file"]).open("xb") as destination:
                destination.write((stage / shot["file"]).read_bytes())
        with (output / "manifest.json").open("x", encoding="utf-8") as destination:
            json.dump(manifest, destination, ensure_ascii=False, indent=2)
            destination.write("\n")
    return manifest


def local_path(value):
    if os.fspath(value).startswith(("//", "\\\\")) or "://" in os.fspath(value):
        raise ValueError("请使用本地文件系统路径。")
    return Path(value)


def main():
    parser = argparse.ArgumentParser(description="离线截取工作台预览与复盘报告，不启动游戏或训练。")
    parser.add_argument("--review", default=DEFAULT_REPORT, help="报告目录、HTML 或 JSON，默认内置合成演示")
    parser.add_argument("--output", default="captures", help="新的或空的截图目录，默认 captures")
    parser.add_argument("--point", help="报告点位，例如 R1-F531。默认优先选择有视频的高分点。")
    parser.add_argument("--chromium", help="本机 Chromium 或 Chrome 可执行文件，默认自动查找")
    args = parser.parse_args()
    try:
        manifest = capture(local_path(args.review), local_path(args.output), args.point,
                           str(local_path(args.chromium)) if args.chromium else None)
    except ImportError:
        parser.error("需要本地 Python Playwright 和 Chromium。")
    except (ValueError, OSError) as exc:
        parser.error(str(exc) if isinstance(exc, ValueError) else "检查本地报告和输出目录权限。")
    except Exception:
        parser.error("请检查本地 Chromium 是否可用，以及报告是否符合 RE:FRAME 格式。")
    print(f"已生成 {len(manifest['shots'])} 张 1920×1080 截图和 manifest.json。")


if __name__ == "__main__":
    main()
