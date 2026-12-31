# ReFrame 游戏端组件与第三方声明

适用于 ReFrame 的 Windows x86 `dinput8.dll` 和其中嵌入的辅助程序。具体版本见随包版本记录。以下说明仅涉及游戏端组件，工作台与视频工具的依赖请另查发布说明。

## 源码、修改与许可

本组件是 [BBCF Improvement Mod v9.0.1](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1) 的独立修改版，上游提交为 `87439d1f3c7418bec0d3144990fe8acded3347e1`。感谢 HaiKamDesu、libreofficecalc、kovidomi 及[上游列出的贡献者](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/README.md#credits)。各自的贡献及原有版权声明予以保留。

ReFrame 项目于 2026 年 12 月 31 日修改了回放控制、游戏启动、训练入口、分支评估和视频采集等逻辑，采用从源码编译的 Microsoft Detours 4.0.1 及独立适配层，调整了嵌入资源清单。发行组件按上游 [GNU GPL 第 3 版](licenses/BBCF-IM-GPL-3.0.txt) 提供，法律许可范围内不附带任何担保。第三方组件另保留各自的许可与声明。

请从 [ReFrame 发布页](https://github.com/geturin/BB_GOHST_BOT_REVIEW/releases) 获取与本二进制相同版本的对应源码及构建说明。源码中的 `native/` 目录包含固定基线的补丁、适配代码、资源清单与构建脚本。复现构建请使用该版本的固定提交和构建文件，保留本文件与同级的 `licenses/` 目录。

## 代码组件

| 组件 | 来源及用途 | 随附许可 |
| --- | --- | --- |
| Microsoft Detours 4.0.1 | [Microsoft 源码](https://github.com/microsoft/Detours/tree/e4bfd6b03e50de46b47abfbd1e46b384f0c5f833)，用于本地游戏进程内的函数调用适配。上游旧版 `depends/detour/detours.lib` 不参与此构建 | [MIT](licenses/Detours-MIT.md) |
| Dear ImGui 1.92.9b | [上游随附的界面实现](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1/depends/imgui)，Omar Cornut 及贡献者 | [MIT](licenses/Dear-ImGui-MIT.txt) |
| stb | Sean Barrett 及贡献者。含 stb_image 2.28、stb_vorbis 1.22，以及 ImGui 随附的 stb_rect_pack 1.01、stb_textedit 1.14、stb_truetype 1.26 变体 | [MIT 选项](licenses/stb-MIT.txt) |
| miniaudio 0.11.25 | [上游随附的音频实现](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1/depends/miniaudio)，David Reid | [MIT No Attribution 选项](licenses/miniaudio-MIT-0.txt) |
| miniz 3.0.0 | [上游随附的压缩实现](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1/depends/miniz)，含 Martin Raiber 的 ZIP 实现部分 | [MIT](licenses/miniz-MIT.txt) |

本组件面向 Microsoft Windows 构建，使用 Microsoft 编译器运行库和 Windows、DirectX、Steam 接口。Microsoft、Windows、DirectX 与 Steam 等名称和标识归各自权利人所有。游戏与 Steam 运行环境由用户另行取得。本组件不授予游戏、SDK、Steam 服务或相关商标的使用许可。

## 字体

字体来源可见上游的 [fonts.cpp](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/src/Overlay/fonts.cpp) 与 [imgui_draw.cpp](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/depends/imgui/imgui_draw.cpp)。以下字体由上游以压缩形式嵌入界面。

- ProggyTinyTT 和 ProggyClean，Tristan Grimmer，[MIT](licenses/Proggy-Clean-Tiny-MIT.txt)。
- ProggyForever 的精简版，Disco Hello 与 Tristan Grimmer，[MIT](licenses/ProggyForever-MIT.txt)。
- Droid Sans 1.00，数字化字体数据 © 2007 Google Corporation，Ascender Corporation 制作。[字体声明](licenses/Droid-Sans-NOTICE.txt)及 [Apache License 2.0](licenses/Apache-2.0.txt)。
- M+ 1p medium 1.063a，© 2019 M+ FONTS PROJECT。[字体原有许可](licenses/Mplus-1p-medium.txt)。

## 上游资源与标识

本构建保留了 BB IM 的部分原有资源。其来源是上述 GPLv3 仓库的 [resource 目录](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1/resource)、[资源清单](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/resource/resource.rc)与 [tools 目录](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/tree/87439d1f3c7418bec0d3144990fe8acded3347e1/tools)。具体用途如下。

- `Logo_Oceanya.png`、`Logo_Laboratories.png` 与 `Logo_O_Centered.png` 用于原 BB IM 菜单标题及背景标记。`BBCFIM.ico` 是上游辅助程序图标。
- `ReplayDb_Logo.png` 标识录像库窗口。[上游 Branding.cpp](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/src/Overlay/Branding.cpp#L34-L48) 将其来源注明为录像服务网站的 `frontend/web/logo.png`。
- `Localization.csv`、`settings.ini`、`palettes.ini` 与 `effect_palette_map.bin` 用于本地化、默认配置及特效调色映射。六个 `replayai_*.py` 脚本用于训练、路线与连段适用范围分析以及评分。内嵌的 `BBCFIMUpdater.exe` 由对应版本源码构建。

上述标识仅用于保留上游界面中的原有功能与来源识别。ReFrame 不以其作为自身品牌，不主张拥有相关商标或取得独立的商标授权。项目与 Arc System Works、游戏发行商、Valve、Microsoft、BB IM 维护者或录像服务运营方均无官方隶属或背书关系。

请只在自己合法持有的正式游戏中进行离线复盘。请遵循[上游使用说明](https://github.com/HaiKamDesu/BBCF-Improvement-Mod/blob/87439d1f3c7418bec0d3144990fe8acded3347e1/README.md#legal)，避免任何损害在线比赛公平性、解锁未购买内容或其他滥用行为。
