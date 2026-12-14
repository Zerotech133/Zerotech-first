# 当前状态（单一真源）

> **只改这个文件，不新建同类文件。**
> 每份新文档必须在这里登记一行，否则不算数。
> 超过 200 行就该拆成子卡。
>
> 最后更新：2026-12-15 · 更新人：DSH-Lead（12-14 正式日批后：已记录 official 16/30、验收合格 VALID 11/30 双口径分列；补 12-14 回执行；前一版 2026-12-14）

---

## 一 里程碑进度（方案 `老田的AI助手整体研发方案与研发计划_2026-10-18.md`）

| 里程碑 | 目标 | 状态 | 依据 |
|---|---|---|---|
| **M0** 架构冻结 | 新旧映射；每模块有归属 | 🟡 **文档已交；R1/R2 门禁已落地（2026-11-29 CMP-49），验收记「有条件的通过」** | `C:\项目\ARCH_MAP.md`：29/29 模块映射；四控制面全「部分」；无授权下单入口**未发现**；**R1 本机装真实下单 SDK / R2 `/brokers/live` 是唯一门禁**。**有条件的通过注记（建议书 2026-11-18 §四）**：M0 通过依赖两前提——①无人 import 券商 SDK（机制保证已就位：R1 闸门三件套 = `multiagent-console/work/check_broker_sdk_import.py` + 主仓 pre-commit `r1-guard.sh` + 计划任务 `BrokerSDK-ImportScan-Weekly`，2026-11-29 首扫 47,876 个 .py 0 命中，负样本自测会拦，回执见 deliverables `2026-11-29_R1门禁首扫基线回执_CMP-49.md`）；②LiveBroker 保持 disabled（无机制保证，`live.py:17` 2026-11-29 复核未变，靠 R2 C1 报批纪律兜住，落字草案见 deliverables `2026-11-29_R2_C1_amendment草案_实盘经纪适配器_CMP-49.md` 待老田定落点）。**打破任一条，M0 须重新审计** |
| **M1** 12 个契约 | 统一契约 + 证据底座 | ✅ **12/12**（2026-11-29 CMP-57 回写：ReviewResult 补齐——`multiagent-console/contracts/reviewresult_v1.json` + `_xf_reviewresult` 跨字段校验，契约自检 14 文件 0 错误 0 告警） | atom / ledger（自建，不在 M1 清单）/ evidenceref / watchsignal / researchdecision / traceevent / orderintent / tradeauthorization / fill / positionevent / portfolioaction / **reviewresult（2026-11-29 CMP-57 新增）** |
| **M2** 策略池 | 新增策略不改主链 | 🟡 **最小版** | `data/strategy_pool.json` 4 策略带回测卡；榜单归属 87.6% |
| **M3** 情报接入+盯盘 | 三验收点 | ✅ **3/3** | ①两队列（research/trade 各 20，全 authorization=null）②异动绑证据 ③失真可见 |
| **M4** 投研与授权 | 有效授权才进队列 | 🟡 **机制版就位，闸门等数据** | 三件套 11-20~11-23 落地（`multiagent-console/work/` 签发器/撮合/复盘 + verify_chain 21/21）；闸门 MIN_CONFIDENCE=0.35 为 11-20 拍板的刻意锁闸（实测 conf 0.31~0.48，verdict 恒观望），实签 0 张（`data/authorizations/` 空）；11-28 串联演练 rc=0（`data/rehearsal/drill_20261128_m4_chain.md`，产线零写入）+ 每日授权回执上线（`data/authorization_receipts.jsonl`，并入 DailyRun 第 9 步）；三条验收证据路径见 CMP-45 报告；**12-30 校准窗口按数据拍板，期间零调参** |
| **M5** 交易中台 | 路由留痕 | 🟡 **机制版就位，席位绑定已回填（11-29 CMP-50）** | 2026-11-28 CMP-46：风格注册表 v1（`multiagent-console/data/style_registry.json`，做T/波段/长坂阵三槽带规则出处；11-29 CMP-50 三槽 seat_binding 已回填 zhaoyun——CMP-4 老板 11-28 问卷拍板选 A 三槽全绑赵云（interaction ce19b488）、CMP-40/41 已建席收口，只回填绑定字段、规则/证据/version 零改动）；PortfolioAction 契约 + `_xf_portfolioaction`（契约表 8/12→11/12）；路由引擎 `multiagent-console/work/route_orders.py` 四档 + 路由留痕 ledger（闸门=trading_permitted 且授权有效，机制版演练恒 0 条）+ 每日路由回执并入 DailyRun 第 10 步；同授权×3 风格可比演练 rc=0（`multiagent-console/data/rehearsal/drill_20261128_m5_routing.md`，演练非实签、产线队列未动）；零调参、--apply 未实跑、真数据仍等闸门开放（11-30 起每日回执自动累积）；route_orders --self-test 第 1 项断言已按挂账收口更新为「席位绑定非空且合法」（11-29 CMP-52，仅 1 处断言、路由逻辑零改动，自测 12/12 rc=0） |
| **M6** 模拟市场 | 连跑完整周期 | 🟡 **机制版就位（2026-11-29 CMP-52）；口径校准与反事实评估等 12-30 后** | 2026-11-29 CMP-52（已批计划 CMP-4#plan v5，审批卡 2e0a86e9）：虚拟账本 `multiagent-console/data/sim/`（account_state.json 现金+三风格槽组合持仓、每持仓 trace_id 链回授权单；sim_events.jsonl append-only 契约复用；sim_receipts.jsonl 日结回执；初始资金单一声明常量 1,000,000 CNY 仅模拟账本用、变更须再批）；模拟市场日结 `work/sim_market_session.py` 四档，self-test 三态 10/10（空转 0 动作留痕 / 演练全链 / 越权拦截 rc=1）；DailyRun 第 11 步挂载（12 步→13 步，最小侵入、失败不阻塞、非交易日跳过留痕；11-29 周日基线回执在案，11-30 起与 M4/M5 回执同步自动累积）；组合级回放 `work/sim_replay.py` 五维（标的/风格槽/策略/Agent/交易日）+ 逐笔链校验（self-test 12/12，演练账本 8 行全链 ✓）；可比演练 run-20261126-181003-13bc20 ×3 风格槽全链 rc=0（`multiagent-console/data/rehearsal/drill_20261129_m6_sim_market.md` + `data/rehearsal/sim/`，fill/positionevent 契约校验 8/8 零错误、演练非实签、产线 sim 账本零污染）+ 回放样例 `data/rehearsal/replay_20261129_m6_sim_replay.md`；口径 v0 成文声明（paper_match 现行模型原样：区间撮合+整手+模块常量费用档，T+1/涨跌停/滑点/市值重估未建模如实声明，零新交易参数）；verify_chain 13 步 22/22 rc=0 |
| **M7** 报告与蒸馏 | 可从账本重算 | 🟡 **机制版就位（2026-11-29 CMP-57）；周报/月报与真实蒸馏等 12-30 后** | 运营日报 `multiagent-console/work/ops_report.py` 四档（四线账本重算六段：信号/授权/成交/风险/盈亏/异常，每字段带来源账本路径+行号；同输入重跑 body_sha 逐字一致=「报告数据可从事件账本重算」的机械证明，演练对照 body_sha `00aa4ad3ee58c832…` 两次一致；盈亏只引用口径 v0 原样声明）；DailyRun 第 12 步挂载（13→14 步，失败不阻塞、非交易日跳过留痕实测 rc=0，11-30 起自动累积）；蒸馏样本 `work/distill_samples.py` 四档（四类决策点全上下文：为何路由/为何选风格/为何拒绝执行/为何卖出，逐条 trace 链回授权单与原始证据，演练 8 条链校验全过 + verify_chain --fast 复用复测 rc=0）；影子对照门禁成文（五步协议 + 缺影子对照报告的「模型候选注册/生产 Agent 替换」机械拒绝 rc=1；授权矩阵 ENTRY.md 零改动）；演练产物隔离 `data/rehearsal/{reports,distill,reviewresults_*.jsonl}`，产线 reports/distill 本轮零写入 |
| **M8** 生产化 | 模拟充分后 | 🟡 **门禁成文（2026-11-29 CMP-58）；时间锁已解除（2026-11-30 老板改判，CMP-63）；M8 本体未启动，按门禁判定** | 门禁清单见本文末「M8 启动门禁清单」节（(a) M6 连续跑通可判定定义 + (b) §M8 六项前提证据映射 + (c) 口径校准〔改判提前〕与锁门纪律）；机械检查器 `multiagent-console/work/m8_gate_check.py` 四档（只读账本，--run 输出仅落 data/rehearsal/）；当前门禁判定=关（当日 11-30 日结未跑 + 校准未登记，rc=1 属正常判定）；M8 计划起草最早时点 = 11-30 口径校准完成（改判提前，并行校准单承接）且 (a)(b) 全绿之后，仍须另行报批 |

