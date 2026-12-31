# 第三方组件、许可与数据边界

适用于 RE:FRAME v0.1.1。此版本发布 Windows 便携包、源码、构建脚本与离线预览。项目由社区独立开发，未获游戏发行商、Steam、BB IM 作者或录像库背书。使用游戏端功能需要自己安装 Steam 版 BBCF。本包不含游戏、存档、玩家录像、模型或训练集。

## 获取对应源码

- [RE:FRAME v0.1.1 源码](https://github.com/geturin/BB_GOHST_BOT_REVIEW/archive/refs/tags/v0.1.1.zip)含工作台、安装器、游戏端补丁、Detours 适配层、[本地编译脚本](https://github.com/geturin/BB_GOHST_BOT_REVIEW/blob/v0.1.1/native/README.md)和[打包说明](https://github.com/geturin/BB_GOHST_BOT_REVIEW/blob/v0.1.1/packaging/README.md)。
- [同版源文件目录](https://github.com/geturin/BB_GOHST_BOT_REVIEW/tree/downloads/v0.1.1/sources)提供上游源码基线、Detours、视频工具及相关组件的源码归档。下载这些文件无需购买、注册或安装游戏。组件来源和 Windows 软件开发工具要求见下文。代码与二进制同版提供。
- [游戏端第三方声明与许可证](https://github.com/geturin/BB_GOHST_BOT_REVIEW/blob/v0.1.1/packaging/notices/NATIVE-NOTICES.md)也在 Windows 包的 `licenses/native/` 下。版本、补丁与 DLL 摘要见 `licenses/native-build.json`。

## 源码与补丁

- [BBCF Improvement Mod](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1) 的固定基线为 `v9.0.1`，提交 `87439d1f3c7418bec0d3144990fe8acded3347e1`。上游附有 [GNU GPL 第 3 版](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/LICENSE)。补丁改动了录像评估、回放控制、工作台启动及训练等逻辑。项目自身许可见仓库根目录的 [LICENSE](https://github.com/geturin/BB_GOHST_BOT_REVIEW/blob/v0.1.1/LICENSE)。请保留上游版权、修改说明与许可证。
- [上游发布脚本](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/v9.0.1/tools/package_release.ps1#L60-L66)将 DLL、更新器与说明放进 ZIP。其 [Detours 头文件](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/v9.0.1/depends/detour/detours.h#L6-L15) 标明 1.5 Build 46。未在该目录或发行说明中查到这份旧静态库单独的再分发许可。不能据此判断作者另有或没有授权。
- 本版排除旧 `depends/detour` 目录和 `detours.lib`，编译微软 [Detours 4.0.1](https://github.com/microsoft/Detours/tree/e4bfd6b03e50de46b47abfbd1e46b384f0c5f833) 源码，使用[对应 MIT 许可](https://github.com/microsoft/Detours/blob/e4bfd6b03e50de46b47abfbd1e46b384f0c5f833/LICENSE.md)。保留原界面标识和字体的用途与说明。没有嵌入游戏音乐。复盘组件与上游普通安装版用途和文件内容不同。
- 游戏由相应权利人所有。请通过 [Steam 上的 BlazBlue Centralfiction](https://store.steampowered.com/app/586140/) 获取自己的副本。勿把 `BBCF.exe`、`steam_api.dll`、`data/`、存档或独立游戏目录打进项目包。

## 工作台依赖

Windows x64 包带有以下独立运行组件。仅调整了嵌入式 Python 的 python312._pth 搜索路径，使其从软件包自身加载 NumPy 与工作台。解释器和官方 wheel 的代码未经修改。

| 组件 | 用途与获取方式 | 许可和来源 |
| --- | --- | --- |
| CPython 3.12.10 | 本地工作台。可从 [Python 官网](https://www.python.org/downloads/windows/) 获取常规安装版，或查阅 [3.12.10 发布页](https://www.python.org/downloads/release/python-31210/) | [CPython 源码及许可](https://github.com/python/cpython/blob/v3.12.10/LICENSE)。Windows 包中的 `LICENSE.txt` 另含 Microsoft 可再发行组件的附加条件。 |
| NumPy 1.26.4 | 读取与处理录像数据。[PyPI 官方发行页](https://pypi.org/project/numpy/1.26.4/#files)列出各版本文件 | [NumPy 许可](https://github.com/numpy/numpy/blob/v1.26.4/LICENSE.txt)为 BSD-3-Clause。Windows wheel 的 `numpy-1.26.4.dist-info/LICENSE.txt` 还列出 OpenBLAS、LAPACK、GCC 运行库与 libquadmath 等组件。 |
| FFmpeg、ffprobe 9.1 | 对比视频合成与校验。使用 [FFmpeg](https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz)、x264、FreeType、HarfBuzz 与 zlib 源码交叉编译。 | 两个独立程序以 GPLv2 或后续版本提供。见包内 `licenses/media/`、[对应源码与构建脚本](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.1.1/sources/Media-Source-v0.1.1.zip)。 |

Windows 包中 CPython 完整许可在 `AutoReview/runtime/python/LICENSE.txt`，NumPy wheel 及其附带库的声明在 `AutoReview/runtime/python/Lib/site-packages/numpy-1.26.4.dist-info/LICENSE.txt`。OpenBLAS 为独立的可替换动态库。其文件名及编译器版本标识对应 [OpenBLAS c2f4bdbb](https://github.com/OpenMathLib/OpenBLAS/tree/c2f4bdbbb43a1d20a7342f40122e18e573ce436a) 和 [GCC 10.3.0](https://gcc.gnu.org/pub/gcc/releases/gcc-10.3.0/gcc-10.3.0.tar.xz)。源码目录另提供这些版本的 OpenBLAS 及包括 libquadmath、libgfortran 和 libgcc 的运行库源文件。GCC 运行库例外、libquadmath 的 LGPL 条款均按原项目说明保留。可根据各组件许可证修改、重建和替换相应组件。

视频工具面向 BMP、PNG 及 H.264 / MP4，启用软件视频编码、字幕及本地文件和管道输入输出。未开启联网、音频编解码、摄像头或 GPU 视频编码。GPU 训练通过单独的训练进程完成。

<details>
<summary>开发时核对的原始安装文件及 SHA-256</summary>

这些摘要对应下载的原始压缩包，不能用于校验解压后的程序或其他版本。文件名和版本一致才可比较。若供应方移除旧文件，请改用受支持版本并从供应方重新获取校验信息。

| 原始文件 | SHA-256 |
| --- | --- |
| [python-3.12.10-embed-amd64.zip](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip) | `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3` |
| [numpy-1.26.4-cp312-cp312-win_amd64.whl](https://files.pythonhosted.org/packages/16/2e/86f24451c2d530c88daf997cb8d6ac622c1d40d19f5a031ed68a4b73a374/numpy-1.26.4-cp312-cp312-win_amd64.whl) | `08beddf13648eb95f8d867350f6a018a4be2e5ad54c8d8caed89ebca558b2818` |

工作台使用上述两个官方发行文件。可用 PowerShell 的 `Get-FileHash -Algorithm SHA256 -LiteralPath .\文件名` 计算摘要。另见 [Python 签名材料](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.sigstore) 和 [PyPI 文件元数据](https://pypi.org/pypi/numpy/1.26.4/json)。

</details>

## 训练依赖

本机训练与工作台使用独立环境。补丁中训练器的下载路径涉及 [Python 3.11.9](https://www.python.org/downloads/release/python-3119/)、[PyPA 的 get-pip.py](https://bootstrap.pypa.io/get-pip.py)、NumPy 以及 [PyTorch 官方安装源](https://pytorch.org/get-started/previous-versions/)。CPU 和 CUDA 12.4 分支使用 PyTorch 2.6.0，CUDA 12.8 分支使用 2.8.0。按实际选项安装即可，查看预览无需训练环境。相关组件的许可分别见 [pip](https://github.com/pypa/pip/blob/main/LICENSE.txt)、[PyTorch](https://github.com/pytorch/pytorch/blob/v2.8.0/LICENSE) 与 [NVIDIA CUDA](https://docs.nvidia.com/cuda/eula/index.html)。安装时还会获取所选包的依赖，具体版本和通知以本机安装的包为准。

## 本地构建与再次分发

再次分发时请保留适用许可、原有版权和显著修改说明，按 [GPLv3 第 5、6 节](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/LICENSE#L208-L315) 提供对应源码和构建入口。Windows 工具链、SDK、商标及游戏受各自的条款约束。公开包没有重打包 SDK、调试符号或 Steam 运行库。

## 联网与个人数据

工作台界面通过本机回环地址与本机进程通信。在线检索与下载由 `online_db.py` 向 [BlazQueue 录像库](https://replays.blazqueue.com/) 的 `/api/v2/` 发送 HTTPS GET 请求。请求可包含所查询的玩家名、SteamID、角色、对手、筛选条件和待下载录像的文件标识。该客户端没有上传本地录像的接口。服务方仍可看到访问 IP 和请求参数。请遵守服务方的访问限制以及选手的训练许可选择。公开浏览权限不等于获准转发录像、模型或选手资料。

安装依赖会访问对应软件源。Steam、游戏、上游 MOD 以及本机已有的其他插件各有网络功能与设置。独立运行目录仍可能共用 Steam 账户和云同步。请按自己的需要检查这些设置。

录像、缓存、训练目录、报告、截图、导出视频、日志与崩溃转储可能含有双方昵称、SteamID、操作序列、本机路径或设备信息。提交问题时优先提供复现步骤和经脱敏的错误片段，遮盖账户、浏览器会话链接与个人目录，勿直接公开完整游戏目录、训练目录或诊断归档。

本清单用于说明来源和核对范围。具体权利义务以相应版本的许可和服务条款为准。
