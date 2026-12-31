# RE:FRAME · BBCF 录像复盘

**v0.1.0 预发布**　[下载源码与离线预览](https://github.com/geturin/BB_GOHST_BOT_REVIEW/releases/tag/v0.1.0) · [48 秒界面演示](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.1.0/ReFrame-UI-Demo-v0.1.0.mp4) · [工作台手册](AutoReview/README.md) · [本地构建](native/README.md) · [剪辑 Agent 指南](docs/VIDEO_AGENT.md)

如果当时多防了一拍，能挡住下一击吗？同一个起手，有没有伤害更高的路线？

RE:FRAME 用《苍翼默示录 神观之梦》的 Steam 版录像做对比实验。在一局里选定 P1 或 P2，让 Ghost 从多个时间点接管这一侧，**对手继续按原录像输入**。工作台比较两条分支，给出回合时间轴、输入差异、局面变化和可选的并排视频。

![工作台中的接管侧、模型和分析选项，使用合成演示数据](docs/img/workbench.png)

## 选一个入口

| 目标 | 从这里开始 |
| --- | --- |
| 先看界面 | 下载 [单文件工作台预览](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.1.0/ReFrame-Preview-v0.1.0.html) 到电脑，用浏览器打开，点页脚“示例报告”。也可直接打开源码中的 `AutoReview/demo.html`。 |
| 已有复盘，想剪视频 | 看[本地剪辑指南](docs/VIDEO_AGENT.md)。脚本通过 HTML 模板生成 1080p 截图，并可把已导出的对比片插入无声粗剪。这个流程无需游戏或 DLL。 |
| 想用自己的录像分析 | 下载[项目源码包](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.1.0/ReFrame-Source-v0.1.0.zip)，按下文准备复盘组件。 |

**发布范围**　这是基于 [BBCF Improvement Mod v9.0.1](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1) 的独立社区项目。当前提供工作台源码、游戏端补丁、构建脚本、离线预览和剪辑工具。上游使用的 Detours 1.5 静态库仍需核清再分发许可和对应源码，公开下载不含预编译 DLL。也不附游戏、运行环境、真实录像、模型或训练集。演示中的输入、血量和分数均为合成数据。

## 复盘一次对局

1. **选原局。** 在“对局复盘”载入一场 `.dat`，选 P1 或 P2。比如选 P1 Ragna，对面为 Jin。若已有匹配模型，可以跳到第 3 步。
2. **选参考选手。** 在“录像库”按选手、己方角色和对手角色筛选。“载入这场复盘”指定被分析的一局，“用这组训练”给 Ghost 提供同一位选手的多场录像。排除重复和当前原局，默认要求 30 场有效录像，最低 5 场仅供试跑。选择 CPU 或兼容的 NVIDIA GPU 训练。
3. **扫描。** 快速试跑最多 12 个点，每点 1 次。全场分析最多 180 个点，每点 3 次。按需要开启轻量、标准或深入抗压搜索，额外试验防御、抢招和无敌技等预设输入。
4. **看分歧。** 在时间轴上选点，跳到“首次不同”，比较原始输入、接管输入和对手输入。左右键逐帧查看，按住 Shift 每次移动 5 帧。优先看同一选择在各次尝试中的得失。
5. **导出。** 勾选“导出对比视频”。默认录制去重后的全部标记，也可以选择全部或精选 3 处。一次可见游戏录制按回合顺序执行，逐段编码并校验，成功后清理对应的临时 BMP。画面尽量保留分歧前和结算后各 1 秒。历史报告可补录。

![合成报告中的回合时间轴、标记与试招结果](docs/img/report.png)

### 如何理解结果

- **立回、压制和连段的观察时间不同。** 无接触时通常观察 60 帧。防守随硬直延长，命中后尽量跟到受身、恢复或 KO，最长 900 帧。相同起手的连段另算增伤，比较伤害时同时看资源消耗。
- **Ghost 决策和预设试招分开看。** 试招找到 `623C` 有改善，只说明这一串输入在当前回放中产生了更好的结果。是否成功出招、对手会不会调整压制，需要单独核对。
- **复盘价值是查看优先级。** 对手不会针对新局面重新选择。分数不能当作胜率、全局最优解或选手真实意图。没有视频的点也可能通过分析。具体门槛见[评分与动态时长](AutoReview/README.md#动态时长与同起手比较)。

## 在 Windows 上运行

需要 Windows 10/11 x64、Steam BBCF **build 11073075**、Git、64 位 Python 3.10+ 和可写的本地目录。生成游戏内对比视频还需要 PATH 中的 FFmpeg、ffprobe 和 libx264。训练器首次运行会在你确认后单独下载 Python、NumPy 与 PyTorch。查询公开录像库需要网络。

1. 把项目放在游戏目录外。用 Visual Studio 2022 的 **x86 Native Tools Command Prompt** 进入仓库根目录。按[完整构建说明](native/README.md)安装 C++ 工具和 Windows SDK，然后运行以下命令。游戏进程为 32 位。

   ```bat
   py -3 -m pip install pefile==2024.8.26
   py -3 native\build.py
   copy /-Y native\out\dinput8.dll .\dinput8.dll
   ```

2. DLL 应位于 `AutoReview` 文件夹旁。双击 `AutoReview\setup.cmd` 创建工作台环境，然后运行 `AutoReview\start.cmd`。工作台仅监听本机回环地址。请保持启动窗口开启。
3. 先备份存档和现有模型，登录 Steam 并退出游戏。选择原游戏目录的 `BBCF.exe`。已有 BB IM 或其他 `dinput8.dll` 时使用**安装共存版**，由工作台在 `BBCF_ReFrame` 下管理独立副本。请勿手动覆盖游戏目录里的插件。有关版本检查、硬链接及卸载见[安装方式](AutoReview/README.md#选择安装方式)。
4. 实际分析由本机游戏引擎结算。采集期间保持游戏可见，不手动切换回合或快进。只在离线复盘中使用。报告保存在 `AutoReview\reviews`，下载保存在 `AutoReview\downloads`。详见[视频与空间说明](AutoReview/VIDEO.md)。

**已用过内部测试版的用户**　公开版本从 0.1.0 开始编号。建议继续保留原工作台、模型和历史目录。只为剪辑既有结果，无需升级或重新训练。新仓库不能直接覆盖旧安装包。

## 开发与版本计划

游戏端以[固定上游提交](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/commit/87439d1f3c7418bec0d3144990fe8acded3347e1)和[可应用的补丁](native/ReFrame-v9.0.1.patch)保存。`python native/build.py --prepare-only` 可核对源码与资源，不需启动游戏。工作台和剪辑工具独立维护。计划在 0.x 阶段打磨回放一致性、安装和报告，并将游戏端改动拆分到上游 fork 供审阅。**1.0 的目标是把复盘流程完整融入 IM MOD**，目前没有上游合并承诺。

| 路径 | 主要内容 |
| --- | --- |
| `AutoReview/studio.py`、`studio.html` | 本机工作台、录像库、训练与任务管理 |
| `AutoReview/scan.py`、`adaptive.py`、`scoring.py` | 回滚扫描、动态结算、评分和排序 |
| `AutoReview/defense*.py`、`selection.py` | 抗压试招、相似标记合并与录制范围 |
| `AutoReview/timeline.html`、`render.py`、`compare_video.py` | 报告、跨回合采集与视频合成 |
| `native/`、`tools/` | 上游补丁、构建、离线预览、测试与剪辑 |

[测试与贡献](CONTRIBUTING.md) · [版本记录](CHANGELOG.md) · [第三方组件及数据说明](THIRD_PARTY.md) · [GPL v3](LICENSE)

感谢 BBCF Improvement Mod 开发者和 [BlazQueue 录像库](https://replays.blazqueue.com/)。游戏与相关商标归各自权利人所有。反馈问题时请移除个人路径、账号、录像、模型和游戏文件。