> **M0 注记更新（2026-11-29 01:30，田丰，CMP-51）**：R2 C1 amendment 已按老板 2026-11-28 拍板（问卷 interaction ce19b488 选 A）落字 `C:\项目\ENTRY.md` §二之二 C1 行「典型动作」列——新增「实现或启用任何实盘经纪适配器（live broker adapter）」为 C1 事前报批条目（草案 CMP-49，deliverables 7baf16f）。上表 M0 行内「落字草案…待老田定落点」就此更新为**已定、已落字**；「有条件的通过」两前提不变，打破任一条重新审计。

**下一档见《研发计划对照评审与升级方案_20261118.md》第 4 章**（`docs/plans/研发计划对照评审与升级方案_20261118.md`；2026-11-24 已从会话工作区复制入仓）。

### 30 天累积（P0-1 的解）

```
机制   work/daily_accumulate.py + 计划任务 MultiagentConsole-DailyRun（每天 18:10）
进度   已记录 official 16/30 个交易日（截至 2026-12-14）；验收合格 VALID 11/30（2026-12-15 01:xx 当前验收器口径）
       口径 A（记录级，运行进度）：`data/daily/index.json` 的 days 共 20 天，
               其中 at_regime=official 且 counts_in_verification=True **16 天** = 11-23/24/25/26/27/30、12-01~04、12-07~11、12-14
               注意：这 16 天里验收器判 VALID 11 天（11-25~27、11-30、12-01~04、12-07~09），
               INVALID 5 天（11-23/24、12-10/11/14，核心 A1 情绪量级不过，多为 LLM 零输出）；
               12-14 的 counts_in_verification=True 只表示「已记录」，不代表「已验收合格」
       口径 B（回执级）：authorization_receipts 只有 12 天 —— M4 于 11-28 才上线，
               11-23~26 有 official run 但无授权回执，故明细表只列 12 行
观测   控制台已显示进度条与最近 7 天
告警   连续 2 天失败 → logs/ACCUMULATE_FAILED.flag
冻结   到 2026-12-30，裁决链路不得改动
```

**有授权回执的 official 天明细（12 天；来源 `multiagent-console/data/authorization_receipts.jsonl`，筛 `verdict.at_regime == "official"`）**

| # | 交易日 | verdict | conf | score | would_issue | intents_blocked |
|---|---|---|---|---|---|---|
| 1 | 2026-11-27 | neutral | 0.4746 | -0.116372 | 0 | 227 |
| 2 | 2026-11-30 | neutral | 0.4736 | -0.115741 | 0 | 264 |
| 3 | 2026-12-01 | neutral | 0.4597 | -0.106447 | 0 | 284 |
| 4 | 2026-12-02 | neutral | 0.4530 | -0.102029 | 0 | 304 |
| 5 | 2026-12-03 | neutral | 0.4578 | -0.105190 | 0 | 324 |
| 6 | 2026-12-04 | neutral | 0.4327 | -0.088439 | 0 | 358 |
| 7 | 2026-12-07 | neutral | 0.4494 | -0.099609 | 0 | 378 |
| 8 | 2026-12-08 | neutral | 0.4371 | -0.091377 | 0 | 398 |
| 9 | 2026-12-09 | neutral | 0.4333 | -0.088881 | 0 | 418 |
| 10 | 2026-12-10 | neutral | 0.3018 | **+0.001209** | 0 | 438 |
| 11 | 2026-12-11 | neutral | 0.3214 | **+0.014276** | 0 | 458 |
| 12 | 2026-12-14 | neutral | 0.3062 | +0.004108 | 0 | 492 |

读法：12 天全部 `neutral`、`would_issue=0`；`intents_blocked` 逐日递增（12-14 为 492）说明**有意图、全被挡**。score 全程在 ±0.12 内，12-10 起由负转正；经查 12-05~12-12 **零裁决链提交**，故为数据驱动，非代码改动。

---

## 二 正在做的事

**M3 原型验证已完成一轮，等 30 天数据积累。**

具体：`C:\项目\multiagent-console` —— 五源采集 → 两源派生 → 两源分析 → 判断 → 榜单。
26 提交 / 6,390 行 / 全链 3,912 ms / 契约 0 错误 / 29 项验收全过。

**它不是独立产品，是 M3 的原型验证**（详见评审文档第三章问题 2）。

**四机日巡检闭环已上线（2026-11-28，田丰，CMP-39）**：远端02/远端04/5号机/zeroq 每日 08:05~08:25 只读探测 + append-only 回执（`ops/patrol_receipts/`），全绿静默、异常才发飞书；机器清单总档与 KgDailySync 缺陷单见登记表。

**M4 投研与授权推进到「验收可判」（2026-11-28，田丰，CMP-45）**：零调参、零实签；三件套串联演练 rc=0（`multiagent-console/data/rehearsal/drill_20261128_m4_chain.md`）+ 每日授权回执 append-only 并入 DailyRun（`multiagent-console/data/authorization_receipts.jsonl`）+ 上方 M4 行登记；「多 Agent 投研机构」列二期，12-30 校准窗口后再议。

**M5 交易中台机制版上线（2026-11-28，田丰，CMP-46）**：零调参、零实签、--apply 未实跑；风格注册表 v1（做T/波段/长坂阵三槽，规则带出处证据，席位字段留空待 CMP-40/41 建席回填）+ PortfolioAction 契约（契约表 8/12→11/12）+ 路由引擎四档与路由留痕 ledger（闸门锁着恒 0 条，「空转留痕」即验收点）+ 每日路由回执并入 DailyRun 第 10 步 + 同授权×3 风格可比演练 rc=0（`multiagent-console/data/rehearsal/drill_20261128_m5_routing.md`，演练非实签）。

**M0 R1/R2 安全门禁落地（2026-11-29 00:50，田丰，CMP-49）**：零实盘动作、只读核验+落档。现场复核发现门禁三件套已由主入口 11-18/11-23 预装（计划基线「闸门脚本 ❌ 无」系误判，脚本在 `multiagent-console/work/`），本轮逐项验证：脚本级+钩子级负样本自测均会拦（假 import 退出码 1 / 真提交被拒 EXIT=1，测后清理留痕）、2026-11-29 首扫全 `C:\项目` 47,876 个 .py 0 命中（200s）、计划任务 `BrokerSDK-ImportScan-Weekly` 在案；R2 C1 amendment 草案成文（不代改授权矩阵，落点选项 A/B 留老田定）；M0 行补「有条件的通过」注记（两前提+打破任一条重新审计）。回执与草案：`deliverables/2026-11-29_R1门禁首扫基线回执_CMP-49.md`、`deliverables/2026-11-29_R2_C1_amendment草案_实盘经纪适配器_CMP-49.md`。

**M5 席位绑定回填（2026-11-29 01:40，田丰，CMP-50）**：零调参、零实签、零实盘动作。`multiagent-console/data/style_registry.json` 三槽 seat_binding 回填 zhaoyun（CMP-4 老板 11-28 问卷拍板选 A 三槽全绑赵云，interaction ce19b488；CMP-40/41 已建席收口），只动三槽绑定字段（seat_binding + seat_binding_note），规则/证据/version/status/routing_defaults/文件级 note 零改动（git diff 3 处 ×2 行）；每日回执挂点自测 5/5，routing_decisions/fills/positions/position_events 仍 0 字节、授权 0 张；route_orders --self-test 第 1 项快照断言（席位字段全空）随回填按设计过时，按红线未动路由引擎，挂账待批。只登记不新建文档。

