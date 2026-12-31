"""Windows 本地复盘启动器。只在用户点击运行后启动同目录脚本。"""
from __future__ import annotations

import configparser
from datetime import datetime
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


ROOT = Path(__file__).resolve().parent
from characters import CHARACTERS
BOT = re.compile(r"([1-9][0-9]{0,17})_([0-9]{1,2})(?:_v([1-9][0-9]?))?")


def read_replay(path):
    try:
        import raw_inputs
    except ModuleNotFoundError as exc:
        if exc.name == "numpy":
            raise ValueError(f'请先安装 NumPy。可运行 "{sys.executable}" -m pip install numpy') from exc
        raise ValueError("请把程序放回含 raw_inputs.py 的完整工具目录。") from exc
    try:
        return raw_inputs.read(path)
    except ValueError as exc:
        raise ValueError(f"无法解析录像，请选择完整的 BBCF .dat 文件。{exc}") from exc


def models(game, character):
    """Filter by the native directory name and cross-check bot.ini, including variants."""
    folder = game / "BBCF_IM" / "ReplayAI" / "Bots"
    result = {}
    if not folder.is_dir():
        return result
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        match = BOT.fullmatch(item.name)
        if (not match or match[2] != str(character) or int(match[1]) >= 1 << 58
                or int(match[3] or 0) >= 64):
            continue
        ini, model = item / "bot.ini", item / "model.bin"
        if any(p.is_symlink() for p in (item, ini, model)) or not ini.is_file() or not model.is_file():
            continue
        cfg = configparser.ConfigParser(interpolation=None)
        try:
            if ini.stat().st_size > 65536:
                continue
            cfg.read_string(ini.read_text(encoding="utf-8-sig"))
            info = cfg["Bot"]
            if info.getint("Character") != character or info.getint("SteamId") != int(match[1]):
                continue
            name = " ".join(info.get("Name", "").split())[:42] or "未命名"
            count = info.get("Replays", "")
            label = f"{name}  ·  {item.name}"
            if re.fullmatch(r"[0-9]{1,7}", count):
                label += f"  ·  {count} 场"
            result[label] = item.name
        except (KeyError, ValueError, OSError, configparser.Error):
            continue
    return result


def destination(prefix):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = ROOT / f"{prefix}-{stamp}"
    if os.path.lexists(path):
        raise FileExistsError(f"结果目录已存在，请重试。{path}")
    return path  # The child script creates its own fresh directory.


def scan_job(game, replay, side, bot, quick, video=False):
    if side not in (1, 2) or not BOT.fullmatch(bot):
        raise ValueError("请选择要替换的一侧和对应的 Ghost。")
    out = destination("review")
    limit, trials = ("12", "1") if quick else ("180", "3")
    args = ["scan.py", "--game", str(game), "--replay", str(replay), "--out", str(out),
            "--side", str(side), "--bot", bot, "--limit", limit, "--trials", trials,
            "--run", "--install"]
    if video:
        args.append("--video")
    return args, out / "report.html"


def video_job(game, report):
    if not report.is_file() or report.stat().st_size > 16 * 1024**2:
        raise ValueError("请选择有效的 report.json。")
    data = json.loads(report.read_text(encoding="utf-8-sig"))
    key = data.get("replay_id") if isinstance(data, dict) else None
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{16}", key) or data.get("demo") is not False:
        raise ValueError("请选择实际扫描生成的 report.json。")
    captures = game / "BBCF_IM" / "ReplayAI" / "AutoReview" / "Captures" / key
    if not any(captures.glob("R*-F*/pair.txt")):
        raise ValueError(f"请先在游戏中打开这场录像，在标记处录制 A/B 对比。\n查找位置  {captures}")
    out = destination("video")
    return ["compare_video.py", "capture", str(report), str(captures), str(out)], out


def run_job(args, events):
    """Drain both pipes without touching Tk from the worker thread."""
    code = 1
    try:
        command = [sys.executable, "-X", "utf8", "-B", "-u", str(ROOT / args[0]), *args[1:]]
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                              env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            for line in proc.stdout:
                events.put(("log", line.rstrip()))
            code = proc.wait()
    except (OSError, ValueError) as exc:
        events.put(("log", f"无法启动任务。{exc}"))
    finally:
        events.put(("exit", code))


