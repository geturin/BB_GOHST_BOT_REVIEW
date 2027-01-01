# 打包 Windows 发行版

玩家可直接[下载 Windows 完整包](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.2.2/ReFrame-v0.2.2-Windows-x64.zip)。本页给维护者使用。

## 构建输入

- 在仓库根目录按 [native/README.md](../native/README.md) 从两个固定上游提交构建游戏端组件。默认读取 `native/out/dinput8.dll` 和 `native/out/resources.json`。如需检查 BB IM 基线，可使用[源文件目录](https://github.com/geturin/BB_GOHST_BOT_REVIEW/tree/downloads/v0.2.2/sources)的 `BBCF-IM-Base-v9.0.1.zip`。它保存了补丁适用的上游项目源码和编译资源，不附 Windows、DirectX 或 Steam SDK、旧 Detours 库、游戏及音乐。构建脚本默认直接读取固定提交，校验补丁、资源和新 Detours 适配层。
- [下载 CPython 3.12.10 嵌入包和 NumPy 1.26.4 官方 wheel](../THIRD_PARTY.md#工作台依赖)，保留原始压缩文件。打包脚本会验证两者的 SHA-256。
- 从[媒体源码包](https://github.com/geturin/BB_GOHST_BOT_REVIEW/raw/refs/heads/downloads/v0.2.2/sources/Media-Source-v0.2.2.zip)的 `README.txt` 和 `build.sh` 开始，按说明生成 FFmpeg、ffprobe 及其许可证。`--media` 指向含 `bin/ffmpeg.exe`、`bin/ffprobe.exe` 和 `licenses/` 的目录。仅在与该发行版一致的原始文件上生成发行包。
- 本目录的 `notices` 是游戏端组件的第三方声明。根目录 `THIRD_PARTY.md` 说明工作台和其他组件的来源。发行版中的 `licenses/native-build.json` 标识编译用的上游、补丁、Detours、适配层和资源摘要。

## 生成玩家 ZIP

示例假设上述输入放在 `inputs` 中。Python 3.10+，命令行参数可改为实际路径。

```bat
py -3 tools\package_windows.py --media inputs\media --python-zip inputs\python-3.12.10-embed-amd64.zip --numpy-wheel inputs\numpy-1.26.4-cp312-cp312-win_amd64.whl
```

默认输出 `dist/ReFrame-v0.2.2-Windows-x64.zip`，保留已有文件，可用 `--output` 指定新文件。工具只读取明确列出的工作台文件和本次编译产物，保留嵌入包及 wheel 的许可，创建独立的 Python 搜索路径，复读 ZIP 内容并校验。`启动复盘.cmd` 由 `Start.cmd` 生成。

在同一命令末尾追加 `--patch-from inputs/ReFrame-v0.1.1-Windows-x64.zip inputs/ReFrame-v0.2.0-Windows-x64.zip inputs/ReFrame-v0.2.1-Windows-x64.zip` 即可生成通用补丁。脚本核对旧包 SHA-256，打入完整工作台模块及三套差异的并集，验证覆盖后所有新发行文件与完整包一致。保留不再引用的旧脚本和用户数据。

## 验证

1. 将 ZIP 完整解压到含空格和中文的空目录，按 `SHA256SUMS.txt` 检查文件。用根目录入口打开工作台并正常关闭。应无需依赖系统 Python 或全局 FFmpeg。
2. 检查游戏目录选择、已有 MOD 共存、旧模型识别和报告读取。对已有数据使用备份或测试副本。
3. 检查两路时长不等的 BMP 序列，确认并排 MP4 帧数、60 fps、中文标签和临时文件清理。
4. 发行前另在授权的真实 Steam 游戏上试跑。模拟测试无法覆盖游戏进程时序、显卡与各 MOD 组合。请在发行说明中列明验证范围。