**M6 平行模拟交易市场机制版上线（2026-11-29 02:40，田丰，CMP-52）**：零实盘动作、零调参、零实签、route_orders --apply 未实跑、产线 sim 账本零动作（闸门锁着恒 0 条，回执只留痕；演练数据全部隔离在 `multiagent-console/data/rehearsal/`）。①M5 挂账两笔收口：断言 #1 由「三槽 seat_binding 全空」改「绑定非空且合法」（仅 1 处断言、路由逻辑零改动，自测 11/12 rc=1 → 12/12 rc=0）；PLAN_STATE §二 CMP-49/50 串写修复——修复前逐字核验：本节 CMP-49 条目完整（480 字、「回执与草案：…md`。」句号收尾）、CMP-50 条目只含本单内容（47,876 首扫/BrokerSDK-ImportScan-Weekly/负样本/R2 C1 等 CMP-49 验证关键词零命中）、「预装」全文恰 1 处且处于完整句内——**串写缺陷在真源当前版本不存在（目标状态已成立），按「不虚构修复」原则零改动，逐字节核验留痕于任务报告**。②`data/sim/` 账本落地 + `work/sim_market_session.py` 四档 + self-test 三态 10/10。③DailyRun 第 11 步挂载（12→13 步，verify_chain/healthcheck 同步，22/22 rc=0）。④`work/sim_replay.py` 五维回放 + 链校验 12/12。⑤可比演练全链 rc=0 + 回放样例落档。只登记不新建计划文档。

**M7 运营报告与策略蒸馏机制版上线（2026-11-29 15:10，田丰，CMP-57）**：零实盘动作、零调参、零实签、零训练零上线；产线 `data/reports/` 与 `data/distill/` 本轮零写入（演练产物全部隔离 `data/rehearsal/`）。①ReviewResult 契约 `contracts/reviewresult_v1.json` + `_xf_reviewresult`（M1 11/12→12/12；复盘结果=对当日各线回执的机械复核：回执齐备性/契约校验结果/越权拦截计数/账本续链校验；演练实例 4 条校验通过、产线零写入）。②运营日报 `work/ops_report.py` 四档：四线账本重算六段（当天信号/授权/成交/风险/盈亏/异常），每字段带来源账本路径+行号可回指；body_sha=sha256(canonical body)（无墙钟，信封外置 generated_at）——演练重跑对照 body_sha 逐字一致（`00aa4ad3ee58c832…` 两次一致，同 date 同 sha 幂等跳过），即「报告数据可从事件账本重算」的机械证明。③蒸馏样本抽取器 `work/distill_samples.py` 四档：四类决策点全上下文（为何路由/为何选风格/为何拒绝执行/为何卖出），逐条 trace 链回授权单与原始证据（chain_verified 全真）；**样本登记：`data/rehearsal/distill/samples_20261126.jsonl` 8 条（route 3 / style 3 / exit 1 / rejection 1，append-only，演练非产线）** + verify_chain --fast 复用复测 rc=0。④影子对照门禁成文（非执行）：五步协议（教师评测→模拟市场验证→候选注册→影子评测→升级报批）成文于 distill_samples 声明与 --show；机械门禁=缺影子对照报告的「模型候选注册/生产 Agent 替换」一律拒绝（负样本 rc=1 断言在 self-test）；授权矩阵 ENTRY.md 零改动。⑤DailyRun 第 12 步挂载（13→14 步，verify_chain/healthcheck 同步：verify_chain 22/22 rc=0）；非交易日跳过留痕实测（2026-11-29 周日 --run rc=0 不写盘）、失败不阻塞；首个交易日（11-30）产线日报由 18:10 计划任务自动生成。

**M8 启动门禁成文 + 机械检查器（2026-11-29 15:27，田丰，CMP-58）**：零实盘动作、零调参、**M8 本体零动作**（不装/不调 SDK、不动裁决链路、不动授权矩阵、不动 R2 门禁、不新建计划文档——升级方案第五节红线照守，只登记不新建）、产线 `data/reports/` 与 `data/distill/` 零写入；CMP-57（M7）在飞不干扰。①门禁清单成文：方案 §M8 六项前提（原文 L560-567）+ 升级方案第三档「M8 前置 = M6 连续跑通」做成可判定门禁 (a)(b)(c)，落本文末「M8 启动门禁清单」节——(a) M6 连续跑通=11-30→12-30 校准窗口全部交易日 `sim_receipts.jsonl` 日结齐备零缺日零故障（可判定定义为提案，老板可改判据）；(b) 六项前提逐项映射证据路径与判定来源；(c) 12-30 口径校准完成且锁门纪律无违反记录。②机械检查器 `multiagent-console/work/m8_gate_check.py` 四档（--dry-run/--show/--self-test/--run）：只读四线账本 + sim_receipts + PLAN_STATE + 各前提证据文件，交易日历复用 sim_market_session 同口径（backtest_framework），逐项输出门禁状态（开/关 + 证据回指路径+行号）；当前数据下（0 个 M6 交易日样本）门禁判定=关、rc=1 属正常判定；self-test 9/9 含负样本断言（缺回执/缺校准记录/校准文件缺失/违反记录非「无」均 rc=1，正样本全绿 rc=0）；--run 输出仅落 `multiagent-console/data/rehearsal/m8_gate/`（显著标注非产线）。③M8 行 ⚪→🟡 门禁成文。时点声明：M8 计划起草最早时点 = 12-30 口径校准完成且 (a)(b) 全绿之后，M8 本体仍须另批；老板要提前或改判据以老板更正为准（改 PLAN_STATE 门禁节标记行与判据即可，检查器按标记行判定）。

**2026-12-14 补登 · 10 天记忆差对齐（DSH-Lead）**：本节自 2026-12-10 20:59 后未更新，现补齐 12-04 → 12-13 的实际进展与读数。全部为只读实测，采样 2026-12-14 04:50–06:10。

① **V1 可跑版收口（12-04，9 个提交）**：告警分级穿透静默窗（`f2a67f80d`）、派单五态补 `legion_worker` 回写（`3d6007bac`）、数据台账接调度（`11fe20929`）、主链修两处假成功（`35900eb`：第 12 步三态 / 第 13 步 `--json` 落盘）、机检脚本 + 验收单（`ce9725eee` / `6959d08`）。
　**验证读数**：`legion_worker=true` 27 → **170**；`review.jsonl` 1 行 → **7 行**（末条 12-11 18:12），13 天零写入终结。

② **两条新能力线（12-13 单日 48 提交）**：`quant_backtest/event_impact/`（可知时点 asof / 对照组 / 覆盖率 / 双分母 / `strict_close` 交易桥）+ `quant_backtest/general_bt/`（外部信号 + 独立日线执行器 + 涨跌停方向敏感 + 停牌顺延不丢信号 + 授权快照 fail-closed），各配独立前端页。治理侧：**`assignee` 与 `owner` 分离**（worker 只认承接人，不再拿 owner 冒充），配套 ADR-028 / ADR-029。

③ **t-engine 侧 119 提交**：P4 五项产物、盘后链迁移、`discovery` 归档留痕、`positions` 四处量纲统一（回执链从「永远 0 件」恢复）、`check_doc_cmds.py` 扫 md 命令可跑性、文档纠偏两份（README 旧数 / CLAUDE 撞号）。

④ **official 交易日已达 12/30**（上方本节原写 1/30 系 11-18 旧值）：11-27、11-30、12-01/02/03/04/07/08/09/10/11、12-14。全部 `neutral`、`would_issue=0`、`intents_blocked` 227→492。

⑤ **仍未动的三处**：`routing_decisions.jsonl` **0 行**（闸门锁着，设计内）；实签 **0 张**；模拟账户 **1,000,000 不变**。

