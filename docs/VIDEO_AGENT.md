# 把一次已完成的复盘剪成操作演示

> 给本地剪辑 Agent 的任务。读已有报告，复现工作台操作画面，突出一个具体选择。保留原目录。无需进入游戏、安装补丁、重新训练或重新分析。

## 直接复制给 Agent

> 先读仓库的 `docs/VIDEO_AGENT.md`。使用我指定的已完成复盘，先检查同目录的报告和视频。用 `tools/capture_review.py` 截取工作台预览及本地报告，按 `manifest.json` 核对点位。优先挑一个有核验视频的 Ghost 分支，演示如何选对局、选模型、扫描、定位首次分歧、看并排结果。用真实数字解释这一次的得失。训练和分析界面要标注预览，预设试招单独讲。做一条 1080p、60 fps、约一分钟的中文教程，保留可编辑素材、字幕和最终 MP4。操作限本地，不改原报告，不上传我的资料。没有对比片就用按键和结果表讲清楚，不补造实战录像。

## 1　找对资料

先找用户原来解压的**工作台目录**。默认每次分析在 `AutoReview\reviews\review-*\` 下单独保存。新克隆的仓库没有你的旧报告。先核对角色、接管侧、点位和录像日期，同一局可能有多次复盘。新旧分析中的排名编号可能不同。

| 本地文件 | 可以拿来做什么 |
| --- | --- |
| `report.json` | 读取 `matchup`、`side`、`points`、`defense` 等。每个点的 `representative` 是 `runs` 的零基下标。 |
| `with-video.html`、`partial-*.html`、`report.html` | 离线复盘页面，含结构化报告。可单独传入其中一个。 |
| `videos-context/R1-F531.mp4` | 例示命名。带前后画面的原局和另一分支并排成片，优先使用。 |
| `videos/R1-F531.mp4` | 旧短版。不要因为缺少一秒前导就硬补原局。 |
| `clip-*.txt`、`clip-time-*.json` | 工作台的校验回执及画面计时。与报告一起保留。 |
| `audit.json` | 需要解释为什么某个起点未入选时查阅，通常无需上屏。 |

点位 ID 中 `R1-F531` 表示第一回合、接管起始帧 531。**起始帧、首次不同输入帧、首次命中帧是三件事**。用点位 ID 找文件，用 `07-inputs.png` 里的首次分歧讲时机。不要按榜单编号找 MP4。

## 2　截图

从**此仓库根目录**打开 Windows PowerShell。Python 3.10+ 即可。首次安装 Playwright 和浏览器需要网络。已有环境可以直接使用，截图阶段浏览器阻断网络请求。无需 NumPy、显卡或 BBCF。

```powershell
py -3 -m venv .venv-video
$py = ".\.venv-video\Scripts\python.exe"
& $py -m pip install playwright
& $py -m playwright install chromium
# 先用合成示例检查中文字体和画幅
& $py tools\capture_review.py --output shots-demo
```

已有 Chrome 或 Edge 时可跳过浏览器下载，给截图命令加 `--chromium "C:\Program Files\Google\Chrome\Application\chrome.exe"`，按本机实际路径修改。桌面缩放不影响输出大小。中文显示方框时先安装中文字体。

```powershell
# 改成旧工作台所在的目录，以下均为路径示例
$reviews = "D:\ReFrame\AutoReview\reviews"
Get-ChildItem -LiteralPath $reviews -Directory -Filter 'review-*' |
    Sort-Object LastWriteTime -Descending | Select-Object -First 10 Name,LastWriteTime
$review = Join-Path $reviews "review-YYYYMMDD-HHMMSS-ffffff"
$shots = ".\shots-match01"
& $py tools\capture_review.py --review $review --output $shots
$m = Get-Content -LiteralPath "$shots\manifest.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$m | Select-Object demo,point,video,video_verified
$m.shots | Format-Table file,source,point,frame
```

- 输出目录须为空或尚不存在。指定文件夹会比对基础数据，优先读取匹配的 `with-video.html`，再看部分完成页、普通 HTML 或 JSON。只剩单个 HTML 也能用，脚本只提取 `script#report` 的 JSON，再使用仓库里的模板渲染。
- 默认优先找有本地视频的高分点，**可能选到预设试招**。若主线要讲 Ghost，先查看 `06-point.png`，必要时换点。用新的输出目录执行下列命令。只有该报告确实包含此点时才用这个例子。

```powershell
& $py tools\capture_review.py --review $review --point R1-F531 --output shots-combo
```

