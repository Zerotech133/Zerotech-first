# 公开数据采集归属台账（三段归口裁定配套）

> 制度依据：org.json 军情司章程「公开数据三段归口」（A0 2026-11-19 裁定，commit 46c312cae）
> 流水线：马良（OSINT1）汇集 → 马超（INTEL0）JEV 判读 → 马谡（ANALYST1）整体判断/对外输出
> 台账纪律：**任务物理不动、归属先改、迁移按工单逐条走**；本表为归属真源，迁移完成一项勾一项。

## 一、已在马良名下（无需迁移，确认归属）

| 任务/线 | 计划任务载体 | 职能 | 状态 |
|---|---|---|---|
| aknews 五段采集 | CR-20261117/18-01（06:00/06:10/06:45/flash30min/07:05） | 新闻三源+判读日更 | 在跑 |
| JevFeed 补采轮 | JevFeed-Daily（21:00） | 晚间补采+cap 告警 | 停（推送令） |
| JEV 质量守门 | JevCoverageDaily / JevDriftDaily | 覆盖率/漂移 | 停（推送令连带） |
| 社交采集 | JEVSocialDaily | 股吧/雪球社交面 | 停（推送令连带）※含采集职能，恢复待裁 |
| 雪球线 | XqTimelineDaily / XueqiuDailyReport / Pulse-NewsHandoff | 雪球时间线/日报 | 在跑 |
| 国家线 | GuojiaDaily | 国家级媒体对账 | 停闸（推送令连带）※同上 |
| 新闻日报 | DailyReport（03:00 --push） | 日报渲染+推送 | 停（推送令） |

## 二、本裁定新划入马良名下（归属即改，物理待迁移）

| # | 任务/线 | 现物理位置 | 原归属板块 | 职能 | 迁移状态 |
|---|---|---|---|---|---|
| 1 | 缠论学习采集 | quant_backtest/chanlun_learn_task.ps1（ChanlunLearnDaily） | 量化 | K 线学习数据自采 | ☐ 待工单 |
| 2 | 策略池日更 | quant_backtest/pool_daily.py（PoolDailyPipeline/StrategyDaily） | 量化 | 选股池数据 | ☐ 待工单 |
| 3 | 港股线 | tools/hk_r1_daily.py（HK_R1_Daily） | 独立 | 港股日度数据 | ☐ 待工单 |
| 4 | 策展刷新 | CuratedDailyRefresh | 知识库 | 精选内容维护 | ☐ 待工单 |

**迁移工单模板**：迁移 = 任务 Action 指向马良板块管理入口 + 台账勾选 + 首轮运行核验；不搬代码目录（代码留原处，避免 import 断链——判例：物理隔离优于物理搬迁）。

## 三、留在板块外（明确不属本裁定）

- 盯盘快照（HuangzhongDaily/houfeng 系）——盯盘引擎内部数据面，非公开数据汇集
- 晨报（DailyBrief0745，zerobound-kg）——内部产出汇总，非采集
- 备份/日志轮转等运维类——运维板块

## 四、下游判读与输出（归属不变，确认流水线）

| 段 | 席位 | 职能 | 红线 |
|---|---|---|---|
| 判读 | INTEL0 马超 | 汇集数据统一进 JEV 判读（口径/复核队列不变） | 推送停等统一规划 |
| 输出 | ANALYST1 马谡 | 整体判断、对外输出口 | 只裁证据支持什么/as_of/判据链/单源不立论/出策不执行；**外发本身走 L2（闸 LOCKED）** |