⑥ **新发现：治理层空转（12-14 实测）**：`work/p1/dispatch_queue.jsonl` 1654 条事件里 `urged` **1166**、`escalated` 257，而 `done` 仅 **14**、`reported` 6。被催的只有 **64 张单**，其中 **43 张被催 ≥10 次**；最高 `D-20261130-004` 被催 **49 次 + 升级 12 次**，状态自 11-30 05:13 `dispatched` 起 12 天未动 —— 催办（每 6h）→ 升级（每 24h）→ 继续催，是**闭环缺失导致的自我循环**，不是催办频率问题。详见工作区《2026-12-14_项目全景拉平_记忆差对齐_v1.md》。

⑦ **文档层漂移**：12-04 之后 `docs/` 仅变更 **6 个文件**（ADR-028/029 + `docs/backtest/` 两份 + `docs/ops` 一份 + `docs/project_wiki.md`），而同期主仓 195 个代码提交。第六节登记表未同步，**本补登不改登记表**，由文档 owner 补登。

⑧ **提交数更正（12-14 复核）**：本补登原文写「主仓 195 / kg 32 / console 11」，系 `git log --since=2026-12-04` 裸日期被解析成「该日当前钟点」截掉了当天更早的提交。改 `--since='2026-12-04 00:00:00' --until='2026-12-15 00:00:00'` 后真值 = **主仓 204 / t-engine 119 / kg 33 / console 13**（合计 369）。

⑨ **assignee 已实现但 0 使用（第五个「机制建好、没人接线」）**：`362b3432f`（12-13）给 devtask 加了 `--assignee`（可选，缺省不落字段，「旧调用字段集不变」）。实测 `tasks.json` **2479 条里含 assignee 字段 0 条**，含 12-04 后新增的 105 条也是 0 —— 派单侧从未传该参数。
　同一族前四例：`legion_worker` 字段从不被写（12-04 修）、`--accept` 无调用方（12-04 补）、`emit_data_ready` 无调度（12-04 挂 audit ps1）、`general_bt`/`event_impact` 无任何调度（G3，未修）。**这是本仓最主要的缺陷模式：不是做错，是做完没接线。**

⑩ **未验证**：`ZhiceChainWatchdog` rc=4294770688 语义、`TEngine-HealthDigest` rc=2 语义、event_impact / general_bt 的接口实跑（只见代码与测试，未跑过接口）。

---

## 三 已完成可复用

| 资产 | 路径 | 说明 |
|---|---|---|
| 采集链路 | `C:\项目\multiagent-console\plugins\collect_*.py` | 5 源，965 条/轮，只读源已验证（213 文件 sha256 不变） |
| 派生链路 | `plugins/derive_*.py` | 缠论 222 + 基本面 200 |
| 分析链路 | `plugins/analyze_*.py` | 情绪 945 + 规则 20，三轴互不干扰 |
| 判断 | `plugins/judge_verdict.py` | 三轴加权，权重无依据（见下） |
| 契约 | `contracts/atom_v1.json` + `ledger_v1.json` | M1 的候选实现 |
| 账本 | `data/ledger.jsonl` | 447 条 / 50 次运行，append-only |
| 界面 | `console.html` + `engine/serve.py` | 8800 端口，安全白名单 16 路径实测 |
| parquet 读取器 | `work/research_effectiveness.py` | 自研，价格列逐值正确，`keep_nulls` 支持对齐 |
| 备份加密 | `C:\aios\jev-eval\backup_daily.ps1` | 流式，2.8 GB 往返一致，兼容旧 .enc |

---

## 四 已知未修（按影响排序）

### P0

| # | 问题 | 位置 | 影响 |
|---|---|---|---|
| 1 | **`verdict` 无预测力证据** | judge | 0 天可对账 → **已启动 30 天累积（1/30）** |
| 2 | **R1 本机装着真实下单 SDK** | `new_tdx64\PYPlugins\...\tqcenter.py:3750` | 任何一次 import 就能下单。**建议做成 CI 闸门** |
| 3 | **R2 `/brokers/live` 是唯一门禁** | `portal_api` | 一旦实现 live 适配器就没有第二道。**建议升 C1 事前报批** |
| 4 | **三轴权重与尺度错配** | `judge_verdict.py` | 名义情绪 50%，实际热度 42% → **等 30 天数据** |

### P1

| # | 问题 | 位置 | 影响 |
|---|---|---|---|
| 5 | 基本面 200 条不参与裁决 | judge | 三维度符号 85%/89%/100% 偏多 → 等数据 |
| 6 | signal 20 条零贡献 | judge | 需加 reliability 轴 → 等冻结期后 |
| 7 | 词表 66.7% 判中性 | `analyze_factor.py` | 降阈值只能救 0.8% → 等冻结期后 |
| 8 | **三套账本互不引用** | 全局 | console ledger / trade_receipt / zhice 审计表缺贯通 ID（ARCH_MAP ②） |
| 9 | **三条风险链无共享授权单结构** | 全局 | paper/risk_gate、zhice opening_guard、PR03 双签各自独立（ARCH_MAP ②） |
| 10 | 异地备份默认 OFF | `backup_daily.ps1` | 等于没有异地 |
| 11 | ~~mode=ro 未改 immutable~~ | — | ✅ **t55 已逐库验证**：只有 tdx_info/graph_cache 能改（rollback 模式无副作用）；pulse 是 WAL 有活跃写，绝不能改 |
| 12 | ~~serve 把 degraded 显示成 FAIL~~ | — | ✅ **已修**：`_status_of()` + `.pill.degraded` / `.badge.degraded` |

### P2（工程卫生，部分已做）

| # | 问题 | 状态 |
|---|---|---|
| 13 | ~~Markdown 报表不可复现~~ | ✅ **已修**：body_sha 三次跑完全相同 |
| 14 | `sh` 函数 4 份实现语义不同 | ⏸ **t58 判定不能合并**（返回语义各异），需先定契约 |
| 15 | `data/runs` retention | ✅ **已建** `engine/retention.py`，dry-run 可删 0（冻结期内一天不删） |
| 16 | `multiagent-console` 无 remote | ⏸ 29+ 提交零异地，需你给远端 |
| 17 | 三个半死源无 stale 标记 | ⏸ `ashare10y` / `tushare_v2` / `anns_pdf`（ARCH_MAP ②） |
| 18 | ~~DailyRun 快照保鲜断点：`daily_accumulate.py:281` 误带 `--json`（只打印 stdout 不落盘），`datasource_stale.json` 停在 11-23，12-01 起 M8 门禁 (b)5 必然 FAIL~~ | ✅ **已修（CMP-59，2026-11-29）**：去 `--json`（1 行 diff），DailyRun 第 3 步恢复每日落盘；实测 as_of=2026-11-29、self-test rc=0、flag 状态型一致；11-30 18:10 自动保鲜复证并入 CMP-4 首日检查点 |

---

## 五 下次从这开始

**如果接续本会话：**

1. 先读本文件（5 分钟），**不要读 218 份计划**
2. 看第四节 P0 清单，选一条
3. 改完在本文登记一行

**如果是新会话：**

1. 读本文件
2. 读《研发计划对照评审与升级方案_20261118.md》第 4 章（升级方案）——`docs/plans/研发计划对照评审与升级方案_20261118.md`
3. 不要重新做「对齐」这一步 —— 本文就是对齐结果

---

## 六 文档登记表

