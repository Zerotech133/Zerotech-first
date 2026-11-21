# L2 · 技能清单层（能力清单，机器可读）

> 真源：`CAPABILITIES.json`（schema=seat_capabilities/v1），12 项能力，字段 name/what/how/boundary/status。
> 本层是「能力包」的可执行核心——每条能力都带边界（boundary），防止 Agent 学会动作却越界。

## 守成层（必须稳，30 天内内化）
| 能力 | what（摘要） | status |
|---|---|---|
| video-source-intake | 视频源接入，落原始档 | pending_wiring |
| four-way-routing | 一源四用分流，四件独立 | manual |
| asr-transcript-governance | 转写治理，finding 带 captured_at | pending_wiring |
| quality-gate-entry | 质检 + 签字闸入列 | manual |
| brief-summary | 转写成文 + 情报卡摘要 | ready |
| inbox-ack-discipline | 清箱 ACK，received≠ack≠decided | ready |

## 开拓层（60~90 天，跟岗后小步上手）
| 能力 | what（摘要） | status |
|---|---|---|
| timeout-escalation | 24h 超时升级推 A0 | manual |
| source-grading | 官方号=C2 子集，博主噪声照收 | ready |
| flow-to-madai | 情绪产品 → 马岱 | manual |
| flow-to-analyst | 归因弹药 → 马谡 | manual |
| flow-to-zhaoyun | 风控哨兵 → 赵云 | manual |
| flow-to-factor1 | 情绪因子 → 蒋琬 | manual |

## 能力状态口径（学会能力前先学会这套口径）
- `ready` = 本地/在册可验，能立刻上手；
- `pending_wiring` = 工具在远端产线，本地不可验，经 bridge 派单执行，不冒充 ready；
- `manual` = 机制在册但本席接入待测，需产线实测或人签后转 ready。

## 增量规则
新增能力只往 CAPABILITIES.json 追加一条（含 boundary + status），跑 `capability_pack.py verify` 验真；
不重写整包、不改五层骨架——这是「方便未来 Agent 输入和增加」的落点。
