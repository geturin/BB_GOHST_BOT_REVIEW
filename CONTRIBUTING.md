# 参与开发

## 本机验证

使用 Python 3.10+，建议从仓库根目录运行，开发与游戏安装目录分开。Linux 上完整测试环境还要有 g++、FFmpeg、ffprobe、可用的中文字体和 PATH 中的 `chromium`。同时安装 PyTorch 才能运行训练器的小样本测试。

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install "numpy>=1.24,<3" playwright
python -m playwright install chromium
python -B tools/test_workbench.py
python -B -m unittest discover -s tools -v
python -B native/build.py --prepare-only
```

工作台测试使用临时目录和自动生成的合成录像，覆盖旧样本包读取、训练请求、回合切换、评分、界面、视频回执与恢复等。未装可选依赖时部分用例会跳过。直接在工作目录中运行旧测试可能找不到 `sample.dat`，请使用上面的入口。

如需运行涉及上游源码的测试，在仓库外准备**独立检出目录**。使用以下 Git Bash 或 Linux 命令。路径示例假定当前目录是本项目根目录。

```sh
git clone --no-checkout https://github.com/HaiKamDesu/BBCF-Improvement-Mod.git ../im-review-dev
git -C ../im-review-dev -c core.autocrlf=false checkout --detach 87439d1f3c7418bec0d3144990fe8acded3347e1
git -C ../im-review-dev apply --check "$PWD/native/ReFrame-v9.0.1.patch"
git -C ../im-review-dev apply "$PWD/native/ReFrame-v9.0.1.patch"
python -B tools/test_workbench.py --mod ../im-review-dev
python -B AutoReview/tests/verify_timeline.py ../im-review-dev
python -B AutoReview/tests/test_tick.py ../im-review-dev
```

模拟测试无法验证真实游戏的驱动、时序或角色行为。报告实机问题时请注明 Steam build、安装模式、Windows 版本、是否开启抗压搜索和录制范围、可重复的最短步骤。可以附已脱敏日志末尾的错误。公开 issue 请勿上传含个人身份和游戏数据的文件。

## 编辑边界

- `studio.html` 和 `timeline.html` 都是模板。变更时间轴后，用 `python AutoReview/demo.py new-demo.html` 生成新文件，核对演示，再替换 `AutoReview/demo.html`。`python tools/preview.py` 可生成单文件预览，目标必须尚不存在。
- 游戏端变更基于固定的上游提交。生成补丁时包含新增源码文件，排除构建输出和个人配置。同步更新 `native/build.py` 中的补丁 SHA-256 以及受影响的资源清单。重新执行 `--prepare-only`。
- 提交前检查 `git diff --cached --check` 和文件清单。不要提交录像、下载缓存、模型、日志、会话令牌、成片、游戏文件或 SDK。说明第三方代码来源和授权。
- 向 IM MOD 上游贡献时，请以维护者接受的功能边界拆分改动。可按时间轴、快照评估、训练选择、导出协议等分别验证。