| 文档 | 日期 | 作用 | 是否长期真源 |
|---|---|---|---|
| `PLAN_STATE.md`（本文） | 2026-11-18 | 当前状态 | ✅ **唯一真源** |
| `ARCH_MAP.md` | 2026-11-18 | M0 架构冻结：四域映射 + 控制面 + 无授权入口审计 + 排除清单 | ✅ **架构真源** |
| `老田的AI助手整体研发方案与研发计划_2026-10-18.md` | 2026-10-18 | M0-M8 目标定义 | ✅ 目标真源 |
| `A项目全盘复盘_研发计划-进度-代码对标_2026-10-26.md` | 2026-10-26 | 20 维度完成度 | 🟡 历史快照 |
| `研发计划对照评审与升级方案_20261118.md` | 2026-11-18 | 本次评审 | ✅ **已归档**至 `docs/plans/`（2026-11-24 复制入仓），结论已并入本文 |
| `研发协同台_问题总账与修复方案_20261118.md` | 2026-11-18 | 七个根因 | 🟡 历史 |
| `研发协同台_项目复盘_20261118.md` | 2026-11-18 | 15 小时复盘 | 🟡 历史 |
| `multiagent-console/README.md` | 2026-11-18 | 该项目说明 | ✅ 项目真源 |
| `multiagent-console/work/audit_*.md`（5 份） | 2026-11-18 | 领域审计 | 🟡 证据存档 |
| `multiagent-console/work/audit_code_*.md`（5 份） | 2026-11-18 | 代码审计 | 🟡 证据存档 |
| `2026-10-27_研发单路由规则_ARCH1优先_v1.md` | 2026-10-27 | 流程规则 L1：新研发需求优先派 ARCH1，DSH/治理席只在三类例外下接单 | ✅ 现行（AGENTS.md §4 引用），**不取代任何计划** |
| `2026-11-10_A7A9吞错收敛立项_v1.md` | 2026-11-10 | A7 KG 吞错 / A9 CowAgent 吞错的收敛立项（立项当日完成，P 纯吞 43→0） | 🟡 已完成归档，**不取代任何计划** |
| `2026-11-10_统一真相源_能力账本+执行计划_v2.md` | 2026-11-10 | JEV 能力账本 v2 + 执行计划 v2 | ✅ **已裁定（2026-11-24 老田 A 案）** —— 并入 FINAL_v1，降为 §八 下的 JEV 子系统方案，自述已改；JEV 域内排期仍以它为准；取代 `JEV_capability_ledger.md` + `2026-11-10_零界全仓审计与新研发计划_整合版.md` |
| `2026-11-10_飞书消息工作台_研发计划_v1.md` | 2026-11-10 | 飞书推送域管理台工作面（v1.1 决策版，待确认执行） | 🟡 待批准，**不取代任何计划**（明确不改统一真相源的 A/P/G 阶段） |
| `2026-11-25_诸葛亮指挥台研发计划_v1.md` | 2026-11-25 | 诸葛亮（AI1）指挥台 P1–P4 推进：S0 止血三件（推送重试 / 快照自刷新 / 闭环按 outcome 拆分）、S1 补完 P3、S2 P2 能派；含 11-25 11:12 全量盘点基线 | ✅ **现行（仅 AI1 席位域）**，**不取代任何计划** |
| `2026-11-25_下一步业务动作清单_v1.md` | 2026-11-25 | AI1 席位域待办清单：队列 5 张待批单 + 4 张空答复卡 + 69 处账本脏点，逐项给「谁做/怎么做/做完怎么验」；含 22:05 数据快照与两项待裁决（--devtask 是否放开、007/009 判据改造） | 🟡 待办行动件（非计划），**不取代任何计划** |
| `docs/ops/机器清单_2026-11-28.md` | 2026-11-28 | 四机+内网机一页式总档：角色/协议/凭据位置（只记位置）/实测连通/巡检任务与时点 | ✅ 现行（运维真源），**不取代任何计划** |
| `docs/ops/2026-11-28_KgDailySync_0x41306_缺陷单_v1.md` | 2026-11-28 | KgDailySync 黄旗诊断：11-27 强杀机理（pull_global_idx 83 分钟 tushare 全球指数超时 × PT2H 上限）+ 11-28 kg_brief DNS 瞬态；ExecTimeLimit 提额建议待所有者处置 | 🟡 缺陷单（待处置），**不取代任何计划** |

> **登记口径（2026-11-24 新增）**：本表由 `tools/check_plan_registry.py` 机检，三条规则 ——
> R1 每份 `docs/plans/*.md`（非 `_archive_*`）必须在本表点名；R2 登记条目必须写明「取代 X」或「不取代任何计划」；
> R3 同一文件不得既在现行又在归档。新增计划未登记时闸门 rc=1。

---

## 七 三条自查（每次会话结束前）

```
□ 我今天的产出，证据是自己实测的还是转述的？
□ 我有没有新增第 219 份计划？（新增必须在第六节登记）
□ 我的「完成」是按哪套判据算的？（方案验收 / 20 维度 / 项目自查）
```

---

## 对账链滞后 2 天（2026-11-19 04:00 实测，非 bug）

### 事实

```
backtest_log.jsonl  71 条，全部 status=pending
  verdict_date 2026-11-17  33 条
  verdict_date 2026-11-18  32 条
  verdict_date 2026-11-19   6 条

ts_daily 真实路径  C:\项目\老田的AI助手\quant_backtest\data\tdx\ts_daily
  89 个分片，最新 part_1023.parquet → trade_date 最大 = 20261117
  每片一个交易日（part_1021=20261113 / part_1022=20261116 / part_1023=20261117）

写入方  TdxTailSync，每天 04:30 跑，rc=0
```

### 为什么全 pending（不是框架坏了）

```
TdxTailSync 在 04:30 跑，写的是「前一天」的 K 线。
11-19 04:30 会写 11-18 的数据 —— 现在（04:00）还没到。

所以此刻：
  11-17 的 run → 次日 11-18 → 需要 11-18 的 K 线 → 没有 → pending
  11-18 的 run → 次日 11-19 → 需要 11-19 的 K 线 → 没有 → pending
  11-19 的 run → 次日 11-20 → 需要 11-20 的 K 线 → 没有 → pending
```

### 结构性结论：对账滞后 2 天

```
run 当天 D      → verdict 落地
D+1 收盘        → 有次日收益的「事实」
D+2 04:30       → K 线才落盘
所以最早 D+2 才能对账
```

`MultiagentConsole-DailyRun` 在 18:10 跑，此刻 K 线最新是 D-1，
能对账的是「前天」的 run —— **滞后 2 天，这是数据源的节奏决定的，不是调度错了。**

### 对 30 天检验的影响

**不影响 official 样本（verdict 是当天落地的），但对账会少 2 天。**

```
12-30 时 official 样本约 30 条
但「能对账」的约 28 条（最后 2 天还在等 K 线）
```

t61 的 verify_30d.py 已经按这个设计：缺对账的 official 日进 `skipped`，不硬算。

### 如果要缩短滞后（需数据线配合，不在我范围）

```
选项 A  TdxTailSync 改到当天收盘后（15:30 以后）跑 —— 但那是别人的任务
选项 B  04:30 之后再跑一次对账 —— 只省 1 天，且要新增任务
```

**当前选择：不改。** 滞后 2 天不影响 30 天检验的样本量（只影响最后 2 天）。

---

## M1 状态更新（2026-11-19 04:30）

### 契约：6/12 → 8/12 → 11/12 → 12/12（2026-11-29 CMP-57 补齐）

| # | M1 要求 | 状态 |
|---|---|---|
| 1 | CandidatePoolItem | **✓ 新增**（t63，10,843 B） |
| 2 | StrategyResearchReport | **✓ 新增**（t63，9,947 B） |
| 3 | WatchSignal | ✓ |
| 4 | ResearchDecision | ✓ |
| 5 | TradeAuthorization | ✓ |
| 6 | PortfolioAction | **✓ 新增**（2026-11-28 CMP-46，`contracts/portfolioaction_v1.json` + `_xf_portfolioaction`，M5 路由产物：组合动作必带风格维度与理由链） |
| 7 | OrderIntent | ✓ |
| 8 | Fill | ✓（M4 期间已补 schema，2026-11-28 CMP-46 登记回写；`contracts/fill_v1.json` + `_xf_fill`） |
| 9 | PositionEvent | ✓（M4 期间已补 schema，2026-11-28 CMP-46 登记回写；`contracts/positionevent_v1.json` + `_xf_positionevent`） |
| 10 | ReviewResult | **✓ 新增**（2026-11-29 CMP-57：`contracts/reviewresult_v1.json` + `_xf_reviewresult`；复盘结果=对当日各线回执的机械复核，机制版实例只在演练中产生） |
| 11 | EvidenceRef | ✓ |
| 12 | TraceEvent | ✓ |

**12/12 全覆盖（2026-11-29 CMP-57 补齐 ReviewResult，M1 契约清单全齐）。**