class Launcher:
    def __init__(self, root):
        self.root = root
        self.running = False
        self.events = Queue()
        self.game, self.replay = tk.StringVar(), tk.StringVar()
        self.side, self.quick = tk.IntVar(value=1), tk.BooleanVar(value=True)
        self.auto_video = tk.BooleanVar(value=False)
        self.bot, self.info = tk.StringVar(), tk.StringVar()
        self.state = tk.StringVar(value="请先选择游戏目录和录像文件。")
        self.choices = {}
        self.last_report = None
        root.title("BBCF  ·  录像复盘")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.minsize(690, 510)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        panel = ttk.Frame(root, padding=(22, 16))
        panel.grid(sticky="nsew")
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(10, weight=1)
        ttk.Label(panel, text="录像复盘", font=("Microsoft YaHei UI", 17, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(panel, text="扫描结束后自动打开报告，已有标记会保留。请在游戏目录外运行本工具。").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(4, 14))
        self.controls = []
        for row, label, var, choose in ((2, "游戏目录", self.game, self.pick_game),
                                         (3, "录像文件", self.replay, self.pick_replay)):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", padx=(0, 16))
            entry = ttk.Entry(panel, textvariable=var, width=53)
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            entry.bind("<FocusOut>", lambda _: self.refresh())
            entry.bind("<Return>", lambda _: self.refresh())
            button = ttk.Button(panel, text="选择…", command=choose)
            button.grid(row=row, column=2, padx=(8, 0))
            self.controls.extend([entry, button])
        ttk.Label(panel, text="替换一侧").grid(row=4, column=0, sticky="w")
        seats = ttk.Frame(panel)
        seats.grid(row=4, column=1, sticky="w", pady=8)
        self.seats = []
        for s in (1, 2):
            b = ttk.Radiobutton(seats, text=f"P{s}", variable=self.side, value=s, command=self.refresh)
            b.pack(side="left", padx=(0, 22))
            self.seats.append(b)
            self.controls.append(b)
        ttk.Label(panel, text="训练模型").grid(row=5, column=0, sticky="w")
        self.combo = ttk.Combobox(panel, state="readonly", textvariable=self.bot)
        self.combo.grid(row=5, column=1, sticky="ew")
        reload_button = ttk.Button(panel, text="刷新", command=self.refresh)
        reload_button.grid(row=5, column=2, padx=(8, 0))
        self.controls += [self.combo, reload_button]
        ttk.Label(panel, textvariable=self.info, wraplength=560, foreground="#495e71").grid(
            row=6, column=1, columnspan=2, sticky="w", pady=(4, 9))
        ttk.Label(panel, text="扫描范围").grid(row=7, column=0, sticky="w")
        scale = ttk.Frame(panel)
        scale.grid(row=7, column=1, columnspan=2, sticky="w")
        for value, text in ((True, "试跑  ·  12 个窗口 × 1 次"), (False, "正常  ·  180 个窗口 × 3 次")):
            b = ttk.Radiobutton(scale, text=text, variable=self.quick, value=value)
            b.pack(side="left", padx=(0, 18))
            self.controls.append(b)
        options = ttk.Frame(panel)
        options.grid(row=8, column=0, columnspan=3, sticky="ew", pady=12)
        auto = ttk.Checkbutton(options, text="扫描后自动录制对比视频（最多 3 处）", variable=self.auto_video)
        auto.pack(anchor="w")
        self.controls.append(auto)
        ttk.Label(options, text="需要 FFmpeg 和约 6 GB 可用空间。录制时请勿操作游戏，完成后游戏保持打开。"
                  "\nMP4 保存在报告目录下的 videos 文件夹内。", foreground="#495e71", wraplength=630).pack(
                      anchor="w", pady=(2, 8))
        actions = ttk.Frame(options)
        actions.pack(fill="x")
        for text, cmd in (("开始扫描", self.scan), ("从报告生成对比视频…", self.video)):
            b = ttk.Button(actions, text=text, command=cmd, padding=(12, 6))
            b.pack(side="left", padx=(0, 10))
            self.controls.append(b)
        self.progress = ttk.Progressbar(actions, mode="indeterminate")
        self.progress.pack(side="right", fill="x", expand=True, padx=(10, 0))
        ttk.Label(panel, textvariable=self.state, wraplength=650).grid(
            row=9, column=0, columnspan=3, sticky="w", pady=(0, 6))
        box = ttk.Frame(panel)
        box.grid(row=10, column=0, columnspan=3, sticky="nsew")
        self.log = tk.Text(box, height=9, width=75, wrap="word", state="disabled", padx=9, pady=6)
        scroll = ttk.Scrollbar(box, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", expand=True, fill="both")
        self.refresh()

    @staticmethod
    def path(var):
        return Path(var.get().strip().strip('"')).absolute()

    def game_dir(self):
        place = self.path(self.game)
        if not self.game.get().strip() or not (place / "BBCF.exe").is_file():
            raise ValueError("请选择含有 BBCF.exe 的游戏目录。")
        return place

    def pick_game(self):
        value = filedialog.askdirectory(title="选择包含 BBCF.exe 的目录", mustexist=True)
        if value:
            self.game.set(value)
            self.refresh()

    def pick_replay(self):
        value = filedialog.askopenfilename(title="选择对局录像", filetypes=[("BBCF 录像", "*.dat")])
        if value:
            self.replay.set(value)
            self.refresh()

    def refresh(self):
        if self.running:
            return
        previous = self.bot.get()
        self.choices = {}
        for s, button in enumerate(self.seats, 1):
            button.configure(text=f"P{s}")
        try:
            if not self.replay.get().strip():
                raise ValueError("选择录像后，按所选角色列出已有的 Ghost 模型。")
            q = read_replay(self.path(self.replay))
            for s, c in enumerate(q.chars):
                self.seats[s].configure(text=f"P{s+1}   {CHARACTERS[c]}")
            char = q.chars[self.side.get()-1]
            self.choices = models(self.game_dir(), char)
            self.info.set(f"{CHARACTERS[char]}  ·  {len(self.choices)} 个模型。列表显示名称、目录名和训练场数。"
                          if self.choices else f"没有找到 {CHARACTERS[char]} 的模型。请先在 Ghost Bots 训练，然后刷新。")
        except (OSError, ValueError) as exc:
            self.info.set(str(exc))
        self.combo.configure(values=tuple(self.choices))
        self.bot.set(previous if previous in self.choices else next(iter(self.choices), ""))
        self.state.set("选择扫描范围，或用已录制的 A/B 画面生成视频。" if self.choices else "等待选择。")

    def scan(self):
        try:
            game = self.game_dir()
            requested = self.bot.get()
            self.refresh()
            if not requested or requested not in self.choices:
                raise ValueError(self.info.get() if not self.choices else "请确认刷新后的模型，再开始扫描。")
            self.start(*scan_job(game, self.path(self.replay), self.side.get(),
                                 self.choices[requested], self.quick.get(), self.auto_video.get()))
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法开始扫描", str(exc))

    def video(self):
        try:
            game = self.game_dir()
            chosen = filedialog.askopenfilename(title="选择已在游戏中录制 A/B 的 report.json",
                initialdir=str(self.last_report.parent if self.last_report else ROOT),
                filetypes=[("复盘报告", "report.json"), ("JSON", "*.json")])
            if chosen:
                self.start(*video_job(game, Path(chosen)))
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法生成视频", str(exc))

    def write(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        if int(self.log.index("end-1c").split(".")[0]) > 2000:
            self.log.delete("1.0", "501.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self, args, result):
        if self.running:
            return
        if not (ROOT / args[0]).is_file():
            raise ValueError(f"缺少 {args[0]}，请解压完整的复盘工具包。")
        self.running = True
        self.result = result
        for w in self.controls:
            w.state(["disabled"])
        self.progress.start(15)
        if "--video" in args:
            self.state.set("正在扫描，随后会自动打开游戏并录制。请保持此窗口打开，勿操作游戏。")
            self.write(f"自动录制  {result.parent / 'videos'}")
        else:
            self.state.set("正在扫描，请保持窗口打开。" if args[0] == "scan.py" else "正在生成对比视频，请保持窗口打开。")
        self.write(f"本次输出  {result}")
        Thread(target=run_job, args=(args, self.events), daemon=False).start()
        self.root.after(80, self.poll)

    def poll(self):
        try:
            for _ in range(120):
                event, value = self.events.get_nowait()
                if event == "log":
                    self.write(value)
                else:
                    self.finish(value)
                    return
        except Empty:
            pass
        self.root.after(80, self.poll)

    def finish(self, code):
        self.running = False
        self.progress.stop()
        for w in self.controls:
            w.state(["!disabled"])
        target = self.result
        report = target.name == "report.html"
        if code or not (target.is_file() if report else target.is_dir() and any(target.glob("*.mp4"))):
            error = f"任务失败，退出码 {code}。" if code else "任务结束但未找到报告或视频。"
            self.state.set(error)
            messagebox.showerror("任务未完成", error + "请查看下方日志。")
            return
        if report:
            self.last_report = target.with_suffix(".json")
        self.state.set("扫描完成。标记安装情况请查看日志。" if report else "完成。已生成对比视频。")
        issue=target.parent/'export-error.txt'
        if report and issue.is_file():
            self.state.set("报告已生成。视频或标记导出未完成，请查看日志。")
            messagebox.showwarning("已保留扫描报告", issue.read_text(encoding='utf-8')[:600])
        self.write(f"完成  {target}")
        try:
            os.startfile(str(target))
        except (AttributeError, OSError):
            messagebox.showinfo("请手动打开结果", str(target))

    def close(self):
        if self.running:
            messagebox.showwarning("任务正在运行", "请等待任务结束后再关闭窗口，避免中断处理。")
            return
        self.root.destroy()


def main():
    root = tk.Tk()
    if sys.version_info < (3, 10):
        root.withdraw()
        messagebox.showerror("Python 版本过低", "请安装 Python 3.10 或更高版本，并启用 Tcl/Tk。")
        root.destroy()
        return 1
    Launcher(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
