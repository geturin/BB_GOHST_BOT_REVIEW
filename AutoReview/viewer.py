"""Write one self-contained, local BBCF timeline. Never request media or import a web framework."""
from __future__ import annotations

import json
from pathlib import Path


def _validate(report):
    if (not isinstance(report.get("demo"), bool) or type(report.get("side")) is not int
            or report["side"] not in (1, 2)):
        raise ValueError("请明确报告是否为演示数据，以及分析 P1 还是 P2")
    rounds = report["rounds"]
    if not all(type(n) is int and n > 0 for n in rounds):
        raise ValueError("回合长度须为正整数")
    for i, point in enumerate(report["points"]):
        rnd, start = point["round"], point["frame"]
        tag = f"第 {i + 1} 个复盘点"
        if not (type(rnd) is type(start) is int and 1 <= rnd <= len(rounds) and 0 <= start < rounds[rnd - 1]):
            raise ValueError(tag + "的回合或起始帧越界")
        if type(point["representative"]) is not int or not 0 <= point["representative"] < len(point["runs"]):
            raise ValueError(tag + "缺少有效代表分支")
        for run in point["runs"]:
            n = run["length"]
            if not (type(n) is int and n == len(run["inputs"]) and 1 <= n <= rounds[rnd - 1] - start):
                raise ValueError(tag + "的输入长度与观察窗口不符")
            if 'original_length' in run:
                m=run['original_length']
                if type(m) is not int or m<1 or max(m,n)>min(900,rounds[rnd-1]-start):
                    raise ValueError(tag + "的独立时长越界")
                tail=run.get('original_tail',[])
                if len(tail)!=max(0,m-n) or any(len(row)!=2 or any(
                        type(w) is not int or not 0<w<=255 or not 1<=w&15<=9 for w in row) for row in tail):
                    raise ValueError(tag + "的原局收尾输入不完整")
            if run["first"] is not None and (type(run["first"]) is not int or not 0 <= run["first"] < n):
                raise ValueError(tag + "的首次分歧帧越界")
            if any(len(row) != 3 or any(type(word) is not int or not 0 < word <= 255 or not 1 <= (word & 15) <= 9
                                        for word in row) for row in run["inputs"]):
                raise ValueError(tag + "须逐帧提供原玩家、Ghost 和对手的输入")
            if run["first"] != next((k for k, (a, g, _) in enumerate(run["inputs"]) if a != g), None):
                raise ValueError(tag + "的首次分歧帧与实际输入不符")


def render(report: dict, path: Path) -> None:
    """Create a portable report, refusing to replace existing output. No network or sidecars."""
    _validate(report)
    if (not report.get('demo') or report.get('defense') or report.get('settings',{}).get('adaptive')) and 'catalog' not in report:
        import selection
        report=dict(report,catalog=selection.catalog(report))
    template = Path(__file__).with_name("timeline.html").read_text(encoding="utf-8")
    if '/*STICK*/' in template:
        from base64 import b64encode
        template=template.replace('/*STICK*/',b64encode(Path(__file__).with_name('stick.webp').read_bytes()).decode('ascii'))
    # The HTML parser treats </script> as an end tag even inside JSON strings.
    payload = json.dumps(report, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    payload = payload.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(template.replace("/*REPORT_JSON*/", payload, 1))