### 交付物：5/5 齐了

| M1 交付物 | 状态 |
|---|---|
| 版本化 JSON Schema/Typed DTO | ✓ 8 个契约 |
| append-only 事件账本 | ✓ ledger.jsonl |
| trace_id 贯穿策略→投研→交易→复盘 | ✓ 用 `id` + `derived_from` 链式引用 |
| 证据引用和快照存储 | ✓ evidenceref_v1 + source |
| **事件查询和单笔交易回放接口** | **✓ 新增**（t65，`GET /api/trace`） |

### 回放接口实测

```
GET /api/trace?id=verdict:f28f5582
  → 200 / 718.8 KB / depth=2 / truncated=false
    ancestors 2296（factor 1148 + claim 710 + event 216 + …）
    外部引用 222（kline:// 全部不展开，原样保留）

&run= 生效；depth=1 → 1370 且 truncated=true
恶意输入 10/10 被拒（SQL 注入 / 路径穿越 / 大写 / 超长）
100 次重复调用 RSS +0.6 MB（无泄漏）
```

### 一个数被纠正两次

```
我此前反复说    M1 = 8/12
缺失检查实测    6/12   （atom_v1/ledger_v1 是自建的，不在 M1 清单里）
补 2 个后       8/12   （巧合地回到了我说过的数字，但含义完全不同）
```

### 一个坑（写进提交信息了）

```
本仓 core.autocrlf=true（无 .gitattributes）
用 git show HEAD:<file> 与工作区做字节比对会误报"契约变了"
因为工作区是 CRLF、HEAD 是 LF，git 自身做归一化所以 status 干净
正确判断方法：git diff --stat / git status --porcelain，不是字节比对
```

---

## M2 口径定案（2026-11-19 04:30，依据 t64 演练）

### 结论：部分成立

计划 L436 原文：**M2 的架构验收不是接入多少策略，而是能否用同一套注册、契约、隔离和评估流程接入第 3 个策略。**

演练实测（%TEMP% 副本，主仓零改动）：

| 维度 | 结果 | 证据 |
|---|---|---|
| 注册 | ✅ | 只切 registry：providers 2⇄3、条数 48⇄50，orchestrator **0 行** |
| 契约 | ✅ | 新产物 validate 0 错 0 警 |
| 隔离 | ✅ | 故意抛异常 → 槽位仍 ok、judge 照跑、4/4 段成功、factor_count 不变（267） |
| **评估** | ❌ | strategy_pool 的回测卡是**人写静态 JSON**，orchestrator 零引用 |
| **新开槽位** | ❌ | 占新 slot 必须改 STAGES + build_plan + 下游 |

### M2 的「不修改主链」在什么条件下成立

```
成立：同槽位新增策略
  新建 plugins/<name>.py（演练 75 行）+ registry 加一个对象（+11 行）
  engine/、其他 plugins、contracts 全 0 行

不成立：新开槽位
  必须改 STAGES(L79-126) + build_plan(L277) + 下游消费方
```

### 「同一套评估流程」这一环是空的

```
data/strategy_pool.json 里的 report_card 是人写的静态 JSON
engine/orchestrator.py 完全不读 strategy_pool（只被 plugins/view_ranking.py 读）
没有自动产出 report_card 的流程
```

**补法（方案 B，60-80 行，冻结期内可做）**：
新建 `work/strategy_report_card.py`，从 backtest_log 自动生成回测卡写回池子。
**只写池子，不碰裁决** → 不违反 30 天冻结。

### 一个架构事实（要知道，不改）

```
engine/orchestrator.py 里 validate 出现 0 次、jsonschema 0 次
→ 契约不是运行时闸门，是事后校验
→ 一个插件产出错格式的 atom，全链照常跑完，只在事后 validate.py 才发现
```

**这不违反 M1**（M1 要"事件可校验"，不是"运行时强校验"），但要知道。
冻结期后再考虑是否加运行时校验。

---

## K 线断在 11-17（2026-11-19 06:20 查清，根因在数据源不在任务）

### 事实

```
ts_daily 最近交易日  20261112 / 20261113 / 20261116 / 20261117
                     20261118 缺失 ← 这是交易日（周三）
                     20261114 缺失 ← 周六，正常

ts_daily 分片 mtime  全部 17:35（part_1021 11-13 / part_1022 11-16 / part_1023 11-17）
                     11-18 当天没有任何分片被写
```

### 写 ts_daily 的任务是 TdxSync_A_高频

```
TaskPath   \ZeroBound\TdxSync_A_高频      ← 在子目录里（用短名查会误报"找不到"）
触发       17:35 每天
执行       pythonw -X utf8 tdx_sync.py --tables ts_daily,ts_daily_basic,...
LastRun    2026-11-18 17:35:01
LastResult 0                                 ← rc=0，任务"成功"
```

**它跑了、返回 0，但没写出 11-18 的数据。**

### 为什么（probe 日志给的答案）

```
C:\Temp\tdx_sync_probe.log
  11-18 19:20  code=1  fail=2  fail_codes=["zero_row_all_key_tables", "no_part_..."]
  11-18 20:20  同上
  ...
  11-18 23:20  同上
  11-19 00:20  code=0  fail=0     ← 到凌晨才恢复
```

**`zero_row_all_key_tables` = 源表零行。**

**判断**：11-18 17:35 跑的时候，TDX 数据源还没有当天的日线；
`tdx_sync.py` 遇到零行时仍返回 rc=0（这本身是个假成功，但不是我的仓）。

### 影响（要说清，不夸大）

**不是永久丢失，是延迟。**

```
backtest_log 按 run_id 覆盖写 → K 线后来有了，重跑就翻 ok
所以 11-17 / 11-18 的 run 只是 pending，不是永远 pending
```

**但如果 11-18 一直补不上**：
```
11-17 的 run → 次日 11-18 → 需要 11-18 的 K 线
11-18 的 run → 次日 11-19 → 需要 11-19 的 K 线
两天连着 pending，30 天里就少了 2 天对账
```

**当前 72 条 backtest_log 记录全部 pending，其中 33 条是 11-17 的、32 条是 11-18 的。**

### 我做了什么 / 没做什么

**做了**：查清根因（任务跑了但源零行）、确认 11-18 是交易日、确认不是永久丢失。

**没做**：不改 `tdx_sync.py`（在 `C:\项目\老田的AI助手\quant_backtest\`，属数据线；
       且它 rc=0 但零行的行为要改的是"零行该报失败"，那是另一件事）。

### 下次要看的两点

```
1 今天（11-19）17:35 的 TdxSync_A 是否能把 11-18 + 11-19 一起补上
  —— 取决于 tdx_sync.py 是增量写还是回补写
2 如果补不上，要问数据线：11-18 的日线在 TDX 客户端里到底有没有
```

---

## 第一条 official 的四个前置条件（2026-11-19 06:45 逐条实测）

### 逐条验证结果

| 条件 | 状态 | 证据 |
|---|---|---|
| 1 累积任务会跑 | ✅ | State=Ready / NextRun=11-19 18:10 / LastRun=11-18 18:10 rc=0 |
| 2 at_regime=official | ✅ | OFFICIAL_HOUR=17；16:10→False / 17:10→True / 18:10→True |
| 3 全链 4/4 | ✅ | 刚跑一次：run-20261119-064003-37c7da，4/4 段成功，退出码 0，12,394 ms |
| 4 测试不阻塞 | ✅ | t62 已保证：失败只记 tests_ok=false + flag，流程继续 |

### 条件 1 的两个潜在风险，实测都比预想的小

**风险 A：`LogonType=Interactive` —— 用户没登录就不跑**

```
当前登录：t / console / Active / 登录时间 2026-11-18 15:09
```

**风险 A 真实存在**：如果注销或重启后没登录，18:10 不会跑。

**风险 B：`WakeToRun=False` —— 机器睡眠时不唤醒**

```
实测电源设置：睡眠 0x00000000 / 休眠 0x00000000
→ 机器从不睡眠、从不休眠
→ WakeToRun=False 在本机不是问题
```

### 一个关键的兜底：错过也会补跑，且补跑仍是 official

```
StartWhenAvailable = True
```

**含义**：如果 18:10 时机器没开机（或没登录），下次开机/登录后任务会自动补跑。

**而补跑时如果时刻 > 17:00，`_is_official_time` 仍然判 True。**

**所以：**
```
延迟 → 仍是 official ✓
只有「当天完全没开机」才会断档 ✗
```

### 如果真断档了怎么办

```
18:10 没跑 + 当天没补跑 → 那天没有 official 样本
30 天里少 1 天 = 少 3.3%
不能补（历史日期不重跑，这是纪律）
```

**所以唯一要保证的：今天（11-19）机器开机且有人登录。**

### 我做了什么

**做了**：逐条实测四条、查清任务的两个潜在风险、确认 `StartWhenAvailable` 的兜底作用、跑一次全链验证 4/4。

**没做**：不改任务配置（`WakeToRun`/`LogonType` 改动属 L2，且本机不睡眠所以没必要）。

---

## 30 天样本的能力边界（2026-11-19 08:30 算清，必须记住）

### 事实

`
成本基准（S2 中性）  c = 24.2bp = 0.242%
三档分界           可交易 > 48.4bp / 边缘 24.2~48.4bp / 无效 < 24.2bp

