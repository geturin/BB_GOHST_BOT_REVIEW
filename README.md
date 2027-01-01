# RE:FRAME · BBCF 录像复盘

**[下载 Windows 完整包 · v0.2.0 预发布](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.2.0/ReFrame-v0.2.0-Windows-x64.zip)**　[从 v0.1.1 升级](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.2.0/ReFrame-v0.1.1-to-v0.2.0-Patch.zip) · [版本说明和校验值](https://github.com/geturin/BB_GOHST_BOT_REVIEW/releases/tag/v0.2.0) · [工作台手册](AutoReview/README.md) · [剪辑 Agent 指南](docs/VIDEO_AGENT.md)

> **第一次使用**　下载上面的 Windows ZIP，全部解压到游戏目录外，双击 **启动复盘.cmd**。完整包已含复盘版 `dinput8.dll`、Python、NumPy、FFmpeg 和 ffprobe。无需预装 BB IM 或自行编译。GitHub 的绿色 Code 按钮和 Source code 链接供开发者下载源码。

如果当时多防了一拍，能挡住下一击吗？同一个起手，有没有伤害更高的路线？

RE:FRAME 用《苍翼默示录 神观之梦》的 Steam 版录像做对比实验。在一局里选定 P1 或 P2，让 Ghost 从多个时间点接管这一侧，**对手继续按原录像输入**。工作台比较两条分支，给出回合时间轴、输入差异、局面变化和可选的并排视频。

![工作台中的接管侧、模型和分析选项，使用合成演示数据](docs/img/workbench.png)

## 选一个入口

| 目标 | 从这里开始 |
| --- | --- |
| 普通玩家 | [下载完整包](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.2.0/ReFrame-v0.2.0-Windows-x64.zip)，参照下方的 Windows 安装步骤。 |
| 先看界面 | 下载 [单文件工作台预览](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.2.0/ReFrame-Preview-v0.2.0.html) 到电脑，用浏览器打开，点页脚“示例报告”。也可直接打开源码中的 `AutoReview/demo.html`。 |
| 已有复盘，想剪视频 | 看[本地剪辑指南](docs/VIDEO_AGENT.md)。脚本通过 HTML 模板生成 1080p 截图，并可把已导出的对比片插入无声粗剪。这个流程无需游戏或 DLL。 |
| 想看示例视频 | [48 秒界面演示](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.1.0/ReFrame-UI-Demo-v0.1.0.mp4) 使用 v0.1.0 界面和合成数据。 |
| 要看代码或自己编译 | [项目源代码](https://github.com/geturin/BB_GOHST_BOT_REVIEW/archive/refs/tags/v0.2.0.zip) · [游戏端构建说明](native/README.md) · [打包说明](packaging/README.md) |

本项目是基于 [BBCF Improvement Mod v9.0.1](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1) 的独立社区项目。复盘版 DLL 改用微软以 MIT 许可发布的 Detours 4.0.1 源码。工作台软件按 [GPL v3](LICENSE) 发布，附[各组件声明](THIRD_PARTY.md)与[对应源码](https://github.com/geturin/BB_GOHST_BOT_REVIEW/tree/downloads/v0.2.0/sources)。完整包不附游戏、真实录像、预训练权重或训练数据库。

## Windows 安装

适用于 **Windows 10/11 x64** 和 Steam 版 BBCF **build 11073075**。工作台是 64 位，游戏及复盘 DLL 是 32 位。

1. 备份存档和已有模型。保持 Steam 登录并完全退出游戏。解压到可写的本地目录，例如 `D:\ReFrame`，双击 **启动复盘.cmd**。请保留命令行窗口。浏览器未自动打开时，把显示的完整地址复制到本机浏览器。不要公开该临时地址。
2. 在“安装与设置”选择 Steam 游戏目录中的 `BBCF.exe`。已有 BB IM 或其他 `dinput8.dll` 时点**安装共存版**，让工作台在本地 NTFS 游戏盘的 `BBCF_ReFrame` 下管理独立副本。请勿手动覆盖原插件。无 MOD 时可直接点“安装复盘组件”。详见[安装与卸载说明](AutoReview/README.md#选择安装方式)。
3. 选录像和模型后开始分析。首次训练新模型时，需要联网下载独立的 CPU 或 CUDA 训练环境。按选项约为 260 MB、2.7 GB 或 3.6 GB。已有匹配模型可跳过训练。查询录像库需要联网。
4. 游戏引擎在本机结算。录制时保持游戏可见，勿手动切换回合或快进。报告在 `AutoReview\reviews`，下载在 `AutoReview\downloads`。查看[视频与空间要求](AutoReview/VIDEO.md)。请只在离线复盘中使用。

**v0.1.1 用户**　关闭工作台，把补丁内 `ReFrame-v0.1.1` 的内容复制到原版同名目录，确认合并与覆盖。保留原有 `reviews`、`downloads`、模型和设置。本次沿用同一版 DLL，补丁无需复制到游戏目录。启动后页脚应显示 RE:FRAME 0.2.0。

**其他旧版用户**　请使用完整包，单独解压并保留旧目录。定位同一个游戏目录，若提示版本不同，通过工作台更新受管组件。模型仍在原复盘安装目录。索引与当前角色对局匹配的模型无需重新训练。如需迁移历史，请在工作台关闭后完整复制相应报告目录，避免覆盖同名文件。

## 查一条连段

1. 在 **连段库** 选已有 Ghost，点 **读取连段库**。从选手的训练录像按动作和命中次数分组，可按招式、单击、连段、版边、CH、FC、OD 筛选。浏览过程不启动游戏。
2. 以 Azrael 为例，选择 **AZ 取消**，留空招式搜索框，点 **筛选**。这样也能看到 236C 或 236C → 6C 后没有出 236D 的样本。选择一行，核对 D 键、出招、命中、冲刺和后续命中。
3. 有原始缓存时，点 **测试此样本** 让游戏从首击开始跑 1、3、5 或 9 次。看命中顺序是否一致、哪一击出现差异，或勾选 **导出代表视频**。这是对训练样本的复测，不能代表陌生对局的成功率。
4. 在 **专项训练与评测** 中可为现有单一对局模型补训。新建模型时默认勾选此项，也可关闭。满 100 场才额外训练路线评分。详见[连段库说明](AutoReview/README.md#连段库与复现测试)。

![连段库与 AZ 取消观察，合成演示](docs/img/combos.png)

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

## 开发与版本计划

游戏端以[固定上游提交](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/commit/87439d1f3c7418bec0d3144990fe8acded3347e1)和[可应用的补丁](native/ReFrame-v9.0.1.patch)保存。`python native/build.py --prepare-only` 可核对源码与资源，不需启动游戏。工作台和剪辑工具独立维护。计划在 0.x 阶段打磨回放一致性、安装和报告，并将游戏端改动拆分到上游 fork 供审阅。**1.0 的目标是把复盘流程完整融入 IM MOD**，目前没有上游合并承诺。

| 路径 | 主要内容 |
| --- | --- |
| `AutoReview/studio.py`、`studio.html` | 本机工作台、录像库、训练与任务管理 |
| `AutoReview/combo_*.py`、`route_training.py` | 离线连段库、同起手复测、附加训练和评测 |
| `AutoReview/scan.py`、`adaptive.py`、`scoring.py` | 回滚扫描、动态结算、评分和排序 |
| `AutoReview/defense*.py`、`selection.py` | 抗压试招、相似标记合并与录制范围 |
| `AutoReview/timeline.html`、`render.py`、`compare_video.py` | 报告、跨回合采集与视频合成 |
| `native/`、`tools/` | 上游补丁、构建、离线预览、测试与剪辑 |

[测试与贡献](CONTRIBUTING.md) · [版本记录](CHANGELOG.md) · [第三方组件及数据说明](THIRD_PARTY.md) · [GPL v3](LICENSE)

感谢 BBCF Improvement Mod 开发者和 [BlazQueue 录像库](https://replays.blazqueue.com/)。游戏与相关商标归各自权利人所有。反馈问题时请移除个人路径、账号、录像、模型和游戏文件。
