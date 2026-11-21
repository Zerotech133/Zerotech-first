# L1 · 工具与接口层（输入/输出管道）

> 纪律：远端产线工具本地**不可自动 verify**，状态如实标 pending_wiring——不伪造 ready（防纸面能力）。

## 产线面（远端，经 bridge 派单执行）
| 工具/链 | 位置 | 用途 | 本地可验 |
|---|---|---|---|
| inbox_watch 采集链 | 远端02 (10.8.0.2) | 视频号/抖音源接入 → 原始档 | 否 · pending_wiring |
| rapidocr 补图文号 | 远端04 (10.8.0.4) GPU | 图像文字补全 | 否 · pending_wiring |
| ASR 转写 + 返回码修复 | 远端04 GPU | 转写稿生成与错误码修复 | 否 · pending_wiring |

## 落库面（一源四用）
- 根目录：`agent_platform/data/video_intel/`（建包时建占位说明；实际件由产线写入）。
- 四类件独立：原始档 / 转写稿 / 结构化件 / 情报卡。
- 转写稿即 finding，必带 `captured_at`；情报卡必带来源时间码与文件定位。

## 接口面
- **派单接单**：bridge_inbox/inbox/*.json，kind=task_request，target=VID1；回执 kind=task_result / task_error。
- **签字闸**：sign_gate_cli submit → A0 adopt → 凭 approval_id 过闸（L2 动作必需）。
- **四流向下游**：MADAI1（情绪产品）/ ANALYST1（归因弹药）/ ZHAOYUN（风控哨兵）/ FACTOR1（情绪因子）——经 bridge 直论派发，产物回投消费方。

## 工具状态说明（给自检器）
本地 ready 的能力仅 2 项（brief-summary / inbox-ack-discipline / source-grading 中可验部分）；
其余标 pending_wiring 或 manual，表示**接入待测**，不是能力不存在。自检只验 ready 项的脚本引用，不误报远端项为纸面能力。