MDE(80% power)     n≈15/组、σ≈1.5% 时 ≈ 153bp
                   （近似式 2.8 × sqrt(2×1.5²/15)）
`

### 结论：30 天检测不出 24-48bp 的效应

`
153bp（可检测下限）  >>  48.4bp（可交易门槛）
`

**这意味着：**

`
30 天能做       排除大效应（>153bp 的方向性）
                排除方向错（偏多组还不如偏空组）
                排除「明显没用」

30 天不能做     确认「可交易」（48.4bp 的门槛远低于可检测下限）
                区分「边缘」与「可交易」
                给权重调参（效应量太小，调了也测不出）
`

### 三档在实际使用中的含义（要和 MDE 一起读）

| 30 天后落哪档 | 实际能得出的结论 |
|---|---|
| raw < 24.2bp | **真的无效**（这个能测出来，因为门槛低于可检测下限） |
| 24.2 ~ 48.4bp | **测不出**（不是「接近可交易」，是「样本量不够」） |
| > 48.4bp 但 < 153bp | **测不出**（同上，别当成「可交易」） |
| > 153bp 且显著 | **真的有大效应**（这才有意义，但概率很低） |

### 写死的纪律

`
落「边缘」档时不许写成「接近可交易」——
那是「本样本量测不出」，不是「差一点就成了」。
`

（来源：work/validity_criteria.md §5）

---

## K 线「断在 11-17」的真相 —— 实际是「延迟 24 小时」（2026-11-20 07:20 修正）

### ⚠ 本节 2026-11-19 08:50 那版结论是错的，已推翻

**错在哪**：我当时写「是 xtcloud API 的 A 股日线从 11-18 起没有产出」，
并据此判断「这不是我能修的，需要问数据源方 / 换源 / 改口径」。

**实际发生了什么**：
\\\
part_1023.parquet  mtime 2026-11-17 17:35:36  （1 个日期 20261117）
part_1024.parquet  mtime 2026-11-19 17:35:40  **2 个日期 20261118~20261119**
\\\

**11-18 的日线没有断供，只是延迟到 11-19 17:35 才出，而且和 11-19 一起装在一片里。**

### 我当时手上的证据其实指向「延迟」

\\\
d_20261118.parquet mtime 11-19 07:00  ← tushare 也是延迟 ~14 小时才出 11-18
\\\

**我看到「tushare 有 11-18」就断定「ts_daily 断供」，却没注意到 tushare 自己也是隔天早上才出的。**

### 两个源的正常节奏（2026-11-20 实测）

| 源 | 写入时间 | 覆盖 | 延迟 |
|---|---|---|---|
| \	dx/ts_daily\ | 每天 17:35 | 一片装 1 天（补欠时装 2 天） | 约 24h（当天写前一天的） |
| \	ushare/daily\ | 每天 07:00 + 20:30 | 一天一片 \d_YYYYMMDD\ | 约 6.5~14h |

**所以两源互补：tdx 延迟时 tushare 早 10 小时补上，反之亦然。**

### 判据（写死，以后照这个判）

\\\
ts_daily 滞后 1 天   → 正常（当天写前一天的）
ts_daily 滞后 2 天   → **延迟，会自己补**（11-18 就是这样，2 天后补上）
ts_daily 滞后 >=3 天 → 才可能是真断供 → CRITICAL
\\\

这正是 \check_datasource_stale.py\ 给 ts_daily 设的 1/2/3 阈值 —— **阈值是对的，是我当时的解读错了。**

### 结果（11-20 07:15 实测）

\\\
ts_daily     FRESH    20261119    1 天    90 片    7天新增 4
个股可用最新  : 20261119
对账 run 数   : 86（可控 65 条 / 待控 21 条）
backtest_log  : {'ok': 65, 'pending': 21}
                ok 按日期: {'2026-11-17': 33, '2026-11-18': 32}
\\\

### 唯一的好处：误判带来了一个正确的冗余

因为误判，我 11-19 10:00 把 \	ushare/daily\ 接成了第二级 K 线源。
**它比 tdx 更快（07:00 就出前一天），所以这个冗余是值的。**
但要说清：**它不是「救命措施」，是「不必要的补救碰巧有用」。**

### 教训

**判断「断供」之前，必须先确认「这个源历史上延迟多久是正常的」。**
`
方法 1  查同一源最近 10 次的 mtime 和对应日期，看有没有「隔天补」的先例
方法 2  查同源的另一个数据点是否也延迟（本例：tushare 也在隔天早上才出）
方法 3  区分两个状态：
        断供 = 永远不来  → 换源/改口径
        延迟 = 晚点会来  → 什么都不用做
`

---

## 旧版结论（2026-11-19 08:50，**已被上面推翻，保留供追溯**）

### 前一版结论是错的

我之前写「TdxSync_A 17:35 跑了但源零行」——
那只是从 probe 日志的 zero_row_all_key_tables 推的。
**今天手动跑了一次增量同步，拿到了更准的结论。**

### 手动增量同步的实测

`
python tdx_sync.py --tables ts_daily

[ts_daily] incremental from 20261117 rows=8252889
[ts_daily] DONE rows=8252517 parts=89 10s
`

**跑了、rc=0、但分片数还是 89（没有新增 part_1024）。**
part_1023 的 mtime 还是 11-17 17:35。

### 决定性证据：59 个表在更新，107 个停在 11-17

| 类别 | 例子 | 最后更新 |
|---|---|---|
| **11-19 04:35-04:43 更新了**（59 个表） | 	s_tdx_member / 	s_dc_member / **	s_us_daily** / 	s_bak_basic / 	s_stk_factor | 11-19 04:3x |
| **停在 11-17**（107 个表） | 	s_daily / 	s_index_daily / 	s_adj_factor / 	s_block_trade / 	s_anns_d | 11-17 1x:xx |

**关键：	s_us_daily（美股日线）更新到 11-19 04:39，而 A 股日线全停在 11-17。**

### 所以真相是

`
❌ 不是任务没跑（TdxSync_A 跑了 rc=0）
❌ 不是脚本坏了（增量逻辑正常，incremental from 20261117）
❌ 不是网络断了（59 个表在 11-19 04:3x 更新成功）
❌ 不是 API 挂了（美股数据在更新）

✅ 是「xtcloud API 的 A 股日线数据从 11-18 起没有产出」
`

**11-18 是周三、11 月无节假日 → 应该是正常交易日。**
**但那天之后，A 股日线类数据一张都没出。**

### 这不是我能修的

`
data/tdx/ 是别人维护的数据仓（C:\项目\老田的AI助手\quant_backtest\）
tdx_sync.py 只是消费者，它从 xtcloud API 拉
API 没数据 → 拉不到 → 不是同步的问题
`

**需要做的（都不在我范围）**：
`
1 问数据源方：11-18 的 A 股日线为什么没出
2 或换数据源（tushare 的 anns_d 还在更新，说明那条链是活的）
3 或接受「这段时间的 K 线缺失」，改对账口径
`

### 对 30 天验证的影响（要诚实）

`
11-17 的 run → 需要 11-18 的 K 线 → 永远 pending
11-18 的 run → 需要 11-19 的 K 线 → 永远 pending
11-19 起：如果 11-19 也是「没出」，会继续累积 pending

