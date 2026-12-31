# 本地构建复盘版 dinput8.dll

BBCF 是 32 位程序。即使 Windows 和 Python 都是 64 位，也要生成 **Win32 / x86** DLL。构建不需要游戏、Steam 账号、录像或显卡。脚本不会启动游戏、运行生成的更新程序或安装 MOD。

构建固定使用 [BBCF Improvement Mod v9.0.1](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1) 和 [Microsoft Detours v4.0.1](https://github.com/microsoft/Detours/tree/e4bfd6b03e50de46b47abfbd1e46b384f0c5f833)。本目录包含复盘补丁、Detours 适配源文件与构建入口。第三方依赖各有许可条款，再分发时请保留相应许可和版权声明。

## 先检查源码

使用 Python 3.10 或更新版本和近期的 Git for Windows。在仓库根目录运行以下命令。尽量选短路径，例如 `C:\src\reframe`。

```bat
py -3 native\build.py --prepare-only
```

默认通过 GitHub 取固定提交的目录树和编译所需文件。脚本校验补丁 SHA-256，在临时副本执行 `git apply --index --check` 并应用补丁，再核对项目中的 316 个编译单元与 14 项静态资源。成功时输出下列提示。

```text
Checked upstream, patch, 316 compilation units and 14 static resources.
Checked Microsoft Detours v4.0.1, MIT notice and Win32 adapter.
```

此步骤无需 Visual Studio 或 pefile，结束后自动清理临时副本，不会生成 DLL。正式构建会重做检查，可直接执行下一节。已有包含上述提交及所需文件的本地 Git 仓库时，检查和构建均可追加 `--upstream "D:\src\BBCF-Improvement-Mod" --detours "D:\src\Detours"`。两个选项只读取已提交的对象，外部工作区的本地修改不会参与编译。解压的上游 ZIP 缺少 Git 对象，不能用于这些选项。

## Windows 构建

1. 在 Visual Studio 2022 或 Build Tools 2022 中安装“使用 C++ 的桌面开发”，包括 MSVC v143 x86/x64 工具、对应的 C++ ATL、Windows 10 或 11 SDK。推荐 MSVC 19.44。
2. 打开 **x86 Native Tools Command Prompt for VS 2022**，进入本仓库根目录。运行以下命令。

```bat
py -3 -m pip install pefile==2024.8.26
py -3 native\build.py -j 4
```

脚本从上游源码编译辅助更新程序，生成资源段，再用 `compile.rsp`、`link.rsp` 中的配置构建主 DLL。它只从上游工程读取编译列表，不执行上游安装步骤。成功后会显示 DLL 路径与 SHA-256。

| 默认输出 | 用途 |
| --- | --- |
| `native\out\dinput8.dll` | 复盘工作台所需的 Win32 模块 |
| `native\out\resources.json` | 两个上游提交，以及补丁、适配文件、DLL 和全部 15 项嵌入资源的 SHA-256 |
| `native\out\dinput8.pdb` | 本地调试符号，可能含构建路径，请勿上传 |

如工作台根目录尚无 DLL，可在同一命令提示符运行以下命令。已有文件时请先自行备份。

```bat
copy /-Y native\out\dinput8.dll .\dinput8.dll
```

DLL 应位于本仓库根目录，与 `AutoReview` 文件夹同级。**不要把构建输出指向 Steam 游戏目录**。工作台后续安装步骤见[项目首页](../README.md)。

- 可用 `--output "D:\build\reframe"` 修改输出目录。重复构建会替换该目录下的同名输出。内存不足时调低并发，例如 `-j 2`。
- 找不到 `cl.exe`、`link.exe`、`rc.exe` 或对象架构不匹配时，检查是否已安装 SDK 并在 x86 工具命令提示符中运行。
- 若补丁或资源散列不匹配，请核对仓库版本与文件完整性。脚本会把补丁的 CRLF 规范化为 LF。
- 旧版第三方静态库可能缺少调试符号。请以脚本退出状态及最终 DLL 校验结果判断是否成功。

## Detours 适配与单独测试

上游 BB IM 使用 Detours 1.5 的 `DetourFunction` 和 `DetourRemove` 两个接口。构建脚本排除原来的 `depends/detour` 目录，通过 `/NODEFAULTLIB:detours.lib` 忽略上游源码的旧链接指令。它从微软指定提交读取 `src/detours.h`、`detours.cpp`、`disasm.cpp`、`modules.cpp`，与本目录的 [适配层](detours-compat/adapter.cpp) 一起编译。加上这四个编译单元，主 DLL 共编译 320 个单元。独立校验覆盖适配层的摘要、[MIT 许可原文](Detours-LICENSE.md) 和链接映射中的关键符号来源。

适配层保留了旧接口的参数、调用约定与返回方式，用 4.0.1 的事务 API 安装或移除替换。线程协调仍由调用方负责。如果存在并发事务，安装可能失败。不同版本对函数开头指令的处理也可能有差异。

如需运行独立的 32 位算术测试，在正式构建时追加 `--build-smoke`。例如在 Windows 命令提示符运行以下命令。

```bat
py -3 native\build.py --build-smoke
native\out\detours-smoke.exe
```

测试程序与 DLL 使用同一批 Detours 和适配层目标文件。它检查无效参数和连续 16 轮安装、调用原函数、调用替换函数及移除后的结果。成功会显示 `PASS`，退出码为 0。该程序不加载游戏、Steam 或复盘 DLL，无法覆盖真实游戏的线程协调和图形路径。

## Linux 交叉构建

此入口用于已有合法工具链的环境。主工程包含 MSVC 特有的 x86 裸函数与内联汇编，使用 Wine 运行 MSVC。辅助更新程序使用 Clang 和 LLD。请自行准备好以下工具。

- 可运行 Hostx64/x86 编译器的 Wine 环境，含其所需的辅助 DLL 和 PDB 工具。默认启动命令为 `wine64`，可用 `WINE` 指定启动程序路径。
- PATH 中的 `clang`、`lld-link` 和 `llvm-rc`，已使用 LLVM 19 验证。
- xwin 格式的 Win32 SDK 目录，包含 `crt/include`、`crt/lib/x86`、`sdk/include/{ucrt,shared,um,winrt}` 和 `sdk/lib/{ucrt,um}/x86`。

```sh
python3 -m pip install pefile==2024.8.26
export MSCL="$HOME/msvc/Hostx64/x86/cl.exe"
export MSLINK="$HOME/msvc/Hostx64/x86/link.exe"
python3 native/build.py --cross "$HOME/xwin" -j 4
```

## 校验范围

脚本检查 PE 架构、唯一导出 `DirectInput8Create`、复盘协议标识和逐项 RCDATA 内容。资源包括 6 个训练与评估脚本、2 个 INI、4 张标志图、本地化表、特效配色映射和本地编译的辅助更新程序。为避免捆绑额外素材，省略音乐、封面、游戏背景和舞台图、调色板参考图与缩略图等，可选图像预览和配色导出可能受限。

编译时间、工具链和调试信息会影响产物哈希。可设置 `SOURCE_DATE_EPOCH` 指定构建标识使用的 UTC 时间，不能保证不同环境逐字节一致。静态检查通过后，仍需在 Windows 实机上验证加载、接管和视频导出。
