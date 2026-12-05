# start_jev_feed.ps1 状态标注（2026-12-05）

**不可清理**：虽在当前 Windows 计划任务中无注册任务直接引用，但存在两处代码级硬依赖：
- `tools/jev_night_preflight.py:150` — 启动器存在性强校验，缺失即报「缺 wrapper」；
- `tools/test_jev_night_preflight_wrapper.py:13,36,40,55` — 单测覆盖该路径。

故文件原地保留，任何清理/归档动作须先同步改 preflight 与单测（归 JEV 线，非本席）。
