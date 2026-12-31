# RE:FRAME 项目导航

接到“剪一段已完成复盘的操作演示”时，先读 [docs/VIDEO_AGENT.md](docs/VIDEO_AGENT.md)。这是剪辑任务，默认直接读取用户指定的本地报告。无需在游戏内重跑录像。不要改动报告、游戏、模型或安装状态。

1. 确认用户的 `AutoReview/reviews/review-*/` 与点位。`tools/capture_review.py` 生成匿名化截图和 `manifest.json`。操作界面截图是预览，实际结果来自本地报告。
2. 按清单核对 `source`、`point`、`frame`、`video` 和 `video_verified`。同一素材目录可能同时保留长短两版。不要把另一点位的预设试招说成这一点的 Ghost 决策。
3. `tools/rough_cut.py` 可生成无声粗剪，用于安排剪辑节奏。原素材、临时文件和成片保存在本地。提交代码时排除个人数据。

修改项目时请查阅 [CONTRIBUTING.md](CONTRIBUTING.md)。
