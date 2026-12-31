# 第三方组件、许可与数据边界

适用于 ReFrame v0.1.0 公开源码版。范围包括 AutoReview 源码、工作台预览、工具、构建说明与面向指定 BB IM 版本的补丁。本项目由社区独立开发，未获游戏发行商、Steam、BB IM 作者或录像库背书。

公开包不附游戏程序、游戏资源、Steam 运行库、BB IM 编译产物、旧版复盘 DLL、第三方运行环境、真实对局录像、训练集或模型权重。查看离线预览不需要把个人对局交给任何服务。实际游戏内复盘需要本机合法安装的游戏和兼容的复盘组件。预览不能代替真实引擎验证。

## 源码与补丁

- [BBCF Improvement Mod](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1) 的固定基线为 `v9.0.1`，提交 `87439d1f3c7418bec0d3144990fe8acded3347e1`。上游附有 [GNU GPL 第 3 版](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/LICENSE)。补丁改动了录像评估、回放控制、工作台启动及训练等逻辑。项目自身许可见仓库根目录的 [LICENSE](LICENSE)。请保留上游版权、修改说明与许可证。
- 补丁针对上述提交。请在本机使用该版本源码并遵循构建文档。这里没有重新打包上游依赖、游戏贴图或音乐。上游的许可不能自动替其他权利人授权。
- 游戏由相应权利人所有。请通过 [Steam 上的 BlazBlue Centralfiction](https://store.steampowered.com/app/586140/) 获取自己的副本。勿把 `BBCF.exe`、`steam_api.dll`、`data/`、存档或独立游戏目录打进项目包。

## 工作台依赖

下表列出开发时核对过的 Windows x64 组合，便于核查来源。发行包不含这些第三方文件。这些版本记录不限制用户选用兼容且仍在维护的版本。

| 组件 | 用途与获取方式 | 许可和来源 |
| --- | --- | --- |
| CPython 3.12.10 | 本地工作台。可从 [Python 官网](https://www.python.org/downloads/windows/) 获取常规安装版，或查阅 [3.12.10 发布页](https://www.python.org/downloads/release/python-31210/) | [CPython 源码及许可](https://github.com/python/cpython/blob/v3.12.10/LICENSE)。Windows 包中的 `LICENSE.txt` 另含 Microsoft 可再发行组件的附加条件。 |
| NumPy 1.26.4 | 读取与处理录像数据。[PyPI 官方发行页](https://pypi.org/project/numpy/1.26.4/#files)列出各版本文件 | [NumPy 许可](https://github.com/numpy/numpy/blob/v1.26.4/LICENSE.txt)为 BSD-3-Clause。Windows wheel 的 `numpy-1.26.4.dist-info/LICENSE.txt` 还列出 OpenBLAS、LAPACK、GCC 运行库与 libquadmath 等组件。 |
| FFmpeg、ffprobe | 可选视频导出。将两个程序放在本机可执行路径中。要求支持 `drawtext` 和 `libx264`。[FFmpeg 官网](https://ffmpeg.org/download.html#build-windows)列出 [Gyan](https://www.gyan.dev/ffmpeg/builds/) 等第三方 Windows 构建提供者 | [FFmpeg 许可说明](https://ffmpeg.org/legal.html)。核对过的 Gyan 9.1 Essentials 为 GPLv3 静态构建，构建说明对应 [FFmpeg 提交 74e4393595](https://github.com/FFmpeg/FFmpeg/commit/74e4393595cf2b5857f0da925c4e0dd74ea306e5)。不同构建的授权条件可能不同。 |

通过 Python 安装依赖时，建议使用独立虚拟环境。Python 官方 embeddable 包没有预装 pip，不能直接按常规安装版的步骤创建环境。可用以下命令核实视频功能。

```bat
ffmpeg -version
ffprobe -version
ffmpeg -hide_banner -filters | findstr drawtext
ffmpeg -hide_banner -encoders | findstr libx264
```

<details>
<summary>开发时核对的原始安装文件及 SHA-256</summary>

这些摘要对应下载的原始压缩包，不能用于校验解压后的程序或其他版本。文件名和版本一致才可比较。若供应方移除旧文件，请改用受支持版本并从供应方重新获取校验信息。

| 原始文件 | SHA-256 |
| --- | --- |
| [python-3.12.10-embed-amd64.zip](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip) | `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3` |
| [numpy-1.26.4-cp312-cp312-win_amd64.whl](https://files.pythonhosted.org/packages/16/2e/86f24451c2d530c88daf997cb8d6ac622c1d40d19f5a031ed68a4b73a374/numpy-1.26.4-cp312-cp312-win_amd64.whl) | `08beddf13648eb95f8d867350f6a018a4be2e5ad54c8d8caed89ebca558b2818` |
| [ffmpeg-9.1-essentials_build.zip](https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip) | `b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd` |

可用 PowerShell 的 `Get-FileHash -Algorithm SHA256 -LiteralPath .\文件名` 计算摘要。校验时可同时查阅 [Python 签名材料](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.sigstore)、[PyPI 文件元数据](https://pypi.org/pypi/numpy/1.26.4/json) 和 [Gyan 校验文件](https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip.sha256)。

</details>

## 训练依赖

本机训练与工作台使用独立环境。补丁中训练器的下载路径涉及 [Python 3.11.9](https://www.python.org/downloads/release/python-3119/)、[PyPA 的 get-pip.py](https://bootstrap.pypa.io/get-pip.py)、NumPy 以及 [PyTorch 官方安装源](https://pytorch.org/get-started/previous-versions/)。CPU 和 CUDA 12.4 分支使用 PyTorch 2.6.0，CUDA 12.8 分支使用 2.8.0。按实际选项安装即可，查看预览无需训练环境。相关组件的许可分别见 [pip](https://github.com/pypa/pip/blob/main/LICENSE.txt)、[PyTorch](https://github.com/pytorch/pytorch/blob/v2.8.0/LICENSE) 与 [NVIDIA CUDA](https://docs.nvidia.com/cuda/eula/index.html)。安装时还会获取所选包的依赖，具体版本和通知以本机安装的包为准。

## 本地构建与再次分发

在本机编译和对外分发涉及不同的许可条件。若计划提供他人可下载的二进制，请先逐项核实以下内容。

- **修改后的 BB IM**　按 [GPLv3 第 5、6 节](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/LICENSE#L208-L315)保留版权及修改日期，随发行物提供许可，并为对应版本提供完整的可修改源码、必要的构建及安装脚本和依赖说明。仅链接到上游最新分支无法说明本地改动或已链接组件的来源。
- **旧版静态库与 SDK**　上游的 [detours.h](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/depends/detour/detours.h) 标为 Microsoft Detours 1.5 Build 46。该目录随附旧版预编译库，未在其中找到对应实现源码和适用的完整授权。请勿将[现代 Detours 的 MIT 许可](https://github.com/microsoft/Detours/blob/main/LICENSE.md)直接套用于旧库。还需核对 [Microsoft 工具链再发行条款](https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution)、DirectX SDK、Steamworks SDK 及其他实际链接组件。不要将整套 SDK 或本机导入库随源码发布。
- **界面和资源**　检查本地构建实际嵌入的 [Dear ImGui](https://github.com/ocornut/imgui/blob/v1.92.9b/LICENSE.txt)、[miniz](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/depends/miniz/LICENSE)、[miniaudio](https://github.com/mackron/miniaudio)、stb、字体和品牌标识。上游字体包括 [ProggyTiny 和 ProggyClean](https://github.com/bluescan/proggyfonts/blob/master/LICENSE)、[ProggyForever](https://github.com/ocornut/proggyforever)、[Droid Sans 1.00](https://www.apache.org/licenses/LICENSE-2.0) 和 M+ 1p medium 1.063a。前两组为 MIT，Droid Sans 为 Apache-2.0。M+ 的该版本采用字体内部记录的 M+ FONTS PROJECT 2019 许可。再发行时应按各自条款附上所需声明、许可全文及适用的 NOTICE。
- **Python 与 NumPy**　如重新打包解释器，请保留完整许可和 Windows 附加条款并说明改动。Windows wheel 中的 GCC 运行库有例外条款，静态链接进 OpenBLAS 的 libquadmath 单列为 [LGPL-2.1 或后续版本](https://spdx.org/licenses/LGPL-2.1-or-later.html)。分发前还需核实其对应源码与重新链接条件。
- **FFmpeg**　上述 Gyan 构建还链接了 x264、x265 等外部库。单独提供 FFmpeg 主项目源码与部分外部库的源码，不能据此确认已覆盖该静态构建的全部对应源码和构建脚本。请使用供应方提供的原始下载，或为自行发布的构建逐项落实许可、源码提供方式及适用的编解码器权利。

## 联网与个人数据

工作台界面通过本机回环地址与本机进程通信。在线检索与下载由 `online_db.py` 向 [BlazQueue 录像库](https://replays.blazqueue.com/) 的 `/api/v2/` 发送 HTTPS GET 请求。请求可包含所查询的玩家名、SteamID、角色、对手、筛选条件和待下载录像的文件标识。该客户端没有上传本地录像的接口。服务方仍可看到访问 IP 和请求参数。请遵守服务方的访问限制以及选手的训练许可选择。公开浏览权限不等于获准转发录像、模型或选手资料。

安装依赖会访问对应软件源。Steam、游戏、上游 MOD 以及本机已有的其他插件各有网络功能与设置。独立运行目录仍可能共用 Steam 账户和云同步。请按自己的需要检查这些设置。

录像、缓存、训练目录、报告、截图、导出视频、日志与崩溃转储可能含有双方昵称、SteamID、操作序列、本机路径或设备信息。提交问题时优先提供复现步骤和经脱敏的错误片段，遮盖账户、浏览器会话链接与个人目录，勿直接公开完整游戏目录、训练目录或诊断归档。

本清单用于说明来源和核对范围。具体权利义务以相应版本的许可和服务条款为准。