- `source=preview` 代表操作界面示例。前四张使用示例选手、场数和设备，不能当作当时的训练记录。`source=report` 才是基于本地数据重绘的报告。`source=demo` 是合成教学示例。传入实际报告后若 `demo=true`，先检查文件选择和报告格式。
- `video_verified=true` 表示报告、视频和适用的时间记录与工作台回执一致。`false` 表示旧目录只有同名视频，须人工核对画面、回合和帧号。`null` 表示无匹配视频。没有视频的点也可以有完整的分析结论。
- `AutoReview/studio.html` 和 `timeline.html` 是模板。直接双击前者缺少模式和插图，后者缺少报告。要补拍交互镜头可运行 `python tools/preview.py`，在浏览器打开 `dist/ReFrame-Preview.html`。实战报告的点击演示仅限自有且可信的本机报告，录制前遮挡身份信息。不要展示带会话令牌的地址栏。

## 3　按镜头剪辑

| 顺序 | 时长 | 画面重点与讲法 | 页面定位 |
| --- | --- | --- | --- |
| 01 | 5 秒 | 选待复盘的录像，再选谁被接管。现成模型可直接选。 | `#workbox`、`#ghost` |
| 02 | 6 秒 | 需要新模型时按 A 对 B 找同一位选手。区分“载入这场复盘”和“用这组训练”。 | `#dbchar`、`#dbopp`、`#dbrows` |
| 03 | 5 秒 | 确认选手、角色对局及设备。解释已有模型可以跳过这一步。 | `#trainbox`、`#player`、`#device` |
| 04 | 7 秒 | 选择快速或全场、抗压细致程度和录制范围。用硬切跳过等待。 | `#full`、`[data-depth]`、`#video`、`[data-scope]` |
| 05 | 6 秒 | 转到本地复盘，用回合时间轴找值得研究的位置。 | `.round`、`.marker` |
| 06 | 6 秒 | 放大一个标记。先说原局吃了多少伤害或错过了什么机会。 | `.point`、`#detail`、`#seed` |
| 07 | 7 秒 | 讲首次输入分歧，屏幕方向、按键、固定对手输入。 | `#first`、`#frame`、`#seedInfo` |
| 对比视频 | 按原长 | 插入该点 MP4。保留原局、分支标签和 HUD。必要时同一片段再以 0.5 倍速看一次。 | `manifest.video` |
| 08 | 6 秒 | 有试招结果时说明压制时机和资源消耗。若与前一镜不是同一点，加转场“再看另一个防守节点”。 | `#search`、`#searchEvent`、`#choices` |

有些报告只有 5 到 7 张截图。按清单实际内容剪。无命中标记时可讲筛选和未达标的原因。使用试招示例时，“输入 623C”只表明尝试该指令，不能推断升龙被受理。连段镜头须确认同一起手和结算边界。单个代表分支的伤害与多次试验的中位数可能不同，字幕写清引用哪一个。切勿把评分读成胜率。

**旁白句式**　“这局我用〔角色〕。先看第〔回合〕回合的〔起始帧〕。到〔首次分歧帧〕，我按了〔原输入〕，这一条分支改成〔分支输入〕。对方仍然照原录像出招。结果是〔实测差异〕，代价是〔资源变化〕。下次进练习模式，我想确认〔具体问题〕。” 先核对报告数值，别照抄括号。

## 4　可选的无声粗剪

需要 PATH 中有 FFmpeg 和 ffprobe，FFmpeg 要支持 libx264。沿用上面的 `$shots`、`$review` 和 `$m`。若更换了截图目录，先重新读取对应的 `manifest.json`。

```powershell
$editArgs = @("tools\rough_cut.py", "--shots", $shots, "--output", "edits\cut-01.mp4")
if ($m.video -and $m.video_verified -eq $true) {
    $editArgs += @("--clip", (Join-Path $review $m.video))
}
& $py @editArgs
ffprobe -v error -show_entries stream=codec_name,width,height,avg_frame_rate,nb_frames -of csv edits\cut-01.mp4
```

粗剪按表中时长硬切，输出 1920×1080、60 fps、H.264 无声 MP4。只在指定 `--clip` 时插入已有视频。无回执的旧片先人工比对再添加。工具不生成游戏画面、鼠标轨迹、配音或字幕。若最后一张试招画面来自别的点位，成片需加转场或删掉该镜。

**交付前** 检查字幕与对应点位、输入方向、帧号、技术名词、手机端可读性。遮挡 Steam ID、选手名、本地路径、窗口通知以及原片 HUD 里的个人信息。截图已处理部分字段，仍需逐镜复核。保留预览角标。未经用户要求，不上传原始报告、模型、视频或成片。