最坏情况：如果 A 股日线一直不出，30 天后有 30 条 verdict 但 0 条对账
         → 只能做「方向对错」，不能做「收益多少」
`

### 监控已经能看见这件事
`
data/datasource_stale.json 里 ts_daily = AGING（滞后 2 天，阈值 1/2）
滞后到 3 天会变 CRITICAL，flag 里写「对账链会持续 pending，30 天结论将作废」
`

### 一个仍未解的问题
**11-18 到底是「休市」还是「数据缺失」？**
`
支持「数据缺失」：週三、11 月无节假日、美股在更新、其他 A 股表也在更新（只是不含日线）
支持「休市」：无（找不到 A 股临时休市的理由）

倾向「数据缺失」，但没有权威来源确认。
`

---

## M8 启动门禁清单（2026-11-29 成文，田丰，CMP-58；CMP-4#plan v7 批复执行；2026-11-30 时间锁解除改判落字，田丰，CMP-63，CMP-4#plan v10 §二.1-2）

> **门禁语义**：以下 (a)(b)(c) 三项同时满足，方可起草 M8 实施计划（**另行报批**）。M8 本体未启动；
> 在此之前默认只允许研究、回测、纸面和模拟交易，不直接接管真实资金（方案 §M8 原文 L569）。
> **判据为提案，老田可改判**：改判只需改本节标记行与判据文字，检查器按标记行判定。
> **改判记录（2026-11-30，时间锁解除）**：老田 2026-11-30 04:14 CST 指令「解除12月30日的门禁，发现问题及时调整」
> （CMP-4 帖 `b12bcbbc-39cc-4312-b842-7ad2a47c4fed`），按已批计划 CMP-4#plan v10（revision
> `be359a4c-1df8-4a2d-b4e2-2d314127b455`，审批卡 interaction `1b9a8ce8-8504-4121-bfb4-c7c94b639c1b` accepted）
> 执行改判：窗口止期 2026-12-30 → **2026-11-30**（当日即首个样本日）；12-30 一次性校准 → **校准提前**
> （立即报批产生，由并行校准单承接并登记下方 `校准证据` 标记行）。判据本体、六项前提、退出码语义
> （0 开 / 1 关正常判定 / 2 工具故障）不变，一条判据不删；**M8 本体仍须另行报批（红线原样保留）**。
> **机械检查器**：`multiagent-console/work/m8_gate_check.py`（四档 --dry-run/--show/--self-test/--run；
> 只读账本，--run 输出仅落 `multiagent-console/data/rehearsal/m8_gate/` 非产线）。
> 退出码语义：0=门禁开；**1=门禁关（正常判定，非工具故障）**；2=工具故障。

### (a) M6 连续跑通（「连续跑通」的可判定定义，提案）

- 窗口：2026-11-30 → 2026-11-30（2026-11-30 老板改判：窗口止期由 12-30 提前至 11-30，当日即首个
  样本日；原「校准窗口，与 30 天验证同窗」的 12-30 止期作废，判据本体不变）
- 判据：窗口内**全部交易日** `multiagent-console/data/sim/sim_receipts.jsonl` 日结齐备、零缺日、
  逐行 `status=ok` 且 `trading_day=true`、无未收口故障
- 判定来源：检查器 (a) 段；交易日历 = backtest_framework.trading_calendar（与 sim_market_session 同口径，不编日历）
- 当前实测（2026-11-30 落字时）：窗口交易日（仅 11-30）日结未跑，合格样本 0 个 → **关**（rc=1 属正常判定）

### (b) §M8 六项前提（方案 `老田的AI助手整体研发方案与研发计划_2026-10-18.md` §M8 原文 L560-567）

| # | 前提（原文） | 证据路径 | 判定来源 |
|---|---|---|---|
| 1 | 证据链完整率达到目标 | `multiagent-console/data/chain_fingerprint.jsonl`（最新行 missing=[] 且不晚于上一交易日）+ `multiagent-console/work/verify_chain.py` | 检查器 (b).1；目标值见下方标记行 `完整率目标`（未成文=未达标） |
| 2 | 模拟成交和回测口径一致 | 校准回执（**立即报批**产生——2026-11-30 老板改判校准提前，由并行校准单承接，产生后在标记行 `校准证据` 登记 L731） | 检查器 (b).2（窗口走完 + 登记且文件在案） |
| 3 | 风险否决和人工升级稳定 | `multiagent-console/data/authorization_receipts.jsonl`（全部行 status=ok）+ 越权拦截证据（`multiagent-console/data/rehearsal/drill_20261126_m6_sim_market.json` rejected 字段 + `work/sim_market_session.py` 负样本断言）+ (a) 成立 | 检查器 (b).3 |
| 4 | Agent 路由可解释 | `multiagent-console/data/routing/routing_receipts.jsonl` + `multiagent-console/data/routing/routing_decisions.jsonl`（0 字节=闸门锁着，机制在案不算失败）+ `multiagent-console/data/rehearsal/replay_20261129_m6_sim_replay.md` | 检查器 (b).4 |
| 5 | 数据新鲜度和质量可监控 | `multiagent-console/data/datasource_stale.json`（schema 正确且 as_of 距今日 ≤7 天）+ `multiagent-console/work/check_datasource_stale.py` | 检查器 (b).5（critical_keys 等事实只呈报不判据——监控可见≠数据已鲜） |
| 6 | 运行故障可恢复 | `portal/data/task_exit_audit/task_exit_summary.json`（generated_at 距今日 ≤7 天）+ `deliverables/2026-11-03_restic_P1试跑一周复盘_回执.md`（恢复演练已固化每月一次） | 检查器 (b).6（failed 计数只呈报事实，处置状态由运行线跟踪） |

标记行登记区（检查器读取；**未登记/未成文的标记=对应前提未达标**）：

- 完整率目标：每日 missing=0（最严）；口径=证据链指纹台账（multiagent-console/data/chain_fingerprint.jsonl）每日完整率；观测窗 2026-11-30→2026-12-30（约 21 个交易日；**2026-11-30 改判注（CMP-63）**：门禁 (a) 窗口止期已提前至 11-30，本观测窗按 CMP-60 老板定值维持 12-30 不变、不再与 (a) 同窗，判据本体不动）；窗口内任一交易日证据链缺行即 (b)1 不达标；定值来源=老板 2026-11-29 问卷答复 interaction c83618c6-788c-4b71-8556-5062414790ef（option=missing_zero）；2026-11-29 落字（CMP-60）
- 校准证据：C:\项目\multiagent-console\docs\M6口径校准回执_模拟成交vs回测口径_2026-11-30.md
- 锁门纪律违反记录：无（截至 2026-11-29；发生违反须在此逐条登记，非「无」开头即判违反）

### (c) 口径校准完成（2026-11-30 改判提前）且窗口锁门纪律无违反记录

- 判定来源：检查器 (c) 段——今日 ≥ 2026-11-30（改判后窗口止期）+ `校准证据` 标记行已登记且文件在案 + `锁门纪律违反记录` 行为「无」
- 当前实测（2026-11-30 落字时）：校准未登记（立即报批中，并行校准单承接）→ **关**

### 时点声明（plan v7 §二.4；2026-11-30 改判更新，CMP-63）

按此门禁，M8 计划起草最早时点 = 11-30 口径校准完成（改判提前，并行校准单承接）且 (a)(b) 全绿之后
（窗口止期已改判为 2026-11-30，当日即首个样本日，日结随 DailyRun 第 11 步自动累积）；M8 本体仍须
另批。当前门禁判定 = **关**（当日 11-30 日结未跑 + 校准未登记，0 个窗口交易日样本，rc=1 属正常
判定）；改判依据见节首「改判记录」，若老板再改判据以老板更正为准，门禁清单改判据、M8 本体仍须另批。


