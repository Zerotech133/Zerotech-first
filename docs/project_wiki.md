# 零界项目 Wiki（自动生成）
> as_of: 2026-12-12T19:24:33+08:00

> 由 `tools/project_wiki.py` 生成；`--check` 校验是否与仓库现状一致。
> 仓库地图/ADR 索引/约定入口的单一自动快照；人工正文请写 docs/ 对应专题。

## 1. 仓库地图

| 顶层目录 | Python 模块数（codebase_intel scope） |
|---|---:|
| `agent_platform/` | 736 |
| `portal/` | 685 |
| `tools/` | 2127 |

codebase_intel 统计：模块 **3548** / 符号 **41553**。

## 2. 核心模块（按路径）

| 模块 | 说明 |
|---|---|
| `agent_platform/__init__.py` | — |
| `agent_platform/a0_agent.py` | A0 总管 agent 实例化骨架 v0.1（K-ORG-006） |
| `agent_platform/a0_chief.py` | A0 总管日报聚合器（K-ORG-001 §4 日报通道落地，K-ORG-003） |
| `agent_platform/a0_evidence_judge.py` | a0_evidence_judge.py — A0 判读常驻流程（离线件，不挂 automation）。 |
| `agent_platform/adapters/__init__.py` | 只读事实源适配器。 |
| `agent_platform/adapters/approvals_registry.py` | M1-阶段二 Approval 注册表只读数据面（供门户 /api/platform/approvals 与 CLI）。 |
| `agent_platform/adapters/business_adapter.py` | M0 P5 业务域只读投影适配器（项目双源 / Academy / GZH）。 |
| `agent_platform/adapters/codex_bridge.py` | 军团 Codex bridge（M1 静态校验器 + M2 试点注册 + M3 子进程沙箱试跑）。 |
| `agent_platform/adapters/credential_trace.py` | 凭据轮次 vs 真源痕迹 交叉校验（只读纯函数，M1 审计层补强）。 |
| `agent_platform/adapters/event_adapter.py` | M0 事实源只读适配器。 |
| `agent_platform/adapters/event_replay.py` | M1-③ 事件回放统一查询层（只读数据面，供门户 /api/platform/replay 与 CLI）。 |
| `agent_platform/adapters/evidence_collect.py` | M2-P1 六域证据收编扫描器（真源只读，只写证据仓）。 |
| `agent_platform/adapters/heartbeat.py` | Paper 引擎心跳采集适配器（Paperclip 心跳对接第一刀，B 路）。 |
| `agent_platform/adapters/idempotency_audit.py` | M0 P3 幂等基线只读审计器。 |
| `agent_platform/adapters/lineage_freshness.py` | lineage_freshness：血缘新鲜度维度（P1-A，纯函数无 IO 核心）。 |
| `agent_platform/adapters/replay_query.py` | M1 统一事件回放查询层（全只读）。 |
| `agent_platform/adapters/sim_market_readonly.py` | SIM_MARKET 独立只读策略适配器。 |
| `agent_platform/adapters/strategy_replay.py` | strategy_replay：strategy 判决 × 影子账本 回放聚合视图（K-ORG-167 第三批）。 |
| `agent_platform/adapters/task_adapter.py` | TaskStore 与 legacy devtask 账本的只读双读适配器。 |
| `agent_platform/adapters/trace_link.py` | trace_link：投研链 trace 贯通映射层（M4-P1） |
| `agent_platform/adapters/unified_projection.py` | M1 统一投影只读聚合器（门户读侧唯一数据面）。 |
| `agent_platform/adapters/usage_ledger.py` | M2-P4 统一模型使用账本（全只读聚合器）。 |
| `agent_platform/analysis_digest.py` | 多角色分析摘要（2026-10-30 WO-INV-POOL-ROLES）。 |
| `agent_platform/bridge_inbox/processed/20261018_sma20_rsi14/strategy_20261018_sma20_rsi14.py` | Codex 试点策略：SMA20 趋势过滤 + RSI14 超买超卖双向门（军团-M2）。 |
| `agent_platform/bridge_inbox/prod_dispatch.py` | bridge_inbox/prod_dispatch.py —— 生产派单器：把 inbox 待办卡接到 kanban（闭环 ①②）。 |
| `agent_platform/bridge_inbox/seat_receipt.py` | bridge_inbox/seat_receipt.py —— 按席位路由的回执闭环工具（SOP §七 落地）。 |
| `agent_platform/bridge_inbox/verify_prod_dispatch.py` | verify_prod_dispatch.py —— prod_dispatch.py 独立验收脚本（黄忠，t_635db28c）。 |
| `agent_platform/command_hq/__init__.py` | — |
| `agent_platform/command_hq/consensus.py` | 指挥部 W-C3：讨论共识判定 + 飞书定版卡 dry-run + 决策回写（K-ORG-20261101-HQCONS）。 |
| `agent_platform/command_hq/execution_gate.py` | HQ L0/L1 执行门（W-C4，K-ORG-20261101-HQEXEC）。 |
| `agent_platform/command_hq/orchestrator.py` | HQ 指挥部编排器 MVP（W-C2，K-ORG-20261101-HQORCH）。 |
| `agent_platform/command_hq/role_contract.py` | 指挥部输出契约 RoleOpinion v1（2026-11-01 K-ORG-20261101-HQROLE / 专项计划 §3.2）。 |
| `agent_platform/command_hq/roles.py` | 指挥部五角色适配器：田丰/诸葛亮/赵云/黄忠/关羽（2026-11-01 K-ORG-20261101-HQROLE）。 |
| `agent_platform/conf_calibration.py` | D1 自报置信度后验校准探针（K-STOCK-086，方案 085-P0-B）。 |
| `agent_platform/contracts/__init__.py` | 统一研究、决策与模拟执行契约。 |
| `agent_platform/contracts/ifs.py` | IFS v1 统一 envelope / error 适配器（F1，WO-IFS-SCHEMA-20261103）。 |
| `agent_platform/contracts/objects.py` | M1 统一对象模型补齐：WorkItem / Artifact / Approval。 |
| `agent_platform/contracts/sim_market.py` | SIM_MARKET 只读数据契约。 |
| `agent_platform/d1_calibration.py` | D1 置信度校准（P1，2026-11-01 WO-D1-CALIB-20261101）。 |
| `agent_platform/d1_daily.py` | D1（鲁肃）部门日报只读聚合（P1，2026-11-01 WO-D1-DAILY-20261101）。 |
| `agent_platform/d1_debate_quality.py` | D1 辩论质量评估（P1，2026-11-01 WO-D1-DEBATEQ-20261101）。 |
| `agent_platform/d1_decision.py` | D1 最终裁决核心（P0，2026-11-01 WO-D1-DECISION-20261101）。 |
| `agent_platform/d1_handoff.py` | D1 交棒回执（P1，2026-11-01 WO-D1-HANDOFF-20261101；v2 2026-11-03 WO-IFS-HANDOFF-20261103）。 |
| `agent_platform/d1_meeting.py` | D1 投研会运行时（P0，2026-11-01 WO-D1-MEETING-20261101）。 |
| `agent_platform/data/shadow/diff_ledger.py` | diff 影子账本基线快照与当前账本，输出当日新增行摘要 |
| `agent_platform/debate_pipeline/__init__.py` | 多AI博弈流水线（蓝图 §8.3 M1-M3，CMP-171）。 |
| `agent_platform/debate_pipeline/_paths.py` | debate_pipeline 公共 path 引导：让模块既可作包导入也可独立脚本运行。 |
| `agent_platform/debate_pipeline/ledger.py` | M3 台账闭环：debates.jsonl → 结论回写 → 裁决派单 → 统计（蓝图 §8.3 M3，CMP-171）。 |
| `agent_platform/debate_pipeline/orchestrator.py` | M2 辩论编排：议题包 → 红蓝对辩 → 评委评分（蓝图 §8.3 M2，CMP-171）。 |
| `agent_platform/debate_pipeline/topic_pack.py` | M1 议题接线：问题条目 → 争议议题包（蓝图 §8.3 M1，CMP-171）。 |
| `agent_platform/decision_outcomes.py` | D1 决策 outcome 台账（只读 sidecar，2026-10-29 · 鲁肃复盘整改 #2）。 |
| `agent_platform/docs/audit/2026-12-03_scan_dangling_refs.py` | org.json × skill_registry 悬空引用普查脚本（CMP-278，只读） |
| `agent_platform/domains/__init__.py` | M1 业务域写侧接线包。 |
| `agent_platform/domains/academy_wiring.py` | M1 业务域写侧接线 · Academy（研究院）。 |
| `agent_platform/domains/dev_wiring.py` | M1 软件开发域接线（域 #5）· TaskStore done 验收门。 |
| `agent_platform/domains/devtask_wiring.py` | M1 软件开发域接线 · devtask 工单线（与 dev_wiring.py 职责切分）。 |
| `agent_platform/domains/gzh_wiring.py` | M1 业务域写侧接线 · GZH（自媒体）首发。 |
| `agent_platform/domains/intel_wiring.py` | M2-P3 情报裁决域：血缘断链 → 情报决策清单（Agent 建议权 + 人工裁决权）。 |
| `agent_platform/domains/invest_wiring.py` | M1 业务域写侧接线 · Invest（股票投研）。 |
| `agent_platform/domains/knowledge_wiring.py` | M2-P2 统一记忆入口：候选知识评审流。 |
| `agent_platform/domains/personal_wiring.py` | M1 个人协同域接线 · schedules 受控写路径（域 #3）。 |
| `agent_platform/domains/pitch_wiring.py` | M1 路演 PPT 域接线（域 #4）· decks 受控状态机。 |
| `agent_platform/domains/portfolio_risk_wiring.py` | 策略结论到组合预算/风险授权请求的只读边界。 |
| `agent_platform/domains/skill_wiring.py` | M2-P3 统一 Skill 目录：跨部门复用动作的注册表。 |
| `agent_platform/engine/__init__.py` | agent_platform.engine：投研团队 DSL 引擎（K-STOCK-004） |
| `agent_platform/engine/anonymous_review.py` | 匿名横评（WO-LEGION-S25 · 进化层 Z3）。 |
| `agent_platform/engine/approvals.py` | M1 统一审批注册表（ApprovalStore）。 |
| `agent_platform/engine/artifacts.py` | 统一产物登记仓（M3-P1）。 |
| `agent_platform/engine/checkpoints.py` | checkpoint + trace 落 SQLite（K-STOCK-004，PoC 本地版） |
| `agent_platform/engine/decision_policy.py` | DecisionPolicy（2026-10-30 WO-D1-EVIDENCE，规则门外置）。 |
| `agent_platform/engine/deepseek.py` | DeepSeek 云端推理客户端（工具级 llm-deepseek · WO-LEGION-LLMDEEPSEEK-20261026）。 |
| `agent_platform/engine/emp_numbering.py` | 军团员工编号契约（v1）——工号与编制号的唯一发号器 |
| `agent_platform/engine/evidence.py` | 统一证据仓（M2-P1）。 |
| `agent_platform/engine/evidence_bundle.py` | EvidenceBundle（2026-10-30 WO-D1-EVIDENCE，执行"无证据不调 D1"）。 |
| `agent_platform/engine/evidence_raw.py` | EvidenceBundle raw-ref 采集（2026-10-31 WO-EVIDRAW，K-ORG-20261031-EVIDRAW）。 |
| `agent_platform/engine/evolve_pipeline.py` | 进化层端到端流水线（WO-LEGION-S27）。 |
| `agent_platform/engine/experience_store.py` | 经验入库（WO-LEGION-S26 · 进化层 Z4）。 |
| `agent_platform/engine/experiment_card.py` | 对照实验卡（WO-LEGION-S24 · 进化层 Z2）。 |
| `agent_platform/engine/idem_hook.py` | 双轨幂等 Hook（M0 P4）。 |
| `agent_platform/engine/idempotency.py` | 统一 IdempotencyRecord 账本（M0 P3）。 |
| `agent_platform/engine/interpreter.py` | 投研团队 DSL 解释器 v0（K-STOCK-004） |
| `agent_platform/engine/l4_artifact.py` | L4 established 的 artifact_ref 必需校验（2026-10-31 WO-L4-M4-HARDEN-20261031）。 |
| `agent_platform/engine/l4_provider.py` | L4 定性来源接口（2026-10-31 WO-D1-L4SOURCE）。 |
| `agent_platform/engine/llm.py` | LLM 绑定层：Ollama 客户端 + MODEL_PROFILES 自动路由 + NovaMax 特种 + 降级三态 |
| `agent_platform/engine/lookahead_guard.py` | 防穿越断言（WO-LEGION-S23 · 进化层 Z5）。 |
| `agent_platform/engine/memory.py` | 四级 namespace 记忆层（K-STOCK-003 §5.2 的本地 PoC 落地版） |
| `agent_platform/engine/openclaw_cli.py` | OpenClaw CLI 桥（军团侧复用，2026-10-26 WO-LEGION-ZHUGE-8796OC）。 |
| `agent_platform/engine/org_audit.py` | 编制完整性审计（WO-LEGION-S34）—— 只读，回答「这个军团到底有多少人、谁在干什么」。 |
| `agent_platform/engine/org_enroll.py` | Agent 编制工具（WO-LEGION-S33）——把「部门要加一个新 Agent」从纸面变成可执行。 |
| `agent_platform/engine/org_migrate.py` | 档案迁入部门档案表（WO-LEGION-S43）——把散在 chief 块 / team_*.json 的档案落到标准位。 |
| `agent_platform/engine/org_profiles.py` | 档案索引（WO-LEGION-S41）——「某席位到底有没有档案、绑的是哪个模型」的唯一口径。 |
| `agent_platform/engine/org_rename.py` | 中文名迁移（WO-LEGION-S43）——「重名 4 对」的消歧通道。 |
| `agent_platform/engine/perf_ledger.py` | 绩效账本（M4-P4）：eval_shadow J2 后验收益沉淀 + intel 阵容校准反馈。 |
| `agent_platform/engine/quant_double_knife.py` | Double-knife signal prototype for A-share daily selection. |
| `agent_platform/engine/quant_double_knife_entry.py` | Minute-level entry confirmation for double-knife daily candidates. |
| `agent_platform/engine/regime_roster.py` | Regime 阵容选择器（M4-P3）：StrategyAgent 的 Regime→profile 落账层。 |
| `agent_platform/engine/router.py` | SmartRouter 智能模型路由器（10-18 老田拍板：自动思考该用什么模型） |
| `agent_platform/engine/shadow_long_cycle.py` | SHADOW 长周期验证与证据聚合（只读入口）。 |
| `agent_platform/engine/shadow_strategies.py` | 军团 shadows 三策略移植（K-ORG-167 第二批）——首批 StrategyAgent 插件。 |
| `agent_platform/engine/shadow_strategy_runner.py` | 独立的 SHADOW 验证入口。 |
| `agent_platform/engine/signature_guard.py` | 进化链签名守卫（WO-LEGION-P0FIX-20261026 · P0-3，渐进式）。 |
| `agent_platform/engine/strategy_config.py` | 策略显式 JSON 配置清单与运行前安全校验。 |
| `agent_platform/engine/strategy_discovery.py` | 显式策略清单驱动的 StrategyAgent 发现与装配。 |
| `agent_platform/engine/strategy_evaluation.py` | 独立多策略结果仲裁与增量评价。 |
| `agent_platform/engine/strategy_promotion.py` | 独立策略生命周期晋级门。 |
| `agent_platform/engine/strategy_registry.py` | strategy 域骨架（第十一域，K-ORG-167）——军团方案仓库路线拍板落 AP。 |
| `agent_platform/engine/strategy_runtime.py` | 策略 Agent 最小运行时隔离门。 |
| `agent_platform/engine/strategy_scheduler.py` | 独立多策略并行调度器。 |
| `agent_platform/engine/tasks.py` | 任务单系统（K-ORG-010 P2-1）：跨部门协作的唯一通道——禁直读记忆，只走任务单 |
| `agent_platform/engine/team_exec.py` | 团队执行账与结果摘要（2026-10-30 WO-INV-TEAM-ENGINE2）。 |
| `agent_platform/engine/team_schema.py` | 菜鸟团队分析结构化输出移植（2026-10-30 WO-INV-CAINIAO-PORT）。 |
| `agent_platform/engine/tools.py` | 数据工具层 v1（K-STOCK-004）：腾讯免费行情接口，零 token 依赖 |
| `agent_platform/eval_shadow.py` | 影子运行评估（蓝图 v2 三判据）——数据攒够 5 交易日后运行 |
| `agent_platform/evals/incident_to_test.py` | 事故→回归草稿：从 dev_events 抽 guard_fail/blocked，生成待评审回归用例草稿。 |
| `agent_platform/evals/judge.py` | LLM-as-judge（带每日预算 + 确定性降级，不伪造分数）。 |
| `agent_platform/evals/run_evals.py` | 赵云评估飞轮：跑行为目录，产出 session/trace/span 三层指标。 |
| `agent_platform/examples/strategy_example_momentum.py` | 只读动量 StrategyAgent 示例。 |
| `agent_platform/gateway/__init__.py` | 军团门面包（WO-LEGION-S21）：对外稳定接口的唯一入口。 |
| `agent_platform/gateway/envelope.py` | 军团对外信封规约（WO-LEGION-S21）。 |
| `agent_platform/gateway/inbox_gateway.py` | 任务投递门面（WO-LEGION-S21）。 |
| `agent_platform/gateway/inbox_offline.py` | WO-FS-157: 离线派单状态契约。禁止接真 inbox、网络、消息或交易。 |
| `agent_platform/gateway/internal_notify.py` | 内部流转通知统一适配器：所有内部生产者 → inbox_gateway。 |
| `agent_platform/gateway/llm_gateway.py` | LLM 稳定门面（WO-LEGION-S21）。 |
| `agent_platform/gateway/osleg_consumer.py` | OSLINK-W4 8795 消费者 worker 骨架（K-QUANT-20261026-OSLEG-CONSUMER）。 |
| `agent_platform/gateway/osleg_http_api.py` | OSLINK-W4 通道② 8795 HTTP 端点层 + 鉴权（离线 / 隔离 store / 不启端口）。 |
| `agent_platform/gateway/serve.py` | 军团门面 HTTP 服务（WO-LEGION-S21）。 |
| `agent_platform/gateway/sign_gate.py` | gateway/sign_gate.py —— 运行时签字闸判定模块（SIGN-GATE-ORDER-v1 G1）。 |
| `agent_platform/governance_review.py` | governance_review — 治理岗「按需复核」的调用方（C3 方案落地）。 |
| `agent_platform/hermes_bridge.py` | D1 ↔ Hermes stock-data 只读 MCP 数据桥（2026-10-30 WO-D1-HERMES-BRIDGE）。 |
| `agent_platform/ide_release_info.py` | IDE release artifact 只读信息：/api/ide/version 的唯一数据源。 |
| `agent_platform/intel_ab_harness.py` | 情报 A/B 隔离运行器（WO-INTEL-ABHARNESS-20261031 / task-20）。 |
| `agent_platform/intel_context.py` | N1 情报上下文：reviewed JEV → news_event（2026-10-31 WO-INTEL-N1AB / task-13）。 |
| `agent_platform/intel_inbox/intel_inbox.py` | 满宠每日情报收件箱（方案B 文件收件箱上行·受理席）。 |
| `agent_platform/intel_inbox/test_intel_inbox.py` | 满宠每日情报收件箱受理席测试（全临时目录，零触碰真实 inbox/ledger）。 |
| `agent_platform/legion_command/__init__.py` | — |
| `agent_platform/legion_command/answer_card.py` | AnswerCard v1 —— 五角色四模型答案卡契约（deliverables/2026-12-07_五角色四模型答案卡最优方案_v1.md §三）。 |
| `agent_platform/legion_command/case_api.py` | Case 服务端文件存储 v1（8796 本地 API 的领域层）。 |
| `agent_platform/legion_command/case_orchestrator.py` | Case 服务端编排 v1：田丰汇总 → 5角色并行 → 会议 → 方案。 |
| `agent_platform/legion_command/credential_catalog.py` | 统一凭据目录：JEV / 数据接口 / 飞书 等业务凭据的统一展示（只读，不复制明文）。 |
| `agent_platform/legion_command/evidence.py` | Phase C：evidence artifact（run manifest）。 |
| `agent_platform/legion_command/governance_kpi.py` | 治理 KPI 聚合（只读；供 8796 `GET /api/governance/kpi`）。 |
| `agent_platform/legion_command/hermes_auth.py` | Hermes WebUI 认证客户端（Phase B1）。 |
| `agent_platform/legion_command/hermes_health.py` | Hermes 8787 会话感知健康探针（2026-10-31 · 24h 审计项）。 |
| `agent_platform/legion_command/hermes_orchestrator.py` | Hermes orchestrator：A0/席位先规划，OH 只执行。 |
| `agent_platform/legion_command/hq_acceptance.py` | 验收会证据聚合：测试基线 + 红队最新 + 黄忠最新验收单 + 日更验收汇总（只读，缺件 fail-visible）。 |
| `agent_platform/legion_command/hq_agenda.py` | 会前议程 v1（P1）：收编 8798 议会厅的议题/留言/预约（只读）+ 留言追加。 |
| `agent_platform/legion_command/hq_meeting.py` | 指挥部会议 v2（P0）：五席晨会/作战会/验收会 纪要 + 订单派单。 |
| `agent_platform/legion_command/hq_stats.py` | 会议看板（P2）：闭环率/跑偏检测/回放（只读）。 |
| `agent_platform/legion_command/ide_context.py` | IDE 上下文引擎：repo map + 词法检索 + 预算压缩。 |
| `agent_platform/legion_command/ide_fs.py` | IDE 调试通道只读文件工具：list_dir / read_file / search。 |
| `agent_platform/legion_command/ide_worktree.py` | OH 工单闭环：worktree 自动准备 / diff / 确认提交。 |
| `agent_platform/legion_command/intent.py` | 军团 OS · 席位意图卡契约（v1）——**现役实现（8796 /api/intent 唯一数据源）** |
| `agent_platform/legion_command/keypool.py` | 三席多 Key 池（田丰/赵云/诸葛亮）— 存储/测试/切换/自动切换。 |
| `agent_platform/legion_command/mailbox_api.py` | legion_command/mailbox_api.py —— Agent 内部流转邮箱 API（8796 域层）。 |
| `agent_platform/legion_command/mcp_bridge.py` | Tushare MCP 工具桥（streamable-http JSON-RPC）。 |
| `agent_platform/legion_command/mission_dispatch.py` | Mission Dispatcher（阶段1）：只做 dry-run 派工计划，不建 worktree、不改代码。 |
| `agent_platform/legion_command/mission_evolver.py` | Mission 阶段3：结果采集 → 经验候选 → 策略建议。 |
| `agent_platform/legion_command/mission_planner.py` | Mission Planner（阶段1）：一份文档 → 任务 DAG → plan.json。 |
| `agent_platform/legion_command/mission_worker.py` | 阶段4-1 Worker：自动接单低风险任务，在 worktree 用 LLM 生成文件改动并提交。 |
| `agent_platform/legion_command/model_allocator.py` | 任务感知模型分配：任务/角色 → 本地 / 云端 / GPT-6。 |
| `agent_platform/legion_command/model_prefs.py` | 研发板块模型手动切换偏好：agent → model 别名。 |
| `agent_platform/legion_command/oh_auth.py` | C1：8796 的 OH 写/执行入口准入（门户 session 或能力令牌）。 |
| `agent_platform/legion_command/openhands_engine.py` | 方案 A：OpenHands Agent Server 适配层（原生会话 API）。 |
| `agent_platform/legion_command/planner_rules.py` | Planner rules from signed experience + A/B comparison. |
| `agent_platform/legion_command/redact_outbound.py` | 出网脱敏工具（P0-2）：A0 desc / 诸葛 diff / 测试输出在发往云端模型前分类与脱敏。 |
| `agent_platform/legion_command/safe_http.py` | 安全 urlopen（legion_command 树入口）：scheme allowlist + 回环禁代理。 |
| `agent_platform/legion_command/seat_router.py` | seat_router：模型别名 + 席位路由表 + 虚拟 Key（网关统一接入层）。 |
| `agent_platform/legion_command/serve.py` | 军团指挥界面套件 HTTP 服务（WO-LEGION-S22）。 |
| `agent_platform/legion_command/snapshot.py` | 军团指挥界面套件（WO-LEGION-S22）：快照聚合器。 |
| `agent_platform/legion_command/tianfeng_view.py` | 田丰（A0）· 产品/研发席前端视图聚合（只读，供 8796 `/api/tianfeng`）。 |
| `agent_platform/legion_command/zhaoyun_cap2.py` | 赵云能力二期：审批闭环 / 能力自检 / 模型路由 / 任务干预 / 记忆策展 / 使用留证。 |
| `agent_platform/legion_command/zhaoyun_debate.py` | 辩论视图（zhaoyun 接口用）：子进程调 py312 tools/zhuge_debate.py（只读）。 |
| `agent_platform/legion_command/zhaoyun_drill.py` | 赵云 · 能力下钻与调整请求（治理席，只读为主 + 请求型动作）。 |
| `agent_platform/legion_command/zhaoyun_quant.py` | 量化只读视图（zhaoyun 页面/接口用）：调 py312 的 tools/quant_readonly.py（只读）。 |
| `agent_platform/legion_command/zhaoyun_view.py` | 赵云 · 治理席前端视图聚合（只读，供 8796 `/api/zhaoyun`）。 |
| `agent_platform/legion_command/zhaoyun_wargame.py` | 兵棋视图（zhaoyun 接口用）：子进程调 py312 tools/zhuge_wargame.py（只读）。 |
| `agent_platform/legion_ide/__init__.py` | 军团 Agent IDE 独立形态（legion_ide）。 |
| `agent_platform/legion_ide/cap_token.py` | 零界本地能力令牌（Phase A）：无状态 HMAC，scope + task + TTL。 |
| `agent_platform/legion_ide/exec_runner.py` | IDE 受控执行（R2）：命令白名单 + 超时/输出上限 + 环境净化。 |
| `agent_platform/legion_ide/exec_sandbox.py` | LDE exec 进程隔离层（Windows Job Object）· fail-closed。 |
| `agent_platform/legion_ide/patchset_journal.py` | LDE patchset 事务磁盘 journal / 崩溃恢复（P0 事务崩溃一致性，2026-10-31）。 |
| `agent_platform/legion_ide/rw_guard.py` | IDE 可写/可执行 · 作用域 / 工单锁 / 会话 / 审计（R0 骨架，D1/D3/D4=A）。 |
| `agent_platform/legion_ide/serve.py` | 军团 Agent IDE · 独立形态服务（legion_ide）· v2（R0+R1+R2）。 |
| `agent_platform/legion_ide/undo_store.py` | LDE undo 持久化：content-addressed 旧内容 + 记录文件。 |
| `agent_platform/legion_ide/writer.py` | IDE 受控编辑（R1）：读/写 worktree 内文件 + 变更摘要（不碰 git index）。 |
| `agent_platform/legion_mcp/__init__.py` | 赵云 MCP 包：零依赖 stdio JSON-RPC 客户端 + 只读工具注册表。 |
| `agent_platform/legion_mcp/client.py` | MCP stdio 客户端（零依赖）：初始化握手 / tools/list / tools/call / 超时。 |
| `agent_platform/legion_mcp/http_client.py` | MCP Streamable HTTP 客户端（零依赖）：POST JSON-RPC，兼容 JSON 与 SSE 响应。 |
| `agent_platform/legion_mcp/registry.py` | 赵云 MCP 工具注册表：服务器配置加载 / 探测 / 白名单调用（只读）。 |
| `agent_platform/legion_mcp/server.py` | MCP stdio JSON-RPC 服务端通用实现（零依赖，stdlib）。 |
| `agent_platform/llm_tier.py` | llm_tier — 本地模型分级调用封装（9b/35b 快判 → 32B 复核）。 |
| `agent_platform/memory/__init__.py` | 赵云 MCP 包记忆 v2 测试。 |
| `agent_platform/memory/store.py` | 赵云记忆 v2：四层记忆（working/episodic/semantic/procedural）+ 混合检索 + 检索评测。 |
| `agent_platform/memory/vector.py` | 记忆 v2 向量升级（可选）：fastembed 语义重排 + sqlite-vec 索引，失败自动降级。 |
| `agent_platform/model_apply/__init__.py` | 模型覆盖 L2 生效编排包。 |
| `agent_platform/model_apply/apply.py` | 模型覆盖生效编排（L2 门控）：只生成计划 + 落审批 marker，**不自动改真源/不自动重启**。 |
| `agent_platform/monday_checkpoint.py` | M5 刀 4：周一观察点护航巡检（2026-10-17 规划 81dda30）。 |
| `agent_platform/morning_check.py` | 影子期晨检一键脚本（K-STOCK-016）：每天早上一条命令核对隔夜自动化产出 |
| `agent_platform/notify/__init__.py` | 赵云通知包。 |
| `agent_platform/notify/flush_outbox.py` | outbox 补发 runner：把 data/outbox 内 status=queued 的消息经飞书 webhook 重发。 |
| `agent_platform/notify/outbox.py` | 通知 outbox + 飞书审批卡片生成（默认只落 outbox，不假装发送）。 |
| `agent_platform/notify/test_outbox_routing.py` | outbox 路由纪律回归测试（老田 2026-11-10 裁定）。 |
| `agent_platform/observability/genai.py` | Agent 可观测：OpenTelemetry GenAI 语义约定适配层（默认关闭）。 |
| `agent_platform/observability/trace.py` | 赵云可观测：最小 trace/span 存储（stdlib sqlite3，字段兼容 OTel GenAI semconv）。 |
| `agent_platform/observe_point_review.py` | 周一观察点复查执行器（K-ORG 预约 2026-10-18 19:1x 条目的机械化执行件）。 |
| `agent_platform/observe_review_task.py` | 观察点复查计划任务 wrapper（ObservePointReviewOnce，OneTime 17:50）。 |
| `agent_platform/onboard_agent.py` | 数字军团入职工具 v0.1（K-ORG-117 一批交付） |
| `agent_platform/paper/__init__.py` | — |
| `agent_platform/paper/entry_policy.py` | Paper 入口策略（IFS v1 F4，2026-11-03 WO-IFS-PAPER-20261103）。 |
| `agent_platform/paper/exchange_facade.py` | Paper Exchange facade（只读路由，不迁移账）—— WO-EXCHANGE-FACADE-20261031，Phase 1-C。 |
| `agent_platform/paper/exchange_gateway.py` | Paper Exchange Gateway（只读路由接入）—— WO-EXCHANGE-GATEWAY-20261031，Phase 2-C。 |
| `agent_platform/paper/paper_book.py` | 纸面组合账本（paper MVP，2026-10-30 WO-INV-PAPER-MVP）。 |
| `agent_platform/paper/risk_gate.py` | paper MVP 风控门（2026-10-30 WO-INV-PAPER-MVP）。 |
| `agent_platform/paper/tenant_model.py` | 模拟交易所多租户/账户契约纯模型（2026-10-31 WO-PAPER-TENANT-20261031，Phase 0-C）。 |
| `agent_platform/paper/trade_receipt.py` | Paper 交易回执（trade receipt，IFS v1 F4；WO-IFS-PAPER-20261103）。 |
| `agent_platform/policy/__init__.py` | Agent 运行时策略包（policy）。 |
| `agent_platform/policy/agent_policy.py` | Agent 工具调用运行时策略引擎 v0（P0 治理，2026-11-01 · WO-AGENT-POLICY-V0-20261101）。 |
| `agent_platform/portfolio_composer.py` | 组合计划器（2026-10-30 WO-INV-POOL-COMBO）。 |
| `agent_platform/prompt_governance.py` | prompt_governance — 治理岗 prompt 模板（可导入）。 |
| `agent_platform/recommendation_pool.py` | 司马徽（ACAD1）推荐池 M1（2026-10-30 WO-INV-RECOMMEND-POOL）。 |
| `agent_platform/repair/__init__.py` | 关羽修复车道包。 |
| `agent_platform/repair/lane.py` | 关羽修复车道 v1：事故/失败 triage → 批次 → pytest 运行 → 留证。 |
| `agent_platform/replay.py` | 辩论回放 CLI（K-STOCK-007）：lineage 人工抽查工具，三判据 J3 的配套 |
| `agent_platform/research/__init__.py` | 赵云只读研究包。 |
| `agent_platform/research/web.py` | 只读 Web 取证：SSRF 防护 + 域名白名单 + 24h 缓存 + 每日预算 + 来源引用。 |
| `agent_platform/research_plan.py` | D1 投研工作台数据合同（2026-10-30 WO-D1-RESEARCH）。 |
| `agent_platform/router.py` | 军团任务路由器 v0.1（K-ORG-119 批1） |
| `agent_platform/run_invest.py` | 投研部执行入口（K-STOCK-004） |
| `agent_platform/run_shadow.py` | 5 日影子运行账本（K-STOCK-004 蓝图 v2 判据的数据采集端） |
| `agent_platform/safe_urlopen.py` | 安全 urlopen：仅允许 http/https scheme（防 file:// / 自定义 scheme）。 |
| `agent_platform/sandbox/__init__.py` | 赵云沙箱包。 |
| `agent_platform/sandbox/runner.py` | 本地受限沙箱：隔离 cwd / 净环境 / 超时 / 输出限额，执行技能 verify（只读验证）。 |
| `agent_platform/sector_regime.py` | 板块/行业 regime（2026-10-30 WO-METHODS-EXIT）。 |
| `agent_platform/skills/backup-bundles/scripts/verify.py` | verify: backup-bundles（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/case-sign-chain/scripts/verify.py` | verify: case-sign-chain（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/council-hall/scripts/verify.py` | verify: council-hall（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/docs-archive/scripts/verify.py` | verify: docs-archive（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/experience-write/scripts/verify.py` | verify: experience-write（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/governance-ai/scripts/verify.py` | verify: governance-ai（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/guanyu-phone-connect/scripts/verify.py` | 关羽 · iPhone 真机连接技能的自验。 |
| `agent_platform/skills/guanyu-phone-connect/scripts/verify_accept.py` | 关羽「连接手机」技能 · 验收 |
| `agent_platform/skills/harness-runner/scripts/verify.py` | verify: harness-runner（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/health-card/scripts/verify.py` | verify: health-card（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/huangzhong/scripts/verify.py` | verify: 黄忠验收守门技能（只读；缺件 fail-visible）。 |
| `agent_platform/skills/llm-deepseek/scripts/verify.py` | verify: llm-deepseek（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/lookahead-guard/scripts/verify.py` | verify: lookahead-guard（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/mutual-review/scripts/verify.py` | verify: mutual-review（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/t-approval-terminal/scripts/exclusive_check.py` | verify: t-approval-terminal 独占性与焊点核验（只读，手写，不被 build_skills.py 覆盖）。 |
| `agent_platform/skills/t-approval-terminal/scripts/verify.py` | verify: t-approval-terminal（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/t-decision-engine/scripts/verify.py` | verify: t-decision-engine —— 只读核验做T决策引擎的运行态。 |
| `agent_platform/skills/t-sanchao/scripts/verify.py` | verify: t-sanchao（长坂阵 · 独立手法）—— 只读核验，不写任何文件、不联网、不起服务。 |
| `agent_platform/skills/task-exit-audit/scripts/verify.py` | verify: task-exit-audit（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/task-launch-probe/scripts/verify.py` | verify: task-launch-probe（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/skills/worktree-hygiene/scripts/verify.py` | verify: worktree-hygiene（只读；由 build_skills.py 生成，勿手改） |
| `agent_platform/smoke_platform_endpoints.py` | ②③端点级真 HTTP 冒烟（临时端口 8092，不触碰 8091 生产进程）。 |
| `agent_platform/strategy_alpha_bridge.py` | ST1 策略旁路 → alpha/D1 上下文桥（2026-10-30 WO-INV-CHAIN）。 |
| `agent_platform/task.py` | 任务单 CLI（K-ORG-011）：open / ls / move |
| `agent_platform/technical_levels.py` | D1 研究化建仓水平（2026-10-31 WO-D1-PLAN-20261031）。 |
| `agent_platform/templates/strategy_agent_template.py` | 第一版可插拔策略 Agent 模板。 |
| `agent_platform/tests/conftest.py` | agent_platform 测试路径守卫（2026-10-30 P78）+ evidence 生产目录隔离（2026-10-31 M1）。 |
| `agent_platform/tests/smoke_test.py` | 冒烟测试（K-STOCK-004）：MockLLM 全链路 + 断言，临时目录不污染正式 data |
| `agent_platform/tests/test_a0_agent_p1.py` | A0 权威 binding 与成对判读审计字段的纯本地回归测试。 |
| `agent_platform/tests/test_a0_chief_evidence_fields.py` | A0 shadow 日报字段透传测试（2026-10-31 WO-D1-B123-20261031 / B3）。 |
| `agent_platform/tests/test_a0_evidence_judge.py` | a0_evidence_judge 单测（K-QUANT-20261026-A0EVJ）。 |
| `agent_platform/tests/test_a_phase_group_board.py` | A 阶段组级看板生成器测试（WO-A-STAGE-BOARD）。 |
| `agent_platform/tests/test_acad1_pool_contract.py` | ACL-103：ACAD1 池 ODCS 契约 v1.0.0 + agentPolicy 只读校验回归（ADR-018）。 |
| `agent_platform/tests/test_acad1_pool_route.py` | ACAD1 全池页路由契约（2026-11-03 WO-ACAD1-POOLROUTE-20261103）。 |
| `agent_platform/tests/test_academy_ops.py` | 研究院运营三件套测试（WO-LEGION-ACAD1-P0）。 |
| `agent_platform/tests/test_academy_role_attrs.py` | 研究院角色属性一致性（2026-10-29 A，WO-ACAD-ROLE-ATTR-20261029）。 |
| `agent_platform/tests/test_academy_wiring.py` | M1 Academy 域接线测试（离线 fixture）。 |
| `agent_platform/tests/test_agent_policy.py` | agent_policy 单测（P0 Agent 工具调用运行时策略引擎 v0 · WO-AGENT-POLICY-V0-20261101）。 |
| `agent_platform/tests/test_agent_sandbox.py` | Agent 沙箱/benchmark 测试（WO-AGENT-SANDBOX-20261027）。 |
| `agent_platform/tests/test_analyst1_a7a8.py` | A7 证据硬度分级 / A8 条件化待办 的回归测试。 |
| `agent_platform/tests/test_analyst1_answer_exam.py` | B 侧答卷工具回归：原生端点 / think:false / 解析失败如实记录 / 模型口径登记。 |
| `agent_platform/tests/test_analyst1_attribution.py` | 马谡六步归因首版回归测试：单源不立论 / 跨步互证 / 只读草稿 / 不批 status。 |
| `agent_platform/tests/test_analyst1_bridge.py` | Tests for the ANALYST1 (Ma Su) x Hermes bridge. |
| `agent_platform/tests/test_analyst1_dual_model_gate.py` | analyst1_dual_model_gate.py 的门控回归测试。 |
| `agent_platform/tests/test_anonymous_review.py` | WO-LEGION-S25 Z3 匿名横评测试。 |
| `agent_platform/tests/test_approval_card.py` | S2 审批卡构建测试。 |
| `agent_platform/tests/test_approval_control.py` | approval_control 测试：批准/驳回/幂等/未授权/自审阻断 + M4 多方签字。 |
| `agent_platform/tests/test_approval_control_m4_enforce.py` | M4 强制开关单测（2026-10-31 WO-M4-ENFORCE-PROBE-20261031）。 |
| `agent_platform/tests/test_approval_rollup.py` | tools/approval_rollup.py 测试（2026-10-31 WO-M4-SIGNERMAP-20261031）。 |
| `agent_platform/tests/test_approval_signers_wiring.py` | M4 签字角色映射接线测试（2026-10-31 WO-M4-SIGNERMAP-20261031）。 |
| `agent_platform/tests/test_approval_ws_wiring.py` | D3 接线冒烟测试：ws 卡片 approval:* 分支 + 动作注册表登记。 |
| `agent_platform/tests/test_approvals_registry.py` | M1-阶段二 Approval 注册表只读数据面测试（离线 fixture + 真实仓冒烟）。 |
| `agent_platform/tests/test_approvals_store.py` | ApprovalStore 幂等契约测试（M0 契约补齐：同键异参拒绝）。 |
| `agent_platform/tests/test_arch1_ops.py` | ARCH1 架构/技术债周巡检测试（WO-LEGION-ARCH1-PATROL）。 |
| `agent_platform/tests/test_artifacts.py` | ArtifactStore 契约测试（M3-P1：统一产物登记仓）。 |
| `agent_platform/tests/test_attribution_gap_report.py` | tools/attribution_gap_report.py 测试（WO-DRILL3-ATTRGAP）。 |
| `agent_platform/tests/test_audit2_guards.py` | pending 不推导水平 + levels 缓存 TTL 测试（WO-AUDIT2-FIX-20261031）。 |
| `agent_platform/tests/test_audit_20261028.py` | 2026-10-28 审计修复回归测试（WO-AUDIT-20261028-FIX）。 |
| `agent_platform/tests/test_authority_audit.py` | authority_audit 测试（WO-AUTHORITY-C3）。 |
| `agent_platform/tests/test_auto_hooks_import.py` | 17:10 自动钩子导入修复测试（2026-10-30 WO-INV-AUTO-FIX）。 |
| `agent_platform/tests/test_automation_supervisor.py` | automation_supervisor dry-run 测试（不触网）。 |
| `agent_platform/tests/test_batch_strategy_drill.py` | 批量新增策略 Agent 的 SHADOW 零主链改动演练。 |
| `agent_platform/tests/test_bind_analyst1_feishu.py` | bind_analyst1_feishu 的单元用例：全部在 tmp_path 内，绝不碰真实 ~/.hermes。 |
| `agent_platform/tests/test_bj_symbol.py` | 北交所符号映射测试（2026-10-30 WO-INV-BJ-POOL）。 |
| `agent_platform/tests/test_build_carrier_bindings_zb_native.py` | CMP-754 回归：staff 席的 ZeroBound 原生载体判定（口径出自 CMP-747）。 |
| `agent_platform/tests/test_business_adapter.py` | M0 P5 业务域投影适配器测试（离线 fixture）。 |
| `agent_platform/tests/test_cap_token.py` | Phase A 能力令牌测试。 |
| `agent_platform/tests/test_capability_self_audit.py` | 能力自检测试（WO-ZHAOYUN-CAP2）。 |
| `agent_platform/tests/test_case_api.py` | Case 服务端文件存储：原子/版本/列表/审批。 |
| `agent_platform/tests/test_case_orchestrator.py` | 服务端 Case orchestrator：5角色 → 会议 → 方案；审批/下发不自动做。 |
| `agent_platform/tests/test_check_crossplatform.py` | 跨平台静态门禁自测：门禁自己漏判比没有门禁更危险。 |
| `agent_platform/tests/test_check_observation_point.py` | check_observation_point 周一观察点一键巡检测试。 |
| `agent_platform/tests/test_check_trigger_chain.py` | check_trigger_chain 周一触发链前置自检测试。 |
| `agent_platform/tests/test_closeout_round.py` | P0-2 日终收口轮测试（WO-LEGION-P0FIX-20261026）。 |
| `agent_platform/tests/test_codex_bridge.py` | 军团 Codex bridge 测试（M1 校验器 + M2 试点注册）。 |
| `agent_platform/tests/test_command_hq_orchestrator.py` | K-ORG-20261101-HQORCH（W-C2）：指挥部编排器 MVP 测试（全 fake，无真实模型/执行）。 |
| `agent_platform/tests/test_command_hq_role_contract.py` | RoleOpinion v1 契约测试（2026-11-01 K-ORG-20261101-HQROLE；专项计划 §3.2）。 |
| `agent_platform/tests/test_command_hq_roles.py` | 五角色适配器测试（2026-11-01 K-ORG-20261101-HQROLE；专项计划 §3.1/§4 W-C1）。 |
| `agent_platform/tests/test_contracts.py` | 统一 contracts 基础契约测试。 |
| `agent_platform/tests/test_credential_trace.py` | adapters/credential_trace 交叉校验器单元测试（K-M1 审计补强）。 |
| `agent_platform/tests/test_credential_trace_audit.py` | _audit_credential_trace 交叉校验测试（tmp 独立仓，不碰真库）。 |
| `agent_platform/tests/test_d1_calibration.py` | D1 校准测试：①扩席门（tools/d1_calibration.py）；②置信度分桶校准 |
| `agent_platform/tests/test_d1_daily.py` | D1 部门日报测试（WO-D1-DAILY-20261101）。 |
| `agent_platform/tests/test_d1_data_fallback.py` | D1 data fallback 测试（WO-AUDIT-FIX-20261031）。 |
| `agent_platform/tests/test_d1_debate_quality.py` | D1 辩论质量评估测试（2026-11-01 WO-D1-DEBATEQ-20261101）。 |
| `agent_platform/tests/test_d1_decision.py` | D1 final_decision 核心测试（WO-D1-DECISION-20261101）。离线、纯文件。 |
| `agent_platform/tests/test_d1_decision_strict.py` | D1 决策 strict JSON 契约测试（2026-10-29 · 鲁肃复盘整改）。 |
| `agent_platform/tests/test_d1_evidence_policy.py` | D1 证据/规则门测试（2026-10-30 WO-D1-EVIDENCE）。 |
| `agent_platform/tests/test_d1_handoff.py` | D1 交棒回执测试（WO-D1-HANDOFF-20261101）。离线文件。 |
| `agent_platform/tests/test_d1_intel_evidence.py` | D1 决策记录接 reviewed 情报证据（INTEL_TO_D1 A/B）单测（WO-INTEL-D1EVID / task-16）。 |
| `agent_platform/tests/test_d1_json_contract.py` | 决策节点 JSON 契约 + LLM 生成元信息留存（10-17 隔离预演驱动的收口）。 |
| `agent_platform/tests/test_d1_l4_provider.py` | L4 provider 契约测试（含 2026-10-31 WO-L4-M4-HARDEN 的 artifact_ref 门）。 |
| `agent_platform/tests/test_d1_meeting.py` | D1 投研会运行时测试（WO-D1-MEETING-20261101）。离线文件。 |
| `agent_platform/tests/test_d1_outcome_daily.py` | D1 outcome 回填 + 校准日常 测试（WO-D1-OUTCOME-DAILY-20261031，离线）。 |
| `agent_platform/tests/test_d1_rehearsal_precheck.py` | D1 rehearsal 17:10 日常预检 离线测试（WO-D1-REHEARSAL-PRECHECK-20261031）。 |
| `agent_platform/tests/test_d1_research_mcp.py` | D1 research MCP 工具测试（WO-D1-HERMES-BRIDGE-20261030）。 |
| `agent_platform/tests/test_data_lineage.py` | 数据血缘 MVP 测试（WO-DATA-LINEAGE-20261027）。 |
| `agent_platform/tests/test_data_pipeline_probe.py` | data_pipeline_probe 测试（WO-SEAT-REAL-B2B）。 |
| `agent_platform/tests/test_debate_ledger.py` | M3 台账闭环单测（CMP-171 plan §5：append-only+幂等键 / 回写 / 派单演练 / 统计）。 |
| `agent_platform/tests/test_debate_orchestrator.py` | M2 辩论编排单测（CMP-171 plan §5：假收敛用例 / 轮次上限 / checkpoint / 载体异构）。 |
| `agent_platform/tests/test_debate_roles.py` | 控辩审契约测试（V2 思路 2 并入 / K-ORG-166，2026-10-18 老田拍板）。 |
| `agent_platform/tests/test_decision_outcomes.py` | D1 决策 outcome 台账单测（不联网）。 |
| `agent_platform/tests/test_decision_outcomes_pit.py` | decision_outcomes PIT/raw refs 增量测试（K-ORG-20261101-D1RAWPIT）。 |
| `agent_platform/tests/test_deepseek.py` | DeepSeek 客户端离线测试（WO-LEGION-LLMDEEPSEEK-20261026）。 |
| `agent_platform/tests/test_demo_guard.py` | M5-P2 演示隔离安全阀测试（刀2 验收门）。 |
| `agent_platform/tests/test_dept_cloud_bindings.py` | 部门负责人云端模型访问：绑定真源校验。 |
| `agent_platform/tests/test_dev_gate_warn_report.py` | tools/dev_gate_warn_report.py 测试（WO-DRILL4-GATEWARN · 2026-10-27）。 |
| `agent_platform/tests/test_dev_legion_ai_card.py` | LS-05 AI 席位卡测试。 |
| `agent_platform/tests/test_dev_legion_api.py` | LS-03 只读 API 契约测试（研发军团作战屏 v1）。 |
| `agent_platform/tests/test_dev_legion_metrics.py` | LS-04 聚合层测试：在制/指标/红线；与 API payload 一致性。 |
| `agent_platform/tests/test_dev_legion_quant_card.py` | LS-06 量化席位卡测试。 |
| `agent_platform/tests/test_dev_legion_real.py` | v1.1 真实量化聚合测试（LV-02/03/04）。 |
| `agent_platform/tests/test_dev_legion_risk_card.py` | LS-07 回测/风控卡测试。 |
| `agent_platform/tests/test_dev_legion_ui.py` | LS-08 前端框架测试：三件套/接口/区块/无自绘色值。 |
| `agent_platform/tests/test_dev_legion_v2_ui.py` | 曹操军团指挥台 v2 页面契约（2026-11-03 WO-CAOCAO-PAGE-20261103）。 |
| `agent_platform/tests/test_dev_metrics_daily.py` | dev_metrics_daily 测试（WO-P0-DEV8-METRICS）。 |
| `agent_platform/tests/test_dev_orchestrator.py` | dev_orchestrator MVP 测试（WO-HARNESS-O12）。 |
| `agent_platform/tests/test_dev_pitch_artifact_wiring.py` | M3-P2 dev/pitch 产线产物挂接测试（离线 fixture）。 |
| `agent_platform/tests/test_dev_route_audit.py` | tools/dev_route_audit.py 回归测试（工单 WO-DRILL1-ROUTEAUDIT）。 |
| `agent_platform/tests/test_dev_weekly_report.py` | tools/dev_weekly_report.py 测试（WO-LEGION-P0WRAP）。 |
| `agent_platform/tests/test_dev_wiring.py` | M1 软件开发域接线测试（TaskStore done 验收门）。 |
| `agent_platform/tests/test_devtask_approver.py` | 研发域最高权限 charter · devtask 审批署名测试（WO-AUTHORITY-B2）。 |
| `agent_platform/tests/test_devtask_contract.py` | O2 任务契约 2.0 测试（WO-HARNESS-O12）：devtask 可选字段落账与旧调用兼容。 |
| `agent_platform/tests/test_devtask_crossplatform_lock.py` | devtask 文件锁跨平台回归（K-RELEASE-20261106）。 |
| `agent_platform/tests/test_devtask_dev_gate.py` | WO-LEGION-DEVEXEC-20261027 devtask 研发试点门（dev_owner_gate）回归测试。 |
| `agent_platform/tests/test_devtask_owner_domain.py` | WO-TF-03 owner 落账校验回归测试（零生产写入）。 |
| `agent_platform/tests/test_devtask_sandbox.py` | devtask sandbox 开关测试（WO-SANDBOX-WIRE-20261027）。 |
| `agent_platform/tests/test_devtask_wiring.py` | M1 devtask 工单线接线测试（离线 fixture）。 |
| `agent_platform/tests/test_diff_baseline.py` | diff_baseline 账本基线对比测试。 |
| `agent_platform/tests/test_emp_numbering.py` | 员工编号契约（engine/emp_numbering.py）的守卫测试。 |
| `agent_platform/tests/test_eval_shadow.py` | eval_shadow J2 逐行后验修复测试（K-STOCK-397）。 |
| `agent_platform/tests/test_evals.py` | 评估飞轮测试（WO-EVAL-HARNESS）。 |
| `agent_platform/tests/test_event_adapter.py` | — |
| `agent_platform/tests/test_event_replay.py` | M1-③ 事件回放查询层测试（离线 fixture + 真实仓库只读冒烟）。 |
| `agent_platform/tests/test_evidence.py` | Phase C evidence artifact 测试（含 P0 证据链内嵌 prev_hash/record_hash）。 |
| `agent_platform/tests/test_evidence_bundle_raw_refs.py` | EvidenceBundle raw refs 测试（2026-10-31 WO-EVIDRAW）。 |
| `agent_platform/tests/test_evidence_collect.py` | M2-P1 证据仓 + 六域收编测试。 |
| `agent_platform/tests/test_evidence_raw_pit.py` | evidence_raw PIT（数据时点）测试（K-ORG-20261101-D1RAWPIT）。 |
| `agent_platform/tests/test_evolve_pipeline.py` | WO-LEGION-S27 进化层端到端流水线 + 指挥台进化视图测试。 |
| `agent_platform/tests/test_exchange_facade.py` | Paper Exchange facade 只读路由测试（WO-EXCHANGE-FACADE-20261031，Phase 1-C）。 |
| `agent_platform/tests/test_exchange_gateway.py` | Paper Exchange Gateway 只读路由接入测试（WO-EXCHANGE-GATEWAY-20261031，Phase 2-C）。 |
| `agent_platform/tests/test_exec_sandbox_failclosed.py` | K-ORG-20261031-SANDBOXFAILCLOSED：exec_sandbox Job Object 失败 fail-closed 单测。 |
| `agent_platform/tests/test_execution_gate.py` | HQ L0/L1 执行门测试（W-C4 / K-ORG-20261101-HQEXEC）。 |
| `agent_platform/tests/test_experience_store.py` | WO-LEGION-S26 Z4 经验入库测试。 |
| `agent_platform/tests/test_experiment_card.py` | WO-LEGION-S24 Z2 对照实验卡测试。 |
| `agent_platform/tests/test_gate3_verdict.py` | 门 3 独立复核工具（tools/gate3_verdict.py）的判据测试。 |
| `agent_platform/tests/test_gate_content_hash.py` | M3-P3 发布闸门 content_hash 绑定测试（批 A 发 B 拒绝）。 |
| `agent_platform/tests/test_gate_coverage_w5.py` | W5 fast gate 覆盖口径 + 关键链路漂移守卫（WO-LEGION-W5-GATE-20261031，2026-10-31）。 |
| `agent_platform/tests/test_gateway.py` | WO-LEGION-S21 军团门面测试：信封/LLM 门面/投递幂等/HTTP 端点。 |
| `agent_platform/tests/test_genai_otel.py` | D3：OTel GenAI 适配层单测（默认关 no-op + 字段映射 + span 包装）。 |
| `agent_platform/tests/test_gov_ai.py` | GOVAI-1 地基测试（WO-LEGION-GOVAI1-20261026）。 |
| `agent_platform/tests/test_gov_ai_case_bridge.py` | GOVAI-3 判例草稿签名链测试（WO-LEGION-GOVAI3-20261026）。 |
| `agent_platform/tests/test_gov_integ.py` | GOVINTEG（P1 消费接线 + P3 输入契约）测试。 |
| `agent_platform/tests/test_governance_clock.py` | 治理时钟测试（WO-LEGION-CLOCK-20261026）。 |
| `agent_platform/tests/test_governance_kpi.py` | 治理 KPI 聚合单测：board/health/gate/bandit/OSV/deadlines（注入目录，无网络）。 |
| `agent_platform/tests/test_gzh_artifact_wiring.py` | M3-P2 GZH 产线产物挂接测试（离线 fixture）。 |
| `agent_platform/tests/test_gzh_wiring.py` | M1 GZH 域接线测试（离线 fixture）。 |
| `agent_platform/tests/test_h1b_data_adapter.py` | H1b 数据适配层测试（只读 CSV 合成夹具；不依赖 parquet/pandas）。 |
| `agent_platform/tests/test_healthcheck_all.py` | test_healthcheck_all：聚合逻辑测试（不真跑五个工具）。 |
| `agent_platform/tests/test_heartbeat.py` | Paper 引擎心跳适配器测试（Paperclip 心跳对接第一刀，B 路）。 |
| `agent_platform/tests/test_hermes_auth.py` | B1 Hermes 认证客户端测试（本地桩，不打真实 8787）。 |
| `agent_platform/tests/test_hermes_auth_fallback.py` | hermes_auth 登录失败回退回归（2026-11-03 HermesUI 探活误报修复）。 |
| `agent_platform/tests/test_hermes_bridge.py` | D1 ↔ Hermes stock-data 桥测试（WO-D1-HERMES-BRIDGE-20261030）。 |
| `agent_platform/tests/test_hermes_health.py` | hermes_health 单测：登录门识别 / 会话优先 / 失败软降级（2026-10-31）。 |
| `agent_platform/tests/test_hermes_orchestrator.py` | Hermes orchestrator：A0 规划 → 是否执行 → OH 只执行。 |
| `agent_platform/tests/test_hermes_ui_probe.py` | HERMES_UI 探活工具测试（WO-HERMES-UI-REAL）。 |
| `agent_platform/tests/test_hq_acceptance.py` | 验收会证据 P1b 测试：gather/HTTP/纪要 acceptance 字段/前端标记 + 日更验收联动。 |
| `agent_platform/tests/test_hq_agenda.py` | 会前议程 P1 测试：收编只读/留言追加/HTTP 路由/前端标记。 |
| `agent_platform/tests/test_hq_consensus.py` | 指挥部 W-C3 测试（K-ORG-20261101-HQCONS）：共识判定/轮次去重/分歧聚类/ |
| `agent_platform/tests/test_hq_meeting.py` | 指挥部会议 v2 P0 测试：schema/校验/列表/派单/HTTP 路由/前端标记。 |
| `agent_platform/tests/test_hq_no_mojibake.py` | 会议纪要编码守卫（R12 D6）。 |
| `agent_platform/tests/test_hq_p2.py` | 会议 P2 测试：看板统计/跑偏/回放、赵云会议绑定覆盖、HTTP、前端标记。 |
| `agent_platform/tests/test_hq_reflux.py` | P1c 回流测试：会议事件/Phoenix trace/agenda 近事件/KINDS。 |
| `agent_platform/tests/test_huangzhong_hr.py` | HUANGZHONG HR 档案一致性测试（WO-HZ-HR-20261030）。 |
| `agent_platform/tests/test_huangzhong_mcp.py` | huangzhong_mcp 单测（只读工具面；不触碰真实 Hermes / Windows 任务）。 |
| `agent_platform/tests/test_ide_bundle_bootstrap.py` | fresh worktree 缺 gitignored IDE bundle 的引导/契约回归（2026-10-31 WO-QUAL-BUNDLE-20261031）。 |
| `agent_platform/tests/test_ide_context.py` | — |
| `agent_platform/tests/test_ide_enrich.py` | Agent IDE 组织架构富化测试（WO-IDE-ENRICH-20261026）。 |
| `agent_platform/tests/test_ide_extension_e2e.py` | P0-3/P0-4 浏览器 e2e（静态桩 + headless Edge，不触生产）。 |
| `agent_platform/tests/test_ide_release_artifact.py` | W1（2026-10-31）：E2E 只测 release artifact + live version/hash smoke（只读）。 |
| `agent_platform/tests/test_ide_release_info.py` | IDE release artifact 版本/哈希契约。 |
| `agent_platform/tests/test_ide_roles.py` | P0-2：LDE 写/执行角色门测试（本地 fallback + 角色拒绝 + 环境覆盖）。 |
| `agent_platform/tests/test_ide_rw.py` | IDE 可写/可执行 R0+R1+R2 测试（D1-D4 全 A）。 |
| `agent_platform/tests/test_ide_worktree.py` | — |
| `agent_platform/tests/test_idem_acceptance.py` | M0 P4 自动化验收：双轨接入 + 死信 + 人工恢复 + 崩溃窗口。 |
| `agent_platform/tests/test_idempotency.py` | 统一 IdempotencyRecord 与只读审计器测试（M0 P3）。 |
| `agent_platform/tests/test_identity_display_names.py` | F2 身份一致性：display_name 唯一、赵云治理/风控区分、视图与 registry 对齐。 |
| `agent_platform/tests/test_ifs_handoff.py` | IFS-HANDOFF：d1_handoff/v2 + watch_plan 消费器 + trigger 测试（WO-IFS-HANDOFF-20261103）。 |
| `agent_platform/tests/test_ifs_paper_chain.py` | IFS-PAPER：确认→paper 唯一入口与四 ID 链测试（WO-IFS-PAPER-20261103）。 |
| `agent_platform/tests/test_inbox_gateway_lifecycle.py` | OSLINK-P4 answered/delivered 生命周期测试（隔离树·待签）。 |
| `agent_platform/tests/test_inbox_offline.py` | WO-FS-157: all effects isolated to system-temp synthetic tickets. |
| `agent_platform/tests/test_intel_ab_harness.py` | 情报 A/B 隔离运行器单测（WO-INTEL-ABHARNESS-20261031 / task-20）。 |
| `agent_platform/tests/test_intel_context.py` | intel_context（reviewed JEV → N1 news_event）单测（WO-INTEL-N1AB / task-13）。 |
| `agent_platform/tests/test_intel_to_n1.py` | INTEL_TO_N1 A/B 接线测试（WO-INTEL-N1AB / task-13）：make_context 层。 |
| `agent_platform/tests/test_intel_wiring.py` | intel_wiring（情报裁决域）测试。 |
| `agent_platform/tests/test_internal_notify.py` | 内部通知适配器：统一投递到 inbox_gateway。 |
| `agent_platform/tests/test_interpreter_run_scope.py` | O6 P2b：engine Interpreter.run 的 run_scope + attempt 记录单测。 |
| `agent_platform/tests/test_invest_chain.py` | 量化交易部联调测试（2026-10-30 WO-INV-CHAIN）。 |
| `agent_platform/tests/test_invest_p0_align.py` | 量化交易部 P0 对齐测试（2026-10-29 WO-INV-P0-ALIGN）。 |
| `agent_platform/tests/test_invest_pool_combo.py` | 每日股票池→组合计划测试（2026-10-30 WO-INV-POOL-COMBO）。 |
| `agent_platform/tests/test_invest_staff_audit.py` | 鲁肃军团人员就位/模型/能力配置审计测试（2026-10-30 WO-INV-STAFF-AUDIT）。 |
| `agent_platform/tests/test_invest_staffing.py` | 鲁肃部门扩编与盯盘/交易分组断言（WO-INV-STAFF-20261030）。 |
| `agent_platform/tests/test_invest_wiring.py` | M1 Invest（股票投研）域接线测试（离线 fixture）。 |
| `agent_platform/tests/test_jev_ammo.py` | tests/test_jev_ammo.py —— JEV-2 弹药库回归锁（真库只读）。 |
| `agent_platform/tests/test_jev_exam_replace.py` | jev_exam.py --replace 重交能力回归测试。 |
| `agent_platform/tests/test_judge.py` | LLM-as-judge 测试（WO-EVAL-JUDGE）。 |
| `agent_platform/tests/test_keygen_script.py` | gen_principal_key.ps1 回归测试（WO-LEGION-KEYGENFIX-20261026）。 |
| `agent_platform/tests/test_kline_local_fallback.py` | kline_daily 本地 parquet 回退测试（WO-KLINE-LOCAL-20261030）。 |
| `agent_platform/tests/test_knowledge_wiring.py` | M2-P2 统一记忆入口测试。 |
| `agent_platform/tests/test_lcs1_h1b_caliber.py` | H1b 口径修复测试（task-40）：E1 涨停容差（H1 对齐）+ A 股 302 白名单。 |
| `agent_platform/tests/test_lcs1_h1b_exposure_regression.py` | H1b §5.2 暴露回归辅方法 测试（WO-LCS1-H1B-EXPOSURE-20261031，离线合成数据）。 |
| `agent_platform/tests/test_lcs1_h1b_harness.py` | LCS-1 H1b 回测骨架 测试（WO-LCS1-H1B-HARNESS-20261031，离线合成数据）。 |
| `agent_platform/tests/test_lcs1_h1b_neutralize.py` | H1b R2 中性化端点 测试（WO-LCS1-H1B-NEUTRAL-20261031，离线合成数据）。 |
| `agent_platform/tests/test_legion_command.py` | WO-LEGION-S22 军团指挥界面套件测试：快照聚合 + HTTP 端点 + dispatch 走门面。 |
| `agent_platform/tests/test_legion_command_run_scope.py` | O6 P2c：legion_command 请求级 run_scope 单测。 |
| `agent_platform/tests/test_legion_contract.py` | LS-02 数据契约测试（M0 冻结前校验）：只读/字段/真源。 |
| `agent_platform/tests/test_legion_ide.py` | 军团 Agent IDE 独立形态测试（WO-LEGION-IDE-STANDALONE-20261026）。 |
| `agent_platform/tests/test_legion_ide_audit.py` | — |
| `agent_platform/tests/test_legion_ide_http.py` | LDE 施工台 HTTP 端点回归（K-QUANT-20261030-LDETEST）。 |
| `agent_platform/tests/test_legion_ide_session.py` | LDE 会话持久化/owner 绑定回归（K-QUANT-20261030-IDEDEEP）。 |
| `agent_platform/tests/test_legion_ide_undo_store.py` | LDE undo content-addressed 持久化测试（K-QUANT-20261030-IDEDEEP2）。 |
| `agent_platform/tests/test_legion_intent_contract.py` | 意图卡契约（legion_command/intent.py）的仓库内守卫。 |
| `agent_platform/tests/test_legion_litellm_route.py` | AUDIT-01 A-03 回归：legion_command/serve.py LiteLLM 子进程健壮性（全 mock）。 |
| `agent_platform/tests/test_legion_meeting_backfill.py` | W42 晨会纪要第④段回填器 legion_meeting_backfill.py 离线测试。 |
| `agent_platform/tests/test_legion_readiness.py` | legion_readiness 测试（合成最小 org/tasks）。 |
| `agent_platform/tests/test_lineage_freshness.py` | lineage_freshness（P1-A 血缘新鲜度维度）测试。 |
| `agent_platform/tests/test_list_rejects.py` | list_rejects 拒档只读浏览工具测试。 |
| `agent_platform/tests/test_llm_routing.py` | MODEL_PROFILES 自动路由验收（10-18 llm.py 改造；10-27 B05 单轨化） |
| `agent_platform/tests/test_lookahead_guard.py` | WO-LEGION-S23 Z5 防穿越断言测试。 |
| `agent_platform/tests/test_lusu_kanze_naming.py` | 鲁肃 / 阚泽 定名防回归守卫（2026-10-27 判例）。 |
| `agent_platform/tests/test_m3_p4_replay_audit.py` | M3-P4 审计回放扩展测试（tmp 独立仓，全封闭不碰真库）。 |
| `agent_platform/tests/test_m4_signoff_status.py` | M4 签收状态只读看板 离线测试（WO-M4-SIGNOFF-STATUS-20261031）。 |
| `agent_platform/tests/test_mailbox_api.py` | tests/test_mailbox_api.py —— AGENT-MAILBOX v1 回归锁。 |
| `agent_platform/tests/test_mailbox_autoanswer.py` | tests/test_mailbox_autoanswer.py —— 席位自动作答 worker 回归锁（2026-11-20）。 |
| `agent_platform/tests/test_make_context_empty.py` | make_context 空K线 fail-visible 测试（2026-10-30 WO-INV-BJ-EMPTY）。 |
| `agent_platform/tests/test_mcp_client.py` | MCP 客户端/服务端/注册表测试（WO-MCP-CLIENT）。 |
| `agent_platform/tests/test_mcp_http_docx.py` | MCP HTTP + DOCX 表格测试（WO-MCP-HTTP-DOCX）。 |
| `agent_platform/tests/test_mcp_stdio_utf8_guard.py` | MCP server stdio UTF-8 守卫测试（WO-MCP-UTF8-GUARD-20261104）。 |
| `agent_platform/tests/test_meeting_roster_static.py` | 会议静态花名册：赵云不重复、曹操归研发线。 |
| `agent_platform/tests/test_memory_gap.py` | 记忆 v2 补差测试（WO-MEMORY-V2-GAP-20261027）：namespace/append-only/有效期/episode 溯源。 |
| `agent_platform/tests/test_memory_v2.py` | 记忆 v2 测试（WO-MEMORY-V2）。 |
| `agent_platform/tests/test_memory_vector.py` | 记忆向量升级测试（WO-MEMORY-VECTOR）：用假 embedder，不下载模型。 |
| `agent_platform/tests/test_model_apply.py` | 模型覆盖 L2 编排测试（WO-MODEL-APPLY）。 |
| `agent_platform/tests/test_model_binding_check.py` | 模型档位执行点检查测试（WO-LEGION-DEVEXEC-20261027 · 报告 C4 · task-8）。 |
| `agent_platform/tests/test_model_binding_check_carrier.py` | T5 第1步：carrier-managed（openai/）席 E3 fallback 豁免验收。 |
| `agent_platform/tests/test_model_router.py` | 模型路由测试（WO-ZHAOYUN-CAP2）。 |
| `agent_platform/tests/test_monday_checkpoint_log.py` | M5 刀4 巡检自写日志回归测试（周一观察点证据链）。 |
| `agent_platform/tests/test_monday_checkpoint_ran_today.py` | monday_checkpoint._ran_today 单测（K-ORG 审计 P1-1 修复回归）。 |
| `agent_platform/tests/test_monday_checkpoint_strategy_observe.py` | B 路追加观察项测试：monday_checkpoint 的 strategy 域首跑可见性（2026-10-18）。 |
| `agent_platform/tests/test_monday_checkpoint_timing.py` | 巡检「首跑未完成」等待条件回归测试（10-17 隔离预演驱动）。 |
| `agent_platform/tests/test_monday_drill.py` | monday_drill（周一观察点只读 dry-run 演练器）测试。 |
| `agent_platform/tests/test_monthly_report.py` | monthly_report.py（W37 月报生成器）测试集——三段勾稽 / 缺账本 INCONCLUSIVE / |
| `agent_platform/tests/test_morning_review_backfill.py` | W42 晨会纪要回填器最小测试集（三态判定 / 出处锚存在性 / 缺数据不编造）。 |
| `agent_platform/tests/test_name_uniqueness.py` | 名称唯一性 CI 测试（WO-NAME-UNIQ-20261027）。 |
| `agent_platform/tests/test_network_policy.py` | 沙箱出口白名单策略测试（WO-SANDBOX-QUOTA-20261027）。 |
| `agent_platform/tests/test_observe_point_review.py` | observe_point_review.py 单测（K-ORG 预约 2026-10-18 19:1x 机械化执行件）。 |
| `agent_platform/tests/test_office_lark.py` | Office + 通知 outbox 测试（WO-OFFICE-LARK）。 |
| `agent_platform/tests/test_oh_auth.py` | C1 OH broker 准入测试。 |
| `agent_platform/tests/test_openclaw_cli.py` | OpenClaw CLI 桥单测（2026-10-26 WO-LEGION-ZHUGE-8796OC）：解析/配置/参数，零网络。 |
| `agent_platform/tests/test_org_audit.py` | WO-LEGION-S34 编制完整性审计测试。 |
| `agent_platform/tests/test_org_chart.py` | org_chart 测试（WO-ORG-CHART）。 |
| `agent_platform/tests/test_org_enroll.py` | WO-LEGION-S33 Agent 编制工具测试。 |
| `agent_platform/tests/test_org_landing_review.py` | 11-03 组织落地复核只读聚合器测试（2026-11-01 WO-ORG-LANDING-REVIEW-20261101）。 |
| `agent_platform/tests/test_org_matrix_migration.py` | org 矩阵迁移测试（WO-ORG-MATRIX P2）：双写校验、幂等、冲突拒绝。 |
| `agent_platform/tests/test_org_migrate.py` | WO-LEGION-S43 档案迁移测试。 |
| `agent_platform/tests/test_org_profiles.py` | WO-LEGION-S41 档案索引测试。 |
| `agent_platform/tests/test_org_rename.py` | WO-LEGION-S43 中文名迁移测试。 |
| `agent_platform/tests/test_osleg_consumer.py` | K-QUANT-20261026-OSLEG-CONSUMER：8795 消费者骨架离线测试。 |
| `agent_platform/tests/test_osleg_http_api.py` | OSLINK-W4 通道② 8795 HTTP 端点层 + 鉴权测试（离线 / 隔离 store / 不启 8795）。 |
| `agent_platform/tests/test_osleg_http_probe.py` | osleg_http_probe 纯函数测试（不启端口、不联网、不动真实 store）。 |
| `agent_platform/tests/test_osleg_p2b_gate.py` | K-QUANT-20261026-OSLEG-P2B：真实 store P2b 闸测试。 |
| `agent_platform/tests/test_outcome_chain.py` | IFS-TRAIN F5：outcome_id / training_episode_id 链与训练数据契约测试。 |
| `agent_platform/tests/test_outcome_wiring.py` | IFS F5c：decision_outcomes 接 outcome_chain 生成 outcome_id 测试。 |
| `agent_platform/tests/test_paper_close.py` | paper 平仓路径与每日 mark 去重回归（2026-11-06）。 |
| `agent_platform/tests/test_paper_event_wiring.py` | M4-P2 Paper 事件入账测试。 |
| `agent_platform/tests/test_paper_mvp.py` | paper MVP 测试（2026-10-30 WO-INV-PAPER-MVP）。 |
| `agent_platform/tests/test_paper_tenant_model.py` | 模拟交易所多租户/账户契约纯模型测试（WO-PAPER-TENANT-20261031，Phase 0-C）。 |
| `agent_platform/tests/test_patchset_journal.py` | patchset_journal 单测（P0 事务崩溃一致性，WO-LEGION-PATCHSET-JOURNAL-20261031）。 |
| `agent_platform/tests/test_perf_ledger.py` | M4-P4 绩效账本测试：幂等/冲突拒绝/缺锚点跳过/链挂接/分组聚合/ |
| `agent_platform/tests/test_personal_wiring.py` | M1 个人协同域接线测试（schedules 受控写路径）。 |
| `agent_platform/tests/test_pitch_wiring.py` | M1 路演 PPT 域接线测试（decks 受控状态机）。 |
| `agent_platform/tests/test_plan_dispatch.py` | plan_dispatch 测试。 |
| `agent_platform/tests/test_policy_check.py` | 策略单源（policy.json）决策器测试（WO-POLICY-CODE-20261027）。 |
| `agent_platform/tests/test_pool_auto_reuse.py` | 同日池复用测试（WO-POOL-STABLE-20261030）。 |
| `agent_platform/tests/test_portfolio_risk_wiring.py` | 组合预算与风险授权边界测试。 |
| `agent_platform/tests/test_pre_observation.py` | pre_observation（周一 17:25 前置一键）测试。 |
| `agent_platform/tests/test_profile_seats.py` | 不占编 profile 席位档案验收（WO-HZ-ZY-PROFILE-20261030）。 |
| `agent_platform/tests/test_quality_gate.py` | quality_gate 测试（WO-SEAT-REAL-B2D）。 |
| `agent_platform/tests/test_quant_double_knife.py` | 双刀移植自测（K-STOCK-018 补全）：信号模块八重过滤合成验证 + 入场确认模块 |
| `agent_platform/tests/test_readonly_surface_fixes.py` | 2026-10-17 复盘审查修复回归（只读面写副作用专项）。 |
| `agent_platform/tests/test_recommendation_pool.py` | ACAD1 推荐池测试（2026-10-30 WO-INV-RECOMMEND-POOL）。 |
| `agent_platform/tests/test_redact_outbound.py` | P0-2 出网脱敏工具测试。 |
| `agent_platform/tests/test_regime_roster.py` | M4-P3 Regime 阵容选择器测试。 |
| `agent_platform/tests/test_release_live_smoke.py` | W1（2026-10-31）live-version smoke 骨架：信任链/发布单元只读验收。 |
| `agent_platform/tests/test_remote02_onboard_run.py` | remote02_onboard_run v2 单测：路径归一 / 逐级 mkdir / 回读校验（含防伪造与防挂起语义）。 |
| `agent_platform/tests/test_repair_lane.py` | 修复车道测试（WO-GUANYU-LANE）。 |
| `agent_platform/tests/test_replay_query.py` | M1 回放查询层测试（离线 fixture + 真实只读冒烟）。 |
| `agent_platform/tests/test_replay_root_ledger_isolation.py` | Offline discovery test for cross-ledger replay(root) path isolation. |
| `agent_platform/tests/test_research_fsm.py` | 研究流水线状态机测试（WO-RESEARCH-FSM-20261027）。 |
| `agent_platform/tests/test_research_plan.py` | D1 投研工作台数据合同测试（WO-D1-RESEARCH）。 |
| `agent_platform/tests/test_research_plan_levels.py` | research_plan levels override 测试（WO-D1-PLAN-20261031）。 |
| `agent_platform/tests/test_research_seat_ops.py` | 研究值守双席测试（WO-LEGION-ACAD1-P2）。 |
| `agent_platform/tests/test_role_group_model.py` | 角色分工/分组适配模型测试（WO-ROLE-GROUP-MODEL）。 |
| `agent_platform/tests/test_roster_d1_contract.py` | 真仓 roster → D1 JSON 契约锚点测试（f59a0738 集成面收口）。 |
| `agent_platform/tests/test_run_shadow_guard.py` | 影子主链防拖死护栏测试（设计稿 §5.2 过渡缓解：单策略产出超时包裹）。 |
| `agent_platform/tests/test_run_shadow_log_redirect.py` | run_shadow 日志重定向护栏测试（K-OPS-20261019-SHADOWFIX）。 |
| `agent_platform/tests/test_run_shadow_trace_link.py` | TRACELINK 回归：run_shadow 必须在成功落账后调用 _record_trace_link（原为死代码）。 |
| `agent_platform/tests/test_run_strategy_shadow.py` | strategy_drill_cli CLI 契约测试（原名 run_strategy_shadow.py，拍板 02 更名去混淆）。 |
| `agent_platform/tests/test_sandbox.py` | 沙箱验证测试（WO-SANDBOX-VERIFY）。 |
| `agent_platform/tests/test_sandbox_quota.py` | 沙箱资源配额测试（WO-SANDBOX-QUOTA-20261027）。 |
| `agent_platform/tests/test_scan_secrets.py` | scan_secrets 只读扫描器测试。 |
| `agent_platform/tests/test_scan_secrets_timeout.py` | scan_secrets git_status_files 超时保护测试（审查 B4）。 |
| `agent_platform/tests/test_seat_batch1.py` | 批次1 测试：A0 取数审计事件 + 全席 prompt 回滚标记（WO-SEAT-REAL-BATCH1）。 |
| `agent_platform/tests/test_seat_eval.py` | 席位评测跑批器测试（WO-EVAL-SEATS-20261027）。 |
| `agent_platform/tests/test_seat_eval_v2.py` | seat_eval schema v2 断言执行器 + 4 席 golden（2026-10-29）。 |
| `agent_platform/tests/test_seat_fallback.py` | 席位级 fallback 链验收（WO-LEGION-DEVEXEC2-20261027）。 |
| `agent_platform/tests/test_seat_heartbeat.py` | seat_heartbeat 测试（WO-SEAT-REAL-B2E）。全部 stub，不真实调用外部模型。 |
| `agent_platform/tests/test_seat_iteration.py` | seat_iteration 测试（11 席迭代配置）。 |
| `agent_platform/tests/test_seat_iteration_alignment.py` | 11 席能力迭代配置口径对齐守卫（task-19 / WO-SEAT-ITER-ALIGN-20261031）。 |
| `agent_platform/tests/test_seat_iteration_receipts.py` | 11 席迭代回执只读跟踪器测试（2026-10-31 WO-SEAT-ITER-RECEIPTS / task-28）。 |
| `agent_platform/tests/test_seat_learning.py` | seat_learning 测试（WO-LEARNING-DEV7）。 |
| `agent_platform/tests/test_seat_realness.py` | 席位真成员化审计器测试（WO-SEAT-REALSTD-20261026）。 |
| `agent_platform/tests/test_seat_receipt_analyst1.py` | seat_receipt.py 的 ANALYST1 登记缺口与 --ids 白名单回归测试。 |
| `agent_platform/tests/test_service_probe.py` | service_probe 多目标探活测试（WO-SEAT-REAL-B2A）。 |
| `agent_platform/tests/test_shadow_isolation.py` | run 路径隔离根与预演阀契约测试（M5 缺口收口）。 |
| `agent_platform/tests/test_shadow_log_open_retry.py` | 影子运行日志/账本追加打开：有界重试+退避测试（2026-10-19 判例修复）。 |
| `agent_platform/tests/test_shadow_long_cycle.py` | SHADOW 长周期只读聚合入口契约测试。 |
| `agent_platform/tests/test_shadow_propose_timeout.py` | 任务 #112：run_shadow 单策略 propose 超时包裹——SKIPPED_TIMEOUT 落账契约测试。 |
| `agent_platform/tests/test_shadow_schema.py` | M5 刀 1：影子账本 schema 收口测试。 |
| `agent_platform/tests/test_shadow_strategies.py` | 军团 shadows 三策略插件测试（trend/momentum/mean-reversion，K-ORG-167）。 |
| `agent_platform/tests/test_shadow_strategy_runner.py` | 独立 SHADOW 验证入口契约测试。 |
| `agent_platform/tests/test_shuijing_nav.py` | 司马徽页导航可发现性（2026-11-03 WO-ACAD1-NAV2-20261103）。 |
| `agent_platform/tests/test_shuijing_ui.py` | 司马徽研究台 /academy/shuijing 页面契约（2026-11-03 WO-ACAD1-DARK-20261103）。 |
| `agent_platform/tests/test_sign_gate.py` | tests/test_sign_gate.py —— SIGN-GATE-ORDER-v1 G1 判定表单测（≥12 用例）。 |
| `agent_platform/tests/test_sign_tools.py` | T3 签名工具三件套测试（WO-LEGION-SIGNTOOLS-20261026）。 |
| `agent_platform/tests/test_signature_guard.py` | P0-3 签名守卫测试（WO-LEGION-P0FIX-20261026）。 |
| `agent_platform/tests/test_sim_exchange_org.py` | TR1 调入 D1 / 模拟交易所主管的 org 断言（WO-SIM-EXCHANGE-ORG-20261030）。 |
| `agent_platform/tests/test_sim_exchange_registry.py` | 模拟交易所归属注册表测试（WO-SIM-EXCHANGE-20261030）。 |
| `agent_platform/tests/test_sim_market_contract.py` | SIM_MARKET DTO 契约测试。 |
| `agent_platform/tests/test_sim_market_readonly.py` | SIM_MARKET 独立只读策略适配器测试。 |
| `agent_platform/tests/test_skill_registry.py` | 技能注册表测试（WO-SKILLS-REGISTRY）。 |
| `agent_platform/tests/test_skill_wiring.py` | M2-P3 统一 Skill 目录测试。 |
| `agent_platform/tests/test_smart_router.py` | SmartRouter 单测（零网络）：关键词路由/等级兜底/注册绑定优先/云端熔断/自动适配 |
| `agent_platform/tests/test_sop_link_check.py` | tools/sop_link_check.py 测试（WO-DRILL5-SOPLINK）。 |
| `agent_platform/tests/test_start_tuned_ollama.py` | start_tuned_ollama.py 的判定逻辑测试（tuned 闸门不许恒真）。 |
| `agent_platform/tests/test_stock_analysis_mcp.py` | H1 stock-analysis MCP 测试（协议/工具注册/请求构造/fail-visible）。 |
| `agent_platform/tests/test_strategy_config.py` | 策略显式 JSON 配置清单测试。 |
| `agent_platform/tests/test_strategy_discovery.py` | 显式策略清单驱动发现测试。 |
| `agent_platform/tests/test_strategy_evaluation.py` | 独立策略结果仲裁与增量评价测试。 |
| `agent_platform/tests/test_strategy_example_plugin.py` | strategy_example_momentum 示例插件验收测试。 |
| `agent_platform/tests/test_strategy_extension_contract.py` | StrategyAgent 扩展插槽验收契约测试。 |
| `agent_platform/tests/test_strategy_ledger.py` | strategy 域账本与证据源测试（K-ORG-167 wiring，M6 深化刀）。 |
| `agent_platform/tests/test_strategy_manifest.py` | StrategyAgent 最小插件元数据契约测试。 |
| `agent_platform/tests/test_strategy_plugin_v1_acceptance.py` | 第一版可插拔策略架构独立验收测试。 |
| `agent_platform/tests/test_strategy_promotion.py` | 独立策略生命周期晋级门测试。 |
| `agent_platform/tests/test_strategy_registry.py` | strategy 第十一域骨架测试（K-ORG-167）。 |
| `agent_platform/tests/test_strategy_replay.py` | strategy_replay 只读聚合视图单元测试（K-ORG-167 第三批）。 |
| `agent_platform/tests/test_strategy_runtime.py` | 策略 Agent 最小运行时隔离门测试。 |
| `agent_platform/tests/test_strategy_scheduler.py` | 独立多策略并行调度器测试。 |
| `agent_platform/tests/test_t1_path_resolve.py` | T1 尾巴收口测试：模块级路径常量 `_resolve(root)` 化（M3 总验收遗留）。 |
| `agent_platform/tests/test_task_adapter.py` | — |
| `agent_platform/tests/test_task_exit_audit.py` | test_task_exit_audit.py — 告警闭环工具测试（决策书 D1）。 |
| `agent_platform/tests/test_tasks.py` | 任务单系统自测（K-ORG-011 P2-1）：状态机全转移+RBAC越权+强制注记 |
| `agent_platform/tests/test_tasks_schema_profile.py` | M6：tasks.json 接 validate_json（profile=tasks）——降级巡检增强。 |
| `agent_platform/tests/test_team_exec.py` | 团队执行账/结果摘要测试（2026-10-30 WO-INV-TEAM-ENGINE2）。 |
| `agent_platform/tests/test_team_schema.py` | 菜鸟结构化输出移植测试（2026-10-30 WO-INV-CAINIAO-PORT）。 |
| `agent_platform/tests/test_team_topology.py` | 团队拓扑防回退（2026-10-30 WO-INV-TOPOLOGY-GUARD）。 |
| `agent_platform/tests/test_technical_levels.py` | D1 研究化水平测试（WO-D1-PLAN-20261031）。 |
| `agent_platform/tests/test_tianfeng_view_hermes_probe.py` | tianfeng_view 8787 探针统一单测（2026-10-31 WO-M4-ENFORCE-PROBE-20261031）。 |
| `agent_platform/tests/test_tools_exitcode_contract.py` | 只读工具「退出码契约」测试（subprocess 级，端到端锁定 CLI 语义）。 |
| `agent_platform/tests/test_topic_pack.py` | M1 议题接线单测（CMP-171 plan §5：≥2 样例，非争议/低 severity 正确拒收）。 |
| `agent_platform/tests/test_trace_cost.py` | trace_cost 单元测试（WO-TRACE-COST-20261027）。 |
| `agent_platform/tests/test_trace_link.py` | M4-P1 trace_link 映射层测试。 |
| `agent_platform/tests/test_trace_link_shadow_sync.py` | trace_link shadow-only 补链（replay_trace 锚点修复）契约。 |
| `agent_platform/tests/test_trace_otel.py` | OTel→Phoenix 导出单测（fake urlopen，不联网）。 |
| `agent_platform/tests/test_trace_run_id.py` | O6 P2a：trace.run_id 透传/迁移单测。 |
| `agent_platform/tests/test_trace_store.py` | Trace 存储测试（WO-TRACE-OTEL）。 |
| `agent_platform/tests/test_trace_usage.py` | LLM usage/成本留证测试（WO-TRACE-USAGE）。 |
| `agent_platform/tests/test_trading_bot_flow.py` | 盯盘触发→人工确认→TR1 模拟执行 端到端测试（WO-BOT-CONFIRM）。 |
| `agent_platform/tests/test_trading_bot_orchestration.py` | 交易机器人多角色组编排测试（WO-TRADING-BOT-20261030）。 |
| `agent_platform/tests/test_trading_methods.py` | 首批交易手法规则/回放测试（WO-METHODS）。 |
| `agent_platform/tests/test_unified_projection.py` | M1 统一投影聚合器测试（离线 fixture）。 |
| `agent_platform/tests/test_usage_ledger.py` | M2-P4 统一使用账本测试。 |
| `agent_platform/tests/test_v11_m0_preflight.py` | v1.1 M0 批前只读预检器测试（task-43）。 |
| `agent_platform/tests/test_verify_analyst1_feishu.py` | verify_analyst1_feishu 的单元用例：tmp_path 构造假 hermes home，绝不碰真实 ~/.hermes。 |
| `agent_platform/tests/test_verify_strategy_ledger.py` | verify_strategy_ledger 三方对账工具测试（军团-M2 验收判据 1 闭环）。 |
| `agent_platform/tests/test_war_room_data.py` | 作战台实时聚合测试（WO-WARROOM-LIVE-20261030）。 |
| `agent_platform/tests/test_watch_alert_feishu.py` | W6 watch_alerts Feishu sink tests (offline; no network). |
| `agent_platform/tests/test_watch_alerts.py` | 盯盘告警账本测试（WO-WATCH-ALERT-20261104）。 |
| `agent_platform/tests/test_watch_engine.py` | 盯盘条件评估引擎测试（WO-WATCH-ENGINE-20261104）。 |
| `agent_platform/tests/test_watch_feed_consumer.py` | WA1 feed consumer 离线测试（WO-WATCH-FEED）。 |
| `agent_platform/tests/test_watch_plan_autoarm.py` | W2 自动 arm 测试（WO-WATCH-AUTOARM-20261104）。 |
| `agent_platform/tests/test_watch_runner.py` | 盯盘 runner + engine status 兼容测试（WO-WATCH-WIRE-20261104）。 |
| `agent_platform/tests/test_watch_runner_alerts.py` | 盯盘 P0.2：engine→alerts 接线 + snapshot prev 跨轮测试（WO-WATCH-WIRE2-20261104）。 |
| `agent_platform/tests/test_watch_trigger_adapter.py` | watch trigger adapter 离线测试（WO-WATCH-TRIGGER）。 |
| `agent_platform/tests/test_watch_trigger_ledger.py` | watch trigger 独立账本测试（IFS v1 F3c；WO-IFS-TRIGGER-LEDGER-20261104）。 |
| `agent_platform/tests/test_web_research.py` | 只读 web 取证测试（WO-WEB-RESEARCH）。 |
| `agent_platform/tests/test_weekly_report.py` | weekly_report.py（W36 周报生成器）最小测试集——W37 工位测试回填。 |
| `agent_platform/tests/test_weekly_report_html.py` | tools/weekly_report_html.py 测试（WO-DRILL2-WEEKLYHTML）。 |
| `agent_platform/tests/test_write_auth.py` | F1 写接口防护：同源校验 + 浏览器写 token（CSRF 回归）。 |
| `agent_platform/tests/test_zhaoyun_cap2.py` | 赵云能力二期测试：审批闭环/干预建议/记忆策展/路由/自检/留证（WO-ZHAOYUN-CAP2）。 |
| `agent_platform/tests/test_zhaoyun_debate.py` | 辩论接线单测。 |
| `agent_platform/tests/test_zhaoyun_drill.py` | 赵云能力下钻模块测试（WO-ZHAOYUN-DRILL）。 |
| `agent_platform/tests/test_zhaoyun_quant.py` | 量化只读 接口/页面 单测（runner 注入，不联网）。 |
| `agent_platform/tests/test_zhaoyun_view.py` | 赵云 · 治理席前端页测试（WO-LEGION-ZHAOYUNPAGE-20261026 / ENH-20261026）。 |
| `agent_platform/tests/test_zhaoyun_view_p2.py` | P2：视图 registry 化配置 + 环境覆盖 + 结构化失败日志。 |
| `agent_platform/tests/test_zhaoyun_wargame.py` | 兵棋接线单测：视图函数 + 页面/路由标记。 |
| `agent_platform/tools/_silent_catch_fix.py` | A7/A9 P 级纯吞批量修复器：给 except Exception: pass/continue 补日志。 |
| `agent_platform/tools/_silent_catch_scan.py` | A7/A9 吞错扫描器：精确分类一方代码的 except 块，产出处置台账。 |
| `agent_platform/tools/academy_ops.py` | 研究院研究运营三件套（ACAD1 P0）：立项简报 / 评审清单 / 研究院周报 + 事件留痕。 |
| `agent_platform/tools/agent_sandbox.py` | Agent 沙箱 + 内部 benchmark（P0⑧ · WO-AGENT-SANDBOX-20261027）。 |
| `agent_platform/tools/analyst1_answer_exam.py` | analyst1_answer_exam.py —— JEV-4 双模型对照考卷 B 侧（马谡）真实答卷。 |
| `agent_platform/tools/analyst1_attribution.py` | analyst1_attribution.py —— 马谡（ANALYST1）深度挖掘席：雷科式六步归因首版。 |
| `agent_platform/tools/analyst1_dual_model_gate.py` | ANALYST1 双模型对照闭环门控器（只读优先 / 失败关闭 / 幂等）。 |
| `agent_platform/tools/analyst1_mcp.py` | ANALYST1 (Ma Su / 马谡) read-only MCP server (stdio) for Hermes. |
| `agent_platform/tools/analyst1_trajectory.py` | analyst1_trajectory.py —— ANALYST1（马谡）只读轨迹索引（B 档新增，零改动既有文件）。 |
| `agent_platform/tools/arch1_ops.py` | ARCH1 架构/技术债周巡检（WO-LEGION-ARCH1-PATROL）。 |
| `agent_platform/tools/bind_analyst1_feishu.py` | 幂等建立 / 补齐 ANALYST1（马谡）的 Hermes 飞书派单绑定 `analyst1:feishu`。 |
| `agent_platform/tools/build_carrier_bindings.py` | build_carrier_bindings —— 生成 registry/carrier_bindings.json |
| `agent_platform/tools/build_skills.py` | 生成赵云 Agent Skills（能力卡源 CAPABILITIES.json → 技能目录 + registry.json）。 |
| `agent_platform/tools/capability_pack.py` | 能力包工具（capability_pack）——「一次性打包、喂给 Agent 学完成为角色」的载体。 |
| `agent_platform/tools/capability_self_audit.py` | 能力自检（capability-self-audit）：核对 CAPABILITIES.json 与真实工具/新鲜度，漂移即报警。 |
| `agent_platform/tools/check_observation_point.py` | check_observation_point：周一观察点一键巡检（只读，fail-visible）。 |
| `agent_platform/tools/check_report_isolation.py` | check_report_isolation.py —— 报告防假绿三查（W38，只读，三态化 + 阳性对照）。 |
| `agent_platform/tools/check_trigger_chain.py` | check_trigger_chain：周一外部触发链前置自检（只读，fail-visible）。 |
| `agent_platform/tools/closeout_round.py` | 日终收口轮（WO-LEGION-P0FIX-20261026 首版 · WO-LEGION-CLOCK-20261026 加固）。 |
| `agent_platform/tools/council_review_client.py` | council_review_client.py — 议会厅席位复核客户端（甲案落地，2026-10-23）。 |
| `agent_platform/tools/d1_research_mcp.py` | D1 research MCP server (stdio) — Hermes 可调用的只读投研工具。 |
| `agent_platform/tools/data_lineage.py` | 数据血缘 MVP（P0⑦ · WO-DATA-LINEAGE-20261027）。 |
| `agent_platform/tools/data_pipeline_probe.py` | 数据管道只读自检工具（B2-b 情报/采集 7 席）。 |
| `agent_platform/tools/diff_baseline.py` | diff_baseline：账本基线对比（观察点 FAIL 后取证第一步，只读，fail-visible）。 |
| `agent_platform/tools/dw_catalog_mcp.py` | 数据目录/资质只读 MCP server（stdio）——MCP-B dw-catalog，服务 DATA4 杨仪。 |
| `agent_platform/tools/dw_etl_dryrun_mcp.py` | 数据仓 ETL dry-run MCP（只生成计划，不执行）——执行批准项 4 的「先 dry-run」阶段。 |
| `agent_platform/tools/dw_governance_mcp.py` | 数据仓治理 MCP server（stdio）——Hermes 只读取数面（WP-I3）。 |
| `agent_platform/tools/dw_quality_mcp.py` | 数据仓质量只读 MCP server（stdio）——MCP-A dw-quality，服务 DATA3 陈群。 |
| `agent_platform/tools/factor_brief/_common.py` | 因子治理每日简报 · 公共层（确定性、零模型依赖）。 |
| `agent_platform/tools/factor_brief/brief_crosscheck.py` | 庞德 · 复核官 · 每日存疑复核清单（no_agent 脚本任务，零 token）。 |
| `agent_platform/tools/factor_brief/brief_executor.py` | FACTOR1 执行位 · 挖掘闭环审计（no_agent 脚本任务，零 token）。 |
| `agent_platform/tools/factor_brief/brief_screener.py` | 魏延 · 排查官 · 每日排查简报（no_agent 脚本任务，零 token）。 |
| `agent_platform/tools/factor_brief/brief_validator.py` | 典韦 · 验证官 · 每日验证抽检（no_agent 脚本任务，零 token）。 |
| `agent_platform/tools/factor_brief/export_projection.py` | 提案瘦身投影：把整条提案（平均 3.4KB）压成模型真正需要的 8 个字段。 |
| `agent_platform/tools/factor_tools_mcp.py` | 因子研究只读 MCP（factor-tools）——FACTOR1 蒋琬席位的只读取数面。 |
| `agent_platform/tools/flow_upsert.py` | 军机流转台账幂等写入器（先查后写），替代席位 agent 直接 record-batch-create。 |
| `agent_platform/tools/gov_ai.py` | GOVAI-1 地基：DeepSeek 进治理动作（异常归纳 / 治理建议 / 判例草稿）。 |
| `agent_platform/tools/h1_e2e_local.py` | H1 端到端本地验收（不部署）：真实 portal_api Handler + 内部分析网关 + stock-analysis MCP。 |
| `agent_platform/tools/healthcheck_all.py` | healthcheck_all：一键聚合体检（周一现场一条命令跑全景，纯聚合零重复实现）。 |
| `agent_platform/tools/hermes_ui_probe.py` | HERMES_UI（糜竺）· 门面探活工具（真运行体成员的最小工具集）。 |
| `agent_platform/tools/huangzhong_mcp.py` | 黄忠验收 MCP server (stdio) — Hermes 可调用的**只读**验收/守门工具。 |
| `agent_platform/tools/kb_corpus_mcp.py` | 知识库语料只读 MCP server（stdio JSON-RPC）——服务 DATA5 谯周（MCP-D kb-corpus）。 |
| `agent_platform/tools/legion_meeting_backfill.py` | W42 晨会纪要第④段（决议与教训）回填器 —— 拍板执行单 #10 方案B：独立脚本，错峰 17:55（A0A 17:50 复盘链尾之后），本脚本自身不注册任何计划任务（注册须另行签准）。 |
| `agent_platform/tools/list_rejects.py` | list_rejects：codex_bridge 拒档只读浏览工具（list_rejects）。 |
| `agent_platform/tools/mailbox_autoanswer.py` | mailbox_autoanswer.py —— 席位邮箱自动作答 worker（2026-11-20） |
| `agent_platform/tools/mcp_probe.py` | MCP 探测/调用 CLI：python agent_platform/tools/mcp_probe.py --json\|--selftest\|--call ... |
| `agent_platform/tools/migrate_org_matrix.py` | org 矩阵迁移（P2）：一席一档 + matrix_assignments，替代"项目部门各存一份完整 profile"。 |
| `agent_platform/tools/model_binding_check.py` | 模型档位执行点检查（model-binding-check）：org 席位绑定 vs model_tiers 档位策略。 |
| `agent_platform/tools/model_binding_reconcile.py` | Phase 0：把 model_policy.yaml 应用到三套注册表（默认 dry-run）。 |
| `agent_platform/tools/model_policy_smoke.py` | Phase 0：model_policy.yaml 的模型冒烟（只读，不写注册表/DB）。 |
| `agent_platform/tools/model_router.py` | 模型路由（model-routing）：按能力/席位给出有序模型链，并在 429/不可用时降级。 |
| `agent_platform/tools/monday_drill.py` | monday_drill：周一观察点现场 SOP 的只读 dry-run 演练器（不执行任何命令）。 |
| `agent_platform/tools/monthly_report.py` | monthly_report.py —— 军团月报生成器（W37，账本投影器，只读）。 |
| `agent_platform/tools/morning_review_backfill.py` | morning_review_backfill.py —— 晨会纪要第④段回填器（W42，账本投影器，零自动定稿）。 |
| `agent_platform/tools/network_policy_check.py` | 沙箱出口白名单策略校验/决策器（P0⑧ 增强 · WO-SANDBOX-QUOTA-20261027）。 |
| `agent_platform/tools/office_doc.py` | Office 文档读写（零依赖优先）： |
| `agent_platform/tools/osleg_http_probe.py` | OSLINK-W4 8795 军团网关隔离验收探针（K-QUANT-20261026-OSLEG-8795PREP）。 |
| `agent_platform/tools/policy_check.py` | 策略单源决策器（P0③ · WO-POLICY-CODE-20261027）。 |
| `agent_platform/tools/pre_observation.py` | pre_observation：周一 17:25 巡检前的「收编 → 判读 → 汇总」一键入口（T 工位）。 |
| `agent_platform/tools/quality_gate.py` | 质量门自检工具（B2-d 研发/质量席）。 |
| `agent_platform/tools/remote02_onboard_run.py` | 远端02（10.8.0.2）VID1 张嶷入职执行器 · C2-C4（v2：Windows 适配 + SFTP 回读校验）。 |
| `agent_platform/tools/research_fsm.py` | 研究流水线显式状态机（P0⑥ · WO-RESEARCH-FSM-20261027）。 |
| `agent_platform/tools/research_seat_ops.py` | 研究院研究值守双席（STRAT1 / BACK1）—— 策略假设值守 + 冻结/回测值守。 |
| `agent_platform/tools/s0_cwd_variant_probe.py` | s0_cwd_variant_probe.py — 0x80070003 根因对照变体探针组。 |
| `agent_platform/tools/scan_secrets.py` | 防泄漏只读凭据扫描器（scan_secrets）。 |
| `agent_platform/tools/seat_eval.py` | 席位评测跑批器（P0① · WO-EVAL-SEATS-20261027）。 |
| `agent_platform/tools/seat_heartbeat.py` | 席位心跳（B2-e）：对指定 LLM 席每日做一次**真实最小模型调用**，补齐触发/审计维。 |
| `agent_platform/tools/seat_realness.py` | 席位「真成员化」审计器（五维：授权/工具/触发/审计/回滚）。 |
| `agent_platform/tools/seat_registry_audit.py` | 席位册对账检查器（只读）。 |
| `agent_platform/tools/service_probe.py` | 运行体/通信线 · 多目标探活工具（B2-a 真成员化）。 |
| `agent_platform/tools/skill_registry.py` | 技能注册表：加载/校验/执行 verify（只读）+ 运行态结果持久化。 |
| `agent_platform/tools/start_tuned_ollama.py` | Ollama 守护启动器（tuned 配置）—— 2026-10-18 建立 |
| `agent_platform/tools/stock_analysis_mcp.py` | 个股分析 MCP server（H1，stdio JSON-RPC，纯 stdlib）。 |
| `agent_platform/tools/strategy_drill_cli.py` | 开发者可执行的独立 SHADOW 策略验证 CLI。 |
| `agent_platform/tools/task_exit_audit.py` | task_exit_audit.py — 计划任务退出码告警闭环（决策书 D1，P0 新能力）。 |
| `agent_platform/tools/task_launch_probe.py` | task_launch_probe.py — S-0①-b 能力正测试探针（2026-10-23）。 |
| `agent_platform/tools/trace_cost.py` | Agent 运行 trace + 成本观测（P0② · WO-TRACE-COST-20261027）。 |
| `agent_platform/tools/trigger_precheck_wrapper.py` | trigger_precheck_wrapper：周一触发链 T-30min 预检计划任务动作体（AgentTriggerChainPrecheck）。 |
| `agent_platform/tools/verify_analyst1_feishu.py` | 只读验收 ANALYST1（马谡）的 `analyst1:feishu` 派单绑定。 |
| `agent_platform/tools/verify_strategy_ledger.py` | verify_strategy_ledger：strategy_runs × 影子账本 × 证据收编 三方对账（只读）。 |
| `agent_platform/tools/weekly_report.py` | weekly_report.py —— 军团周报生成器（W36，账本投影器，只读）。 |
| `agent_platform/trading_bot_flow.py` | 交易机器人：盯盘触发 → 人工确认 → TR1 模拟执行（2026-10-30 WO-BOT-CONFIRM）。 |
| `agent_platform/trading_methods.py` | 首批交易手法规则引擎 + paper 历史回放（2026-10-30 WO-METHODS-20261030）。 |
| `agent_platform/training/__init__.py` | 训练数据聚合包（IFS v1 F5；WO-IFS-TRAIN-20261103）。 |
| `agent_platform/training/outcome_chain.py` | Outcome / training_episode 只读链（IFS v1 F5；WO-IFS-TRAIN-20261103）。 |
| `agent_platform/watch_alert_feishu.py` | Feishu sink for watch_alerts（W6 test-channel only）. |
| `agent_platform/watch_alert_kanban.py` | 告警侧：把真实告警源变成「可执行卡片」（带按钮），发到飞书。 |
| `agent_platform/watch_alerts.py` | 盯盘告警运行时账本（watch_alert/v1；WO-WATCH-ALERT-20261104）。 |
| `agent_platform/watch_engine.py` | 盯盘条件评估引擎 MVP（IFS F3 / 盯盘完整系统；WO-WATCH-ENGINE-20261104）。 |
| `agent_platform/watch_feed_consumer.py` | WA1 feed consumer：signal_pool + chanlun_pool → watch trigger adapter（2026-10-30）。 |
| `agent_platform/watch_plan_autoarm.py` | W2 自动 arm：d1_handoffs.jsonl → 自动消费为 armed watch_plan + 过期回收。 |
| `agent_platform/watch_plan_consumer.py` | watch_plan 消费器（IFS-HANDOFF，2026-11-03 WO-IFS-HANDOFF-20261103）。 |
| `agent_platform/watch_runner.py` | 盯盘 runner（IFS F3 接线层；WO-WATCH-WIRE-20261104）。 |
| `agent_platform/watch_trigger_adapter.py` | watch trigger adapter（2026-10-30 WO-WATCH-TRIGGER-20261030）。 |
| `agent_platform/watch_trigger_ledger.py` | watch trigger 独立账本（IFS v1 F3c；WO-IFS-TRIGGER-LEDGER-20261104）。 |
| `agent_platform/watchlist.py` | 每日股票池解析（2026-10-30 WO-INV-POOL-COMBO）。 |
| `portal/_smoke_algo_market.py` | K-STOCK-087 冒烟：/algo 页渲染 + 卡密激活闭环 + 主页统计口径。 |
| `portal/agent_auto_commit.py` | agent_auto_commit.py — 各 Agent 代码定时强制入库（portal 统揽板块运维） |
| `portal/alert_grade_consumer.py` | 告警分级消费管线（D-20261130-002 落地清单 #3/#5）。 |
| `portal/alert_kanban_action.py` | 可执行告警卡动作 handler（kanban 侧，2026-12-02 新增）。 |
| `portal/api_a2a.py` | A2A Agent Card 只读入口（W3）。 |
| `portal/api_acad1_pool.py` | ACAD1 官方推荐池只读数据口（IFS-POOL，WO-IFS-POOL-20261103）。 |
| `portal/api_analysis.py` | 个股分析门户入口（/api/analysis/*）——独立文件，portal_api.py 只加早分派。 |
| `portal/api_analysis_internal.py` | 个股分析 · 内部网关（H1）：供 Hermes MCP / 本地自动化调用。 |
| `portal/api_approvals.py` | M1-阶段二 Approval 注册表只读 mixin（挂 portal_api.Handler 继承链）。 |
| `portal/api_backtest.py` | P4 批 6：回测域 Mixin（backtest 页族/pulse/custom 批族）。 |
| `portal/api_backtest_bt2.py` | api_backtest 拆分 B1（2026-10-30 P68）：bt2 参数化回测 / 我的策略 / minute 产物读取。 |
| `portal/api_backtest_jobs.py` | api_backtest 拆分 B6（2026-10-30 P71）：回测作业/状态辅助函数（custom/cbt/pulse/ |
| `portal/api_backtest_json_api.py` | api_backtest 拆分 B5（2026-10-30 P71）：JSON API（sa_result/sa_start/algo_activate）。 |
| `portal/api_backtest_minute.py` | api_backtest 拆分 B1（2026-10-30 P68）：minute 框架（注册表/校验/重放/产物）。 |
| `portal/api_backtest_pages_a1.py` | api_backtest 拆分 B7（2026-10-30 P75）：api_backtest_pages_a1.py。 |
| `portal/api_backtest_pages_a2.py` | api_backtest 拆分 B7（2026-10-30 P75）：api_backtest_pages_a2.py。 |
| `portal/api_backtest_pages_b1.py` | api_backtest 拆分 B7（2026-10-30 P75）：api_backtest_pages_b1.py。 |
| `portal/api_backtest_pages_b2.py` | api_backtest 拆分 B7（2026-10-30 P75）：api_backtest_pages_b2.py。 |
| `portal/api_backtest_pages_html.py` | api_backtest 拆分 B2（2026-10-30 P69）：回测页 HTML builder（fut / sellpoint）。 |
| `portal/api_backtest_pages_stock.py` | api_backtest 拆分 B7（2026-10-30 P75）：api_backtest_pages_stock.py。 |
| `portal/api_board_bt.py` | 板块分析与回测接口 —— `/api/board/*`（2026-11-09）。 |
| `portal/api_bridge.py` | P4 批 2：桥接域 Mixin（bridge 决策/预览/动作族）。 |
| `portal/api_brief.py` | 复盘简报只读投影（驾驶舱·复盘舱数据面二期 R5）。 |
| `portal/api_capability.py` | M3-P5 能力看板只读 mixin（挂 portal_api.Handler 继承链）。 |
| `portal/api_catalog_data.py` | 数据打通 2026-11-05（T1 后端通道组）：catalog 258 表实时元数据 / 样本只读 HTTP 出口。 |
| `portal/api_chanlun_actions.py` | 缠论动作位（I3 的最小闭环）· 动作流水 append-only。 |
| `portal/api_chanlun_buy.py` | 🛒 买点实战台（/bt-buy）——只看买点 · K-ORG-20261107-BUYDESK。 |
| `portal/api_chanlun_domain.py` | 缠论新域 4 页（I1b §3.3）· 复用智测 L1 tokens + L2 nav + L3 sec 范式。 |
| `portal/api_chanlun_pages.py` | P4 批 5：缠论页面 Mixin（chanlun 页/标注/PNG/池族）。 |
| `portal/api_chanlun_sl_tp.py` | K78/K78b 缠论止损止盈预测与自动叠加线（Handler Mixin 拆出）。 |
| `portal/api_commercial.py` | P2.1 门户只读入口：/api/commercial/*（套餐/租户/用量/审计/健康）。 |
| `portal/api_common.py` | P4 批 0：portal 共享底座（helper+方案A+状态锁/常量+导航族+tp共享+_sched判色）。 |
| `portal/api_common_alert.py` | api_common 四组拆分：alert 组（2026-10-31 WO-COMMON-SPLIT-20261031）。 |
| `portal/api_common_assets.py` | api_common 四组拆分：assets 组（2026-10-31 WO-COMMON-SPLIT-20261031）。 |
| `portal/api_common_sched.py` | api_common 四组拆分：sched 组（2026-10-31 WO-COMMON-SPLIT-20261031）。 |
| `portal/api_common_stock.py` | api_common 四组拆分：stock 组（2026-10-31 WO-COMMON-SPLIT-20261031）。 |
| `portal/api_customer.py` | P2.4 客户门户 API：/api/customer/*（登录/分析/报告下载/历史/配额）。 |
| `portal/api_d1_decision.py` | D1 最终裁决 POST API（WO-D1-DECISION-20261101，2026-11-01）。 |
| `portal/api_d1_handoff.py` | D1 交棒回执 API（WO-D1-HANDOFF-20261101；v2 WO-IFS-HANDOFF-20261103）。 |
| `portal/api_d1_meeting.py` | D1 投研会 API（WO-D1-MEETING-20261101，2026-11-01）。 |
| `portal/api_d1_training.py` | D1 training episodes 只读 API（IFS v1 F5；WO-IFS-TRAINAPI-20261104）。 |
| `portal/api_daily_data.py` | 数据日报聚合出口 mixin（K-ORG-183 M1，2026-10-18）。 |
| `portal/api_data.py` | P4 批 1：数据域 Mixin（data_health/warehouse/sync 族 + Handler 方法壳）。 |
| `portal/api_data_governance.py` | P0-E 2026-11-06：数据治理四端点只读出口（SLA / 上游健康度 / lifecycle / 源登记）。 |
| `portal/api_dataops.py` | 数据运营指挥台 /api/dataops/overview —— 采集动线 + 数据池 + 管道调度聚合视图。 |
| `portal/api_dev_legion.py` | 研发军团作战屏 v1 · 只读 API（LS-03，2026-10-28）。 |
| `portal/api_dialog.py` | 个股分析对话入口（/api/analysis/dialog/*）——独立文件，portal_api.py 只加早分派。 |
| `portal/api_dw_registry.py` | 数据仓统一取数 HTTP 入口（WP-I3，独立 handler 文件）。 |
| `portal/api_events.py` | R6 事件总线数据面（8091 侧 ingest/query，Gate 0 前置离线开发 M1 骨干）。 |
| `portal/api_evolution.py` | 进化账本只读投影（驾驶舱·复盘舱数据面二期）。 |
| `portal/api_execution.py` | R1 执行健康总线（联动层一期 T1，K-ORG-112 三层只读投影）。 |
| `portal/api_factor.py` | 因子服务只读目录 + 受限计算入口（P1）。 |
| `portal/api_flow.py` | 动作流中心 API — flow.html 后端（P4 批7 mixin） |
| `portal/api_gate.py` | 周一观察点门判只读投影（驾驶舱·复盘舱数据面二期）。 |
| `portal/api_guard_deck.py` | 看护驾驶舱入口（/api/monitor/guard/*）——独立文件，portal_api.py 只加早分派。 |
| `portal/api_guojia.py` | 郭嘉·预判对账司出口 mixin（K-ORG-191/193，2026-10-18）。 |
| `portal/api_health_portal.py` | 门户健康/观测族 Mixin 与 helper（A5 B2，2026-10-31 关羽）。 |
| `portal/api_hq.py` | HQ-06 只读 API：/api/hq/*（由 portal_api.do_GET 早分支调用）。 |
| `portal/api_huangzhong.py` | 黄忠验收事件只读投影（WO-HZ-HERMES-PHASE2-20261031）。 |
| `portal/api_intel0_deck.py` | 马超工作台 v3 实时数据源 /api/intel0/deck（2026-11-21 A0 令「接实时」）。 |
| `portal/api_intel0_v4.py` | 马超工作台 v4 Phase 2 实时数据端点 /api/intel0/v4/*（2026-11-25 施工）。 |
| `portal/api_intel_bus.py` | 情报总线唯一出口 mixin（六域→总线→双路径，2026-10-19 联调首包）。 |
| `portal/api_intel_evidence.py` | news.db 的新闻—标的显式代码证据只读投影。 |
| `portal/api_intel_graph.py` | K-MDC-E2: /api/intel-graph/dossier — one-stock candidate-edges endpoint. |
| `portal/api_intel_health.py` | 采集链健康只读出口 mixin（L0/L1 观测面 → 情报工作台面板，2026-11-08）。 |
| `portal/api_jev.py` | JEV 判定只读查询接口 —— `/api/jev/query`（2026-10-26 JEVAPI）。 |
| `portal/api_jev_access.py` | JEV 能力开放层 —— 调用留痕 + 失败溯源 + 能力目录（2026-11-07）。 |
| `portal/api_jev_evidence.py` | 消息举证证据链接口 —— `/api/jev/evidence`（2026-11-07）。 |
| `portal/api_jev_evidence_item.py` | 单条证据四级溯源接口 —— `/api/jev/evidence/item`（2026-11-07）。 |
| `portal/api_jev_graph.py` | 板块联动图接口 —— `/api/jev/graph`（2026-11-08，Step 5）。 |
| `portal/api_jev_interpret.py` | AI 解读结论接口 —— `/api/jev/interpret`（2026-11-07）。 |
| `portal/api_jev_intraday.py` | 日内 5 分钟价格回溯接口 —— `/api/jev/intraday/{code}`（2026-11-07）。 |
| `portal/api_jev_kg.py` | JEV 知识图谱只读接口 —— `/api/jev/kg`（2026-11-09，Step 2）。 |
| `portal/api_jev_platform.py` | JEV 中台健康只读接口 —— `/api/jev/platform`（2026-11-07）。 |
| `portal/api_jev_review.py` | JEV 低置信复核工作台 API（2026-10-30 K-JEV-20261030-QUEUEUI）。 |
| `portal/api_jev_story.py` | 个股叙事线接口 —— `/api/jev/story/{code}`（2026-11-07）。 |
| `portal/api_jev_target.py` | 标的四面聚合接口 —— `/api/jev/target/{code}`（2026-11-07，v2 升级）。 |
| `portal/api_jev_wordcloud.py` | JEV 判定加权词云只读接口 —— `/api/jev/wordcloud`（2026-11-07）。 |
| `portal/api_kb.py` | 知识库检索 API（portal 挂载用）。 |
| `portal/api_kb_corpus.py` | 语料知识库只读接口（YouTube 量化语料，portal 独立 handler 文件）。 |
| `portal/api_kb_qa.py` | 知识库问答 HTTP handler（预接线，未注册到运行中的 8091）。 |
| `portal/api_kb_read.py` | 知识库只读 HTTP handler（预置，未接线）。 |
| `portal/api_kg.py` | P4 批3：知识图谱域 Mixin（kg 页族 17 方法 + 卡片/标注 JS 与小函数）。 |
| `portal/api_learning_conclusions.py` | W3-3b 学习结论只读 API：GET /api/learning/conclusions。 |
| `portal/api_learning_tool_intel.py` | W3-4 工具情报库只读 API：GET /api/learning/tool-intel（task-161）。 |
| `portal/api_legion_ops.py` | 军团作战大屏数据源（K-ORG-121 L3）：GET /api/legion/ops |
| `portal/api_legion_ops_v2.py` | 军团作战大屏数据源 v2（K-ORG-121 L3+ · 下钻/派工/复盘三端点） |
| `portal/api_lineage.py` | 管道血缘只读 mixin（挂 portal_api.Handler 继承链）。 |
| `portal/api_manager_portal.py` | 门户管理/雇佣族 Mixin（A5 B3，2026-10-31 关羽）。 |
| `portal/api_misc.py` | P4 批7-MISC：杂域合并 Mixin（qpzm/org/aim/vd/subscribe/feishu/intel/audit/devops 页族 |
| `portal/api_misc_home.py` | K-STOCK-167 驾驶舱数据面（自 home_server.py/8094 移植，方案 A 拍板）。 |
| `portal/api_model_admin.py` | 模型管理控制台 API（10-18 · 纯标准库 · 127.0.0.1:8098） |
| `portal/api_monitor.py` | 个股批量监控入口（/api/monitor/*）——独立文件，portal_api.py 只加早分派。 |
| `portal/api_news_intel.py` | 新闻情报台聚合出口 mixin（K-ORG-208 判读输出台视图，2026-10-19）。 |
| `portal/api_notify.py` | 通知指挥四态队列只读聚合出口 mixin（K-ORG-201 W36，2026-10-19）。 |
| `portal/api_os_goal.py` | OS 目标/事项/成果接口（G0 骨架） |
| `portal/api_pages_portal.py` | 门户页面渲染族 Mixin（A5 B1/B1b，2026-10-31 关羽）。 |
| `portal/api_perf.py` | M4-P5 投研绩效看板只读 mixin（挂 portal_api.Handler 继承链）。 |
| `portal/api_portfolio.py` | P4 批7-PF：持仓/投委会域 Mixin（debate/council 页族 + portfolio 函数族）。 |
| `portal/api_portfolio_csv.py` | P4 批7-PF 函数族拆出：portfolio 摘要/CSV/平仓原因分类/配置生效。 |
| `portal/api_replay.py` | M1-③ 事件回放查询只读 mixin（挂 portal_api.Handler 继承链）。 |
| `portal/api_screen.py` | P4 批7-SCR：数据/筛选域 Mixin（screen 页族 + build_screen/kline/chips 函数族）。 |
| `portal/api_screen_kline.py` | 选股屏 K 线数据族（A5 拆分首批，2026-10-31 关羽 P129）。 |
| `portal/api_sim_confirm.py` | 门户：模拟交易人工确认 API v2（IFS v1 F4；WO-IFS-PAPER-20261103）。 |
| `portal/api_tickets.py` | 工单只读投影（驾驶舱一期·复盘舱数据面）。 |
| `portal/api_trace_drilldown.py` | A 方案交付物：轻量 trace + 血缘 下钻看板（只读）。 |
| `portal/api_ui_today.py` | I2 今日页聚合器 —— GET /api/ui/today.json（只读，目标 < 2s）。 |
| `portal/api_unified.py` | M1 统一投影只读 mixin（挂 portal_api.Handler 继承链）。 |
| `portal/api_xq_intel.py` | 雪球情报出口 mixin（两线预案 M-RT3 消费端门户挂载，2026-10-18）。 |
| `portal/api_zhice_bff.py` | 零界只读 BFF：智策健康 + 菜鸟只读统计 + 契约入口。 |
| `portal/api_zhuge_adoption.py` | api_zhuge_adoption.py — 诸葛亮建议采纳率只追加路由（WO-OS-32 / C1，2026-10-23； |
| `portal/api_zhuge_brief.py` | WO-OS-04 诸葛亮建议引擎（规则版 v1）；WO-OS-20 扩第七源 pushflow。 |
| `portal/api_zhuge_review.py` | 诸葛亮 IDE 复核 HTTP 适配器（P0 + 运营化 2026-10-31，WO-LEGION-REVIEWOPS-20261031）。 |
| `portal/api_zhuge_route.py` | WO-OS-09 诸葛亮建议引擎只读路由（GET /api/zhuge/brief，2026-10-21）。 |
| `portal/approval_card.py` | K-ORG-201 W37：管理公告审批卡（老田飞书卡片确认 → 审批留痕）。 |
| `portal/approval_control.py` | S2 审批卡回调处理（D2-D3，2026-10-30 WO-SUPERVISOR）。 |
| `portal/auth_gateway.py` | Phase A auth-gateway（2026-10-30，单独模块，与只读 BFF 分离）。 |
| `portal/auth_oidc.py` | B1 OIDC 客户端（Pocket ID，默认关；不替换密码登录入口）。 |
| `portal/auth_oidc_runtime.py` | B2 OIDC runtime 配置包装层。 |
| `portal/authorization.py` | 授权名单主表读取/查询（P0-2，2026-10-26）。 |
| `portal/block_triage.py` | 通知队列 blocked 存量分诊只读分析器（FB-G 工位，2026-10-20）。 |
| `portal/board_bt.py` | 板块分析与回测 —— `board_bt`（2026-11-09）。 |
| `portal/build_authorization.py` | 授权名单主表构建（P0-2，2026-10-26）。 |
| `portal/build_daily_data_public.py` | 数据日报公网快照构建器（K-ORG-186 M2，2026-10-18）。 |
| `portal/build_dept_chats.py` | 按组织架构批量建部门群 + 拉 5 个监督席 + 部门全员（2026-11-22）。 |
| `portal/build_guojia_public.py` | 郭嘉对账公网快照构建器（K-ORG-191，2026-10-18，同 build_daily_data_public 判例）。 |
| `portal/build_houfeng_index.py` | 候风平台门户页生成器：模板 _templates/houfeng_index.src.html -> 产物 houfeng/index.html |
| `portal/build_pick_details.py` | 对今日选股清单逐只抓取全维度事实包 → portal/data/pick_details/<code>.json |
| `portal/build_pick_verdicts.py` | 选股信号后验计算器：历史池子里的票，信号日后 1/3/5 交易日的真实反应。 |
| `portal/build_platform_today.py` | 宿主首页 · 三平台今日一句 |
| `portal/build_todays_picks.py` | 聚合全部选股策略今日强制扫描结果 → portal/data/todays_picks.json |
| `portal/cainiao_auth.py` | 菜鸟(yudao) OAuth2 Bearer token 校验模块 —— X1 登录整合预置（2026-10-08）。 |
| `portal/card_actions.py` | K-PUSH-004：交互动作统一注册表（按钮归档）。 |
| `portal/card_audit.py` | H-B · 卡片模板覆盖审计（P3-lite 波次 2026-10-20，纯离线只读）。 |
| `portal/card_sign.py` | 卡片回调安全：HMAC 签名 + request_id 幂等（W40 收口，2026-10-26）。 |
| `portal/card_templates.py` | FB-L · 卡片差异化模板注册表（8097 发送侧，P1 波次 2026-10-20）。 |
| `portal/chanlun_buy_coarse.py` | 粗信号可执行性检验块（自 api_chanlun_buy 拆出，保持页面文本不变）。 |
| `portal/chanlun_viewer.py` | 缠论查看器前端片段（2026-11-07 从 api_chanlun_pages.py 拆出）。 |
| `portal/check_houfeng_publish.py` | 候风发布集锁校验（K-HF-PUB-20261116）。 |
| `portal/comm_dispatch.py` | 阚泽部 · 派单通道（K5.1，WO-FS-148-7）。 |
| `portal/comm_flags.py` | 阚泽部 · 开关读取统一入口（WO-FS-152）。 |
| `portal/comm_intake.py` | 阚泽部 · 智能接话层（K2.1 + K3.1，WO-FS-148-4/5）。 |
| `portal/comm_interest.py` | 阚泽部 · customer_interest 聚合与商机信号（K4.1/K4.2，WO-FS-148-6）。 |
| `portal/comm_memory.py` | 阚泽部 · 会话记忆（K2.2，WO-FS-148-4）。 |
| `portal/comm_router.py` | 阚泽部 · 通信入口智能路由核心（K1.1/K1.2/K1.3，WO-FS-148-2/3/4）。 |
| `portal/comm_summarize.py` | 阚泽部 · 出向智能摘要（K5.2，WO-FS-148-8）。 |
| `portal/comm_zhuge.py` | 阚泽部 · 诸葛亮咨询位（K6，WO-FS-148-10）。 |
| `portal/conftest.py` | pytest 收集排除：脚本式自检文件（K-STOCK-211 任务 4，2026-10-17）。 |
| `portal/contacts_store.py` | contacts_store.py — 商业关系库（客户/投资人/VP/文档档案）。 |
| `portal/council_evidence.py` | 议事依据读取器：给 5 个监督席提供「发言前必须读」的数据（2026-11-22）。 |
| `portal/council_flow.py` | 议事决议自动流转（2026-11-22）。 |
| `portal/council_ops.py` | council_ops.py — 议会厅交互桥（v3，2026-10-23）。 |
| `portal/council_poll.py` | 零界议事系统 · 通用轮询器（2026-11-22）。 |
| `portal/council_queue.py` | 议事队列：分级 + 攒批 + 到点一起开（2026-11-22）。 |
| `portal/council_v2.py` | 零界议事协调器 v2（2026-11-22）。 |
| `portal/d1_data.py` | D1 投研工作台数据口（2026-10-30 WO-D1-RESEARCH）。 |
| `portal/daily_report/_audit_settle_1120.py` | 核对当日（20261120）到期项：cohorts/*/maturities 推算 vs settlements.jsonl 实落。只读。 |
| `portal/daily_report/_check.py` | 对每日汇报 H5 做移动端截图 + 交互自检（只读，不改页面）。 |
| `portal/daily_report/_check_drift.py` | 数据驱动守卫：篡改数据包，验证页面每个数字都真的跟着变。 |
| `portal/daily_report/_diff_arena.py` | 逐票对比：同一个 cohort，cohort 结算口径 vs arena 成交口径，差在哪只票。 |
| `portal/daily_report/_patches/_fix_margin_ev.py` | 重写两融抽屉：原内容是 11-06 08:39 的快照（全篇建立在「深市 0 只」上）， |
| `portal/daily_report/_patches/_rewrite_readable.py` | 把每日汇报 H5 的文案从「内部工作稿」改写为「外部人能读」。 |
| `portal/daily_report/_patches/_wire_data.py` | 把日报 H5 的静态文案改成数据驱动（换日不再手改模板）。 |
| `portal/daily_report/_patches/_wire_hold.py` | 给日报接「买入后表现」一列。 |
| `portal/daily_report/_probe_settle_1610.py` | — |
| `portal/daily_report/_settle_check_1610.py` | — |
| `portal/daily_report/_shot_arena.py` | 只读自检：渲染 paper_arena.html 截图 + 抓控制台错误 + 核对首页关键文本。 |
| `portal/daily_report/_shot_houfeng.py` | 只读自检：把 houfeng.html 渲染成截图，用于确认降级线区块是否真的显示。 |
| `portal/daily_report/_sync_rolling.py` | 把 status_latest.json 的 rolling 字段按最新 cohort_track.rolling_alpha() 重算同步。 |
| `portal/daily_report/_verify_settle_1610.py` | — |
| `portal/daily_report/build.py` | 每日汇报 H5 构建器：数据 JSON + 模板 → 自包含单文件 index.html。 |
| `portal/daily_report/build_arena.py` | 把 arena/latest.json 注入 arena_template.html → paper_arena.html |
| `portal/daily_report/build_houfeng.py` | 候风信号台账独立页构建器。 |
| `portal/daily_report/build_houfeng_today.py` | 候风 · 今日状态页构建器（D1 日更第一件）。 |
| `portal/daily_report/build_lens.py` | 把 lens/latest.json 注入模板，生成 multi_lens.html。 |
| `portal/daily_report/check_products.py` | 按 product_registry.yaml 实测每个逻辑产物的新鲜度。 |
| `portal/daily_report/cohort_track.py` | 信号台账：方案产出的【所有】满足条件的票，自动登记 → 监控 → 到期复盘。 |
| `portal/daily_report/cohorts/health_check_20261110.py` | 【已废弃 2026-11-11】判据有缺陷，勿再用：本脚本先取 max(trade_date) 当 asof， |
| `portal/daily_report/cohorts/health_check_20261111.py` | 【已废弃 2026-11-11】判据有缺陷，勿再用：本脚本先取 max(trade_date) 当 asof， |
| `portal/daily_report/data_health.py` | 盘后数据巡检：断言「每张表的最新数据日 == 目标数据日」。 |
| `portal/daily_report/gen_registry_catalog.py` | 从 catalog.json 生成「物理表层」登记（product_registry_catalog.yaml）。 |
| `portal/daily_report/health_check_20261116.py` | 2026-11-16 盘后数据体检：七类覆盖 + 两融口径（复用 _gen_daily_h5 的 scan_datasets/margin_status）。 |
| `portal/daily_report/health_check_20261124.py` | 2026-11-24 盘后数据体检：七类覆盖 + 两融口径（复用 _gen_daily_h5 的 scan_datasets/margin_status）。 |
| `portal/daily_report/health_check_20261204.py` | 2026-12-04 盘后数据体检：七类覆盖 + 两融口径（复用 _gen_daily_h5 的 scan_datasets/margin_status）。 |
| `portal/daily_report/hold_track.py` | 持仓跟踪：算「这批票买了以后到现在怎么样」。 |
| `portal/daily_report/lens_engine.py` | 多棱镜：一份事实 × 多种互斥解释 × 数据判定。 |
| `portal/daily_report/paper_arena.py` | 多策略前向模拟盘（paper arena）—— 让系统自己完成买卖动作 |
| `portal/daily_report/sector_synth.py` | 板块日线：本地自合成，替代已断供的上游板块数据。 |
| `portal/daily_report/test_settle_pending.py` | settle() 的「数据未发布」与「真缺价」必须分开（2026-11-11 立）。 |
| `portal/daily_report/test_snap_guard.py` | 快照价格守卫（snap_guard）的判定测试。 |
| `portal/daily_report/verify_arena.py` | arena 正确性校验：不靠自洽，靠外部锚点。 |
| `portal/dead_letter.py` | K-ORG-201 W38：送达死信账（dead_letters.jsonl）。 |
| `portal/defer_retry.py` | 延迟队列的重试策略与死信判定（2026-11-22）。 |
| `portal/dev_legion_aggregate.py` | 研发军团作战屏 · 聚合层（LS-04，2026-10-28）。 |
| `portal/dev_legion_ai_card.py` | 研发军团作战屏 · AI 席位卡数据（LS-05，2026-10-28）。 |
| `portal/dev_legion_quant_card.py` | 研发军团作战屏 · 量化席位卡数据（LS-06，2026-10-28）。 |
| `portal/dev_legion_quant_real.py` | 作战屏 v1.1 · 策略运行只读聚合（LV-02，2026-10-29）。 |
| `portal/dev_legion_risk_card.py` | 研发军团作战屏 · 回测/风控卡数据（LS-07，2026-10-28）。 |
| `portal/dev_legion_risk_real.py` | 作战屏 v1.1 · 影子/回测只读聚合（LV-03，2026-10-29）。 |
| `portal/factor_worker.py` | 因子计算 worker（独立子进程；只读 parquet，不联网、不写库）。 |
| `portal/feed_extract.py` | 投喂正文抽取（P2 投喂补强，2026-10-26）。 |
| `portal/feishu_acceptance.py` | 邓芝台 · W4 验收脚本（2026-10-24）。 |
| `portal/feishu_app_pool.py` | 角色 → 飞书应用凭据池（W2 前置，2026-10-24）。 |
| `portal/feishu_bot_base.py` | 零界机器人公共壳 v1（邓芝台 W1，2026-10-24）。 |
| `portal/feishu_bot_ws.py` | 飞书下钻机器人（L1）· WebSocket 长连接，无需公网 IP。 |
| `portal/feishu_card_v2.py` | 飞书卡片 2.0 通用多层折叠卡 builder（下钻形态 L0）。 |
| `portal/feishu_console.py` | 邓芝台 · 飞书中台管理台（W1 离线版，2026-10-24）。 |
| `portal/feishu_control.py` | 飞书控制中枢（K-STOCK-135）：卡片按钮 → 后端四域真实落盘。 |
| `portal/feishu_dsh_bot.py` | 零界·执行 bot（zb.owner.exec）—— 我的远程入口（W2 目标文件，2026-10-24）。 |
| `portal/feishu_dsh_relay.py` | 飞书私聊 → DSH headless → 回复（远程桥，2026-10-24 增强版）。 |
| `portal/feishu_notify_bot.py` | 零界·通知 bot 常驻壳入口（zb.ops.notify，2026-10-25 拉起）。 |
| `portal/feishu_push.py` | 飞书推送统一封装 v1（2026-10-25）。 |
| `portal/feishu_registry.py` | 飞书机器人注册表与路由表（邓芝台 · W1 底座，2026-10-24）。 |
| `portal/feishu_render.py` | 飞书统一输出协议（2026-11-22）。 |
| `portal/feishu_rollback_drill.py` | W3 切换回滚演练（dry-run，2026-10-24）。 |
| `portal/feishu_sender_switch.py` | W3 sender 统一切换器（dry-run 默认可跑，2026-10-24）。 |
| `portal/feishu_sop_runner.py` | 新增机器人 7 步 SOP 执行器（W4 演练工具，2026-10-24）。 |
| `portal/feishu_target_audit.py` | 飞书收件人可达性审计（W3 清债工具，2026-10-24）。 |
| `portal/feishu_target_recollect.py` | 新 app 域收件人重采工具（W3 sender 统一前置，2026-10-24）。 |
| `portal/feishu_w3_preflight.py` | W3 切换窗口前置检查（GO / PARTIAL-GO / NO-GO，2026-10-24）。 |
| `portal/gen_result_evidence.py` | WO-OS-27 首个真实 ResultEvidence 供数器（2026-10-21）。 |
| `portal/harvest_adoption.py` | harvest_adoption.py — 诸葛亮建议采纳率归集器（C1 · 服务器侧方案，2026-10-23）。 |
| `portal/hermes_report_job.py` | Hermes 军机驿日报/周报/月报 · 平台侧定时抓取与投递（H3 收尾，2026-10-26）。 |
| `portal/identity_registry.py` | IdentityContext registry resolver（P3 统一身份，只读）。 |
| `portal/ifs_envelope.py` | IFS F1b：D1 读接口统一 envelope / request_id 接线（WO-IFS-ENVELOPE-20261104）。 |
| `portal/ifs_idempotency.py` | IFS G1：D1 写接口幂等重放（WO-IFS-IDEMP-20261104）。 |
| `portal/inbound_gateway.py` | W43 入向受理器（飞书通知指挥四期 · 环 2 投喂环主施工）。 |
| `portal/intel_extract.py` | 情报五要素抽取 v0 —— 人 / 地 / 事 / 物 / 组织。 |
| `portal/intel_feishu_export.py` | K-MDC-E3 (阚泽·信驿司): feishu intel export — windowed, read-only, receipted. |
| `portal/issues_store.py` | issues_store.py — OS 问题账本（问题生命周期管理：发现→认领→解决→清除归档）。 |
| `portal/jev_card_action.py` | 盯盘预警卡片动作统一 handler（W3 清债：9104 老链迁移目标，2026-10-24）。 |
| `portal/jev_casebook.py` | JEV 组合 pattern 案例库 + 演化路径验证器（P5.2 / P5.3 / P5.4）。 |
| `portal/jev_chain.py` | 接力层 —— 连板梯队 / 龙虎榜席位 / 上榜原因（2026-11-08） |
| `portal/jev_cross.py` | 涨停事件交叉卡 v2（J-03，2026-11-13 定案两维卡） |
| `portal/jev_flow.py` | 资金流与披露层 —— `jev_flow`（2026-11-08，Step 5 补第 2/3 刀）。 |
| `portal/jev_graph.py` | 板块联动网络 —— `jev_graph`（2026-11-08，Step 5）。 |
| `portal/jev_hit_basis.py` | 判定命中溯源与准入校验 —— 「这条新闻凭什么算这只股票的事件」的答案层。 |
| `portal/jev_kg.py` | JEV 知识图谱关系层（Step 2 / 2026-11-09）。 |
| `portal/jev_pattern.py` | JEV 组合 pattern 匹配引擎（P5.1 · 2026-11-10）。 |
| `portal/jev_seat.py` | 席位层 —— 龙虎榜席位分层与匿名化（J-02，2026-11-13） |
| `portal/jev_snapshot_gate.py` | JEV 社交快照可信度闸门（渲染层共享纯函数 + 校准链路唯一取数口） |
| `portal/jev_social.py` | 散户热度读取层 —— 雪球四榜 + 股吧人气榜 + 股吧帖子（2026-11-08） |
| `portal/jev_theme.py` | 题材层（开盘啦概念）—— 板块口径的第二条腿（2026-11-08）。 |
| `portal/job_spec_registry.py` | Persistent, non-executable descriptors for minute execution sources. |
| `portal/kg/__init__.py` | api_kg 拆分目录：kg_html / kg_service（第一批）。 |
| `portal/kg/kg_html.py` | kg 页族 HTML 片段（resonance/net/overview）（P4 api_kg 拆分第一批：自 api_kg.py 纯搬运，零行为变化）。 |
| `portal/kg/kg_js.py` | KG 页面内嵌 JS 常量（拆分收尾，2026-10-30 自 api_kg.py 迁出）。 |
| `portal/kg/kg_pages_canvas.py` | kg 页族 canvas/canvas_v2（api_kg 拆分第四批，纯搬运 self→h）。 |
| `portal/kg/kg_pages_events.py` | kg 页族 events/doc/battle（api_kg 拆分第三批，纯搬运 self→h）。 |
| `portal/kg/kg_pages_misc.py` | kg 页族 misc（api_kg 拆分第二批：ask/lexicon/flow/label/card/shadow/map/company/page）。 |
| `portal/kg/kg_service.py` | kg 数据/写入 helper（label/card save+diff）（P4 api_kg 拆分第一批：自 api_kg.py 纯搬运，零行为变化）。 |
| `portal/kg_stock_query.py` | 轻量股票血缘查询脚本（供 Bot subprocess 调用）。 |
| `portal/km_feishu_hub.py` | KM 知识库飞书联动枢纽（127.0.0.1:8099）。 |
| `portal/legacy_telemetry.py` | 旧模板调用遥测（P3 观察期，2026-10-25）。 |
| `portal/legion_write_guard.py` | 军团写接口的浏览器上下文守卫（2026-10-30 P0 安全加固）。 |
| `portal/m_analysis.py` | 分析总览 H5 payload（2026-10-26，统一分格第一批）。 |
| `portal/m_api.py` | 移动端页面数据接口 /api/m/*（P1，2026-10-25）。 |
| `portal/m_brief.py` | 信息采集·今日简报 H5 payload（2026-10-26）。 |
| `portal/m_contract.py` | 移动端页面契约加载与校验 v1（2026-10-25）。 |
| `portal/m_feed.py` | 投喂面 H5 payload（P1-3，2026-10-26）：/m/feed。 |
| `portal/m_links.py` | 卡片/消息里的移动端链接自动签发（2026-10-25，P1 后续批次）。 |
| `portal/m_public_gate.py` | 移动端公网受限门 m_public_gate.py（2026-10-25，P0 公网方案执行）。 |
| `portal/m_push.py` | 推送中台 H5 payload（2026-10-26，本地直读版）。 |
| `portal/m_score.py` | 5 核心评分口径快照（B1-2，2026-10-26）。 |
| `portal/m_strategy.py` | 策略工单 H5（W43 环 3 工程落地，2026-10-26）。 |
| `portal/m_summary.py` | 8091 只读汇总 API（供 Hermes 总控/H4 协同，2026-10-26）。 |
| `portal/m_test_cards.py` | 一键发送「逐页测试卡」脚本（2026-10-25）。 |
| `portal/m_tokens.py` | 移动端页面令牌（HMAC-SHA256）v1（2026-10-25）。 |
| `portal/market_performance.py` | 只读绩效账本投影（K-STOCK-132）。 |
| `portal/notification_decision.py` | K-PUSH-012: 人工/Hermes 通知决策账；执行需单独启用，不使用 schedule.json 触发。 |
| `portal/notify_contracts.py` | K-ORG-201 轨道A：通知指挥底座契约（单一事实源）。 |
| `portal/org_command_api.py` | org_command_api.py — Agent 指挥台后端（K-ORG-190，2026-10-19 老田拍板四项落地） |
| `portal/os_asr.py` | 本地离线高精度语音识别（SenseVoiceSmall / funasr）—— 加固版。 |
| `portal/os_bp.py` | G2a：商业计划（BP v1/v2）隔离生成器。 |
| `portal/os_controlled.py` | C 阶段最小真实受控闭环（CONTROLLED_ONLY）。 |
| `portal/os_goal_contract.py` | OS 目标—事项—成果合同 v1.1（G0 内核判据，纯函数、只读、可单测） |
| `portal/os_goal_store.py` | OS 事项账本 v1.1（G0：append-only 事件账本 + 哈希链 + 投影） |
| `portal/os_quickstart.py` | Quickstart：一句话 → 一张卡 → 确认即执行（首版主交互） |
| `portal/os_software_flow.py` | 软件面流程（G1）：需求→推荐卡→授权→工单/认领→隔离执行→测试→试用→验收→返工 v2 |
| `portal/overview_layers.py` | overview 分层取数（2026-11-08 K-ORG-20261108-OVWSPLIT）。 |
| `portal/paper_data.py` | paper MVP 只读数据口（2026-10-30 WO-INV-PAPER-UI）。 |
| `portal/policy_geo_collector.py` | policy_geo_collector.py — 政策地缘情报域采集器（免费公开源起步）。 |
| `portal/pool_data.py` | ACAD1（司马徽）推荐池只读数据口（IFS-POOL，2026-11-03）。 |
| `portal/portal_api.py` | OS 控制台 API 桥（纯标准库）— 127.0.0.1:8091 |
| `portal/portal_db.py` | 综合平台数据底座：portal.db 三表（K-STOCK-094，K-STOCK-093 第一步）。 |
| `portal/portal_report.py` | 青萍之末分析师报告引擎（portal_report）—— K244。 |
| `portal/publish_picks.py` | publish_picks.py — X5 选股公网发布一键链（sync + 多文件线上比对 + 状态留痕） |
| `portal/publish_schedule_server.py` | publish_schedule_server.py — picks 定时发布管理页 + 本地调度器（127.0.0.1:8095） |
| `portal/publish_watchdog.py` | publish_watchdog.py — picks 公网发布看门狗（本地定时兜底） |
| `portal/push_605100_drill.py` | 605100 华丰股份 L0 正式折叠报告（下钻形态实机验证）。 |
| `portal/push_admin_server.py` | AI 工作站 · 推送中台（127.0.0.1:8097）——消息触达底座，商业化入口。 |
| `portal/push_daily_digest.py` | 军机驿·推送日报（P1-4，2026-10-26）：每日一条只读摘要卡。 |
| `portal/push_egress_audit.py` | 推送出口审计 v2（四通道版，2026-12-01 全量重审）。 |
| `portal/push_legacy_audit.py` | 旧模板调用审计（P3 观察期，2026-10-25）。 |
| `portal/push_matrix.py` | 市场推送矩阵解析器（K-ORG-197 轨道A，W32 提前实装 2026-10-19）。 |
| `portal/push_matrix_send.py` | 客户推送发送器（K-ORG-197 轨道C，工单 W34 提前实装）。 |
| `portal/push_picks_digest.py` | 今日选股 · 手机速览版直投（内容直投方案 A）。 |
| `portal/push_picks_public_link.py` | 今日选股公网链接（带访问码）→ 飞书（个人 + 家人群）。 |
| `portal/push_picks_upgrade_note.py` | picks.html 两轮改版升级通告 → 飞书（个人 + 机器人在的群）。 |
| `portal/push_unified_adapter.py` | P2 生产者统一分装适配器（2026-10-25）。 |
| `portal/qd_daily_snapshot.py` | qd_daily_snapshot.py — 全市场基础数据每日快照（K-STOCK-028） |
| `portal/qd_replay_verify.py` | 尾盘两段式历史回放验证（K-STOCK-025 验证轮） |
| `portal/qd_scanner.py` | 量子双刀全市场扫描器（研究预览版，K-STOCK-022） |
| `portal/qd_view.py` | qd_view.py — 量子双刀 · 选股中心 展示层（K-STOCK-027 分层重构） |
| `portal/quant_mid/__init__.py` | — |
| `portal/quant_mid/api_routes.py` | K-QUANT-002: quant_mid REST API 子路由 —— 挂载到 8097 push_admin_server. |
| `portal/quant_mid/guojia_adapter.py` | K-QUANT-004: 郭嘉·缠论信号适配层 — chan_monitor → trade_pool. |
| `portal/quant_mid/test_trade_pool.py` | K-QUANT-001: trade_pool 单元测试 (mock psycopg2). |
| `portal/quant_mid/test_trade_pool_feedback.py` | K-QUANT-004: trade_pool 双向反馈列 (feedback_*) 单元测试. |
| `portal/quant_mid/trade_pool.py` | K-QUANT-001: trade_pool 推池接口 + 状态机。 |
| `portal/rate_limit.py` | P2.5 生产化：轻量内存限流（滑窗），供门户/客户 API 使用。 |
| `portal/redeliver.py` | W41 死信自动补达（2026-10-26）：退避 + 次数封顶 + 独立补达流水。 |
| `portal/redeliver_policy.py` | T77（2026-11-20）：死信补达的三道闸。 |
| `portal/refresh_zb_hq_snapshot.py` | CMP-266 工作台「指挥部」页面（/zb-hq）快照刷新器。 |
| `portal/register_feishu_watchdog_task.py` | 注册 FeishuBotWatchdog SYSTEM 计划任务（每 5 分钟自愈拉起飞书机器人）。 |
| `portal/renewal_reminder.py` | 订阅到期前提醒 · 纯函数能力（飞书中台 P3.7-lite · L-B 工位 2026-10-20）。 |
| `portal/renewal_state.py` | 订阅到期提醒 · 时区口径 + 已发去重状态（P3.8-lite · M-A 工位 2026-10-20）。 |
| `portal/risk_feedback_ledger.py` | 执行反馈账本 v0（盯盘→策略回流 · 协作协议 v0 账本解耦）。 |
| `portal/route_baseline.py` | portal_api.py 路由回归基线（K-STOCK-077 P-4 第一步）。 |
| `portal/route_table.py` | portal_api GET 精确路由表（B4a-lite，2026-10-31 关羽）。 |
| `portal/run_bot_now.py` | — |
| `portal/run_build_pick_verdicts_safe.py` | build_pick_verdicts.py 安全运行器（P2-1）：固定 py311 + 超时 + 分片 + 进度日志 + 独立输出。 |
| `portal/safe_urlopen.py` | 安全 urlopen：仅允许 http/https scheme（portal 树副本；含回环禁代理豁免）。 |
| `portal/score_guard.py` | 评分口径守卫（B1，2026-10-26）：5 个核心指标的强制校验/展示规范。 |
| `portal/score_registry.py` | 零界评分口径注册表（Score Registry，2026-10-26）。 |
| `portal/server_gate.py` | 今日选股公开访问壳：访问码 Cookie 门禁 + 路径白名单（源头版，进 git）。 |
| `portal/setup_tunnel_api.py` | Cloudflare API Token 模式：建命名隧道 → 绑 DNS → 起 cloudflared → 改链接基地址。 |
| `portal/share_tokens.py` | 分享令牌（K-PUSH-002 A1）——推送卡片深链的溯源 token：签发/校验/访问账。 |
| `portal/sim_confirm.py` | 门户：模拟交易人工确认（WO-BOT-CONFIRM）。 |
| `portal/source_names.py` | 渠道（source）标识 → 中文名：全站单一事实源。 |
| `portal/start_feishu_bot.py` | FeishuBotWatchdog 拉起器：无 feishu_bot_ws 进程则 DETACHED 启动。 |
| `portal/stock_card.py` | stock_card.py — 全站统一股票详情卡（K-STOCK-051，046 §5.1 一致性规范落地） |
| `portal/strategy_market.py` | K-STOCK-122 策略市场数据层（纯只读，零第三方依赖）。 |
| `portal/strategy_pool_projection.py` | Fail-closed, read-only strategy-pool membership projection. |
| `portal/strategy_ring.py` | W43 策略工单环 MVP（2026-10-26）：选股方法 → 工单 → LLM 草案 → 回测留桩 |
| `portal/strategy_worker.py` | 策略工单后台 worker（W43 环 3）：解析→回测→前视→影子/拒绝。 |
| `portal/subscription_store.py` | 订阅账本最小集（飞书中台 P2 · FC-B 工位，契约先行）。 |
| `portal/subscriptions.py` | K-STOCK-122 M3 订阅与组合数据层（单用户版，纯标准库）。 |
| `portal/sync_ledger.py` | 交易台账快照生成（K-STOCK-353）：quant_backtest/positions.json → portal/data/ledger.json。 |
| `portal/sync_publish.py` | sync_publish.py — X5 快照刷新一键脚本 |
| `portal/tech_feed.py` | tech_feed.py — 科技前沿域采集（免费公开源）。 |
| `portal/test_alert_source_health.py` | Adversarial, isolated tests for the alerts display and source evidence. |
| `portal/test_alerts_level.py` | E8 预警分级：build_alerts 每条 alert 须含 level ∈ {market,eng,strategy}， |
| `portal/test_api_a2a.py` | A2A cards API：7 卡 discovery、单卡、未知 404。 |
| `portal/test_api_brief.py` | 复盘简报只读投影单测（仿 test_api_tickets.py / test_api_gate.py 判例）。 |
| `portal/test_api_common_env_allowlist.py` | B5（2026-10-21）：_load_cainiao_env 注入面白名单化测试。 |
| `portal/test_api_evolution.py` | 进化账本只读投影单测（仿 test_api_tickets.py 判例）。 |
| `portal/test_api_factor.py` | api_factor P1 契约测试：目录/健康/单因子/compute 校验与缓存。 |
| `portal/test_api_flow.py` | R4 rerun 扩容单测（仿 test_api_evolution.py 判例）。 |
| `portal/test_api_flow_artifact_auth.py` | P1-01 回归：/api/flow/artifact 产物预览必须鉴权（K-SEC-20261108-FLOW-ARTIFACT-AUTH）。 |
| `portal/test_api_flow_pg_credentials.py` | P1-02 回归：PG 凭据单一来源 + 缺凭据 fail-closed。 |
| `portal/test_api_gate.py` | 周一门判只读投影单测（仿 test_api_tickets.py 判例）。 |
| `portal/test_api_guojia.py` | 郭嘉出口单测（K-ORG-191，仿 test_api_brief.py 判例，tmp 注入不读真实产物）。 |
| `portal/test_api_hq.py` | HQ-06 /api/hq/* 只读契约：8 端点、未知 404、无写路径。 |
| `portal/test_api_intel0_v4.py` | api_intel0_v4 六端点单元测试（离线直调，不依赖 8091 进程）。 |
| `portal/test_api_news_intel.py` | K-ORG-207/208：api_news_intel 判读输出台聚合单测。 |
| `portal/test_api_notify.py` | K-ORG-201 W36：api_notify 四态队列只读聚合单测。 |
| `portal/test_api_tickets.py` | 工单只读投影单测（驾驶舱一期，仿 test_execution_mixin.py 判例）。 |
| `portal/test_api_zhuge_adoption.py` | test_api_zhuge_adoption.py — C3 契约测试：POST /api/zhuge/adoption 路由接线。 |
| `portal/test_api_zhuge_brief.py` | — |
| `portal/test_api_zhuge_route.py` | — |
| `portal/test_approval_flow.py` | K-ORG-201 W37/W38：公告审批流（卡片确认）+ 送达证据/死信 单测。 |
| `portal/test_auth_session_persist.py` | S1（2026-11-03）8091 会话持久化单元测试。 |
| `portal/test_auto_commit_secret.py` | K-STOCK-185：agent_auto_commit 敏感内容守卫正则自测（纯函数级，不碰 git）。 |
| `portal/test_bot_ws_backoff.py` | P2.7 bot WS 内部重连退避单测（G-A 工位）。 |
| `portal/test_briefing_special.py` | 田丰简报 / 人专项页面：路由、鉴权、链接静态断言。 |
| `portal/test_bundle_branding.py` | P2.6 FE-A：8787 大 bundle 品牌残余分拣抽查。 |
| `portal/test_cainiao_auth.py` | cainiao_auth.py 单元测试：不依赖外部网络（mock urllib / 本地 http.server）。 |
| `portal/test_capability_mixin.py` | portal mixin pytest 收编（M3-P5）：api_capability + api_unified 读侧。 |
| `portal/test_card_actions_dispatch.py` | WO-FS-141 · P3.11-lite：card_actions.dispatch 买点订阅/退订迁移单测。 |
| `portal/test_card_audit.py` | H-B · card_audit 审计脚本单测（P3-lite 波次 2026-10-20，离线只读）。 |
| `portal/test_card_templates.py` | FB-L · card_templates 单测（P1 波次 2026-10-20，离线纯函数）。 |
| `portal/test_case_page.py` | Case 前端：路由、审批门、现有会议接口复用。 |
| `portal/test_comm_dispatch.py` | 阚泽部派单通道单测（K5.1，WO-FS-148-7）。 |
| `portal/test_comm_intake.py` | 阚泽部 会话记忆 + 智能接话层单测（K2.1/K2.2/K3.1）。 |
| `portal/test_comm_interest.py` | 阚泽部 customer_interest 聚合与商机信号单测（K4.1/K4.2）。 |
| `portal/test_comm_interest_api.py` | `/api/comm/interest` 商机信号只读端点测试（K4.2 展示端，WO-FS-148-9）。 |
| `portal/test_comm_router.py` | 阚泽部通信路由核心单测（K1.1/K1.2/K1.3，WO-FS-148-2/3/4）。 |
| `portal/test_comm_summarize.py` | 阚泽部出向智能摘要单测（K5.2）。 |
| `portal/test_comm_zhuge.py` | 阚泽部诸葛亮咨询位单测（K6，WO-FS-148-10）。 |
| `portal/test_console_contract.py` | K-ORG-182：/console 离线入口、API 归属与执行健康契约。 |
| `portal/test_daily_subscription_job.py` | N-B · 订阅日跑编排入口单测（飞书中台 P3.9-lite · WO-FS-122，离线）。 |
| `portal/test_dataops_v3.py` | test_dataops_v3.py — 门户「指挥操作系统 v3」统一验收脚本 |
| `portal/test_dead_letter_fifo_compact.py` | N7 单测（2026-12-10 饿死审计裁决）：dead_letter 账本层 FIFO/归档/重写原语。 |
| `portal/test_debt_cleanup.py` | P2.5 FD-C · 遗留债清尾 · 离线契约测试（2026-10-20）。 |
| `portal/test_dengzhi_branding.py` | FB-N · 邓芝 branding 测试（P1 波次，全部离线只读）。 |
| `portal/test_dept_chat.py` | 部门点对点对话页：路由/静态契约。 |
| `portal/test_domain_routing.py` | P2 分域（FC-A）：domain 一级路由字段单测。 |
| `portal/test_events.py` | R6 事件总线 api_events 单测（仿 test_api_brief.py 判例）。 |
| `portal/test_execution_mixin.py` | R1 执行健康总线单测（联动层一期 T1，对齐 test_capability_mixin.py 判例）。 |
| `portal/test_feed_redteam.py` | 投喂补强 · 注入红队 20 条（W42 验收门禁，2026-10-26）。 |
| `portal/test_feishu_acceptance.py` | W4 验收脚本单测：检查聚合口径、Markdown 渲染、CLI 可执行、真实检查项可跑。 |
| `portal/test_feishu_app_pool.py` | feishu_app_pool 单测（W2 前置）：角色凭据确定化、sender 选择、目标域校验、状态报告。 |
| `portal/test_feishu_bot_base.py` | feishu_bot_base 单测（W1）：群策略纯函数、凭据加载、心跳、AT 清洗、注册表联动。 |
| `portal/test_feishu_console.py` | feishu_console（邓芝台 W1 离线版）单测：数据采集结构、检查项、HTML 渲染、JSON 输出。 |
| `portal/test_feishu_console_annotations.py` | OS-FIX-W4CLOSE：push_flow 测试归因清单（feishu_console）回归。 |
| `portal/test_feishu_dsh_relay_allowed.py` | feishu_dsh_relay.allowed 多域白名单单测（2026-10-25 换新 app open_id 修复）。 |
| `portal/test_feishu_event_guard.py` | — |
| `portal/test_feishu_p0_fix.py` | P0 出口修复单测（2026-10-19 派工单 FB-B / B5）。 |
| `portal/test_feishu_push.py` | 飞书推送统一封装单测（2026-10-25）。 |
| `portal/test_feishu_registry.py` | feishu_registry 单测（W1 底座）：合法/非法注册表、路由匹配、白名单、通道铁律。 |
| `portal/test_feishu_rollback_drill.py` | W4 回滚演练单测：材料核验结构、回滚清单完整、结论口径、CLI。 |
| `portal/test_feishu_sender_switch.py` | sender 统一切换器单测：目标域阻塞判定、步骤清单、状态盘点、CLI。 |
| `portal/test_feishu_sop_rehearsal.py` | 新增机器人 7 步 SOP 离线演练（W4 预演，不创建真实飞书 app）。 |
| `portal/test_feishu_sop_runner.py` | W4 SOP 执行器单测：dry-run 7 步全绿、无生产副作用、live 缺角色 FAIL、CLI。 |
| `portal/test_feishu_target_audit.py` | feishu_target_audit 单测：分类、注入 opener 的校验、汇总口径（离线，不触网）。 |
| `portal/test_feishu_target_recollect.py` | 收件人重采工具单测：纯匹配逻辑、补丁生成、离线 chats-file、CLI 无凭据降级。 |
| `portal/test_feishu_w3_preflight.py` | W3 前置检查单测：结论口径、凭据判定、渲染、CLI。 |
| `portal/test_gen_result_evidence.py` | WO-OS-27 契约测试：真实证据供数器（先红后绿）。 |
| `portal/test_harvest_adoption.py` | test_harvest_adoption.py — 采纳率归集器测试（C1 · 服务器侧方案）。 |
| `portal/test_health_page_async.py` | 抽取真实门户函数，隔离验证慢扫描、缓存及并发刷新，不加载凭据。 |
| `portal/test_hq_page_ux.py` | U1 /hq 驾驶舱体验静态断言（2026-11-03，DSH·前端体验）。 |
| `portal/test_inbound_feed_card.py` | J-B · inbound:feed 注册单测（P3.5-lite 波次 2026-10-20，离线纯函数）。 |
| `portal/test_inbound_gateway.py` | W43 入向受理器单测（施工单强制门禁锁定项）。 |
| `portal/test_inbound_subscription.py` | FC-C · 入向订阅闸 + 引导卡片单测（P2 波次 2026-10-20）。 |
| `portal/test_init_subscription_db.py` | 订阅账本离线初始化工具单测（飞书中台 P3.8-lite · M-C / WO-FS-113）。 |
| `portal/test_intel_bus.py` | 情报总线出口单测 + 量化路径影子对账（2026-10-19 联调首包）。 |
| `portal/test_jev_access.py` | 能力开放层单测：留痕 wrap（状态捕获/异常兜底/静默纪律）+ trace 查询 + capabilities。 |
| `portal/test_jev_card_action.py` | jev_card_action 单测（W3 清债：9104 老链迁移目标）+ dispatch 接线。 |
| `portal/test_jev_casebook.py` | P5.2 案例库 / 演化路径验证器回归测试。 |
| `portal/test_jev_evidence.py` | api_jev_evidence 单测：消息流聚合/时间线/结论/参数。 |
| `portal/test_jev_evidence_item.py` | api_jev_evidence_item 单测（四级溯源）+ interpret 云端降级链单测。 |
| `portal/test_jev_intraday.py` | api_jev_intraday 单测：5 分钟聚合/事件对齐/反应计算/降级。 |
| `portal/test_jev_pattern.py` | JEV P5.1 pattern matcher 回归测试。 |
| `portal/test_jev_platform.py` | api_jev_platform 单测：聚合结构钉子 + 只读纪律 + 分派路由。 |
| `portal/test_jev_query.py` | `/api/jev/query` 单测（K-ORG-20261026-JEVAPI）。 |
| `portal/test_jev_review_api.py` | JEV 低置信复核 API 回归：列表筛选/排序/裁决写回。 |
| `portal/test_jev_social_coverage.py` | JEV P2.3 前置 · 快照可信度 / 覆盖率护栏回归测试 |
| `portal/test_jev_source_names.py` | source_names 单测：渠道中文名映射的完整性与降级行为。 |
| `portal/test_jev_story.py` | api_jev_story 单测：事件串联/双轨/信源战绩/验证计数/结论。 |
| `portal/test_jev_target.py` | api_jev_target 单测：归一/四面聚合/形态量价/降级/缓存隔离/参数校验。 |
| `portal/test_jev_wordcloud.py` | `/api/jev/wordcloud` 单测（WO-INTEL-WORDC1-JEV-20261107-001 治理线实现）。 |
| `portal/test_km_card_kind.py` | P3.5-lite km_card 链路 kind 透传单测（2026-10-20 派工单 J-A）。 |
| `portal/test_legion_auth_p0.py` | P0 鉴权整改专项回归（2026-10-19 议事厅 G2 前置）。 |
| `portal/test_legion_g3_release_gate.py` | G3 发布前离线安全闸门：仅使用临时房间和内存 HTTP handler。 |
| `portal/test_legion_live_boot_p0.py` | P0 鉴权整改真实 HTTP 验证：临时环回端口启动 H2，不触碰现役 8096。 |
| `portal/test_legion_ops_v2_dispatch_error.py` | 8096 dispatch：HTTPError 400 必须保留 8093 错误体，不再误报“不可达”。 |
| `portal/test_legion_private_get_auth.py` | H2 私人 GET 路由读鉴权：内存 handler 执行真实 do_GET 与 _send。 |
| `portal/test_legion_resolution_projection.py` | G3 决议只读投影专项测试：隔离房间数据、临时端口运行真实 H2 路由。 |
| `portal/test_legion_room_api_live.py` | 议事厅（G2）实机 API 验证：临时端口 18096 拉起 H2，走真实 HTTP 全链路。 |
| `portal/test_legion_room_list_end_to_end.py` | 临时 HTTP H2 档案列表到 OS 页面脚本的离线跨层验收（非浏览器）。 |
| `portal/test_legion_room_list_health.py` | 议事厅列表健康元数据与读鉴权回归。 |
| `portal/test_legion_room_unit.py` | 议事厅（G2）模块单元测试：多轮消息、版本化白板、边界与防篡改。 |
| `portal/test_m_analysis.py` | 分析总览 payload 单测（2026-10-26 统一分格第一批）。 |
| `portal/test_m_api.py` | P1 移动端接口单测：令牌→scene 数据、picks 每票短链、埋点校验、HTTP 适配桩。 |
| `portal/test_m_contract.py` | 移动端契约与令牌单测（P0）：四契约校验、签名/验签、过期/作用域。 |
| `portal/test_m_links.py` | m_links 卡片链接自动签发单测（P1 后续批次）。 |
| `portal/test_m_public_gate.py` | 移动端公网受限门单测（白名单/限流）。 |
| `portal/test_market_performance.py` | /market 只读绩效账本的契约测试。 |
| `portal/test_meeting_entry.py` | 指挥部会议主系统入口：/meeting 页面与 8796 API 路由静态断言。 |
| `portal/test_model_endpoint_guard_offline.py` | Offline, AST-isolated security regression for the two model-backed POST routes. |
| `portal/test_my_subscription.py` | 客户订阅面离线契约测试（飞书中台 P2.5 · FD-A 工位）。 |
| `portal/test_my_subscription_security.py` | 客户面订阅端点安全加固回归（WO-FS-101 · P3.7-lite R1）。 |
| `portal/test_my_subscription_ux.py` | 客户订阅面「到期可视化」离线契约测试（飞书中台 P3.9-lite · N-C 工位 2026-10-20）。 |
| `portal/test_n7_redeliver_wiring.py` | N7 单测第二程（2026-12-10 饿死审计裁决）：redeliver 侧接线。 |
| `portal/test_notification_decision.py` | — |
| `portal/test_notify_blocked_archive.py` | blocked 存量治理（方案 A：T+7 过期归档 + 簇折叠投影）单测。 |
| `portal/test_notify_contracts.py` | K-ORG-201 轨道A：notify_contracts 底座契约单测。 |
| `portal/test_ops_board.py` | FB-M 运维对账面 · 离线契约测试（2026-10-20 飞书中台 P1） |
| `portal/test_ops_probe.py` | P2.6 FE-C · 8097 观测债三项 · 离线契约测试（2026-10-20）。 |
| `portal/test_org_command_api.py` | org_command_api 单测（K-ORG-190 拍板落地验收） |
| `portal/test_org_e2e.py` | K-ORG-190 指挥台端到端预演（容器重启前的预验凭据） |
| `portal/test_org_guard_p1.py` | P1 判定源修复 + org 写回端点守卫补丁回归测试（2026-10-19 老田批准执行）。 |
| `portal/test_os_council.py` | test_os_council.py — 会议厅契约测试（S-1b）。 |
| `portal/test_os_entry_adoption_link.py` | os_entry 建议卡 linkFor：decision_id 透传契约（静态检查）。 |
| `portal/test_p0p1_batch.py` | P0/P1 批次单测：评分注册表 / 授权主表 / 投喂面 payload。 |
| `portal/test_p2_batch.py` | P2 单测：W41 死信补达 + W43 策略工单环 + 投喂补强（抽取/L3 标注）。 |
| `portal/test_page_manifest.py` | page_manifest 回归（UI-UNIFY-MANIFEST-20261103）。 |
| `portal/test_perf_mixin.py` | M4-P5 投研绩效看板 pytest：api_perf mixin（perf board + 四环回放）。 |
| `portal/test_portal_compat_regressions.py` | 门户模块拆分后的兼容回归测试。 |
| `portal/test_portal_key_rotation.py` | — |
| `portal/test_preview_hq.py` | 本机只读预览：页面与 nginx 边界静态断言。 |
| `portal/test_publish_allowlist.py` | — |
| `portal/test_push_admin_server.py` | 推送调度保存与计划任务联动结果；所有计划任务调用均打桩。 |
| `portal/test_push_daily_digest.py` | OS-FIX-W4CLOSE：push_daily_digest 统一发送 + 静默窗回归。 |
| `portal/test_push_legacy_audit.py` | 旧模板调用审计单测（P3 观察期）。 |
| `portal/test_push_matrix.py` | 市场推送矩阵解析器单测（K-ORG-197 轨道A，纯离线零触网）。 |
| `portal/test_push_matrix_send.py` | 市场推送矩阵发送器单测（K-ORG-197 轨道C，纯离线零触网）。 |
| `portal/test_push_unified_adapter.py` | P2 适配器单测：disabled 原样 / shadow 只记录 / enabled 换新卡 / 异常回落。 |
| `portal/test_qd_amount_fix.py` | qd_scanner 尾盘复核量纲修复（W1-2 任务B 20261014）单测。 |
| `portal/test_qd_breadth_note.py` | W3-5b 任务B 单测：量子双刀市况宽度影子注记（离线合成数据，不触网、 |
| `portal/test_qd_multisource.py` | qd_scanner 多源降级（[20261014_p1_tail] 腾讯→新浪→东财）单测。 |
| `portal/test_reconcile_subscription.py` | 订阅账本勾稽自检单测（P3.7-lite · L-D / WO-FS-104）。 |
| `portal/test_renewal_reminder.py` | L-B · 订阅到期提醒单测（P3.7-lite 2026-10-20，离线纯函数）。 |
| `portal/test_renewal_state.py` | M-A · 已发去重状态 + 时区口径单测（P3.8-lite 2026-10-20，离线）。 |
| `portal/test_revoke_cmd.py` | bot 指令族「撤销 <open_id> <档位>」桩测（P3.13-lite ② 方案 a，2026-10-21）。 |
| `portal/test_revoke_subscription.py` | 撤销订阅方案 a 单测（2026-10-21 老田拍板，WO-FS-145 主会话实施）。 |
| `portal/test_sa_single_write.py` | 回归守卫：/sa 页面不得在 _html() 完整响应后再写 wfile（K-ORG-20261026-SAWRITE）。 |
| `portal/test_score_guard.py` | score_guard 测试（B1 评分口径强制，2026-10-26）。 |
| `portal/test_strategy_h5.py` | 策略工单 H5 单测（W43 环 3 工程落地）。 |
| `portal/test_sub_admin.py` | FD-B 商务运营面 · 离线契约测试（2026-10-20 飞书中台 P2.5） |
| `portal/test_sub_admin_cmds.py` | 飞书中台 P3-lite 订阅管理员指令族单测（H-A 工位）。 |
| `portal/test_sub_admin_list_security.py` | `/api/subscription/list` 鉴权加固离线安全测试（WO-FS-112 · P3.8-lite M-B）。 |
| `portal/test_sub_admin_p36.py` | 订阅管理员指令健壮性单测（飞书中台 P3.6-lite · K-B 工位）。 |
| `portal/test_sub_admin_paging.py` | `/api/subscription/list` 分页接线 + 订阅运营面翻页（WO-FS-131 · P3.10-lite O-A）。 |
| `portal/test_subscription_list.py` | 订阅批量列表端点离线契约测试（飞书中台 P2.6 · FE-B 工位）。 |
| `portal/test_subscription_paging.py` | 订阅者分页离线单测（飞书中台 P3.9-lite · N-A 工位 2026-10-20）。 |
| `portal/test_subscription_smoke.py` | O-C · G3 演练脚本单测（P3.10-lite · WO-FS-133，2026-10-20）。 |
| `portal/test_subscription_store.py` | 订阅账本最小集单测（飞书中台 P2 · FC-B 工位）。 |
| `portal/test_t77_redeliver_gates.py` | T77 单测：死信补达的三道闸（黑名单 / selftest 白名单 / 跨 dead_id 次数上限）。 |
| `portal/test_ticket_loop.py` | 派单巡视自动催办单测（2026-10-25）：去重 / 合并 / 历史工单收口。 |
| `portal/test_voice_ingest.py` | voice_ingest 回归测试：无网络、无凭证、无 lark SDK 也必须能跑完。 |
| `portal/test_w40.py` | W40 收口单测：卡片签名/幂等、操作人配对、超时升级、日报每日一次。 |
| `portal/test_wall_adapter.py` | F4 观点墙适配器测试：wall.json schema 键齐全、幂等、坏输入 fail-visible、 |
| `portal/test_warehouse_dashboard.py` | 验证真实渲染的数据口径及不可信内容转义，不访问生产数据。 |
| `portal/test_warehouse_update_api.py` | 每日接口仅使用临时任务库和注入服务，不整体导入门户。 |
| `portal/test_warehouse_update_routes.py` | AST隔离新路由，禁止整体导入门户的认证初始化与外发功能。 |
| `portal/test_warehouse_update_services.py` | 真实临时仓的门户服务适配，不加载门户或采集配置。 |
| `portal/test_watch_tower_linkage.py` | — |
| `portal/test_watch_tower_snapshot.py` | — |
| `portal/test_zhuge_guard.py` | 诸葛亮 L5 注入护栏契约。 |
| `portal/test_zhuge_morning.py` | — |
| `portal/test_zhuge_morning_review.py` | 晨报离线审核闸：所有测试只用 tmp_path，不访问生产账本或发送端。 |
| `portal/tests/_node_bin.py` | 统一的 node 二进制解析（portal 测试共用）。 |
| `portal/tests/conftest.py` | portal 测试默认隔离宿主 watch 环境。 |
| `portal/tests/test_acad1_sso_client.py` | ACAD1 军团接口 SSO 客户端回归（WO-ACAD1-SSO-20261104）。 |
| `portal/tests/test_analysis_strategy_proxy.py` | H3 策略工作室门户代理测试（portal/api_analysis.py strategy 端点）。 |
| `portal/tests/test_api_acad1_pool_fullview.py` | ACAD1 全池 30 只读聚合视图（默认 full / 显式 single）单测 — ACAD1-FULLDEFAULT（2026-11-04）。 |
| `portal/tests/test_api_analysis_internal.py` | H1 内部分析网关测试（portal/api_analysis_internal.py）。 |
| `portal/tests/test_api_backtest_contract.py` | api_backtest.py 契约测试（B0 冻结，2026-10-30 · 关羽）。 |
| `portal/tests/test_api_backtest_jev_render.py` | JEV 研报 AI 观点块渲染回归。 |
| `portal/tests/test_api_backtest_minute.py` | Minute API integration tests with an import-time isolated JobSpec catalog. |
| `portal/tests/test_api_commercial.py` | P2.5: 商业化接口网关 token 测试。 |
| `portal/tests/test_api_customer.py` | P2.4 客户门户 API 测试（token/校验/路径防护，不跑真实分析）。 |
| `portal/tests/test_api_d1_decision.py` | D1 decision API 契约测试（WO-D1-DECISION-20261101）。离线，不写生产账。 |
| `portal/tests/test_api_d1_handoff.py` | D1 交棒回执 API 测试（WO-D1-HANDOFF-20261101）。离线。 |
| `portal/tests/test_api_d1_meeting.py` | D1 投研会 API 契约测试（WO-D1-MEETING-20261101）。离线。 |
| `portal/tests/test_api_d1_research.py` | D1 投研工作台页面/路由测试（WO-D1-RESEARCH）。 |
| `portal/tests/test_api_d1_training.py` | D1 training episodes 只读 API 测试（IFS v1 F5；WO-IFS-TRAINAPI-20261104）。 |
| `portal/tests/test_api_daily_collect.py` | collect_section 单测：采集 SLA 出口投影（全 mock，不连服务、不读生产文件）。 |
| `portal/tests/test_api_dialog.py` | 对话入口 HTTP 测试（/api/analysis/dialog/*，工单 K-DIALOG-C1-20261107）。 |
| `portal/tests/test_api_dw_pg.py` | DW API pg_table 支持测试（WO-DW-API-PG-20261104）。 |
| `portal/tests/test_api_envelope_d1.py` | IFS F1b：D1 读接口 envelope / request_id 接线测试（WO-IFS-ENVELOPE-20261104）。 |
| `portal/tests/test_api_hardening_p0b.py` | P0-B API 加固测试（K-ORG-20261031-APIHARDEN，审计 v2 H3/M3/M5）。 |
| `portal/tests/test_api_intel_evidence.py` | — |
| `portal/tests/test_api_intel_graph.py` | K-MDC-E2 tests: dossier endpoint — honest empty, candidate-only, traceable. |
| `portal/tests/test_api_kg_contract.py` | api_kg 契约测试骨架（2026-10-28 首建，拆分前先钉住行为）。 |
| `portal/tests/test_api_monitor.py` | 批量监控门户测试（/api/monitor/*）。 |
| `portal/tests/test_api_paper.py` | paper 页面测试（2026-10-30 WO-INV-PAPER-UI）。 |
| `portal/tests/test_api_pool_page.py` | ACAD1 推荐池页面测试（2026-10-30 WO-INV-POOL-UI）。 |
| `portal/tests/test_api_sim_confirm.py` | 门户人工确认入口测试（WO-BOT-CONFIRM）。 |
| `portal/tests/test_api_war_room.py` | 作战台页面/路由测试（WO-WARROOM-LIVE-20261030）。 |
| `portal/tests/test_api_war_room_envelope.py` | IFS F1d：war-room/snapshot envelope + 页面迁移测试（WO-IFS-WARROOM-ENVELOPE-20261104）。 |
| `portal/tests/test_api_watch_plans.py` | `/api/d1/watch-plans` 引擎状态/过滤/armed 时效回归（WO-WATCH-API-20261104）。 |
| `portal/tests/test_api_zhuge_review.py` | api_zhuge_review HTTP 适配器测试（stub handler，不起服务）。 |
| `portal/tests/test_auth_contracts.py` | P3 后半段认证契约测试：SessionContext / RFC 8693 Token Exchange。 |
| `portal/tests/test_auth_gateway.py` | Phase A auth-gateway 单元测试（无网络、无真实凭据）。 |
| `portal/tests/test_auth_local_admin.py` | 本地管理员（vault PBKDF2 哈希）回归。 |
| `portal/tests/test_auth_oidc.py` | B1 OIDC 客户端测试：默认关、start/PKCE、callback/JWT/nonce、session/映射。 |
| `portal/tests/test_auth_oidc_runtime.py` | B2 runtime 包装层测试（不修改 auth_oidc.py）。 |
| `portal/tests/test_board_bt.py` | 板块分析与回测（board_bt / api_board_bt）单测 —— 2026-11-09。 |
| `portal/tests/test_catalog_data_api.py` | T1 后端通道组单测：/api/data/catalog/* 只读端点。 |
| `portal/tests/test_council_evidence_intel13.py` | 情报部 13 席议事依据 reader 回归测试（2026-11-23）。 |
| `portal/tests/test_council_retired_20261105.py` | 2026-11-05 OPS-COUNCIL-RETIRE-20261105 regression tests. |
| `portal/tests/test_council_seat_bot_status.py` | 情报部席位飞书载体状态回归测试（2026-11-23）。 |
| `portal/tests/test_council_speaking_order.py` | 议事顺序按圈型生成 + proposer 传递回归测试（2026-11-23）。 |
| `portal/tests/test_d1_envelope_ui.py` | D1 页面 IFS envelope 迁移回归（IFS v1 F1c / WO-IFS-ENVELOPE-UI-20261104）。 |
| `portal/tests/test_d1_levels_ui.py` | D1 水平来源/ATR/支撑阻力展示与 pending 防误导回归（WO-D1-LEVEL-UI-20261031）。 |
| `portal/tests/test_d1_overview_page.py` | P0-07：D1 总览页与 8734 受控入口的静态契约测试（不启动服务）。 |
| `portal/tests/test_d1_research_ui.py` | D1 投研页正式裁决接入测试（WO-D1-UI-20261101，离线）。 |
| `portal/tests/test_d1_training_page.py` | D1 训练面板页面回归（IFS F6b / WO-D1-TRAINPAGE-20261104）。 |
| `portal/tests/test_dataops_v3.py` | S1-03 输出级健康字段单测（portal/api_dataops.py）。 |
| `portal/tests/test_drift_error_structured.py` | S1-04 F3/F4 单测：drift 错误结构化 + portal 侧 DSN 去重（全 mock，不连生产 PG）。 |
| `portal/tests/test_dw_catalog_alignment.py` | 数据仓 HTTP stats 与 catalog/registry 口径对齐。 |
| `portal/tests/test_dw_catalog_fallback.py` | dw.html「实时 catalog 优先 + 静态快照兜底」双通道契约测试。 |
| `portal/tests/test_dw_query_post.py` | POST /api/dw/query 接线回归（2026-11-02 修复 2/3 参数不匹配）。 |
| `portal/tests/test_health_portal_mixin.py` | B2b 健康/观测拆分不变量：锁对象共享、缓存归属、方法经 MRO 可见（2026-10-31）。 |
| `portal/tests/test_huangzhong_events.py` | GET /api/huangzhong/events 只读投影单测（WO-HZ-HERMES-PHASE2-20261031）。 |
| `portal/tests/test_huangzhong_events_page.py` | A2 事件 UI 页（portal/static/huangzhong_events.html）存在性/只读性/增强元素守护测试。 |
| `portal/tests/test_i1a_step3_conclusion.py` | I1a 步 3 单测：三个活页「一句话结论 + asof」。 |
| `portal/tests/test_i1b_chanlun_domain.py` | I1b §3.3 新域 4 页：路由契约 + 判定诚实性 + 转义 + 降级路径。 |
| `portal/tests/test_i1b_nav_domain.py` | I1b §3.1 导航域回归：新域 4 页高亮正确 + 老 8 页零漂移 + 带斜杠 falsifier。 |
| `portal/tests/test_i1b_nginx_route.py` | I1b §3.2 nginx 新域路由：离线 location 选择 + CRLF/结构校验。 |
| `portal/tests/test_identity_registry.py` | P3 统一身份映射测试（2026-10-30）。 |
| `portal/tests/test_ifs_auth_contract.py` | Q2 契约补口：D1 envelope / auth / idempotency 契约测试（WO-Q2-AUTHCONTRACT-20261104）。 |
| `portal/tests/test_ifs_idempotency.py` | IFS G1/G2：D1 写接口幂等重放 + 403 error/v1 测试（WO-IFS-IDEMP-20261104）。 |
| `portal/tests/test_ifs_wire_chain.py` | IFS v1 端到端链路回归：decision → handoff v2 → watch_plan → confirmation → paper receipt 四 ID。 |
| `portal/tests/test_intel_dossier_skeleton.py` | K-INTEL-20261022-FE: offline skeleton contracts, without loading live sources. |
| `portal/tests/test_intel_feishu_export.py` | K-MDC-E3 tests: window gate, digest honesty, four-account receipt. 全离线不真发. |
| `portal/tests/test_intel_privacy.py` | 情报私有化 nginx 静态回归（2026-10-31 拍板 1「全私有」，WO-INTEL-PRIVATE-20261031）。 |
| `portal/tests/test_intel_sort_order.py` | 情报排序/新鲜度回归（2026-10-31 排序拍板，WO-INTEL-PRIVATE-20261031）。 |
| `portal/tests/test_intel_workbench_xq_link.py` | Offline regression for evidence-to-Xueqiu ticker links; no live source calls. |
| `portal/tests/test_jev_card_forward.py` | JEV 告警卡并轨转发（FB-A）回归测试。 |
| `portal/tests/test_jev_cross.py` | J-03 交叉卡门禁（2026-11-13，两维卡定案后重写）。 |
| `portal/tests/test_jev_drill.py` | Step 4 门禁：生产页 L1 零改动 + L2/L3 下钻层契约（判例 #31）。 |
| `portal/tests/test_jev_evidence.py` | Step 4b 门禁：L1 下半区证据层可收，但 L1 结构零删除（判例 #31 补）。 |
| `portal/tests/test_jev_intraday_pick.py` | JEV 盘中降级选票（pick_codes_intraday）门禁 —— 2026-11-09。 |
| `portal/tests/test_jev_kg.py` | JEV 知识图谱关系层（Step 2）门禁 —— 2026-11-09。 |
| `portal/tests/test_jev_kg_fallback.py` | Step 3 / 判例 #30 门禁：前端 KG 能力探测与降级链路（2026-11-09 计划 A）。 |
| `portal/tests/test_jev_media_lag.py` | J-01 媒体滞后时钟门禁（2026-11-13）。 |
| `portal/tests/test_jev_review_frontend_identity.py` | JEV 复核前端身份回归（K-ORG-20261101-H4HARDEN，审计 v2 M3 收尾）。 |
| `portal/tests/test_jev_seat.py` | J-02 席位层门禁（2026-11-13，判例 #40/#41）。 |
| `portal/tests/test_job_spec_registry.py` | — |
| `portal/tests/test_job_spec_registry_expiry_recovery.py` | — |
| `portal/tests/test_legion_ops_cors.py` | UF-12：legion ops CORS 通配下线回归。 |
| `portal/tests/test_legion_write_guard.py` | 军团写接口浏览器上下文守卫单测（2026-10-30 P0 安全加固）。 |
| `portal/tests/test_login_ui.py` | /login UI 与 /os-entry 登录态静态测试。 |
| `portal/tests/test_minute_router_isolated.py` | Exercise the actual portal HTTP router with an isolated minute JobSpec root. |
| `portal/tests/test_minute_router_process_restart.py` | Exercise minute HTTP recovery across two separate portal OS processes. |
| `portal/tests/test_nginx_api_auth_subset.py` | H4-B（K-ORG-20261101-H4HARDEN，审计 v2 H4）：/api/ 公开白名单 + 默认拒绝静态回归。 |
| `portal/tests/test_nginx_auth_request.py` | nginx auth_request 页面真保护配置回归（2026-10-30 L2）。 |
| `portal/tests/test_os_approval_voice_page.py` | 语音审批台页面结构测试（纯静态页，不改服务）。 |
| `portal/tests/test_os_asr.py` | VOICE3：本地 SenseVoice ASR 端点与页面接线测试。 |
| `portal/tests/test_os_asr_selfcheck.py` | ASR 自检守卫：路由存在且能返回自检结果。 |
| `portal/tests/test_os_auth_hardening.py` | H2（K-ORG-20261031-PORTALAUTH，审计 v2）：sign_real_grant 服务端一次性 nonce。 |
| `portal/tests/test_os_bp.py` | G2a：一句话 → 商业计划（BP v1/v2）同交互测试。 |
| `portal/tests/test_os_controlled.py` | C 阶段最小真实受控闭环（CONTROLLED_ONLY）测试。 |
| `portal/tests/test_os_controlled_audit.py` | C0/C1 审计修复回归测试：撤销/停用/重复裁决/过期/能力匹配。 |
| `portal/tests/test_os_controlled_c1.py` | C1：L2 人工审批通道测试（不外发，仅审批+受控 outbox）。 |
| `portal/tests/test_os_controlled_ui.py` | C1 审批台：消费者列表 / 审批单列表 API 与页面存在性测试。 |
| `portal/tests/test_os_entry_ia.py` | /os-entry v10 四视图信息架构契约（静态）。 |
| `portal/tests/test_os_entry_links.py` | zero_proto → Quickstart 一句话入口结构测试。 |
| `portal/tests/test_os_goal_api.py` | G0 API 纯函数单测（不起 HTTP、不绑端口）。 |
| `portal/tests/test_os_goal_contract.py` | G0 合同判据单测（OS-CLOSE-G0）。 |
| `portal/tests/test_os_goal_store.py` | G0 账本单测：append-only / 哈希链 / 幂等 / 投影 / 证据包。 |
| `portal/tests/test_os_page_tools.py` | OS 页面工具（搜索/折叠）契约。 |
| `portal/tests/test_os_quick_auth.py` | H1（K-ORG-20261031-PORTALAUTH，审计 v2）：/api/os/* 认证 + 预览防 XSS 回归。 |
| `portal/tests/test_os_quickstart.py` | Quickstart 单测：一句话→一张卡→确认即执行（三句话交互）。 |
| `portal/tests/test_os_software_flow.py` | G1 软件面流程单测（同一账本：需求→卡→授权→工单/认领→隔离执行→测试→试用→验收/返工）。 |
| `portal/tests/test_os_software_preview.py` | G1b：只读预览路由（白名单 + 路径限定）与软件面工作台页面静态检查。 |
| `portal/tests/test_overview_split.py` | overview 分层契约（2026-11-08 K-ORG-20261108-OVWSPLIT）。 |
| `portal/tests/test_p0_04_contract_gate.py` | P0-04：D1 9 接口契约测试入 fast gate 的覆盖守卫与受控负控。 |
| `portal/tests/test_p0e_governance.py` | R5-A 单测：P0-E 数据治理四端点 /api/data/governance/*（只读）。 |
| `portal/tests/test_p1_6_manual_inventory.py` | P1-6 分层落地守卫（2026-11-08）。 |
| `portal/tests/test_page_guard.py` | 页面登录态软保护测试（Phase A，只读）。 |
| `portal/tests/test_persist.py` | P2.6: SQLite 滑窗限流（多实例共享），+ 持久化任务测试。 |
| `portal/tests/test_post_auth_early_branches.py` | P142 回归：do_POST 早分支变更端点必须先过 X-Portal-Token（审计 L-01/L-02）。 |
| `portal/tests/test_push_flow_message_id.py` | push_flow.record 的 message_id 可选键（2026-11-09）。 |
| `portal/tests/test_quant_alert_render_contract.py` | Offline assertions for the real quant portal alert loader (Node.js required). |
| `portal/tests/test_rate_limit.py` | P2.5: 限流测试。 |
| `portal/tests/test_risk_feedback_ledger.py` | 执行反馈账本 v0 最小测试：合成数据 + 临时目录，不碰 portal/data。 |
| `portal/tests/test_round2_catalog_pages.py` | R2-A 页面接线 · catalog 双通道契约测试（纯读源文本，无浏览器 / 无服务 / 无网络）。 |
| `portal/tests/test_round2_cleanup.py` | R2-B 清理收口 · 第二轮契约测试（2026-11-05）。 |
| `portal/tests/test_round2_p1c.py` | R3-C / P1-C 两页接入 · catalog 双通道契约测试（纯静态断言 + node 执行 URN 解析）。 |
| `portal/tests/test_round4_browser_fixes.py` | 浏览器复核回归守卫（2026-11-06）。 |
| `portal/tests/test_round4_p1d.py` | R4-C · P1-D 两页示范接入 · catalog 双通道静态契约测试（不依赖浏览器 / 服务 / 网络）。 |
| `portal/tests/test_round5_customer.py` | R5-B · P1-D 第 1 批 · `portal/customer.html` catalog 双通道静态契约测试。 |
| `portal/tests/test_round5_p0d.py` | R5-D · P0-D「需维护窗口」三处口径修正 · 静态契约测试（不依赖浏览器 / 服务 / 网络）。 |
| `portal/tests/test_round5_t5.py` | R5-C · T5 剩余 6 类清理项 · 契约测试（2026-11-06）。 |
| `portal/tests/test_round6_zeroL2.py` | R6 · 零 L2 四项（老田 2026-11-06 批准）· 契约测试。 |
| `portal/tests/test_round7_closeout.py` | nginx 收口累积契约（R7 + R8，2026-11-06）：三处 + 两个 nav 入口。 |
| `portal/tests/test_round9_six_items_closeout.py` | R9 · pending-20261106 六处收口 · 契约测试。 |
| `portal/tests/test_route_table_contract.py` | route_table 契约测试（WO-INTEL-PRIVATE-20261031 P0：'str' object is not callable 502 修复）。 |
| `portal/tests/test_run_build_pick_verdicts_safe.py` | P2-1: build_pick_verdicts 安全运行器与分片语义单测。 |
| `portal/tests/test_strategy_pool_projection.py` | Isolated deny-by-default strategy-pool projection and HTTP router tests. |
| `portal/tests/test_trace_drilldown_guard.py` | trace_drilldown 看板的守卫测试（R12 批次 6）。 |
| `portal/tests/test_ui_adoption.py` | UI Kit 在两个高频面的接入契约。 |
| `portal/tests/test_ui_kit.py` | UI Kit v0.1 契约：组件/页面/交互原语存在。 |
| `portal/tests/test_ui_parts.py` | ui_parts 单测（I1a 步 1 验收）。 |
| `portal/tests/test_ui_today_stale.py` | api_ui_today.read_today 的过期检测用例（2026-11-25 断点 1）。 |
| `portal/tests/test_unify_os_ui.py` | OS 全站注入工具测试：幂等、双标记、check/apply、空 body 兜底。 |
| `portal/tests/test_watch_admin_exit.py` | 出口层 watch-admin pytest 基线（WO-WATCH-EXITBASELINE-20261104；S1 §6.4 P0 第一项）。 |
| `portal/tests/test_weak_market_state_gate.py` | 弱市闸门 C 方案回归（2026-11-26 老田批准）+ 量纲修正回归（2026-11-29）。 |
| `portal/tests/test_zhice_bff_contracts.py` | 三系统契约 + 只读 BFF 测试（2026-10-30）。 |
| `portal/tests/test_zhuge_ops.py` | Phase C：复核 rate limit / adoption 测试。 |
| `portal/tests/test_zhuge_review.py` | 诸葛亮 IDE 复核 P0 单测：默认关/校验/解析/异步/缓存。 |
| `portal/ticket_loop.py` | 派单闭环：催办 / 回复 / 状态摘要（2026-10-25，老田反馈"派单后只能刷新、没有催促"）。 |
| `portal/tools/export_xunyou_latest.py` | 导出荀攸盘后日报最新产物 → portal/data/xunyou_latest.json（G8 Agent 日报入口数据源） |
| `portal/tools/push_flow_stats.py` | T77：push_flow 成功率统计（原始口径 / 排除重投 / 排除 selftest 三档并列）。 |
| `portal/tune_gate.py` | 调优闸门（K-PUSH-002 B2/B3）——客户反馈调优闭环的核心状态机。 |
| `portal/ui_parts.py` | 缠论新域 UI 组件（I1a 步 1）· 复用智测 L3 布局范式。 |
| `portal/verify_watch_admin.py` | Independent verification for watch_admin_snapshot (M2/M3 read-only admin). |
| `portal/vid1_poll.py` | 张嶷（VID1）飞书轮询兜底（2026-11-22）。 |
| `portal/voice_ingest.py` | 飞书语音消息 ingest（P0：语音 → 文本） |
| `portal/wall_adapter.py` | F4 观点墙适配器：portal/data/todays_picks.json（+ 可选 pick_verdicts.json） |
| `portal/war_room_data.py` | 量化作战台实时数据聚合（2026-10-30 WO-WARROOM-LIVE）。 |
| `portal/warehouse_dashboard.py` | 数据仓五视图：服务端只消费快照，每日操作经浏览器明确预览与确认。 |
| `portal/warehouse_update_api.py` | 每日数据仓接口；仅接受服务端冻结计划，不整体导入门户或启动采集。 |
| `portal/warehouse_update_services.py` | 真实本地仓服务适配；无凭据导入、远端请求或旧任务历史倒推。 |
| `portal/watch_admin_route_ackdash.py` | Watch-admin read-only view: 单A — 实时 ACK / 多 Agent 投票 / 用量看板. |
| `portal/watch_admin_route_alert.py` | 告警契约离线看板 —— 只读路由（P2 特性 F，盯盘只读管理页 M2/M3）。 |
| `portal/watch_admin_route_backtest.py` | 盯盘只读管理页 —— 回测分面横向对比（只读路由）。 |
| `portal/watch_admin_route_chanlun.py` | Standalone read-only route: 缠论信号池全量下钻 (Chanlun signal-pool drill-down). |
| `portal/watch_admin_route_combos.py` | 组合器静态配置下钻（quad 展开 + 红线标注）只读路由。 |
| `portal/watch_admin_route_contract.py` | 盯盘只读管理页 —— 席位/模型契约一致性看板（只读路由，P2 特性 E）。 |
| `portal/watch_admin_route_shadow.py` | Read-only "影子账本逐票决策下钻" (shadow ledger per-ticket decision drill-down) |
| `portal/watch_admin_server.py` | Read-only admin HTTP server for the Watch multi-Agent management & model |
| `portal/watch_admin_snapshot.py` | Read-only Watch Admin snapshot aggregation (M2 real read-only + M3 A/B shadow). |
| `portal/watch_tower_linkage.py` | Read-only historical market linkage for Watch Tower replay. |
| `portal/watch_tower_snapshot.py` | Read-only Watch Tower snapshot aggregation. |
| `portal/weather_store.py` | weather_store.py — 环境日程域·天气源（wttr.in 免费无 key）。 |
| `portal/zhuge_guard.py` | 诸葛亮 L5 注入护栏：高置信度规则命中才阻断；其余放行并留痕。 |
| `portal/zhuge_morning.py` | WO-OS-18 诸葛亮晨报生成器（06 的分层落地：仅生成器）。 |
| `portal/zhuge_morning_review.py` | 诸葛亮晨报离线审核演练账。无发送器、无调度、无身份认证与真实送达能力。 |
| `portal/zhuge_review.py` | 诸葛亮 IDE 复核：只读、异步、可缓存（P0）+ 运营化（WO-LEGION-REVIEWOPS-20261031）。 |
| `tools/_fake_llama_cli.py` | 测试替身：模拟 llama-cli 的 CLI 行为与 stderr timing 输出。 |
| `tools/_gray_e2e_probe.py` | portal 灰度三档端到端验证（真实跑，不是模拟）。 |
| `tools/_jev_backfill_parallel.py` | JEV 积压并发清理执行器（甲批件）。 |
| `tools/_korg056_dev1.py` | K-ORG-056 驱动脚本：研发部 DEV1 按方案条目产码（主控代跑产线接口）。 |
| `tools/_korg056_dev1_fix1.py` | K-ORG-056 迭代轮：冒烟缺陷反馈单回 DEV1（产线 F4 迭代回路）。 |
| `tools/_l2_guard.py` | L2 危险操作评审门（K-STOCK-416）——宿主机级危险操作合并拦截器。 |
| `tools/_mixin_integrity.py` | P4 拆分第四道门槛：Handler 方法集 AST 断言（K-STOCK-089）。 |
| `tools/_repo_paths.py` | _repo_paths.py — 统一「主工作树根」解析（linked worktree 回落主仓）。 |
| `tools/_reset_s1_watch_state.py` | 一次性：按 INTEL0 A裁定重置 S1 watch state，抹除 verify 误报 P1 留痕。 |
| `tools/_scan_secrets_selftest.py` | scan_secrets 自验证：生成随机假密钥夹具 → 运行扫描器 → 程序化断言。 |
| `tools/_telemetry_probe.py` | 埋点接入实测：验证三个调用点是否真的把调用写进 PG 台账。 |
| `tools/a0_patrol.py` | 田丰总监察（K-ORG-121 L4 · A0 巡察） |
| `tools/a2a_cards.py` | A2A Agent Card v1 只读校验/清单（W3 planned）。 |
| `tools/a_phase_group_board.py` | A 阶段组级看板生成器（2026-10-27 WO-A-STAGE-BOARD）。 |
| `tools/acad1_bridge_reconcile.py` | ACAD1→D1 桥的逐项对账（2026-11-16 WO-ACAD1-D1-RECONCILE）。 |
| `tools/acad1_candidate_preflight.py` | acad1_candidate_preflight.py — ACAD1 候选生成门预检包装（2026-11-01）。 |
| `tools/acad1_pool_adapter.py` | ACAD1 池只读适配器：复核卡 × 本仓数据仓（CN/HK/US；CRYPTO unsupported）。 |
| `tools/acad1_pool_align.py` | 按池对齐：把「已裁但已不在 ACAD1 池内」的盯盘计划置为 cancelled（2026-11-16 WO-POOL-ALIGN）。 |
| `tools/acad1_pool_bridge.py` | ACAD1（司马徽）官方池 → D1（鲁肃）裁决/交棒 桥（2026-11-16 WO-ACAD1-D1-BRIDGE）。 |
| `tools/acad1_v2_export.py` | acad1_v2_export.py — 从张松仓（zhice v2）只读导出 ACAD1 30 卡桥接 JSON。 |
| `tools/acad_d4_freeze_check.py` | acad_d4_freeze_check.py — ACAD1/DATA1 D4 冻结对账（只读，2026-10-31）。 |
| `tools/acad_d4_tiebreak.py` | acad_d4_tiebreak.py — D4 冲突键 tie-break 策略模拟（只读，2026-10-31）。 |
| `tools/academy_ledger_check.py` | ACAD1 研究账本一致性校验（2026-10-30，关羽 P99）。 |
| `tools/academy_research.py` | 研究院课题台账与状态流转（K-ORG-126）。 |
| `tools/academy_worker_plan.py` | 研究院课题到 Legion Worker 工单的受控编排器。 |
| `tools/acceptance_check.py` | 验收清单检查器（2026-11-16 WO-ACCEPTANCE-CHECK）。 |
| `tools/access_stats.py` | 调取统计（第 ⑧ 问：开放后调取统计）。 |
| `tools/adr.py` | adr.py — 架构决策记录（ADR）登记工具（K-ORG-041，落点 docs/adr/） |
| `tools/agent_census.py` | agent_census.py — 智能体点名册：谁在干活、在干嘛、手里有没有活。 |
| `tools/agent_coder.py` | K-ORG-032: Agent 编码执行器——在编岗以人设真模型产出，直接写仓库工作区。 |
| `tools/agent_daily.py` | agent_daily.py — 每日工作项点名：把"他们每天干什么"变成可检查的事。 |
| `tools/agent_obs_export.py` | 把零界既有审计事件导出为 OTel GenAI 形态 JSONL（最小可观测闭环，H0-1）。 |
| `tools/ai_onboard.py` | AI 快速接入台：一条命令给新 AI 生成虚拟 Key + 配置片段 + 注册表。 |
| `tools/alert_push_watchdog.py` | S2 断链探针（2026-11-08 告警链转正清单）：alert_push 停摆即飞书直发。 |
| `tools/alerts_shadow.py` | 8001 策略预警影子服务（alerts_shadow，K-DASH-002 立项恢复实体）。 |
| `tools/analyst_judge.py` | 马谡判读分档路由器（ANALYST1）。 |
| `tools/analyst_prompt_build.py` | 题面生成器：判读题面里的每个数字都必须从事实表算出来，不许手写。 |
| `tools/annotate_plan_status.py` | 给 docs/plans 计划补一行权威 STATUS（有则跳过）。 |
| `tools/apply_hermes_patches.py` | Hermes 本地补丁层：把 patches/*.patch 幂等地应用/检查/回滚到运行中的 checkout。 |
| `tools/apply_responses.py` | apply_responses.py — 把答复批量回填到质询卡账本（2026-11-24）。 |
| `tools/approval_audit.py` | 审批抽样审计 v1（只读）：对 approvals.db 已决记录做确定性抽样。 |
| `tools/approval_card.py` | S2 审批卡构建（D2-D3，2026-10-30 WO-SUPERVISOR）。 |
| `tools/approval_inbox.py` | approval-inbox：L2 审批队列（本地 JSON，append 决策留痕）。 |
| `tools/approval_rollup.py` | M4 签字汇总（只读 CLI）——2026-10-31 WO-M4-SIGNERMAP-20261031。 |
| `tools/arm_llama_bench.py` | ARM / 国产算力推理压测套件（llama.cpp 路线）。 |
| `tools/attribution_gap_report.py` | 归因缺口报表（WO-DRILL3-ATTRGAP）——只读统计开发事件层的归因缺失。 |
| `tools/attribution_repair.py` | 归因缺口修复映射（2026-10-29 · 事件层归属率整改）。 |
| `tools/audit/check_link_relpath.py` | 退层路径守卫：检出「从 __file__/HERE 往上退层」的常量在 C:\aios 别名入口下会算错的写法。 |
| `tools/audit/check_tdx_total_paging.py` | TDX `total` 分页守卫：禁止按下发接口的 `total` 算页数/容量。 |
| `tools/audit/scan_json_stdout.py` | 扫描 tools/ 下「有 --json 开关」的工具，找会被打到 stdout 的诊断输出。 |
| `tools/audit_del_refs.py` | 删除前依赖扫描：53 个待提交删除是否仍被 代码/脚本/文档/计划任务 引用。 |
| `tools/audit_onboarding.py` | audit_onboarding.py — 81 席入职要素核查（只读，2026-11-25）。 |
| `tools/audit_p1_observability.py` | P1 可观测性只读审计。 |
| `tools/audit_seat_landing.py` | audit_seat_landing.py — 全编制落地盘点（只读）。 |
| `tools/audit_strategy_acceptance.py` | 策略分层验收的只读门禁审计。 |
| `tools/audit_task_targets.py` | 逐个验证计划任务的动作目标文件是否真的存在（只读）。 |
| `tools/audit_training_candidates.py` | 只读审计训练候选清单。 |
| `tools/auth_gateway_smoke.py` | Phase A auth-gateway 端到端 smoke（只读自检；不打印密码/token/sid）。 |
| `tools/authority_audit.py` | ARCH1 研发域最高权限审计与看板（2026-10-27 WO-AUTHORITY-C3）。 |
| `tools/automation_supervisor.py` | 自动化监督器 dry-run（D2-D3，2026-10-30 WO-SUPERVISOR）。 |
| `tools/b4_restore_drill.py` | B4 备份恢复演练（季度）—— 把 2026-11-05 那次人工演练固化成可调度脚本。 |
| `tools/backfill_card_owner.py` | 存量卡回填责任人（2026-11-24）。 |
| `tools/backup/restic_receipt.py` | restic 每日备份 receipt 生成器（P1 生产化第一步）。 |
| `tools/bff_readonly.py` | 零界只读 BFF CLI：不启服务、不写库，直接输出只读视图 JSON。 |
| `tools/branch_audit/conflict_classify.py` | 冲突定性：把「冲突文件数」拆成「真冲突 / 假冲突」。 |
| `tools/branch_audit/conflict_detail.py` | 对 36 个需人工分支采集冲突文件路径 + 冲突块规模，用于制定统一处置方案。 |
| `tools/branch_audit/conflict_effort.py` | 冲突工作量量化：每个冲突文件在分支侧相对 base 改了多少行。 |
| `tools/branch_audit/conflict_nature.py` | 把冲突工作量按文件性质拆分：生成物 / 文档 / 测试 / 代码。 |
| `tools/branch_audit/disposition.py` | 最终处置表：给 36 个冲突分支逐个下处置结论。 |
| `tools/branch_audit/dominance.py` | 分支支配关系分析：判断哪些分支是另一个分支的祖先（可被一并合入）。 |
| `tools/branch_audit/gen_candidates_doc.py` | 从演练结果生成《悬空分支可合并候选清单》markdown。 |
| `tools/branch_audit/global_merge_drill.py` | 全局顺序演练：把「可干净叠加」的分支按低耦合优先排序，一次性叠加验证。 |
| `tools/branch_audit/merge_candidates_v2.py` | 悬空分支「净贡献」判定 v2 —— 逐文件三方比对。 |
| `tools/branch_audit/merge_plan_v3.py` | 合并演练 v3：按「线」分组 → 组内按时间序 → 用 merge-tree 逐级叠加模拟合并。 |
| `tools/branch_audit/missing_vs_both.py` | 区分两类「未落地」： |
| `tools/branch_audit/recency.py` | 判断「已存在但版本不同」的文件谁更新：master 侧最后改动时间 vs 分支侧最后改动时间。 |
| `tools/browser_verify.py` | browser-verification：Playwright 真浏览器验收（goto/click/fill/expect/screenshot）。 |
| `tools/build_agent_ide_bundle.py` | Agent IDE 注册表聚合器（K-ORG-022）。 |
| `tools/build_capture_drafts.py` | build_capture_drafts.py — 逾期质询卡催办草稿（2026-11-24）。 |
| `tools/build_console_data.py` | build_console_data.py — 主公控制台只读数据导出器（2026-11-24）。 |
| `tools/build_data_lineage.py` | 生成「数据怎么来」全景页：源 → 探活 → 适配器 → 落盘 → 调度 → 目录 → 对账。 |
| `tools/build_department_duty.py` | build_department_duty.py — 「部门 → 应接什么活」映射 + 空转席位派单建议（2026-11-25）。 |
| `tools/build_dw_prototype.py` | 构建数据仓原型 v2：聚合 catalog/registry/snapshot/freshness → portal/static/dw_v2.html。 |
| `tools/build_performance_ledger.py` | 绩效账本聚合器（K-STOCK-094，K-STOCK-093 第一步的账本雏形）。 |
| `tools/build_persona.py` | 分身数据层（《分身数据契约 v1》§1–§4）：账本折叠 + 投影。**纯读，绝不写账本。** |
| `tools/bundle_bootstrap.py` | B5：clean clone/worktree 缺 IDE bundle 时的幂等 bootstrap（K-ORG-20261031-BUNDLEB5）。 |
| `tools/bundle_phase2_dryrun.py` | K-ORG-20261031-BUNDLEP2：bundle Phase2（去 tracked）离线 dry-run 规划器。 |
| `tools/buy_path_probe.py` | tools/buy_path_probe.py — BUY 路径探针（2026-11-17 WO-BUY-PATH-PROBE） |
| `tools/c6_daily_kpi.py` | C6 指标日报生成器（只读、确定性、零 LLM）。 |
| `tools/candidate_evidence_guard.py` | candidate_evidence_guard.py — W3 候选证据包只读校验器（2026-10-31）。 |
| `tools/candidate_generation_guard.py` | candidate_generation_guard.py — 候选池生成层只读门（2026-11-01）。 |
| `tools/cap.py` | 能力令牌 CLI（Phase A）：init / issue / verify。 |
| `tools/change_gate.py` | 评估闸门 v0：prompt/模型变更的可比较、可回滚基线。 |
| `tools/char_audit.py` | 同形字符审计：找出混进代码/文档的西里尔、希腊、全角字符（2026-11-16 WO-CHAR-AUDIT）。 |
| `tools/chart_hypothesis.py` | 漏斗层1：图形推演引擎（K-ORG-120 图先行·事佐证） |
| `tools/check_api_routes.py` | 接口方法与路由注册核对（2026-11-28）。 |
| `tools/check_auth_surfaces.py` | 身份入口守卫：只允许 config/auth_surfaces.json 中的 5 个凭证面。 |
| `tools/check_crossplatform.py` | 跨平台静态门禁（Windows 开发 / Linux 生产）。 |
| `tools/check_deliverables_dual.py` | deliverables 双写核对 + pre-commit 闸门（技术强制）。 |
| `tools/check_deliverables_parity.py` | deliverables 双根一致性只读护栏（漂移门禁）。 |
| `tools/check_delivery.py` | 收尾自检：本轮产出是否真的落库（⑪「跑绿 ≠ 交付」的可执行形式）。 |
| `tools/check_dep_closure.py` | 依赖闭包检查：已入库的模块，不得 import 未入库的本地模块。 |
| `tools/check_dirty.py` | 脏文件看板/协议守卫（P0 #2，2026-10-28）。 |
| `tools/check_dw_prototype.py` | 校验数据仓原型 v2 产物：结构/数据契约/依赖/无外部地址/大小。 |
| `tools/check_format_args.py` | 格式串占位符 vs 参数数 AST 静态校验（W9 门禁，K-STOCK-393）。 |
| `tools/check_governance.py` | 治理检查总入口 —— 一条命令代替 17 个分散的 check_*.py。 |
| `tools/check_import_boundaries.py` | 导入边界联动检查：业务模块的新增 import 必须仍落在对应单测白名单内。 |
| `tools/check_llm_binding_three_way.py` | 三方对账：org.json / five_roles 台账 / 载体 config.yaml 的 llm_binding（只读）。 |
| `tools/check_name_uniqueness.py` | 名称唯一性 CI 规则（P3）——编制内一名一席、治理/虚拟席必须带席位限定。 |
| `tools/check_patch_anchors.py` | patch 锚点唯一性预检（2026-12-08 军师席） |
| `tools/check_plan_registry.py` | 计划登记闸门：新增/改动的研发计划必须在 PLAN_STATE 第六节登记并声明取代谁。 |
| `tools/check_portal_split.py` | portal 大文件拆分守卫（2026-10-28，守则 v1）。 |
| `tools/check_ports.py` | 端口注册表守卫（K-STOCK-103）：治抢端口/私起服务。 |
| `tools/check_ps1_exitcode.py` | check_ps1_exitcode.py — 静态检查 .ps1 里「退出码采集会失效」的写法。 |
| `tools/check_public_surface.py` | public-surface gate — 存量冻结 / 增量阻断 |
| `tools/check_report_field_consistency.py` | 组织报线字段双写一致性检查（org.json）。 |
| `tools/check_seat_name_collision.py` | seat name collision gate — 组织名号唯一性机械闸门。 |
| `tools/check_syntax.py` | 语法门：一方文件编译检查（SyntaxError 阻断；SyntaxWarning 可按门禁策略阻断）。 |
| `tools/check_task_artifact.py` | Phase D1：按任务校验 evidence artifact（测试结果 + 证据）。 |
| `tools/check_task_owner.py` | check_task_owner.py — 任务账本 owner 字段校验闸门（2026-11-24）。 |
| `tools/check_task_paths.py` | 目录迁移后检查清单（通用）：一次性找出所有受影响的 Windows 计划任务。 |
| `tools/check_tokens_drift.py` | check_tokens_drift.py — tokens.css 单一真源漂移门（工单 UI-UNIFY-TOKENS-20261103）。 |
| `tools/check_workspace_output.py` | 判一张 kanban 卡「有没有产出」——给「止损」这类动作一个可机检的锚点。 |
| `tools/chief_patrol.py` | chief_patrol — 田丰监督回路巡检器（K-ORG-026 批E1）。 |
| `tools/cleanup_apply.py` | 垃圾清理 · 第 2 步：执行删除。 |
| `tools/cleanup_pytest_tmp.py` | pytest tmp 产物 TTL 清理（K275 根治：C 盘 62G pytest 泄漏） |
| `tools/cleanup_scan.py` | 垃圾清理闭环 · 第 1 步：只读扫描 + 三级分类。 |
| `tools/cn_fut_backtest.py` | cn_fut_backtest: 国内期货主力连续 × 放行策略 walk-forward 回测（F3b，K161-B/K163-C） |
| `tools/cn_fut_vol_backtest.py` | cn_fut_vol_backtest: 国内期货 量能/持仓量维度策略回测（K228，用户「量能的方法」点题）。 |
| `tools/cn_gold_seasonal_tsmom.py` | cn_gold_seasonal_tsmom: 沪金季节性 scout + TSMOM 全史 WF（K229）。 |
| `tools/codebase_intel.py` | codebase-intelligence：repo map / 符号检索 / 引用与影响面（只读，带缓存增量）。 |
| `tools/comm_chain_verify.py` | 开闸后服务侧全链验证（打桩不发飞书，可反复跑）。 |
| `tools/comm_e2e_smoke.py` | 阚泽部全链端到端冒烟（K1-K6，WO-FS-148-2~10）。 |
| `tools/comm_gate_check.py` | 飞书智能层开闸后自动核对（开闸操作单步骤 4 的自动化版）。 |
| `tools/comm_router_smoke.py` | 阚泽部意图路由 smoke + 混淆矩阵（K1.1 验收工具，WO-FS-148-2）。 |
| `tools/composition.py` | 组合清单校验器 / 组合运行时（P1，v0.2）。 |
| `tools/console_server.py` | console_server.py — 主公台只读静态服务（2026-11-24）。 |
| `tools/convergence_dashboard.py` | 收敛看板 · 每天回答五个问题，任一指标连续 3 天恶化就报警。 |
| `tools/cost_report.py` | — |
| `tools/council_route.py` | council_route.py — 议会厅工作流路由器（2026-10-22）。 |
| `tools/credential_catalog.py` | CLI：统一凭据目录（JEV/数据/飞书等，只读）。 |
| `tools/credential_store.py` | 平台业务凭据库（Windows DPAPI）：Tushare/数据接口等 Key 加密存储。 |
| `tools/d1_calibration.py` | D1 校准门（2026-10-30）：无 Brier/ECE 不谈加人。 |
| `tools/d1_daily_batch.py` | D1 日终批量裁决 + 交棒（2026-11-16 WO-D1-DAILY-BATCH）。 |
| `tools/d1_outcome_daily.py` | D1 outcome 回填 + 校准日常任务（幂等、离线可测、**不自动交易**）。 |
| `tools/d1_q2_state_check.py` | D1 P0-01 状态口径检查（只读）。 |
| `tools/d1_raw_pit_audit.py` | D1 raw/decision_id/PIT 只读审计（2026-11-01 K-ORG-20261101-D1RAWPIT）。 |
| `tools/d1_rehearsal_precheck.py` | D1 rehearsal 日常预检（17:10，计划 E3）：隔离根跑单票 + 五字段核对 + 校准记录。 |
| `tools/d1_rollback_drill.py` | D1 P0-03 rollback drill preflight / runbook (read-only by default). |
| `tools/d1_runtime_ledger_check.py` | D1 P0-05 runtime-ledger readiness checker (read-only). |
| `tools/d1_slo_window.py` | D1 P0-02 SLO 7d 窗口采样与收窗报告（只读）。 |
| `tools/d1_t1_check.py` | P0-05 T+1 检查（2026-11-16 09:40 一次性任务用）。 |
| `tools/d1_write_slo.py` | D1 写接口 SLO（从 portal_api access log 补测，2026-11-16 WO-D1-WRITE-SLO）。 |
| `tools/daily_dispatch_wrapper.py` | 每日投研派活的日志包装器（2026-11-16 WO-DISPATCH-DAILY）。 |
| `tools/daily_report.py` | tools/daily_report.py — 投研日报 v1：采集 + 渲染 + CLI（A 席 report-core）。 |
| `tools/daily_review.py` | 军团每日复盘引擎（K-ORG-122）：每个 Agent 每天回答三问 |
| `tools/daily_subscription_job.py` | 订阅日跑编排入口（飞书中台 P3.9-lite · N-B 工位 · WO-FS-122 · 2026-10-20）。 |
| `tools/daily_three_ledger.py` | 日终三账快照（任务 / 计划 / 证据，只读一条命令）。 |
| `tools/data_hub/__init__.py` | data_hub：全网数据源接入与治理。 |
| `tools/data_hub/__main__.py` | data_hub 命令行。 |
| `tools/data_hub/catalog_cli.py` | catalog 的读取侧 —— 让 A 组的人能发现仓里有什么数据。 |
| `tools/data_hub/collect.py` | 最小可用的"登记即取数"闭环：适配器 → 质量校验 → 落地 → 清单。 |
| `tools/data_hub/govern.py` | 治理对账：源登记 ↔ 数据目录 ↔ 仓物理登记，三方比对出缺口。 |
| `tools/data_hub/ingest.py` | 外部治理产物的准入通道。 |
| `tools/data_hub/ingest_auto.py` | 收件箱自动准入 —— 每 N 分钟扫一次，ready 的直接进仓。 |
| `tools/data_hub/net.py` | 数据接入出口层：每个源一条明确的出网路径，不靠继承环境变量。 |
| `tools/data_hub/prep_derive_date.py` | 从某一列里推导日期列 —— 给「没有现成日期列」的投递方用。 |
| `tools/data_hub/prep_flatten.py` | 把 jsonl 的嵌套字段展平成 `父_子` 单层列 —— 给「日期埋在嵌套里」的投递方用。 |
| `tools/data_hub/probe.py` | 源可用性探活。 |
| `tools/data_hub/registry.py` | 源登记表的加载与校验。校验只报问题、不抛异常，便于 CI 与治理报告复用。 |
| `tools/data_hub/requests.py` | 补齐需求单：把 govern 的欠账清单变成「谁该补、怎么补」的结构化单子。 |
| `tools/data_hub/sentiment.py` | 社区情绪日表：把帖子流压成 (code, trade_date) 一行，喂风控/因子。 |
| `tools/data_hub/tests/test_govern_lag.py` | govern 滞后口径的回归护栏（本包第一组测试）。 |
| `tools/data_lag_audit.py` | 数据对齐审计 + 真补齐（源侧 vs 本地逐日对比）。 |
| `tools/data_sync_manual.py` | 手动同步更新数据（一键 L1 动作）：Tushare 增量 → 六表守护 → 复权 → 港股 → 公告 → 驾驶舱快照。 |
| `tools/datawarehouse/__init__.py` | DATA1 数据仓治理工具包（只读）。 |
| `tools/datawarehouse/acad1_pool_projection.py` | ACAD1 官方池只读 PG→JSON 投影（IFS-POOL，WO-IFS-POOL-20261103）。 |
| `tools/datawarehouse/ann_history_sync.py` | ann_history 增量回填（DATA1 治理 · L2-2A 批准范围）。 |
| `tools/datawarehouse/apply_asset_registration.py` | tools/datawarehouse/apply_asset_registration.py · W7 数据仓注册执行器（task-165）。 |
| `tools/datawarehouse/backup_receipt_check.py` | 备份回执核对（只读）：最新备份代、产物齐全、异地 receipt、断档小时数。 |
| `tools/datawarehouse/build_lineage_db.py` | S3-05 派生血缘入 DB：hypotheses / 策略库 / KB 四份 lineage YAML → research/lineage.db。 |
| `tools/datawarehouse/catalog_snapshot.py` | 目录快照：catalog（当前 v12）与来源资格 registry 一致性 + 物理漂移抽样（只读）。 |
| `tools/datawarehouse/common.py` | 数据仓治理工具公共层（只读）。 |
| `tools/datawarehouse/contract_export.py` | 数据契约生成器：catalog v12 六核心表 → ODCS v3 契约（datacontract-cli 可 lint）。 |
| `tools/datawarehouse/data_source_health.py` | 数据源健康盘点（可定期重跑）。 |
| `tools/datawarehouse/dataset_registry.py` | 数据集级统一登记/取数（WP-I1/I3 骨架；DWH-103 wave1 增 pg_table/contract_artifact）。 |
| `tools/datawarehouse/dataset_registry_cli.py` | 统一取数入口 CLI（WP-I3 骨架）：dataset_id 一码查/取。 |
| `tools/datawarehouse/db_health.py` | SQLite 健康检查（A4 制度化）：给 DW 周检提供 quick_check / journal / 空间 / 索引卫生。 |
| `tools/datawarehouse/db_instance_probe.py` | 数据库实例只读探活：TCP 端口（不连库、不用凭据）。 |
| `tools/datawarehouse/etl_dryrun_daily.py` | 清洗 dry-run 批次台账（DATA-05 / DATA2 刘巴 06:40 证据）。 |
| `tools/datawarehouse/final_acceptance.py` | S3-08 终验收一键检查（G1–G10，只读，输出证据 JSON/MD）。 |
| `tools/datawarehouse/final_report_render.py` | S3-08 终验收报告渲染器：读 final_acceptance JSON + KPI，输出标准 Markdown 报告。 |
| `tools/datawarehouse/freshness_report.py` | 新鲜度报告：六表 prod_max（footer，不凭 mtime）+ 4 库停摆（只读 sqlite）。 |
| `tools/datawarehouse/hermes_mcp_probe.py` | Hermes MCP 底座探针：真实启动 dw-* MCP servers，列出工具并执行一次 dw_query 证据。 |
| `tools/datawarehouse/hq_brief.py` | 张松数据仓 → 指挥部数据简报（只读 MVP）。 |
| `tools/datawarehouse/k10_e2e_verify.py` | K10 验证：通过 MCP stdio 对数据仓做 10 问 E2E（只读），产出 research/reports/k10_e2e_<date>.json。 |
| `tools/datawarehouse/kpi_report.py` | KPI 自动采集工具（S3-08，2026-11-02 task-66）——只读、可复跑、可入 fast 门。 |
| `tools/datawarehouse/lifecycle.py` | 资产生命周期覆盖读取（catalog/registry/freshness 共用，fail-open）。 |
| `tools/datawarehouse/lifecycle_coverage.py` | 数据生命周期覆盖率审计（P2-2，2026-10-30）：catalog lifecycle 字段只读盘点。 |
| `tools/datawarehouse/lineage_impact.py` | 血缘影响分析（只读、静态）：catalog 表 → store → alias → 仓内消费方。 |
| `tools/datawarehouse/manifest_check.py` | manifest 覆盖核对：4 个 `_manifest.json` 键 ∩ catalog 表名（只读）。 |
| `tools/datawarehouse/manifest_repair.py` | manifest 修复工具：为 catalog 中 manifest_status=missing/open 的表补齐源清单条目。 |
| `tools/datawarehouse/metadata_consistency.py` | 元数据一致性检查：catalog × registry × data_lifecycle × 物理 store。 |
| `tools/datawarehouse/pg_physical_tables.py` | PG zhice_os_v2 · public schema 物理表数（口径真源，只读）。 |
| `tools/datawarehouse/post_sync_qualify.py` | post_sync_qualify：首夜同步后「资质复判自动化」工具（2026-11-02 task-73）。 |
| `tools/datawarehouse/qualify_probe.py` | 来源资格取证探针（批次 1：tushare 深层表 26 张）。 |
| `tools/datawarehouse/quality_daily.py` | 数据仓质量日报（DATA-06 / DATA3 陈群 07:00 巡检证据）。 |
| `tools/datawarehouse/quality_legacy_repair.py` | W3-1 数据仓质量遗留修复（task-146）：manifest 行数、tdx 重复行、freshness 口径。 |
| `tools/datawarehouse/quality_test.py` | 确定性质量检查（只读）：表存在/空分片/分区重复/行数/主键抽样。 |
| `tools/datawarehouse/query_coverage.py` | S3-06 P1 专用查询覆盖率实测脚本（2026-11-02 task-50）。 |
| `tools/datawarehouse/reclaim_prev_gen.py` | staging 上一代目录回收（2026-12-01 t_761cddcf）。 |
| `tools/datawarehouse/refresh_contract_baseline.py` | 契约产物 sha256 基线维护（R12 D4）。 |
| `tools/datawarehouse/registry_align.py` | catalog → warehouse_registry 自动对齐（P0-1，2026-11-03 task-81）。 |
| `tools/datawarehouse/registry_rebuild.py` | warehouse_registry v2 重建：按 catalog v12 全量对齐物理表资格台账。 |
| `tools/datawarehouse/run_all.py` | 数据仓日检总入口：串起各只读工具 → 汇总 → 可选写观察记忆。 |
| `tools/datawarehouse/staging_health.py` | staging 生命周期检查增强（2026-10-28）：保留窗口 + 清单未知 + 陈旧锁。 |
| `tools/datawarehouse/tdx_sync_probe.py` | TdxSync 零行/锁跳过看门狗（只读，fail-visible）。 |
| `tools/datawarehouse/tests/test_acad1_pool_api.py` | ACAD1 官方池 API（/api/acad1/pool 数据口径）单测 — IFS-POOL。 |
| `tools/datawarehouse/tests/test_acad1_pool_projection.py` | ACAD1 只读 PG→JSON 投影脚本单测 — IFS-POOL。 |
| `tools/datawarehouse/tests/test_acad1_research_datasources.py` | ACAD1 research reviews/decisions 数据源登记（ACAD1-DATAREFS，2026-11-04 task-58）。 |
| `tools/datawarehouse/tests/test_ann_history_sync.py` | ann_history_sync 纯本地单测（不联网、不碰生产库）。 |
| `tools/datawarehouse/tests/test_catalog_snapshot.py` | catalog_snapshot 审查回归测试（2026-11-02 task-77）。 |
| `tools/datawarehouse/tests/test_contracts.py` | contract_export 纯单测：类型映射/契约构建/check 语义（不读真实数据根）。 |
| `tools/datawarehouse/tests/test_daily_ops.py` | DATA-05/06 日常证据生成器契约测试（写 tmp 不污染主仓）。 |
| `tools/datawarehouse/tests/test_data_catalog.py` | 数据册校验（v2 契约起，当前 v6）：YAML 合法 / 条目数 / id 唯一 / 字段齐全 / 修正项落盘。 |
| `tools/datawarehouse/tests/test_data_layer_audit_fixes.py` | 数据层审计修复回归测试（2026-11-02 task-31）。 |
| `tools/datawarehouse/tests/test_dataset_query.py` | S3-06 P1 通用 query 单测（2026-11-02 task-50）。 |
| `tools/datawarehouse/tests/test_dataset_refs_declared.py` | dataset_registry 显式 ref 登记单测 — IFS-POOL（D1 6 data refs）。 |
| `tools/datawarehouse/tests/test_dataset_registry.py` | dataset_registry 契约测试：id 唯一/list/search/get/sample/emit。 |
| `tools/datawarehouse/tests/test_db_health.py` | db_health 单测：用临时 SQLite 验证 ok/warn/fail 三态（不依赖真实业务库）。 |
| `tools/datawarehouse/tests/test_dw_catalog_mcp.py` | dw-catalog MCP 测试：stdio JSON-RPC 真调 + 真实值对账 + 只读性。 |
| `tools/datawarehouse/tests/test_dw_etl_dryrun.py` | dw-etl-dryrun MCP 测试：只返回计划、不写文件。 |
| `tools/datawarehouse/tests/test_dw_prototype_ui.py` | P0-3 前端质量门：dw_v2 原型结构 + 可见英文=0 + 前后端对齐契约。 |
| `tools/datawarehouse/tests/test_dw_quality_mcp.py` | MCP-A dw-quality 测试：stdio JSON-RPC 协议 + 只读工具调用 + 错误路径。 |
| `tools/datawarehouse/tests/test_dw_snapshot_daily.py` | S1-06 dw_snapshot 每日脚本测试：刷新成功路径 + 一致性校验失败路径 + 日志回执。 |
| `tools/datawarehouse/tests/test_dw_wp_i3.py` | WP-I3 测试：HTTP handler（直接调用）+ MCP stdio（子进程）。 |
| `tools/datawarehouse/tests/test_dwh103_pg_temp_registry.py` | DWH-103 wave1 定向测试：pg_table / contract_artifact / C:\Temp 白名单 / stats_v2 / CLI。 |
| `tools/datawarehouse/tests/test_dwh103_wave2.py` | DWH-103 wave2 定向测试：pg_table 动态发现 public.v2_% 全量 + 安全取样 + CLI 契约。 |
| `tools/datawarehouse/tests/test_factor_tools_mcp.py` | factor-tools 只读 MCP 测试：stdio JSON-RPC 协议 + 真实产物 + 失败路径（fail-visible）。 |
| `tools/datawarehouse/tests/test_final_acceptance.py` | final_acceptance（S3-08 终验收一键检查 G1–G10）单测。 |
| `tools/datawarehouse/tests/test_final_report_render.py` | final_report_render 单元测试：纯函数渲染，不依赖真实数据。 |
| `tools/datawarehouse/tests/test_freshness_expectation.py` | freshness 期望模型（freq-aware）单测。 |
| `tools/datawarehouse/tests/test_freshness_parse.py` | freshness_report._parse_day 单测（2026-10-28 BUG 修复回归）。 |
| `tools/datawarehouse/tests/test_kb_corpus_mcp.py` | MCP-D kb-corpus 测试：stdio JSON-RPC（子进程）+ 只读/白名单/错误路径。 |
| `tools/datawarehouse/tests/test_kg_log_gate.py` | kg_sync_task.log 前置闸门判定单测（2026-11-05 v2）。 |
| `tools/datawarehouse/tests/test_kpi_report.py` | kpi_report.py 测试（2026-11-02 task-66）：各数据源/状态/缺数据 fail-visible/JSON schema/CLI。 |
| `tools/datawarehouse/tests/test_lifecycle.py` | lifecycle 覆盖单测。 |
| `tools/datawarehouse/tests/test_lifecycle_archived.py` | lifecycle 四态（archived）单元测试（2026-10-30 P72）。 |
| `tools/datawarehouse/tests/test_lifecycle_coverage.py` | lifecycle_coverage.py 回归测试（DWH-101，2026-11-02；仅测试，不改实现）。 |
| `tools/datawarehouse/tests/test_lineage_db.py` | S3-05 lineage DB 构建测试（隔离输出，不覆盖 research/lineage.db）。 |
| `tools/datawarehouse/tests/test_manifest_repair.py` | manifest_repair 纯函数单测：扫描/清单路径/合并写入（临时目录夹具）。 |
| `tools/datawarehouse/tests/test_metadata_consistency.py` | metadata_consistency 单测（临时 catalog/registry/lifecycle 夹具）。 |
| `tools/datawarehouse/tests/test_metadata_daily_summarize.py` | 日报层 pending 豁免单测（2026-12-03 甲批，CMP-121）。 |
| `tools/datawarehouse/tests/test_otel_tracing.py` | otel_tracing 纯单测：默认关闭 no-op / 装饰器透传 / fail-open。 |
| `tools/datawarehouse/tests/test_pg_dsn_fallback.py` | DW-PG-DSN：dataset_registry PG 连接解析 fallback 单测（2026-11-04 task-52）。 |
| `tools/datawarehouse/tests/test_post_sync_qualify.py` | post_sync_qualify 测试（2026-11-02 task-73）：mock registry/qualify 调用，全部 tmp。 |
| `tools/datawarehouse/tests/test_qualify_probe.py` | qualify_probe 单测：纯本地 fixture，不读真实数据仓/不联网/不写 registry。 |
| `tools/datawarehouse/tests/test_registry_align.py` | registry_align 单测（2026-11-03 task-81）：全部 tmp 目录，不读/写生产数据根。 |
| `tools/datawarehouse/tests/test_registry_rebuild_review.py` | registry_rebuild 审查回归测试（2026-11-02 task-77）。 |
| `tools/datawarehouse/tests/test_registry_repo_anchor.py` | 2026-11-07 WO-GUANYU-DATASEED-20261106：dataset_registry.REPO 统一真源回归。 |
| `tools/datawarehouse/tests/test_staging_health.py` | staging_health 周检单测（临时目录 + 注入体积，避免真造大文件）。 |
| `tools/datawarehouse/tests/test_staging_retention.py` | staging_health 保留窗口/陈旧锁单测（2026-10-28 增强）。 |
| `tools/datawarehouse/tests/test_tdx_sync_probe.py` | tdx_sync_probe 看门狗单测（全 mock/临时目录，不碰真计划任务/真数据根/真 C:\Temp）。 |
| `tools/datawarehouse/tests/test_tools.py` | datawarehouse 工具层单测（纯本地，不依赖网络/真实数据仓/凭据）。 |
| `tools/datawarehouse/tests/test_upstream_timing_gate.py` | 时序前提修复单测（2026-12-01 t_761cddcf）：freshness / backup 两处上游竞态。 |
| `tools/delivery_ledger.py` | 非研发部门交付台账（周度 CSV）：init / check / summary。 |
| `tools/dep_age_check.py` | 依赖版本年龄检查（O8 P3b，warn-only，只读）。 |
| `tools/dep_audit.py` | 依赖锁校验 + 安全审计周检（P1-3，2026-10-30）。 |
| `tools/derive_seat_capabilities.py` | derive_seat_capabilities.py — 从 hr/<ID>/resume.yaml 派生席位能力卡（2026-11-25）。 |
| `tools/dev_acceptance_audit.py` | 实现/验收分离审计（只读）：dev 单是否有独立验收人与验收命令。 |
| `tools/dev_gate_warn_report.py` | 研发试点门（[dev-gate]）告警汇总（WO-DRILL4-GATEWARN · 2026-10-27）。 |
| `tools/dev_legion_smoke.py` | 研发军团作战屏 v1 · 冒烟（LS-10，2026-10-28）。 |
| `tools/dev_metrics_daily.py` | C6 每日指标（2026-10-27 WO-P0-DEV8-METRICS）。 |
| `tools/dev_orchestrator.py` | 研发编排状态机 MVP（O1 · 2026-10-27 WO-HARNESS-O12）。 |
| `tools/dev_route_audit.py` | 研发派工路由审计（只读工具，WO-DRILL1-ROUTEAUDIT）。 |
| `tools/dev_weekly_report.py` | 研发部周报生成器（C5/C6 交付物 · 2026-10-27 WO-LEGION-P0WRAP）。 |
| `tools/devtask.py` | devtask — 多 Agent 协作开发调度器（K-STOCK-104 方案丙）。 |
| `tools/devtask_audit.py` | — |
| `tools/diagnostics.py` | O7 Diagnostics：一键生成脱敏诊断包（zip）。 |
| `tools/disk_ttl_cleanup.py` | disk_ttl_cleanup.py — 运行产物磁盘 TTL 清理（默认 dry-run） |
| `tools/dispatch_daily_cards.py` | 每日「未决派单」飞书卡片：把 `tianfeng_dispatch --my-open` 的结果按席位推给人。 |
| `tools/dispatch_status.py` | 一条命令看每日任务跑得怎样（2026-11-16 WO-DISPATCH-STATUS）。 |
| `tools/dispatch_suggest.py` | dispatch_suggest.py — 派单路由建议（AI 判断该派给谁）。 |
| `tools/dispatch_task.py` | dispatch_task.py — 按工作流派单，按部门主官分级批（2026-11-25）。 |
| `tools/doc_sync_probe.py` | 文档同步校验器的「自我破坏」探针（2026-11-16 WO-DOC-SYNC-PROBE）。 |
| `tools/download_dflash2_hybrid.py` | DFlash2 模型多连接下载器（ModelScope 匿名限速 ~1MB/s，多连接可叠加提速） |
| `tools/durable_workflow.py` | durable-workflow 最小版：持久步骤状态机（断点续跑/超时/重试）。 |
| `tools/dw_dashboard.py` | 数据仓驾驶舱快照生成器 v2：KPI 下钻 + 来源详情 + 今日动态 + 挖掘时间线 + 治理路线。 |
| `tools/dw_q2_probe.py` | data-warehouse Q2 探针：API + 登录页验收 + SLO。 |
| `tools/dw_snapshot_daily.py` | dw_snapshot 每日刷新 + 一致性校验（《数据仓研发计划 v3》S1-06）。 |
| `tools/e2e_pipeline.py` | 端到端全自动工单驱动器 v2（K-ORG-065 · 055 计划 11-08 里程碑彩排）。 |
| `tools/e2e_report.py` | — |
| `tools/e2e_run.py` | E2E 运行器（O5）：跑 tests/e2e 首批冒烟场景，产 artifact。 |
| `tools/endpoint_retire_scan.py` | 端点下线盘点（C + D）。 |
| `tools/ensure_daily_review.py` | ensure_daily_review —— 晚间复盘「缺失即重排」的外部看护（不碰 hermes 核心）。 |
| `tools/entry_archive_scan.py` | 入口归档扫描 v2（P1-5，2026-10-30）：引用链证据（代码/配置，排除文档）。 |
| `tools/eol_renormalize_worktree.py` | eol_renormalize_worktree.py — 把工作区里"仅 EOL 不同"的文件按 blob（LF）重写，为 autocrlf=false 收口。 |
| `tools/escort_premonday_check.py` | 周一护航只读预检（escort-premonday-check）。 |
| `tools/eval_harness.py` | eval-harness：10 条金标任务 + 断言评分 + 回归报告。 |
| `tools/event_emit.py` | R6 产线侧事件上报配方（emit_event 一段函数，设计稿 §5 镜像件）。 |
| `tools/events.py` | 零界开发进度事件层（K-STOCK-113）——开发侧全量自动回流平台的数据地基。 |
| `tools/events_profile.py` | 事件资料（公告）生成器：从本地 anns_d 取近期公告并按类型归类（2026-11-16 WO-EVENTS-PROFILE）。 |
| `tools/evidence_chain_audit.py` | P0 evidence 链式审计器（evidence_chain_audit，只读 / 默认不落盘）。 |
| `tools/evolve_sign_payloads.py` | Z4 判例卡待签 payload 生成器（只生成 payload，不签名、不落库）。 |
| `tools/execution_watchdog.py` | R3 失败必响巡检（联动层一期 T3）：计划任务「AI工作站执行失败巡检」动作体。 |
| `tools/export_claude_agents.py` | K-ORG-036 F6: 27 在编岗人设 → Claude Code --agents JSON 导出（子代理化）。 |
| `tools/export_nav.py` | 前端入口统一治理（K-STOCK-100）· 第一件：导航单一源导出器。 |
| `tools/export_page_linkage.py` | export_page_linkage.py — 从导航注册表生成「全量前端页面联动矩阵」。 |
| `tools/extension_lint.py` | 扩展 manifest 校验器（O3）：只读校验 extensions/*/manifest.json。 |
| `tools/extension_manifest_audit.py` | O3-P2 对账：扩展 manifest ↔ 运行配置（servers.json / tool entry）只读差异。 |
| `tools/factor_bridge_i1.py` | I1 · 因子撞出触发器（实例一接线 · 第一段） |
| `tools/factor_bridge_i2.py` | I2 · 关联集构建（实例一接线 · 第二段） |
| `tools/factor_bridge_i3.py` | I3 · 评级（实例一接线 · 第三段） |
| `tools/factor_bridge_i4.py` | I4 · 回灌（实例一接线 · 第四段） |
| `tools/factor_bridge_verify.py` | I1-I4 验收校验器（实例一接线 · 验收段） |
| `tools/feishu_inbound_ledger.py` | 飞书入站「日账」采集器：把"收到了但没处理"变成可对账、且能区分「被拒 / 丢了 / 看不见」。 |
| `tools/feishu_preflight_backup.py` | 飞书中台开闸/重启前备份工具（checklist 32 缺口补齐）。 |
| `tools/file_lock.py` | 通用跨进程文件锁（默认安全：同刻只允许一个持有者）。 |
| `tools/fin_report_sync.py` | 财报数据补齐（按报告期）：拉 Tushare *_vip → 合并进按股票 parquet（增量、去重、可重拉）。 |
| `tools/finance_profile.py` | F1 基本面资料生成器：从本地 tushare 财务 parquet 取一份可复核的画像（2026-11-16 WO-FIN-PROFILE）。 |
| `tools/finetune/bailian_eval.py` | W17 百炼部署后评测（task-177）：W13 40 题 × 百炼 OpenAI 兼容接口复测。 |
| `tools/finetune/bailian_sft.py` | 阿里云百炼（Model Studio）SFT 微调自动化脚本（file 上传 → 建任务 → 轮询）。 |
| `tools/finetune/build_cloud_bundle.py` | 构建微调云训练上传包（SFT v2 / DPO v2 / 配置 / 一键脚本）。 |
| `tools/finetune/build_cloud_bundle_v4.py` | 构建微调云训练上传包 v4（SFT v4 修正引用上下文 + 4090/A100 配置 + 一键脚本）。 |
| `tools/finetune/build_dataset_d0.py` | D0 数据管线（按《量化投资知识库垂域模型微调训练方案 v1》）： |
| `tools/finetune/build_sft_v2.py` | 构建 SFT v2：v1(2678) + 拒答样本(refusal_v1) + 引用样本(citation_v1)。 |
| `tools/finetune/build_sft_v3.py` | 构建 SFT v3：v2(3079) + F 类通用回混(960)。 |
| `tools/finetune/build_sft_v4.py` | SFT v4：修复引用样本（把上下文注入 user 消息），其余同 v3。 |
| `tools/finetune/card/build_card_sft.py` | build_card_sft.py —— 用「已产出的卡 + 原始文案」造卡片抽取的 SFT 数据集。 |
| `tools/finetune/card/card_dataset_check.py` | card_dataset_check.py —— 卡片抽取 SFT 数据「就绪校验」门（只读，无 GPU）。 |
| `tools/finetune/card/card_eval.py` | card_eval.py —— 卡片抽取的「胜任度」评测：拿 val 集问模型，按硬指标打分。 |
| `tools/finetune/card/cmp551/preflight_sys.py` | — |
| `tools/finetune/card/eval_hf.py` | 本地 HF 后端评测（远端没有 vllm，直接用 transformers + 4bit + LoRA adapter） |
| `tools/finetune/card/eval_hf_cmp551.py` | cmp551 评测：在 eval_hf 基础上支持 --no-adapter（评未微调基线）。 |
| `tools/finetune/card/train_manual.py` | 卡片抽取 LoRA 手写训练循环（绕过 Trainer，显存可控，Windows 上更稳） |
| `tools/finetune/check_gpu_env.py` | 训练环境自检与推荐配置（D1/D2 前置）。 |
| `tools/finetune/eval_regression_gate.py` | 评测回归门禁：读取 bailian_eval 40 题结果，按 W13/v4d 阈值判定；可对比 baseline 防退化。 |
| `tools/finetune/gen_dpo_pairs.py` | W20 · DPO 拒绝采样生成偏好对（task-180）：k=8 采样 + W13 规则评分选 top/bottom。 |
| `tools/finetune/generate_c_qa.py` | D0-C（并行版）：云端 DeepSeek 从干净单元生成「阅读理解 QA」，4 并发、更大输出预算。 |
| `tools/finetune/leak_audit_sft_v2.py` | SFT v2 held-out 泄漏过滤审计：识别/过滤拒答与引用样本中的 held-out 概念/笔记。 |
| `tools/finetune/sample_dpo_v3.py` | DPO v3 拒绝采样：W13 30 题 + citation 90 题（带上下文），k=4，产出百炼 DPO 格式。 |
| `tools/finetune/validate_bailian_schema.py` | W26 · 百炼数据集 schema 校验门禁（task-186）：上传前离线校验 SFT / DPO JSONL。 |
| `tools/fix_task_ledger_empty_fields.py` | D-20261125-006 dry-run：只读统计 + 生成待改清单，不写账本。 |
| `tools/flaky_probe.py` | flaky 复验探针（2026-10-29，关羽）。 |
| `tools/full_universe_baseline.py` | 全量选股 Phase A 只读基线（WO-STRAT-FULL-BASE-20261102）。 |
| `tools/fut_backtest.py` | fut_backtest: 期货量化分析层 F3（K161-B）——核心池 9 策略回测对照。 |
| `tools/fut_scan.py` | fut_scan: 国际期货扫描快照 + 核心宏观池行情（tradingview-mcp F1+F2，K161-C） |
| `tools/fut_walkforward.py` | fut_walkforward: 核心宏观池 × 9 策略 walk-forward 样本外验证（tradingview-mcp F3 严格试测） |
| `tools/fx_fill.py` | 汇率数据补齐（换源）：东方财富日线 → data/tushare/fx_daily/。 |
| `tools/gaorta_models.py` | K-STOCK-137 S-a · gaorta 模型目录生成器 |
| `tools/gate3_verdict.py` | 门 3 独立复核工具（第二意见）——只读，不写任何文件。 |
| `tools/gen_bff_score_distribution.py` | 生成菜鸟评分快照历史分布（只读）。 |
| `tools/gen_council_data.py` | gen_council_data.py — 会议厅数据生成器（S-1b，2026-10-22）。 |
| `tools/gen_data_manifest.py` | gen_data_manifest.py — 数据根轻量清单（只读，不复制任何数据）。 |
| `tools/gen_docs_index.py` | DOCS_INDEX.md 的生成与校验工具。 |
| `tools/gen_entrypoints.py` | 脚本入口登记表生成器（2026-10-28）。 |
| `tools/gen_health_card.py` | gen_health_card.py — 治理健康卡（只读，零第三方依赖）。 |
| `tools/gen_task_fixes.py` | 为 7 个"动作起不来"的计划任务生成修正版 XML（只读线上定义，只写工作区）。 |
| `tools/gen_tianfeng_attr.py` | 生成田丰（A0）属性页：legion_command/static/tianfeng.html。 |
| `tools/git-hooks/fix_eol.py` | 按 .gitattributes 的 eol 声明修正工作区行尾。 |
| `tools/git-hooks/install_guard.py` | 把「提交前守卫」装进 .git/hooks/pre-commit。 |
| `tools/git-hooks/install_test_gate.py` | 安装/卸载 pre-commit 测试闸门（2026-11-29 诸葛亮）。 |
| `tools/git-hooks/wb_guard_log_stats.py` | wb-guard 留痕日志的只读统计：按顶层目录前缀聚合，决定先给哪些前缀上 scoped enforce。 |
| `tools/git_worktree_guard.py` | 主仓 core.bare 自愈守卫（2026-10-31 事故 · 关羽 P110）。 |
| `tools/glm_retry_probe.py` | glm_retry_probe.py — GLM-5.3 额度探测（两阶段，外发最小化；审计 B M-03/S-01 收口）。 |
| `tools/gov_ai_case_bridge.py` | GOVAI-3：AI 判例草稿 → Z4 待签 payload → 验签入库（人类签字门）。 |
| `tools/gov_ratchet.py` | 治理硬闸棘轮（P1/P2，ADR-025）。 |
| `tools/grade_approvals.py` | grade_approvals.py — 按工作流给任务定审批级（参考情报部马超模式，2026-11-25）。 |
| `tools/h1b_data_adapter.py` | H1b 数据适配层：tdx/tushare（parquet）或 CSV 合成夹具 → panel/events JSON。 |
| `tools/hermes_acad1_build.py` | Hermes ACAD1（司马徽 / Zhice 研究台）扩展构建流水线 · P2-3 |
| `tools/hermes_audit.py` | 数字军团 Hermes 底层使用审计 v1（只读）。 |
| `tools/hermes_croniter_repair_20261118.py` | hermes 内置 Python 运行时 croniter 后置修复（幂等） |
| `tools/hk_connect_sync.py` | H17 数据补齐：港股通（南向）资金流 + 港股通持股明细。 |
| `tools/hk_daily_backfill.py` | 回补 hk_daily 2021-01-01 ~ 2023-09-15（tushare hk_daily 按交易日）。 |
| `tools/hk_r1_daily.py` | HK R1 两周观察 · 每日跑批（默认 dry-run；--append 才执行并追加台账）。 |
| `tools/hooks/egress_guard.py` | egress-guard — pre-commit 闸门：拦「新代码直写外部通道 API」。 |
| `tools/hq_agenda.py` | HQ v2：会议/议程/派单只读聚合。 |
| `tools/hq_approvals.py` | HQ-03：审批队列只读模型 v1。 |
| `tools/hq_budget.py` | HQ-04：预算 / 运行成本只读模型 v1。 |
| `tools/hq_c1_verify.py` | C1 激活后自检器（P0，2026-11-03）：一条命令复跑 8091/API/公共鉴权/L1 口径。 |
| `tools/hq_case.py` | Zero-Bound Case 流程 v1：田丰汇总 → 五角色意见 → 会议 → 方案 → 人类审批 → 下发。 |
| `tools/hq_cloud_think.py` | 部门主管调度云端模型思考（CloudThink v1）。 |
| `tools/hq_commercial.py` | HQ v2：商业能力只读模型。 |
| `tools/hq_daily_run.py` | A0 每日跑板：13 部门负责人真实云端汇报 → 田丰简报（可被计划任务调用）。 |
| `tools/hq_dept_brief.py` | 08:00 部门早会：部门负责人早报采集 + 会议载荷生成（只读/可 dry-run）。 |
| `tools/hq_directives.py` | HQ Directive 只读模型（C3，2026-11-03）。 |
| `tools/hq_heartbeat.py` | HQ-05：heartbeat 合并唤醒只读模型 + 纯去重契约 v1。 |
| `tools/hq_meeting_prep.py` | HQ 五角色晨会议程准备（C2，2026-11-03）。 |
| `tools/hq_meeting_record.py` | HQ 会议纪要草稿器（C2，dry-run；2026-11-03）。 |
| `tools/hq_org.py` | HQ-01：零界组织/角色/权限只读模型 v1。 |
| `tools/hq_personal_brief.py` | 云端 A0 个人版早报：只消费 LocalBrief 的授权摘要/证据。 |
| `tools/hq_q2_probe.py` | HQ 控制面 Q2/SLO 探针（W3 前置，只读）。 |
| `tools/hq_reports.py` | HQ LegionReport 只读模型（C3，2026-11-03）。 |
| `tools/hq_roles.py` | HQ v2：五角色指挥层只读模型。 |
| `tools/hq_snapshot.py` | HQ-06 snapshot：把 HQ-01~05 只读模型合成一个静态快照。 |
| `tools/hq_status.py` | 零界指挥部 · 只读状态视图 v1。 |
| `tools/hq_task_contract.py` | HQ-02 原子领取（checkout）契约 v1——纯函数、默认不着盘。 |
| `tools/hq_tasks.py` | HQ-02：任务板只读模型 v1（数据源 .worktrees/tasks.json）。 |
| `tools/huangzhong_1104_finalize.py` | 黄忠 11-04 终版回执生成器 v1（只读汇总 + 写终版回执模板）。 |
| `tools/huangzhong_1104_preflight.py` | 黄忠 11-04 复核 Preflight 一键检查（只读编排）。 |
| `tools/huangzhong_1104_receipt.py` | 黄忠 11-04 观察期复核回执自动生成器 v1（只读编排，草案非最终回执）。 |
| `tools/huangzhong_1104_run.py` | huangzhong_1104_run.py — 11-04 复核一键执行器（只读编排，v1）。 |
| `tools/huangzhong_accept.py` | 黄忠 · 验收守门官 v1（观察模式，**不阻断 merge**）。 |
| `tools/huangzhong_blind_audit.py` | 黄忠盲审抽样包生成器（P3-C，2026-11-01，只读生成，不发送/不通知）。 |
| `tools/huangzhong_blocking_sim.py` | 黄忠阻断分级模拟（P3-D · WO-HZ-BLOCKSIM-20261101，只读）。 |
| `tools/huangzhong_brief.py` | 黄忠每日简报 v1（只读汇总；**不自动推送**）。 |
| `tools/huangzhong_cert_lifecycle.py` | 黄忠认证生命周期 dry-run v1（只读编排；**不创建任务、不发消息、不改配置**）。 |
| `tools/huangzhong_corpus.py` | 黄忠验收语料库与一致性基准 v1（只读；不写 work/）。 |
| `tools/huangzhong_coverage_trend.py` | 黄忠覆盖率趋势与 11-04 投影（只读，纯 stdlib）。 |
| `tools/huangzhong_daily.py` | 黄忠每日验收观察（观察模式）：跑验收单 → 记 daily.jsonl → 周报指标。 |
| `tools/huangzhong_defect_classify.py` | 黄忠缺陷分类与周报（taxonomy v1，只读）：REJECT/OBSERVE 原因归类 + 周聚合。 |
| `tools/huangzhong_drill.py` | 黄忠受控演练 helper（复演/复证；**默认 dry-run**，--apply 才写盘）。 |
| `tools/huangzhong_evidence_lint.py` | 黄忠验收单证据 schema lint（P8，2026-10-31，**只读**）。 |
| `tools/huangzhong_evidence_refresh.py` | 黄忠验收证据每日刷新（L2 计划任务 HuangzhongEvidenceRefresh 的执行体）。 |
| `tools/huangzhong_go_no_go.py` | 黄忠 2026-11-04 Go/No-Go 决策工具（只读）。 |
| `tools/huangzhong_grade.py` | 黄忠 W1 四件套自动批改（Rubric 100 分，≥80 通过）。 |
| `tools/huangzhong_health.py` | 黄忠工具链自监控心跳（只读；默认不写盘）。 |
| `tools/huangzhong_health_alert.py` | 黄忠健康告警联动（只读评估，**默认 dry-run**；--apply 才写 flag/state）。 |
| `tools/huangzhong_impact.py` | 黄忠变更影响面验证工具（P0-2 / P1-D，2026-10-31，**只读**）。 |
| `tools/huangzhong_incidents.py` | 黄忠事故台账 CLI（append-only）：add / list / verify / stats。 |
| `tools/huangzhong_ops.py` | 黄忠运维 CLI（P2，2026-10-31）：B 飞书推送开关管理 + 事件统计/轮转。 |
| `tools/huangzhong_peer_verify.py` | 黄忠跨 Agent 互验报告（只读）：黄忠验收 vs 赵云抽查 vs 关羽修复批次。 |
| `tools/huangzhong_perf_signal.py` | 黄忠性能/SLO 信号（只读）：关键端口/页面延迟抽样，纳入验收证据面。 |
| `tools/huangzhong_policy.py` | 黄忠策略即代码（P1-A · WO-HZ-POLICY-AS-CODE-20261031，只读）。 |
| `tools/huangzhong_review.py` | 黄忠认证 v2 六条一键复核（只读）。 |
| `tools/huangzhong_risk_coverage.py` | 黄忠风险加权覆盖率 2.0（只读，纯 stdlib）。 |
| `tools/huangzhong_security_signal.py` | 黄忠安全扫描信号（P2-E · WO-HZ-SEC-20261031，只读）。 |
| `tools/id_stability_lint.py` | R-01 id 稳定性静态检查：拦截裸 Python 内置 hash() 调用。 |
| `tools/idem_replay_verify.py` | M0 P4 事件回放验证（只读）。 |
| `tools/identity_context.py` | P3 IdentityContext CLI（只读）：列出/解析零界·智策·菜鸟 actor 映射。 |
| `tools/ifs_e2e_acceptance.py` | IFS v1 F7 隔离全链端到端验收（WO-IFS-E2E-20261104）。 |
| `tools/index_governance_assets.py` | 全量计划 + 仓外交付物索引（2026-10-31 治理收口；K-ORG-20261031-PLANREG 修生成物分类）。 |
| `tools/init_subscription_db.py` | 订阅账本离线初始化工具（飞书中台 P3.8-lite · M-C / WO-FS-113）。 |
| `tools/inject_os_tools.py` | 给 /os-board、量化/情报域页注入通用页面工具（搜索/折叠）。 |
| `tools/inspect_format_mismatch.py` | 对 check_format_args 的 MISMATCH 逐个打印完整源码段，人工定真假。 |
| `tools/intel0_cloud_precheck.py` | INTEL0 cloud independent precheck - Stage 1 dry-run tool (A0 order 2026-11-16). |
| `tools/intel0_s1_guard_watch.py` | INTEL0 · S1 guard 真实样本只读监视器。 |
| `tools/intel0_v4_dispatcher.py` | intel0_v4_dispatcher — v4 任务调度器（自运转最后一环，2026-11-25 施工）。 |
| `tools/intel0_v4_seat_executors.py` | intel0_v4_seat_executors — v4 A1 真实席位执行器（execute_hook 实现，2026-11-25 施工）。 |
| `tools/intel_ai_first_pass.py` | N1 AI 初筛写入器（WO-INTEL-AI1ST-20261031）。 |
| `tools/intel_batch_preflight.py` | 人工复核批次入库前质量闸（WO-INTEL-COMPANIES-AUDIT / P0）。 |
| `tools/intel_brief_pregen.py` | AIDE 研判卡预生成 —— 把「打开页面才现算」改成「浏览前已梳理好」。 |
| `tools/intel_cross_impact.py` | 重大判断的交叉影响矩阵（P2）——脚本级情景推演，不做平台模块。 |
| `tools/intel_entity_extract.py` | 情报实体链补齐 · news.db 实体抽取前置工具 v0（只读 + staging，不写库）。 |
| `tools/intel_evidence_targets.py` | IL-13 · 情报「证据—标的」只读接口工具 v1（tools 层，供 portal API 后半复用）。 |
| `tools/intel_facts_backfill.py` | 情报五要素回填 v0 —— news（13.7 万条）→ intel_facts.db。 |
| `tools/intel_human_batch_apply.py` | 人工复核批次校验/回填器（WO-INTEL-HUMANAPPLY-20261031）。 |
| `tools/intel_outcomes.py` | 情报结论反馈与校准（P3）——intel_outcomes 表 + 月度命中率/Brier。 |
| `tools/intel_pre_review.py` | 情报机器预审 200/日（只读建议，WO-INTEL-MACHINE-20261031）。 |
| `tools/intel_priority_score.py` | 情报队列优先级评分（P1）——标准 + 权重 + 敏感性，一次运行留痕。 |
| `tools/intel_review_archive.py` | 情报复核队列归档：pending 预算分层 → unreviewed_legacy（WO-INTEL-REVIEW-20261031）。 |
| `tools/intel_review_batch.py` | 情报 50 条人工复核批次生成器（只读；WO-INTEL-REVIEWBATCH-20261031）。 |
| `tools/intel_source_health.py` | 情报来源健康检查（只读，WO-INTEL-HEALTH-20261031 / I1）。 |
| `tools/intel_source_probe.py` | IL-08 情报源健康盘点 · 只读探针 helper（供 tools/intel_source_health.py 增量调用）。 |
| `tools/intel_sources.py` | 情报来源登记表只读查询 + 已有落盘样本采样（Phase 2，WO-INTEL-SOURCES-20261031）。 |
| `tools/invest_staff_audit.py` | 鲁肃军团（量化交易部）人员就位/模型/能力配置审计（2026-10-30）。 |
| `tools/jev_ammo.py` | tools/jev_ammo.py —— JEV-2 马谡归因弹药库：按票反查全部已判读事件。 |
| `tools/jev_arbitrate.py` | tools/jev_arbitrate.py —— 分歧仲裁环：评审写回 review 字段的读写通道。 |
| `tools/jev_arbitration_writeback.py` | Q1 裁决落库 + 按裁决回写主源 news.jev。 |
| `tools/jev_arbitration_writeback_verify.py` | Q1 裁决回写独立验收器。 |
| `tools/jev_attribute.py` | tools/jev_attribute.py —— 马谡雷科式归因一键入口（六步骨架 v0.1）。 |
| `tools/jev_audit.py` | JEV 判读账本 + 后验回填 + 校准报告（K-DATA-20261026-JEVAUDIT，P1-lite）。 |
| `tools/jev_backup_paths.py` | JEV 基线备份路径集中定义（单一真源）。 |
| `tools/jev_bench.py` | jev_bench.py — JEV 两段式推理 A/B 基准（K-ORG-20261026-JEV2STAGE）。 |
| `tools/jev_calib_runner.py` | JEV 后验校准 runner（WO-JEV-OPS-20261103，只读 dec_audit，只写 outputs/）。 |
| `tools/jev_calibrate.py` | JEV conf 校准重训（K-DATA-20261110-JEVCAL2）。 |
| `tools/jev_chain_consistency.py` | JEV 因果链自洽检测器（客观判据，不投票）。 |
| `tools/jev_chain_consistency_selftest.py` | 用 D2 十条的真实标注集验证 jev_chain_consistency 检测器。 |
| `tools/jev_companies_audit.py` | JEV companies 质量门（WO-INTEL-COMPANIES-20261031）。 |
| `tools/jev_companies_fix.py` | jev.companies 错配批量修正（口径：以主数据判定主体，news.stocks 与 companies 各有对错）。 |
| `tools/jev_companies_fix_verify.py` | companies 错配修正 + D2 缺陷修正 + D3 分流写入 的独立验收器（v2）。 |
| `tools/jev_companies_fix_verify_mut.py` | jev_companies_fix_verify.py (v2) 的配套变异检验。 |
| `tools/jev_companies_residual_audit.py` | companies 错配残余的独立审计器（2026-12-10 23:xx 老田拍板第 1 项）。 |
| `tools/jev_companies_residual_audit_mut.py` | jev_companies_residual_audit_verify.py 的变异检验（2026-12-10）。 |
| `tools/jev_companies_residual_audit_verify.py` | jev_companies_residual_audit.py 的独立验收器 + 变异检验（2026-12-10）。 |
| `tools/jev_concept_fetch.py` | 开盘啦题材成分快照采集 —— 板块口径的第二条腿（2026-11-08）。 |
| `tools/jev_conf_model_conf_backfill.py` | #467：conf → model_conf 迁移的存量回填工具（先 dry-run，统计覆盖率）。 |
| `tools/jev_conf_model_conf_verify.py` | #467 conf → model_conf 双读兼容验收器。 |
| `tools/jev_cross_disagree_register.py` | 2026-12-11 INTEL0：远端异议三方交叉结果落库（老田拍板「干」授权，登记性质，不改主源 news.jev）。 |
| `tools/jev_d2_defect_fix.py` | D2 缺陷批量修正：10 条 bias/reason 因果倒置与硬冲突（已定案）。 |
| `tools/jev_d3_companies_fix.py` | D3 527 条 companies 修正执行器（对称证据判据 v3）+ D3 登记结案。 |
| `tools/jev_d3_companies_fix_verify.py` | D3 527 条 companies 修正 + 5,913 条格式还原 的独立验收器。 |
| `tools/jev_d3_triage.py` | D3 527 条「不可判定」的重新分流（保守对称证据判据，替代全量人工）。 |
| `tools/jev_disagree_cross_analysis.py` | 远端异议样本三方交叉分析（INTEL0 第一份交叉情报）。 |
| `tools/jev_dq_backfill.py` | HIT-DQ-20261107 / V1' 公告结构化前缀回填执行器。 |
| `tools/jev_eval_harness.py` | JEV-Eval 评测门（2026-10-30 JEVEVAL，离线只读，CI 可用）。 |
| `tools/jev_exam.py` | tools/jev_exam.py —— JEV-4 双模型对照考卷：复核队列最难样本分发器。 |
| `tools/jev_fc10_writeback.py` | fc 10 条 wrong 回写主源 news.jev 的 bias（INTEL0-PR-20261211-01，五角色会议决议 C）。 |
| `tools/jev_final_adjudication.py` | #463 甲类 78 条 + #466 pending 79 条 最终方向定案落库。 |
| `tools/jev_final_adjudication_verify.py` | #463/#466 最终方向定案落库验收器（17 条判据 V0~V14）。 |
| `tools/jev_flip_autokeep_resolve.py` | 2026-12-11 INTEL0：fc auto_keep 1,035 条批量 resolve（老田回贴授权「执行①」）。 |
| `tools/jev_flip_b122_register.py` | 2026-12-11 INTEL0：真翻转 149 的 B 类 122 条补入人工队列（老田「按你的计划实施」授权）。 |
| `tools/jev_flip_conflict_register.py` | 2026-12-11 INTEL0：老田回贴授权三件事的登记落地（只动 INTEL0 自建行/新行，不改主源）。 |
| `tools/jev_flip_replay.py` | 2026-12-11 INTEL0：R1-P0 回源重放（老田回贴授权）。 |
| `tools/jev_flip_second_vote.py` | legacy flip 47 第二票盲读（INTEL0-PR-20261211-01 WP3+WP2，老田授权「flip 47 重点」）。 |
| `tools/jev_flip_triage.py` | 2026-12-11 INTEL0：fc 1,389 按异族盲读重放统计分流（老田「按你的计划实施」授权）。 |
| `tools/jev_high_risk_subset.py` | 高危子集检测：双方链条各自自洽、但方向相反（2026-12-10 老田清单第 2 项）。 |
| `tools/jev_hit_gap_manifest.py` | JEV hit 空后验缺口优先清单（只读 worklist，task-11 / WO-JEV-OPS-20261103）。 |
| `tools/jev_hq5_opinions.py` | 2026-12-11 INTEL0：老田令「让五角色给出意见」——指挥部五席（田丰/诸葛亮/赵云/黄忠/关羽） |
| `tools/jev_jia107_review_log.py` | 甲类 107 条远端复核结果落库（可审计性补洞）。 |
| `tools/jev_jia107_review_log_verify.py` | 甲类 107 条复核结果落库验收器（15 判据）。 |
| `tools/jev_jia78_final_verdict.py` | #463 甲类 78 条最终方向定案（链条自洽性 + prompt 条款一致性双判据）。 |
| `tools/jev_jia78_objective_verdict.py` | 甲类 78 条：用独立判据交叉验证三方裁决结论。 |
| `tools/jev_kg_fetch.py` | JEV 知识图谱「只读快照」采集工位 —— `_jev_kg/`（2026-11-09，Step 5 / 计划 A）。 |
| `tools/jev_legacy_preclass.py` | WP3 legacy 200 隔离预分类（INTEL0-PR-20261211-01，老田回贴授权「可随时开工」）。 |
| `tools/jev_manual_arbitration.py` | JEV 远端复核·人工仲裁队列（Q1 落地，2026-12-10 INTEL0 老田拍板）。 |
| `tools/jev_manual_arbitration_verify.py` | JEV 人工仲裁队列 独立验收器（Q1）。 |
| `tools/jev_mcp.py` | JEV 只读 MCP Server（stdio）——把 JEV 判定查询/校准状态暴露给 Hermes agent。 |
| `tools/jev_media_lag.py` | J-01 媒体滞后时钟 v0 —— 「媒体快讯相对价格异动的到达时延」实证器 |
| `tools/jev_mins_fetch.py` | 按需补拉个股分钟线 —— Step 5 板块联动图的前置补数（2026-11-08）。 |
| `tools/jev_night.py` | jev_night.py —— 夜间 JEV 独占跑批（22:00 暂停 M3 → 07:00 恢复）。 |
| `tools/jev_night_preflight.py` | JEV 夜跑前置检查（2026-10-30 PREFLIGHT，只读；--warm 可选预热 9B）。 |
| `tools/jev_night_summary.py` | 夜跑轮次摘要（2026-10-30 NIGHTSUM，只读日志）。 |
| `tools/jev_p200_final_verdict.py` | #466：pending 200 中远端分歧 79 条的最终方向裁决（四路判据）。 |
| `tools/jev_pending.py` | Print current JEV pending count (single integer) for wrappers/scripts (2026-10-29). |
| `tools/jev_pending200_remote_review.py` | pending 200 条送远端复核（老田授权方案 ①）。 |
| `tools/jev_pending200_remote_review_verify.py` | pending 200 条远端复核的独立验收器。 |
| `tools/jev_posterior_poc.py` | JEV 后验校准 POC v2（K-DATA-20261026-JEVCAL，JEV × yz-substrate P0）。 |
| `tools/jev_prefilter_eval.py` | prefilter 灰度评估（2026-10-30 PREFILTEREVAL，只读 news.db）。 |
| `tools/jev_prefilter_revert.py` | 回退预筛写入的 JEV 行（2026-10-30 BATCH4，K-ORG-20261030-BATCH4）。 |
| `tools/jev_prompt_clause_check.py` | prompt 明示条款一致性检测器（#463 / #466 的第四方判据）。 |
| `tools/jev_prompt_conflict_ab.py` | #465 A/B 验证：prompt「原文方向表述与链条冲突」条款的效果。 |
| `tools/jev_queue_ops.py` | JEV 复核队列运营视图（只读，task-8 / WO-JEV-OPS-20261103）。 |
| `tools/jev_queue_refresh.py` | JEV 复核队列滚动刷新（WO-JEV-OPS-20261103，只读扫描 + 受控入队）。 |
| `tools/jev_r3_probe.py` | HIT-R3-20261107 · 「补标的映射」只读试点探针（不写任何 DB）。 |
| `tools/jev_remote_calibration.py` | 【修正版】JEV 远端复核·校准统计 v3。 |
| `tools/jev_remote_followup.py` | JEV 远端复核·下游可检索化（Q2 + R2 落地，2026-12-10 INTEL0 老田拍板）。 |
| `tools/jev_remote_followup_verify.py` | JEV 远端复核·下游可检索化 独立验收器（Q2 + R2）。 |
| `tools/jev_remote_review_ingest.py` | 远端复核结果通用落库（jev_remote_review_ingest）。 |
| `tools/jev_remote_writeback.py` | JEV 远端复核结果回写器（INTEL0 · A-1 闭环，2026-12-10）。 |
| `tools/jev_remote_writeback_verify.py` | JEV 远端复核回写独立验收器（INTEL0 · A-1 闭环，2026-12-10）。 |
| `tools/jev_review_loop.py` | 低置信 review 闭环（2026-10-30 JEVREVIEWLOOP，只读 news.db / 本地 JSONL）。 |
| `tools/jev_review_min.py` | jev_review_min.py — 军情司复核最小可跑工具（审查侧，只读，不代评级） |
| `tools/jev_review_sla_watchdog.py` | tools/jev_review_sla_watchdog.py —— JEV 人工复核队列 SLA 看门狗（INTEL0-PR-20261211-01 WP1）。 |
| `tools/jev_risk_alert.py` | JEV 风险告警桥（2026-10-30 JEVALERT，只读 news.db + 本地去重状态）。 |
| `tools/jev_roles_daily.py` | jev_roles_daily.py — JEV 三席「日产出物」生成器（K-ORG-20261026-JEVROLE）。 |
| `tools/jev_scope_observe.py` | JEV 公告范围治理「一周影子抽样」观测（RFC-20261107 §8 用例 3/7）。 |
| `tools/jev_secmap_refresh.py` | 刷新证券主数据快照（xtcloud ts_stock_basic 全量），供 companies 判定使用。 |
| `tools/jev_semantic_diff.py` | jev 语义比对工具（2026-12-10，因 #467 存量回填引入）。 |
| `tools/jev_sentinel.py` | JEV 中台漏跑哨兵（O3）——四查 + 飞书告警，rc 语义可挂计划任务。 |
| `tools/jev_signal.py` | JEV 信号分层（conf 弃用后的替代信号层）。 |
| `tools/jev_social_coverage.py` | JEV P2.3 覆盖率表 · 唯一入口（只读 / 离线 / 纯统计） |
| `tools/jev_social_fetch.py` | 股吧 / 雪球散户热度采集器 —— JEV 事件源第三类（2026-11-08） |
| `tools/jev_source_defect_register.py` | 落库三件事（全部只加列/加表，不动主源 jev 内容）： |
| `tools/jev_source_defect_verify.py` | 缺陷登记 + 子类落库 独立验收器（不 import 写库器）。 |
| `tools/jev_title_fact.py` | 标题原文事实判据（#463 / #466 的第四方证据）。 |
| `tools/jev_title_fact_eval.py` | T 判据（标题原文事实判据）评估器（2026-12-11，老田清单第 3 项配套）。 |
| `tools/jev_validator.py` | JEV 三维度三角定位 · 判伪→N日回落 验证器（轻量、离线优先）。 |
| `tools/jev_wp2_council.py` | INTEL0 五角色会议：wrong 63 条回写裁量（A 批准 / B 维持 / C 部分批准）。 |
| `tools/jev_wp2_pilot_consume.py` | WP2 试运行消费（INTEL0-PR-20261211-01，关羽 ACK v1.1 后执行④）。 |
| `tools/jev_xc_blind_replay.py` | xc 549 补第二判据盲读（INTEL0-PR-20261211-01 WP2，老田授权「补第二判据后升格」）。 |
| `tools/jev_xc_legacy_consume.py` | xc 549 + legacy 200 统一消费落库（INTEL0-PR-20261211-01 WP2/WP3，老田授权链）。 |
| `tools/jev_xc_third_vote.py` | xc 53 条第三票（INTEL0-PR-20261211-01，老田「执行 xc 53」授权）。 |
| `tools/kanban_worker_guard.py` | kanban worker 看护：心跳停顿 → 自动 reclaim + 重新派发。 |
| `tools/kb_api/pull_kb.py` | 从 2 号机同步 kb.db 到本机（只读拉取，不写 2 号机） |
| `tools/kb_api/server.py` | 知识库只读查询服务（kb_api）v2 |
| `tools/kb_cards_gen.py` | 批量问答生成知识卡（B 项）。 |
| `tools/kb_corpus/_calib_anchor_gate_20261120.py` | 金融锚点词硬门槛 —— 阈值标定探针（2026-11-20）。 |
| `tools/kb_corpus/_calib_wordlist_20261120.py` | 词表缺口实验：被拦的"人判 pass"里，哪些交易术语根本没被计入锚点。 |
| `tools/kb_corpus/_clean_stock_anchor_20261120.py` | 存量清理：用 v2 硬门槛全量刷一遍已生效单元，产出剥离清单（2026-11-20）。 |
| `tools/kb_corpus/_clean_stock_anchor_v21_20261120.py` | v2.1 词表存量重刷（2026-11-20 批准动作）。 |
| `tools/kb_corpus/_fit_gate_20261120.py` | 用 7,434 条人工判定拟合 v2 锚点门槛（2026-11-20）。 |
| `tools/kb_corpus/_fix_anchor_field_20261121.py` | 补丁：P0 新档的 legacy_unit_id/anchor_status 同步写进 evidence。 |
| `tools/kb_corpus/_probe_fit_20261120.py` | 探针 2：现行单元 → 旧段档 的 (file,line) 桥；以及 7,434 条人工判定的粗拟合。 |
| `tools/kb_corpus/_probe_join_20261120.py` | 探针：7,434 条人工判定能不能 join 到 claim；34,466 条旧段档还剩什么。 |
| `tools/kb_corpus/_probe_legacy_anchor_20261121.py` | P0 只读探针：用 A7 硬闸的 norm() 在现行 19,738 单元里回查断言 quote。 |
| `tools/kb_corpus/_probe_v2_disk_gate_20261120.py` | 定位首刷 v2 的历史口径：词表(当前/disk) × 门槛(统一6/长短分档) 四组合对落盘标签。 |
| `tools/kb_corpus/_probe_v2_disk_words_20261120.py` | 从首刷落盘档留存的 anchor_hits 反推当时词表，定位 v2-disk 复原失败的原因。 |
| `tools/kb_corpus/_scan_round_20261120.py` | 全库抽样扫描：按 10% 目标分批推进，每轮产一张待复核 CSV（2026-11-20）。 |
| `tools/kb_corpus/_verify_p0_20261121.py` | P0 验证：逐条反算锚点、原档不变量、关键数字码点复核。 |
| `tools/kb_corpus/_verify_v21_20261120.py` | v2.1 重刷的硬验证（2026-11-20）。 |
| `tools/kb_corpus/anchor_pattern_evidence_20261121.py` | 把 4 个模式的 sample_quotes 摊平成好判的信息对照表。 |
| `tools/kb_corpus/anchor_pattern_homogeneity_20261121.py` | 628 / 82 模式「判读同质性」全量分析（2026-11-21）。 |
| `tools/kb_corpus/anchor_pattern_review_20261121.py` | ①的减负层：754 条主锚择一按「候选项目组合模式」批量判（2026-11-21）。 |
| `tools/kb_corpus/anchor_primary_review_20261121.py` | 754 条 anchored_ambiguous 主锚人工择一工具（2026-11-21）。 |
| `tools/kb_corpus/answer_eval.py` | W13 答案侧评测（task-171）：hybrid 检索 top5 + qwen3.5:9b 生成，40 题（含 10 不可答）。 |
| `tools/kb_corpus/apply_asset_decisions.py` | 执行治理审批（② manifest 结果记录 + ③ 注册/忽略/暴露决策落册）。 |
| `tools/kb_corpus/apply_candidate_exclusions.py` | P0-1：把指标说明书排除清单下发改到候选池（过滤第二期垃圾候选）。 |
| `tools/kb_corpus/assertion_conflict.py` | 术语级定义冲突检测：找"同一个概念被两套说法定义"的断言对。 |
| `tools/kb_corpus/assertion_conflict_fixture.py` | 冲突判定的受控测试：8 对已知答案，量 14B 到底会不会判。 |
| `tools/kb_corpus/assertion_cross_conflict.py` | 跨源断言冲突检测（模型级）。 |
| `tools/kb_corpus/assertion_extract.py` | 断言抽取器（P0-1）：把重切后的口播段抽成「条件→动作」四要素断言。 |
| `tools/kb_corpus/assertion_graph.py` | 断言图构建器（P0-C）：把 assertion jsonschema 的四要素落到图上，验证新谓词能建、能查。 |
| `tools/kb_corpus/assertion_legacy_anchor_20261121.py` | P0：给 v12_final 的 2,642 条断言补 legacy_unit_id（quote 精确回查）。 |
| `tools/kb_corpus/assertion_precheck.py` | 断言预审器：跨条目检查 + 三级分流，为人工审核做前置过滤。 |
| `tools/kb_corpus/assertion_rule_edges_20261121.py` | P2：REQUIRES / PRODUCES 规则推断版（独立影子图，不碰生产主图）。 |
| `tools/kb_corpus/assertion_target_refine_20261121.py` | P1：断言 target 的标的维度细化（只读文本依据，绝不臆造个股）。 |
| `tools/kb_corpus/assertion_verify.py` | 断言忠实度校验（verification pass）：模型级复核，专治机械规则抓不到的方向性错误。 |
| `tools/kb_corpus/batch_ingest.py` | 批量入库驱动：逐文件子进程隔离（防原生崩溃拖垮整批），可续跑。 |
| `tools/kb_corpus/build_eval_set_120.py` | 构建 120 题评测集（task-184 / W24）：W13 40 + held-out 40 + citation_clean 40。 |
| `tools/kb_corpus/build_full_index.py` | 扩索引 · 将 P4-lite 从 pilot100 扩到 core_quant 过滤后的全量视频。 |
| `tools/kb_corpus/build_pure_factor_cards_10.8.0.4.py` | 固化纯化+可计算因子档，供方案与后续回测消费。只读中间档，输出两个最终档。 |
| `tools/kb_corpus/build_rag_index.py` | 接入 AI/111111 RAG：从语料生成 markdown 文档 → KnowledgeBase 建索引 → 验证问答。 |
| `tools/kb_corpus/card_from_units.py` | 知识单元草稿 → 学习卡候选（S5 自动化，task-130）。 |
| `tools/kb_corpus/card_llm_extract.py` | LLM 提炼试点：对重提炼后仍被驳回的候选，用本地 qwen3.5:9b 重新抽取 concept/answer。 |
| `tools/kb_corpus/card_merge.py` | 学习卡合并工具（默认 dry-run；--apply 需人工审核勾选后使用）。 |
| `tools/kb_corpus/card_precheck.py` | 学习卡机器预审建议（60 候选 → pass/revise/reject + 理由 + 置信），**仅辅助、不 apply**。 |
| `tools/kb_corpus/card_precheck_generic.py` | 视频号 291 候选统一预审 → proposals + Top 抽审清单（复用 laomu 预审规则）。 |
| `tools/kb_corpus/card_precheck_laomu.py` | 老木候选卡预审 + 生成 card_merge 兼容 proposals（清洁 Markdown 噪声/去重/质量门）。 |
| `tools/kb_corpus/card_precheck_v3.py` | 第二轮 40 候选机器预审（wave27 CU）：复用 card_precheck 规则，补齐审核页第二轮预填。 |
| `tools/kb_corpus/card_proposal.py` | 建议学习卡审核稿生成器（wave10 缺口建议 → pending_review 学习卡）。 |
| `tools/kb_corpus/card_proposal_v2.py` | 零卡主题概念卡候选（wave10 AB 的 14 个 0 卡主题 → pending_review 概念卡）。 |
| `tools/kb_corpus/card_proposal_v3.py` | 学习卡第二轮扩卡（wave25 CO）：70 张卡覆盖缺口 → 30-40 候选卡。 |
| `tools/kb_corpus/card_proposal_v4.py` | 学习卡第三轮扩卡候选（task-126）：124 卡 21 主题深度分析 → <3 卡主题缺口 → 20-30 候选。 |
| `tools/kb_corpus/card_quality_audit.py` | 105 张学习卡质量复核（只读审计，**不修改学习卡**）。 |
| `tools/kb_corpus/card_reextract.py` | 候选重提炼：从知识单元抽取「术语短语概念」，过滤元数据/口语，生成 candidates v2。 |
| `tools/kb_corpus/card_review.py` | 学习卡审核工作流（60 候选 → 统一清单 → decisions → 合并预览/落盘）。 |
| `tools/kb_corpus/card_review_merge.py` | 合并抽审清单：把「规则抽取」与「LLM 重抽」两路的候选合成一张给人看的清单。 |
| `tools/kb_corpus/card_review_top.py` | Top 候选终审（Lead 代审）：规则终审 → 生成 reviewed proposals + 决策清单。 |
| `tools/kb_corpus/card_revision.py` | 学习卡 revise 24 张修订建议稿（**仅建议，不改 checklist/学习卡**）。 |
| `tools/kb_corpus/card_revision_apply.py` | 学习卡修订落地（wave24 CL）：把 wave23 CJ 的 merge_fix 14 / drop 10 执行到学习卡。 |
| `tools/kb_corpus/card_revision_round2.py` | 第二轮 45 张 revise 修订建议稿（**仅建议，不执行、不改学习卡/清单**）。 |
| `tools/kb_corpus/citation_retry_scale.py` | citation_retry 扩样 A/B（30 条，决定是否把 citation_retry 切为默认）。 |
| `tools/kb_corpus/citation_verifier.py` | 引用校验器（task-184 / W24）：离线校验答案中 [n] 引用是否被上下文支撑。 |
| `tools/kb_corpus/concept_dedup.py` | 同 concept 重复知识单元审计（只审计不改数据）。 |
| `tools/kb_corpus/concept_merge_cloud.py` | 概念语义归并（云端版）：DeepSeek 判定候选概念对是否同一概念，合并后重算多源数。 |
| `tools/kb_corpus/concept_merge_llm.py` | 长尾概念 LLM 语义归并 v1.0（W1-2c，2026-11-03）。 |
| `tools/kb_corpus/concept_synonyms.py` | 概念命名统一 / 同义归并 v1.0（W1-2，2026-11-03）。 |
| `tools/kb_corpus/daily_briefing.py` | 每日研报简报生成器：从研报知识库取最新内容，生成简报 md + JSON（供飞书/门户推送）。 |
| `tools/kb_corpus/daily_kb.py` | 知识库每日自动化编排器（daily_kb）：按序刷新学习卡/研报面板/入库状态（可选问答检索冒烟）。 |
| `tools/kb_corpus/data_governance_overview.py` | 数据治理情况总览：知识治理 + 数据仓治理 + 机制 + 未闭环问题。 |
| `tools/kb_corpus/dataset_requirements.py` | 训练/策略所需数据集需求清单（60 项）与状态判定。 |
| `tools/kb_corpus/distill_remaining.py` | 剩余研报知识单元蒸馏（跳过已蒸馏），后台批跑；失败记录不中断。 |
| `tools/kb_corpus/eval_audit.py` | 检索评测两阶段偏差审计（wave11 支线 AF）：wave9（41 查询）vs wave10（89 查询）。 |
| `tools/kb_corpus/eval_registry.py` | 检索评测集资产化管理（wave14 支线 AP）：把冻结评测集导出为带版本 + sha256 的标准资产。 |
| `tools/kb_corpus/eval_report_header.py` | 评测报告头工具：统一从「冻结评测集资产」生成报告头部（set_id/content_hash/annotation_policy）。 |
| `tools/kb_corpus/eval_search_v2_ext.py` | 检索 v2 评测扩展（wave9 支线 X）：40 条人工标注查询，v1 vs v2 统计性对比。 |
| `tools/kb_corpus/eval_search_v2_ext2.py` | 检索 v2 评测第二阶段（wave10 支线 AA）：**89 条查询 + 分级标注 + NDCG@5 + bootstrap CI**。 |
| `tools/kb_corpus/eval_set_v3.py` | 评测集 v3（wave19 支线 BG）：补齐 merged-concept 查询 + 合并复评。 |
| `tools/kb_corpus/eval_v3_baseline.py` | 评测基线 v3 全量回归（wave21 支线 CF）：当前默认 search_v2（soft + synonym 0.6）vs v1。 |
| `tools/kb_corpus/export.py` | P1 · 语料规范化导出：video_channel_map / videos / comments。 |
| `tools/kb_corpus/export_conclusions.py` | 学习结论静态导出（W3-3 / task-151）：conclusions lib → portal/static/learning_conclusions.json。 |
| `tools/kb_corpus/export_governed_data.py` | 导出已治理数据包 v3（2026-11-04，多源口径=canonical 29）：知识单元(全量/有效) / 学习卡 / Top100 结论 / |
| `tools/kb_corpus/extract_factor_cards_v6_10.8.0.4.py` | 从 v6 训练卡里提取可计算因子候选（方法/规则类，命中三类主题）。 |
| `tools/kb_corpus/extract_factor_methods_10.8.0.4.py` | 从 teacher_pool_1500 提取 K线量能/择时择势/建仓管理 方法候选。 |
| `tools/kb_corpus/factor_export_contract_v2.py` | factor_export contract v2 · 导出期闸门（老田 2026-12-08 批）。 |
| `tools/kb_corpus/factor_export_unified_20261121.py` | 因子统一出口规范化（2026-11-21 老田裁定） |
| `tools/kb_corpus/factor_handoff_20261121.py` | 因子统一出口 → 下游承接 交接清单（2026-11-21 老田裁定） |
| `tools/kb_corpus/gen_tier2_review_html.py` | gen_tier2_review_html.py — 生成「全部文案 20261108」tier2 抽检人审清单 HTML。 |
| `tools/kb_corpus/gen_tier3_T1_dump.py` | tier3 T 类第一轮 dump 生成器（3,000 条，博主轮转取样，2026-11-08） |
| `tools/kb_corpus/golden_spotcheck.py` | 知识单元 golden 抽检：schema / 页码 / 章节 / 证据接地率。 |
| `tools/kb_corpus/gov_status.py` | 语料库治理状态 → 门户静态 JSON（零重启方案，2026-10-30）。 |
| `tools/kb_corpus/governance_action_packages.py` | 生成三项治理「审批即可执行」包：DATA2 外部抓取 / DATA3 manifest 补键 / DATA4 注册暴露。 |
| `tools/kb_corpus/governance_drift_alert.py` | W0-4 治理漂移告警：读最新知识治理报告 + 基线，按阈值判定漂移并告警。 |
| `tools/kb_corpus/governance_today_audit.py` | 今日入库文件治理情况审计（2026-11-03 视频号 8+3 文件）。 |
| `tools/kb_corpus/guard_threshold_ab.py` | guard 阈值 0.6 vs 0.7 扩样 A/B：同一批 multi 答案离线重算两种阈值的 guard 结果。 |
| `tools/kb_corpus/guard_threshold_study.py` | guard 阈值敏感性研究：inference_ratio 阈值 × 最小被引单元数 的通过率/质量权衡。 |
| `tools/kb_corpus/ingest_revive_probe_20261121.py` | ③新任务探针：975 条 unanchored 断言「重新 ingest 老项目」可行性（只读，不写生产库）。 |
| `tools/kb_corpus/kb_daily_push.py` | 知识库每日推送准备（飞书交互卡片 payload，dry-run，不发送、不联网）。 |
| `tools/kb_corpus/kb_ingest_status.py` | PDF 知识入库状态 → 门户静态 JSON（零重启方案）。 |
| `tools/kb_corpus/kb_qa.py` | 研报知识库 RAG 问答（检索融合 + 本地 LLM 生成 + 引用/置信说明）。 |
| `tools/kb_corpus/kb_qa_bank.py` | 问答候选问题库：从知识单元批量生成 20–40 条候选问题（默认不调 LLM）。 |
| `tools/kb_corpus/kb_qa_bank_v2.py` | 问答问题模板 v2：7 类模板生成 40–60 条候选问题 + retrieval-only 自检 + 可答率验证。 |
| `tools/kb_corpus/kb_qa_bank_v3.py` | 问答问题库 v3：claim 覆盖度过滤 + 可答率扩验（12 条）+ 与 v2 对比。 |
| `tools/kb_corpus/kb_qa_eval.py` | 问答答案质量评估（wave16 支线 AU）：引用校验 + 支撑度分级 + 幻觉启发式（不调 LLM）。 |
| `tools/kb_corpus/kb_qa_eval_v2.py` | 问答答案质量评估 v2（wave17 支线 AX）：schema v2 + 幻觉规则调优（不调 LLM）。 |
| `tools/kb_corpus/kb_qa_expand.py` | 问答样本扩量：32 问题库 → 10–15 条新样本（逐条 kb_qa.ask，串行+降级），合并原 5 条成 15–20 条。 |
| `tools/kb_corpus/kb_qa_guard.py` | multi 答案质量守卫（P0）：引用可解析硬门 + 推断比例限制 + 被引单元集中度。 |
| `tools/kb_corpus/kb_qa_multi.py` | 多单元聚合回答 MVP：检索 top-k 单元 → 聚类 → 多单元聚合 prompt（允许综合推断）→ 与 v3 单单元对比。 |
| `tools/kb_corpus/kb_qa_multi_ab.py` | 多单元聚合扩样 A/B（single vs multi）：决定 multi 是否设为默认问答模式。 |
| `tools/kb_corpus/kb_qa_multi_ab50.py` | multi 扩样 50 条复跑：v3 全 50 题 single vs multi，复用已有 single/multi 基线。 |
| `tools/kb_corpus/kb_qa_multi_eval.py` | multi 答案质量评估（wave18 支线 BB）：single vs multi 的引用/支撑/幻觉对比（不调 LLM）。 |
| `tools/kb_corpus/kb_qa_prompt_v2.py` | multi 答案质量提升：prompt v2 A/B（独立实验，不改变现有 kb_qa/kb_qa_multi 行为）。 |
| `tools/kb_corpus/kb_qa_prompt_v3.py` | prompt v3 调优 A/B：先「事实摘录」后「推断（≤2 条且引用线索）」+ few-shot 示例。 |
| `tools/kb_corpus/kb_qa_prompt_v3_35b.py` | 35b 模型 prompt v3 A/B：验证「模型能力是否 v3 失败瓶颈」。 |
| `tools/kb_corpus/kb_qa_prompt_v4.py` | prompt v4 + guard 分段解析（segment）A/B：治「事实行未标【事实】」根因。 |
| `tools/kb_corpus/kb_qa_prompt_v4_scale.py` | prompt v4 扩样验证（30-40 条 A/B）：决定是否把 v4+segment 切为默认。 |
| `tools/kb_corpus/kb_qa_rank.py` | 问答检索 @1 排序优化：对 kb_qa 检索 top-k 做后处理重排（不改 kb_qa.py、不调 LLM）。 |
| `tools/kb_corpus/kb_qa_samples_refresh.py` | 门户问答样例刷新到 v4 默认（task-112）。 |
| `tools/kb_corpus/kb_qa_schema_v2.py` | 问答样本 schema v2（wave17 支线 AX）：字段定义、从 v1 样本推断迁移、备份与校验。 |
| `tools/kb_corpus/kb_qa_selfcheck.py` | 问答问题库 retrieval-only 自检：命中率@1/@5、无命中与缺口归因、按主题覆盖统计。 |
| `tools/kb_corpus/kb_qa_v4_default_recheck.py` | v4 默认复评（灰度稳定性）：用当前 CLI 默认（prompt v4 + guard segment）实跑 20 条复评。 |
| `tools/kb_corpus/kb_read_api.py` | 知识库只读接口 · 参考实现（CLI/JSON，供 Agent 消费）。 |
| `tools/kb_corpus/kb_reports_gov.py` | 研报知识库治理状态 → 门户静态 JSON（零重启）。 |
| `tools/kb_corpus/kb_reports_search.py` | 研报知识单元检索（Agent 工具，只读）：知识单元 + RAG 记录双通道。 |
| `tools/kb_corpus/kb_rerank_diag.py` | 诊断：为什么 rerank 在 lite 线上语料上反而掉点（2026-12-07）。 |
| `tools/kb_corpus/kb_rerank_diag2.py` | 诊断续：候选池天花板效应（2026-12-07）。 |
| `tools/kb_corpus/kb_rerank_leak_check.py` | 决定性实验：评测口径的 query 泄题检验（2026-12-07）。 |
| `tools/kb_corpus/kb_rerank_lite_eval.py` | 线上语料（lite 索引）上的 Recall@5 对照：混合召回 vs 混合+rerank。 |
| `tools/kb_corpus/kb_rerank_saturation_cmp.py` | 决定性对照：用已有 full 评测报告检验「基线饱和度」假设（2026-12-07）。 |
| `tools/kb_corpus/kb_rerank_service.py` | 线上检索的 rerank 灰度服务（Phase 6）。 |
| `tools/kb_corpus/kb_rerank_shadow_batch.py` | 影子采样批跑：产出线上口径的「原排序 vs rerank 排序」对照样本。 |
| `tools/kb_corpus/kb_units_snapshot.py` | 知识单元全量快照 v1.3：书籍/研报/策略经典 三源 → portal/static/kb_units_all.json。 |
| `tools/kb_corpus/knowledge_dedupe.py` | 知识单元重复 cohort 合并（W0-2 / task-138）。 |
| `tools/kb_corpus/knowledge_governance.py` | 知识治理 v1：去重 / 辨真伪（溯源+多源一致性+冲突）/ 信号偏移 / 有效结论输出。 |
| `tools/kb_corpus/knowledge_governance_all.py` | DEPRECATED：薄封装，转发到 knowledge_governance.py --all（保持 PS1/旧调用兼容）。 |
| `tools/kb_corpus/knowledge_multisource.py` | 知识多源交叉验证与置信分级 v1.0（W1-1，2026-11-03）。 |
| `tools/kb_corpus/learning_analysis.py` | 学习卡质量与主题覆盖分析（缺口清单）生成器。 |
| `tools/kb_corpus/learning_capability_map.py` | 学习能力图谱：数据可用性结论 / 知识输出能力 / 战法策略 / 数据仓组合 / 因子补齐 / 军团调用。 |
| `tools/kb_corpus/learning_capability_notify.py` | 学习能力图谱通知：把能力/战法/因子/军团调用摘要推送给相关军团（默认 dry-run）。 |
| `tools/kb_corpus/learning_card_push.py` | 学习卡每日推送（默认 dry-run，--send 走既有飞书通道）。 |
| `tools/kb_corpus/learning_cards.py` | 知识单元 → 人类学习卡（Q/A + 出处页码）。 |
| `tools/kb_corpus/learning_conclusions_lib.py` | W1-4 有效结论库 v1（learning_conclusions_lib）。 |
| `tools/kb_corpus/learning_curation.py` | 学习流水线后置治理：去重 + 指标说明书排除（供每日 pipeline 任务调用）。 |
| `tools/kb_corpus/learning_dashboard_build.py` | 学习项目看板数据聚合器：registry + learning_* 报告 + 知识库统计 → 静态看板 JSON。 |
| `tools/kb_corpus/learning_digest.py` | 学习卡/简报/策略结论 → 门户每日学习摘要（learning digest）生成器。 |
| `tools/kb_corpus/learning_gate.py` | 学习数据后流程门禁（v2）：阶段门 + 发布门（阻断式）。 |
| `tools/kb_corpus/learning_health.py` | 学习项目日增流水线健康检查（红绿灯）。 |
| `tools/kb_corpus/learning_intake.py` | 学习项目入库工具（原文件/Word/PDF/文本）——只写学习命名空间，绝不触碰数据仓。 |
| `tools/kb_corpus/learning_intake_watch.py` | 学习项目入库监听（SOP S0/S1 自动化脚手架）。 |
| `tools/kb_corpus/learning_ops.py` | 学习流水线运维：pipeline（S2-S5 草稿）/ governance（审计）/ standardize（规范）。 |
| `tools/kb_corpus/learning_release.py` | 统一发布器 learning_release（发布门强制 · task-132）。 |
| `tools/kb_corpus/learning_schema_migrate.py` | 学习数据 v1→v2 契约迁移：回填 schema_version + 生成 canonical decisions + 迁移报告（只做必要写回，先备份）。 |
| `tools/kb_corpus/learning_status_flow.py` | learning_status_flow.py — 学习单元状态机（jsonl 真源层）。 |
| `tools/kb_corpus/lineage_write.py` | 语料库血缘写入 quant-pg lineage（job_run + lineage_edge），幂等。 |
| `tools/kb_corpus/llm_rerank_eval.py` | Phase 4 增强验证：LLM rerank（无模型下载）对 Recall@5 的增益（抽样 12 条）。 |
| `tools/kb_corpus/llm_router.py` | LLM 三级降级路由器 + 调用成本监控（task-183）。 |
| `tools/kb_corpus/merge_full_index.py` | 合并扩索引 shards → packed_full（门户/验证可用）。 |
| `tools/kb_corpus/merge_sim.py` | concept 合并影响模拟（只在内存/临时副本合并，绝不写真实数据）。 |
| `tools/kb_corpus/merge_sim_89.py` | 合并模拟扩展：冻结 89 查询评测集（graded）上的 concept 合并影响（内存，不改真实数据）。 |
| `tools/kb_corpus/migrate_unit_id.py` | 把 KB 知识单元的顺序型 unit_id 迁移为内容派生的稳定 ID。 |
| `tools/kb_corpus/morning_brief_push.py` | 零界知识早报：学习卡(5张) + H18 预告修订观察(前8条) 合并为一条早报（默认 dry-run）。 |
| `tools/kb_corpus/multi_pair_eval.py` | v4d vs Ollama multi 配对评测（生产检索 + 同材料生成）。 |
| `tools/kb_corpus/multi_source_canonical.py` | 多源概念唯一口径（canonical v1，2026-11-04 冻结）。 |
| `tools/kb_corpus/onnx_rerank_eval.py` | bge-reranker-base（ONNX）cross-encoder 重排评测（golden 50）。 |
| `tools/kb_corpus/p2_clean.py` | P2 · 评论清洗：去重（精确+近重复）、PII 脱敏、噪声过滤。 |
| `tools/kb_corpus/p3_distill.py` | P3b · 字幕 → 知识单元蒸馏（本地 qwen3.5，think=false）。 |
| `tools/kb_corpus/p3_fetch_subs.py` | P3a · 试点视频字幕抓取（yt-dlp，网络可用时执行）。 |
| `tools/kb_corpus/p3_probe.py` | Phase 3 网络探测：YouTube 可达则自动跑试点转写+蒸馏。 |
| `tools/kb_corpus/p3_select.py` | P3a · 试点选题（内容相关性过滤版）。 |
| `tools/kb_corpus/pack_index.py` | 把 rag_index_corpus.json 打包成门户 handler 可直接加载的二进制（无 numpy 依赖）。 |
| `tools/kb_corpus/pdf_ingest.py` | PDF 知识入库 · 标准能力 CLI（2026-10-31，工单 WO-PDF-INGEST-20261031）。 |
| `tools/kb_corpus/pdf_layout.py` | MinerU-lite · 布局感知 PDF 解析（PyMuPDF，无需 torch/新依赖）。 |
| `tools/kb_corpus/pdf_ocr.py` | OCR 扫描版 PDF（C:/项目/PDF）：PyMuPDF 渲染 + RapidOCR(ONNX)。 |
| `tools/kb_corpus/phase0_manifest.py` | Phase 0 · corpus_manifest.json + 交付报告对账（P0 交付物补齐）。 |
| `tools/kb_corpus/phase1_dq.py` | Phase 1 · 数据质量检查（DQ）+ Phase 2 · MinHash 近似去重抽样。 |
| `tools/kb_corpus/phase5_faithfulness_v2.py` | 修正 faithfulness 判分（三档：1/0.5/0），重测 15 条 golden，与 phase5_ragas_lite 合并。 |
| `tools/kb_corpus/phase5_full_eval.py` | Phase 5 · Golden 扩到 50 + 生成式引用正确率抽检。 |
| `tools/kb_corpus/phase5_ragas_lite.py` | Phase 5 · RAGAS 风格评测（免安装：本地 qwen3.5 作 judge）。 |
| `tools/kb_corpus/pipeline_check.py` | 知识全链路检查器：按标准 yaml 校验「入库产物」是否达标，并输出下一步 SOP 清单。 |
| `tools/kb_corpus/qa_acceptance.py` | 问答链路端到端验收（CLI / HTTP 预接线 / 门户）：三段验收 + 上线结论。 |
| `tools/kb_corpus/qa_channel_capacity.py` | 通道容量/限流语义复核（task-122）：mock 慢 LLM，真实 LLM 0 次。 |
| `tools/kb_corpus/qa_channel_limit.py` | single/multi 通道限流复核（task-119）：6/分窗口 vs 真实 LLM 延迟。 |
| `tools/kb_corpus/qa_http_live_acceptance.py` | 8091 问答 HTTP 端到端上线验收（真实 HTTP，不再进程内 mock）。 |
| `tools/kb_corpus/qa_http_loadtest.py` | 8091 问答 HTTP 限流/并发/长稳压测（retrieval 为主，控制 LLM 成本）。 |
| `tools/kb_corpus/qa_http_recheck.py` | 8091 问答验收复跑（限流 300/分 + 检索缓存优化后，2026-11-02）。 |
| `tools/kb_corpus/qa_live_quality_review.py` | 8091 线上 multi 质量抽检（真实 HTTP，非离线）：3 条 + 人工可审清单。 |
| `tools/kb_corpus/qa_quality_daily.py` | 问答质量每日抽检 + 漂移告警（真实 HTTP multi 1-2 条/日，低成本）。 |
| `tools/kb_corpus/rag_answer_gen.py` | W16 RAG 生成侧优化 A/B/C 对比（task-176）：不改模型，只改生成策略。 |
| `tools/kb_corpus/rag_baseline_eval.py` | W6 RAG 基线评测（task-164）：本地 bge-m3 检索 + qwen3.5:9b 生成，50 题。 |
| `tools/kb_corpus/rag_eval.py` | Phase 4 · 混合检索（向量 + BM25 融合 + 可选 LLM rerank）+ Phase 5 · Golden 评测。 |
| `tools/kb_corpus/rag_eval_rerank.py` | Phase 4/5 · 混合检索 + 交叉编码器精排（rerank）三阶段对照评测。 |
| `tools/kb_corpus/rag_heldout_eval.py` | W12 · RAG 真实 held-out 复评（task-170）：105 条真实题集 → 50 题纯向量基线。 |
| `tools/kb_corpus/rag_hybrid_eval.py` | W10 RAG 混合检索评测（task-168）：BM25 + bge-m3 向量 + RRF 融合（k=60）。 |
| `tools/kb_corpus/rag_lite.py` | P4-lite · 语料本地检索问答（标题+描述+评论，bge-m3 + qwen3.5）。 |
| `tools/kb_corpus/rag_lite_online_eval.py` | rag_lite prompt 线上 40 题回归（2026-11-09）。 |
| `tools/kb_corpus/rag_rerank_eval.py` | 检索重排实验（W25，task-185）：复用已有 hybrid 候选，规则重排并对比 baseline。 |
| `tools/kb_corpus/rebuild_unit_blogger_map.py` | rebuild_unit_blogger_map.py — 为「全部文案」批次的 units 重建博主归属映射。 |
| `tools/kb_corpus/review_backfill_20261120.py` | 人工判定回填工具（2026-11-20）：把两批待判清单做成可填、可校验、可合并。 |
| `tools/kb_corpus/review_second_batch.py` | P0-2：第二期 46 有效候选人工终审（17 预审通过经抽检判定为工具推广/碎片，不发布）。 |
| `tools/kb_corpus/review_sheet.py` | 知识单元人工复核表生成器：随机抽样 N 条，附原页文本摘录，供人工对照。 |
| `tools/kb_corpus/revive_ingest_stage_20261121.py` | ③第一步：975 条退役断言「重新 ingest」stage 试切（2026-11-21）。 |
| `tools/kb_corpus/rewrite_batch12.py` | 改写批1（hype 去夸大）+ 批2（time_sensitive 时效标注），2026-11-08 |
| `tools/kb_corpus/rules_judge.py` | tier3 规则化人审判定引擎（从 tier2 580 条显式判定沉淀，2026-11-08） |
| `tools/kb_corpus/safe_json.py` | 静态产物 JSON 安全写入工具（中风险批次 · wave28 CX）。 |
| `tools/kb_corpus/search_v2.py` | 研报/知识单元检索 v2：多字段加权 + 同义词扩展 + 短语/AND/OR + 分组 + 小评测。 |
| `tools/kb_corpus/search_v2b.py` | 检索 v2b：软 AND + 同义词低权重实验（修复 wave10 的 AND 类回退）。 |
| `tools/kb_corpus/shipinhao_batch_normalize.py` | 视频号「新增账号批次汇总」→ 知识库 canonical 源件文本（规范化 + 同音字纠正）。 |
| `tools/kb_corpus/shipinhao_cards_routine.py` | 视频号学习卡·常态化流水线（候选重提炼 → 统一预审 → 回写预审状态 → Top 抽审清单 → 指标）。 |
| `tools/kb_corpus/shipinhao_methodology.py` | 视频号 8 博主：方法论卡片 + 主题摘要/对比报告（基于清洗文本/知识单元/候选卡）。 |
| `tools/kb_corpus/signoff_multi_source_30.py` | 多源 30 签核：canonical v1.0(29) → v1.1(30，布林线)，并同步 final/KPI。 |
| `tools/kb_corpus/split_source.py` | split_source.py — 把"拼接式"学习源大 md 按视频切成一视频一文件。 |
| `tools/kb_corpus/static_writer_audit.py` | 静态产物写入脚本审计（wave26 支线 CR）：防「并发会话覆盖门户静态 JSON」事故再发。 |
| `tools/kb_corpus/to_parquet.py` | P1b · JSONL → Parquet（videos / comments / map）。 |
| `tools/kb_corpus/tool_intel_extract.py` | 第二期工具情报库结构化（task-158 / P1）：3 份 clean 文本 + 二期 units → 工具情报 JSON/MD/CSV。 |
| `tools/kb_corpus/training_data_matrix.py` | 训练真实数据标准化表格：生成 xlsx（多 sheet）+ CSV，并可 --verify 复核实际数据。 |
| `tools/kb_corpus/unit_classify.py` | unit 内容分型（M/T/U）入库打标工具 —— 规则带版本号，默认 dry-run。 |
| `tools/kb_corpus/unit_overrides.py` | 人工分型覆盖表（schema ``unit_class_override.v2``）：读取与匹配的唯一真相源。 |
| `tools/kb_corpus/unit_pit_index.py` | 补齐 _unit_id_map：从源 md 反解每个存量单元的时点（video_key → pit）。 |
| `tools/kb_corpus/units_v2.py` | units_v2 —— 学习源件「按段切分」版知识单元生成器（自包含、默认 dry-run）。 |
| `tools/kb_corpus/validate_full.py` | 全量 packed 索引检索验证（bge-m3 + 余弦 top5 + 可选 qwen 生成）。 |
| `tools/kb_corpus/verify.py` | P0 · YouTube 量化语料交付包完整性核验。 |
| `tools/kb_corpus/weekly_eval_regression.py` | 每周评测回归（task-125）：v3 冻结基线漂移监控（不调 LLM）。 |
| `tools/kb_corpus/yt_commons_match.py` | 可行性验证：YouTube-Commons（PleIAs，HF 镜像）与本语料 video_id 交叉匹配。 |
| `tools/kb_corpus/yt_commons_scan.py` | YouTube-Commons 多 shard 命中率抽样（判断 Phase3 解阻可行性）。 |
| `tools/kb_query.py` | YouTube 知识库检索（RAG）。 |
| `tools/kernel_guard.py` | 内核守卫（P1 MVP）：内核契约文件改动必须带 ADR 号。 |
| `tools/kg_rel_backfill_batch.py` | C4 配套：大边型 valid_from 批量化回填（IN TRANSACTIONS，防单事务 OOM）。 |
| `tools/killsvc_guard.py` | Hermes8787-KillSvc Gate 0 前置逻辑层（R7，纯逻辑，零注册零执行零杀进程）。 |
| `tools/knowledge_distill.py` | 知识提炼器（LCS-2 知识环）：让 AI 越来越聪明的飞轮 |
| `tools/l1_acceptance.py` | L1 单栈验收（ADR-016）v1。 |
| `tools/l2_window_precheck.py` | 11-05 L2 窗口只读预检器 v1（task-14 / WO-L2-PRECHECK-20261104）。 |
| `tools/lcs1_h1b_harness.py` | LCS-1 H1b 回测骨架（预注册 v1，2026-11-01；**不跑真实回测**）。 |
| `tools/legacy_scan.py` | 历史代码引用链扫描（P0-2，2026-10-30）：为 legacy_registry 提供证据。 |
| `tools/legion_debate.py` | 军团分析 AI · LCS-1 全链固化版（K-ORG-120/LCS-1 判例产物） |
| `tools/legion_heartbeat_bridge.py` | 军团心跳桥接器（K-ORG-190 拍板⑤ 立项产物）。 |
| `tools/legion_meeting.py` | 军团晨会引擎 + 知识提炼器（LCS-2 四制一环） |
| `tools/legion_meeting_room.py` | 议事厅（G2）：多轮会议消息 + 版本化白板的持久化。 |
| `tools/legion_probe.py` | 军团 API 只读探针（直连 8096；不经 nginx /legion-api）。 |
| `tools/legion_pulse.py` | 军团心跳模块（K-ORG-121 L1 · observe 账本补账） |
| `tools/legion_readiness.py` | 曹操军团实战就绪审计（只读，2026-10-29 WO-LEGION-READY）。 |
| `tools/legion_scheduler.py` | 军团排程调度器（K-ORG-122）：事先调度的机器化 |
| `tools/legion_tri_party_meeting.py` | 三方会议阶段一：结构化会议、双观点、分歧与人工确认。 |
| `tools/legion_worker.py` | 数字军团 Agent Worker（K-ORG-123）。 |
| `tools/litellm_route.py` | LiteLLM 路由最小接入：Key 池 → Router（多 Key/多 provider/fallback/成本）。 |
| `tools/llm_ledger.py` | LLM 调用台账（LLM Call Ledger）—— token / 延迟 / 成本的可查询事实源。 |
| `tools/llm_remote.py` | llm_remote.py — 三后端推理路由（2026-11-24 建立）。 |
| `tools/llm_telemetry.py` | LLM 埋点门面（调用侧只用这一个入口）。 |
| `tools/llm_v100.py` | llm_v100.py — V100 服务器（10.8.0.5）Ollama 推理通道（2026-11-24 建立）。 |
| `tools/local_bridge.py` | 本地桥（stdio JSON-RPC v1）：桌面 Agent/本地进程调用本地库工具。 |
| `tools/local_consent.py` | 本地授权同意书（按用户、可过期、可撤销；不存原文）。 |
| `tools/local_library.py` | 本地个人库读取/本地总结适配器（云边协同 v1）。 |
| `tools/log_rotate.py` | 日志轮转工具 v0（只读演示默认，--apply 才动手；不删除，仅归档+截断）。 |
| `tools/m1_evidence_pack.py` | M1 信任链证据包聚合器（M1 evidence pack，只读一条命令）。 |
| `tools/m4_signoff_status.py` | M4 签收状态只读看板（工具，2026-10-31 WO-M4-SIGNOFF-STATUS-20261031）。 |
| `tools/mailbox_digest.py` | tools/mailbox_digest.py —— 军团邮箱每日催办 digest（AGENT-MAILBOX v1 配套）。 |
| `tools/mark_prod_artifacts.py` | 每日自动产物：批量打/撤 `skip-worktree` 标记（R12 T-F A 类配套）。 |
| `tools/mcp_registry.py` | 私有 MCP Registry v1 只读校验/清单。 |
| `tools/mcp_ro_filesystem.py` | MCP 只读文件 server：list_dir / read_file / stat（根目录白名单，防路径穿越）。 |
| `tools/mcp_ro_git.py` | MCP 只读 git server：status / log / diff（固定参数，无 shell，仓库白名单）。 |
| `tools/mcp_ro_zhaoyun.py` | 赵云 MCP 只读工具 server（stdlib，复用 zhuge_mcp_server 的只读数据函数）。 |
| `tools/mcp_security_check.py` | MCP 白名单安全自查（只读）：对齐 MCP Security Best Practices + ADR/安全策略。 |
| `tools/meeting_to_dispatch.py` | 会议决议 → D 单 → 批准 → 建单（meeting_to_dispatch.py） |
| `tools/memory_rag.py` | memory-rag 最小版：本地 hash-vector 索引 + 判例/文档召回（无外部 Key）。 |
| `tools/merge_gated.py` | 合并入口（兼容层）——质量闸已内联 `devtask.py merge`（P0#1 收尾，2026-10-29 P37）。 |
| `tools/merge_lock.py` | 跨进程 merge 串行锁（默认安全：同刻只允许一个 merge_gated/devtask merge）。 |
| `tools/merge_parquet.py` | merge_parquet.py — 分片 parquet 的目录级合并（统一 schema + 流式写入）。 |
| `tools/merge_preflight.py` | 合并前预检（pre-merge-commit 钩子用，2026-10-28 · P13）。 |
| `tools/merge_train.py` | merge train 门（W1/UF-09，ADR-015/ADGS v1.1 §9.8）——独立工具，纯 stdlib、无副作用。 |
| `tools/merge_window_run.py` | Merge 窗口批处理（2026-11-16 WO-MERGE-WINDOW）。 |
| `tools/metadata_daily.py` | 元数据日报（P0-1，2026-10-30）：一致性/新鲜度/备份覆盖 → 每日一条事件。 |
| `tools/method_replay.py` | 交易手法 paper 历史回放（WO-METHODS）。只读 K 线，不写 paper 账本。 |
| `tools/mission.py` | Mission MVP CLI：文档→plan；dry-run 派工；列表。 |
| `tools/mission_evolve.py` | Mission 阶段3 CLI：采集/汇总/进化建议/候选/签字入库。 |
| `tools/mission_worker.py` | Mission Worker CLI：自动接单低风险任务 → 在 worktree 写文件 → 语法检查 → commit。 |
| `tools/model_route.py` | — |
| `tools/morning_brief.py` | tools/morning_brief.py —— 晨会三件套生成器 v0（K-ORG-056） |
| `tools/mutual_review_advice.py` | P2 异族互镜第 1 轮：本地 Qwen（非 DeepSeek 模型族）逐条复核最近 5 条 AI 治理建议。 |
| `tools/news_origin_backfill.py` | 新闻传播关系回填：原创 / 首发 / 转发 / 采集重复 / 周期重播。 |
| `tools/night_batch.py` | night_batch.py — 夜间长跑批处理循环器（本地模型两条积压队列）。 |
| `tools/night_test_baseline.py` | 夜跑测试基线：分套件跑 pytest，保存基线 JSON；--check 对比上一次，新增失败即 rc=1。 |
| `tools/notify_devops.py` | 开发指挥台 · 飞书卡型（K-STOCK-114 M2）——离屏遥控三卡。 |
| `tools/notify_hub.py` | notify_hub —— 健康检查家族统一红告警出口（S3，2026-11-08）。 |
| `tools/ocr_gate_eval.py` | OCR 门噪声评估采样器（P2-3，2026-10-30）。 |
| `tools/offsite_backfill_chain.py` | offsite_backfill_chain.py — 按优先级串行补传多个备份代。 |
| `tools/offsite_chain_followup.py` | offsite_chain_followup.py — 看门狗：等当前 chain 跑完 → 重写 11-27/11-28 回执 → 启动 11-25/26 补传。 |
| `tools/ollama_rag_smoke.py` | 本地 Ollama/RAG 运行与 smoke 工具（K-STOCK-160）。 |
| `tools/ops/dw_page_swap_20261105.py` | 11-05 /dw.html 页面替换演练/执行（默认 dry-run）。 |
| `tools/ops/sentiment_product_dashboard.py` | 情绪数据产品化：每日看板生成器（离线、自包含、只读状态）。 |
| `tools/org_chart.py` | 研发部组织架构图生成/校验（2026-10-27 WO-ORG-CHART）。 |
| `tools/org_landing_review.py` | 11-03 组织落地硬复核 · 只读聚合器（2026-11-01 WO-ORG-LANDING-REVIEW-20261101 / task-42）。 |
| `tools/org_model_consistency.py` | org 模型一致性 gate（K-ORG-20261031-ORMMODEL / W4 决策 D2）。 |
| `tools/org_registry_server.py` | 组织架构图注册服务（K-ORG-053 · 架构即注册表）。 |
| `tools/org_supervision.py` | 组织监督判读脚本（K-ORG-063 · 055 计划 L2 治理线配套）。 |
| `tools/os_goal_ref/os_gate_check.py` | OS 首版「单事项闭环」合同校验器 v1.0（WP0 参考实现，非生产代码） |
| `tools/os_goal_ref/os_goal_check.py` | 零界 v1.1「事业目标—事项—成果」三级关系校验器（WP-A1 参考实现） |
| `tools/os_goal_ref/os_samples.py` | 合成事件账本样本工厂 —— 给 os_gate_check 自测与演示用。 |
| `tools/os_goal_ref/tests/test_os_gate_check.py` | os_gate_check 合同校验器回归测试（WP0 自测，全内存、不写盘）。 |
| `tools/os_goal_ref/tests/test_os_goal_check.py` | v1.1「事业目标—事项—成果」三级关系校验器回归测试（全内存）。 |
| `tools/otel_tracing.py` | OTEL 追踪助手（fail-open，默认关闭）：给关键链路加轻量 trace，不改变业务行为。 |
| `tools/outcome_contract_check.py` | W3 outcome 契约只读检查器（outcome_contract_check）。 |
| `tools/p0_eval_runner.py` | P0-4 确定性基线评测 runner（30 golden）。 |
| `tools/p0_shadow_guard.py` | p0_shadow_guard.py — 诸葛亮能力底座 P0-5：最小护栏（shadow 模式）。 |
| `tools/p0_trace.py` | p0_trace.py — 诸葛亮能力底座 P0-6：Phoenix 本地 tracing。 |
| `tools/p1_citation_eval.py` | P1-1 引用率评测：对 factual 用例跑 grounded_chat，检查 [S#] 引用。 |
| `tools/p1_rag_eval.py` | P1-2 M1 recall@3 评测：8 条 factual，检查相关证据是否进入 BM25 Top3。 |
| `tools/p1_rag_observe.py` | p1_rag_observe.py — P1-2 观察期汇总（只读 grounding_usage.jsonl）。 |
| `tools/p2_weekly.py` | P2 周报包装器（只读）。 |
| `tools/p4_ast_gate.py` | p4_ast_gate.py —— P4 拆分的 AST 断言门（K-STOCK-089 第四道门落地工具） |
| `tools/p4_batch0_rehearsal.py` | P4 批 0 预演（K-STOCK-096）：在 git archive 副本里演练 api_common.py |
| `tools/page_manifest.py` | 页面清单（Page Manifest）机器版 v0 —— 零界 UI 宪法 §10 / 页面清单 v0 的落地工具。 |
| `tools/page_shell_gen.py` | PageShell v2 生成器：统一壳资产注入 + 新页模板。 |
| `tools/paper_bridge.py` | paper_bridge：pick_verdicts → paper.db 薄桥（K-STOCK-095，10-16 实弹）。 |
| `tools/paper_daily.py` | 量化部 paper 日报（2026-10-30 WO-INV-PAPER-MVP）。 |
| `tools/patch_backup_receipt_check.py` | patch_backup_receipt_check.py — 让 backup_receipt_check 解析 receipt 内容。 |
| `tools/patch_sync_root_docs.py` | patch_sync_root_docs.py — 修 sync_root_docs.py 的两处退出码缺陷。 |
| `tools/persona_evidence.py` | 分身证据解析（主公分身 · 第 9 个 tab）. |
| `tools/pg_index_bloat_check_20261118.py` | 智策数据仓 PG 索引健康巡检 · 三级阈值定版（可直接贴日志或飞书） |
| `tools/pg_robot_watchdog.py` | PG-Robot 看门狗（K-STOCK-302） |
| `tools/phoenix_start.py` | Phoenix 幂等自启：健康检查→(在跑则退出0/不在跑则拉起并等健康)。 |
| `tools/pip_osv_audit.py` | 依赖漏洞审计兜底：PYPI 冻结清单 → OSV batch API。 |
| `tools/plan_dispatch.py` | 研发计划拆解 → 工单/派工（半自动，2026-10-29 WO-PLAN-DISPATCH）。 |
| `tools/plan_register.py` | 计划台账生成器（2026-10-30，关羽 P90）。 |
| `tools/plan_staging_cleanup.py` | 生成 tushare_staging 清理清单（只读，不删任何东西）。 |
| `tools/plan_status_lint.py` | plan_status_lint.py — docs/plans 计划 STATUS 覆盖 lint（只读，2026-11-01）。 |
| `tools/planner_experience.py` | Planner 经验规则 CLI：status / build-rules / ab。 |
| `tools/pool_review_daily.py` | 司马徽（ACAD1）推荐池每日复盘（2026-10-30 WO-INV-RECOMMEND-POOL）。 |
| `tools/pool_tradability_audit.py` | pool_tradability_audit: 候选池可成交性审计（mask-first 思想落地，arXiv 2507.07107 对照） |
| `tools/portal_keepalive.py` | 门户族服务保活（2026-11-16 WO-PORTAL-KEEPALIVE）。 |
| `tools/portal_route_inventory.py` | portal_api 路由清单/一致性基线（A5 B0，2026-10-31 关羽）。 |
| `tools/portal_route_table_draft.py` | portal_api do_GET/do_POST 路由表草案生成器（A5 B4/B5，2026-10-31 关羽）。 |
| `tools/portal_smoke.py` | 门户 8091 全路由只读冒烟自检（P4 基座拆分跨域回归固化）。 |
| `tools/post_commit_event.py` | 跨 Windows/Git shell 的 post-commit 事件回流适配器。 |
| `tools/postclose_c15_minute_gate.py` | C15 · 盘后分钟定价源时序复核（只读判据，不进 07:30 闸门） |
| `tools/power_watch.py` | 电源/挂起心跳守护（独立脚本，零第三方依赖，Python 3.9+）。 |
| `tools/premarket_data_gate.py` | 盘前数据闸门（premarket data gate）—— 每日 07:30 的第一道判据门。 |
| `tools/preopen/audit_preopen.py` | 盘前数据校对（后峰 Agent 每天开盘前第一件事）。 |
| `tools/preopen/build_preopen_report.py` | 后峰盘前策略简报 → 自包含 H5（可直接转发）。 |
| `tools/preopen/daily_check_dispatch.py` | 每日数据检查（05:30）+ 按责任部门发信要求处理。 |
| `tools/preopen/daily_check_rescue.py` | 05:30 派单后的「回执核验 + 云端抢险」。 |
| `tools/preopen/detect_drift.py` | 发现问题（detect_drift）：找那些「表都正常、但合起来不对」的事。 |
| `tools/preopen/event_log.py` | 事情化（event_log）：把「一次盘前运行」变成「一件可复盘的事」。 |
| `tools/preopen/evolve.py` | 自进化（evolve）：从事件账里长出建议，并且记得上次的建议结果。 |
| `tools/preopen/log_review.py` | 把盘后复盘的「评分排序」观测挂进事件账，供自进化链路积累。 |
| `tools/preopen/preopen_status.py` | 盘前四态体检：启动了吗 / 算票了吗 / 简报出了吗 / 收盘复盘了吗。 |
| `tools/preopen/run_preopen.py` | 盘前一键：校对 → 选票 → 出报告 → 记账。后峰盘前 Agent 的唯一入口。 |
| `tools/preview.py` | 前端页面「看 / 测 / 回滚」闭环小工具（K-ORG-20261107-PREVIEW）。 |
| `tools/probe_llm_capability.py` | probe_llm_capability.py — 本地推理能力探针（健康卡第 22 项候选）。 |
| `tools/probe_task_start.py` | probe_task_start.py — 任务启动链路探针（80 行级，只读判据 + 一次性任务）。 |
| `tools/product_metrics.py` | product-metrics 最小版：P2 产品数据闭环（本地聚合 + 反馈）。 |
| `tools/profile_route_fix.py` | profile_route_fix.py — 慢链路整改（10.8.0.5:11434 → 天枢云端） |
| `tools/project_wiki.py` | project_wiki：生成仓库 Wiki（仓库地图 / 核心模块 / ADR 索引 / 约定入口）。 |
| `tools/prompt_version_registry.py` | D1 (K-ORG-030, ARCH1): prompt 版本化登记器 |
| `tools/prune_worktrees.py` | prune_worktrees.py — worktree 自动回收（默认 dry-run）。 |
| `tools/push_capture_drafts.py` | push_capture_drafts.py — 把逾期质询卡催办汇总推给主公（2026-11-24）。 |
| `tools/push_challenge_cards.py` | push_challenge_cards.py — 把诸葛亮质询卡按责任人分发出去（2026-11-25）。 |
| `tools/push_eval_reminder.py` | K-STOCK-304 C 项评估日提醒（一次性，2026-10-20 09:00 由计划任务拉起）。 |
| `tools/push_liveness.py` | 推送活性巡检（K-STOCK-304 B 件） |
| `tools/push_offsite_resume.py` | push_offsite_resume.py — 按文件独立补传，断了能续。 |
| `tools/q2_acceptance.py` | S2 Q2 验收编排（只读）：data-warehouse 登录/SLO 探针 + 4 个 Q1 军团 Q2 证据包状态汇总。 |
| `tools/q2_evidence.py` | 六军团 Q2 证据包生成器（自动证据，不替代人工验收）。 |
| `tools/q2_probe.py` | 组合 Q2 健康探针（只读）：只 GET 本机只读端点，不写服务、不改 manifest。 |
| `tools/q2_rollback_dryrun.py` | 组合 Q2 rollback 静态 dry-run（WO-Q2-CLOSE-20261104）。 |
| `tools/q2_slo_alert.py` | 组合 SLO 告警闭环 v2（只读评估）。 |
| `tools/qa1_review.py` | qa1_review.py — QA1 质检复核固化工具（K-ORG-038a）。 |
| `tools/qa_run.py` | qa_run.py —— QA 岗实跑验证工具（K-ORG-090 / T3，QA-RUN 五步闭环）。 |
| `tools/qs1_accept_upstream.py` | WA1 → QS1 上行受理/ACK 链（2026-10-30 WO-INV-CHAIN）。 |
| `tools/qs1_runtime_probe.py` | QS1（司马懿）运行体只读探针（2026-10-29 WO-INV-P0-ALIGN）。 |
| `tools/quality_scale_check.py` | O2 质量分级检查器：席位/工具/集成三层 × Bronze/Silver（只读）。 |
| `tools/quant_pool_daily.py` | 每日股票池 → 组合计划（2026-10-30 WO-INV-POOL-COMBO）。 |
| `tools/quant_readonly.py` | P2 量化只读工具 v0：复用 tushare-http MCP（258 工具），只读、白名单、不落明文。 |
| `tools/r1_daily_check.py` | R1 恢复只读检查器（计划任务 ``HK_R1_Daily`` 18:30 节点）。 |
| `tools/reason_norm.py` | 龙虎榜上榜原因归一化（reason -> 维度）。 |
| `tools/rebuild_academy_source_snapshot.py` | 重建零界学院 E 盘只读候选来源快照。 |
| `tools/recent_data_fill.py` | 研究相关数据「补齐」：最近缺口按日/按公告日拉取并落盘。 |
| `tools/reconcile_dispatch_ledgers.py` | 派单账本对账（2026-11-30 t28）：kanban / devtask 的结果自动回流到派单账本。 |
| `tools/reconcile_subscription.py` | 订阅账本勾稽自检（飞书中台 P3.7-lite · L-D / WO-FS-104）。 |
| `tools/redteam_daily.py` | P2 红队定时化 v0：每日抽样 + 周报（不建计划任务，先提供可调度入口）。 |
| `tools/refresh_curated.py` | 重建「整理层」tushare_curated（raw → curated）。 |
| `tools/refresh_hermes_capabilities.py` | 刷新 Hermes「赵云」能力卡（seat_capabilities/v1）——保守刷新器。 |
| `tools/refresh_index_stat.py` | refresh_index_stat.py — 刷新 .git/index 里的过期 stat，清掉"status 报脏、diff 报空"的假 M。 |
| `tools/regen_zhaoyun_seat_card.py` | regen_zhaoyun_seat_card.py — 只重生成**赵云一张** SEAT_CARD（L2 席位卡）。 |
| `tools/regenerate_receipts.py` | regenerate_receipts.py — 重写指定日期的 offsite 回执（verify-only）。 |
| `tools/register_supply_alert_task.py` | 注册 \ZeroBound\KanbanSupplyAlert —— R4 供给断流告警，每日 10:00。 |
| `tools/registry_guard.py` | R-02 注册表—桥文件一致性守卫。 |
| `tools/release_artifact_guard.py` | artifact 完整性 guard + 只读锁工具（K-ORG-20261031-ARTLOCK）。 |
| `tools/release_legion_ide.py` | 军团 IDE 扩展发布工具（P0-0 方案 A）。 |
| `tools/release_provenance.py` | release artifact provenance 生成/校验器（P0 发布供应链，SLSA 启发，零外部依赖）。 |
| `tools/release_rollback_drill.py` | W1 Legion IDE 发布回滚演练（release rollback drill，隔离、可重复、一条命令）。 |
| `tools/release_sbom.py` | release artifact SBOM 生成/校验器（CycloneDX 1.5 JSON，离线、零外部依赖）。 |
| `tools/repo_map.py` | K-ORG-035/036 F2: 仓库地图（借 Aider RepoMap 范式，自研实现）。 |
| `tools/report_health.py` | 投研日报的数据健康与数据缺口两个函数（契约：docs/ops/2026-11-17_投研日报v1_接口契约.md 第三节）。 |
| `tools/req_lines_check.py` | O8 P2：分线 lock 快照校验（只读）。 |
| `tools/research/ah_premium.py` | H15 · A/H 溢价收敛研究（汇率换算 + 港股日线 + A 股日线）。 |
| `tools/research/alpha101_engine.py` | Alpha101 表达式引擎（Tushare factor_list 的 101 条公式）。 |
| `tools/research/ann_classify.py` | 公告分类 v2：columns_txt（官方类型）+ 标题关键词 双层规则。 |
| `tools/research/asof_20261106.py` | 截至 2026-11-06 收盘的组合口径盘点：绝对收益 vs 超额 vs alpha（K-RES-20261108-ASOF）。 |
| `tools/research/attribute_b1_p3_tilt.py` | B1 P3 21 日 tilt 归因：拆解 P3 相对 P1 的增量收益来源。 |
| `tools/research/audit_lock_open_retry.py` | 同构锁审计：找出所有"加锁有等待语义、但打开锁文件没有"的位置。 |
| `tools/research/b1_horizon_analysis.py` | B1 动量/反转周期拆分分析。 |
| `tools/research/b1_mom21_residual_ic.py` | b1_mom_21d 截面正交化后的独立 IC 检验。 |
| `tools/research/behavior_fingerprint.py` | 行为指纹探针 v1 —— 能否从 T-1 公开数据反推「这笔钱是谁的」 |
| `tools/research/book_batch_test.py` | tools/research/book_batch_test.py · 量学战法批量四关初筛（2026-11-01，支线 D）。 |
| `tools/research/bt_harness.py` | 统一回测口径 bt_harness v1（2026-11-01 · 支线 C）。 |
| `tools/research/chan_factor_prescreen.py` | 缠论因子独立前筛（W2-6 · 司马微 · task-152）。 |
| `tools/research/chan_struct.py` | 日线结构位止损（缠论语义）：中枢 ZG / 笔低点（=分型低点）。 |
| `tools/research/chanlun_pool.py` | 缠论股票池：结构入池 ≠ 买入信号（v2，自带结构重算与生命周期）。 |
| `tools/research/chanlun_regime.py` | 缠论择势层：判断「现在这个市场，允不允许做多」。 |
| `tools/research/coarse_shadow.py` | 粗信号影子清单：收盘后可判的底分型 → 次日开盘入场 → 20 日持有（纸面跟踪）。 |
| `tools/research/coarse_signal_bt.py` | K-RES-20261107-COARSE：缠论买点「当天可判」能力检验。 |
| `tools/research/combo_shadow.py` | 组合影子清单：sigdens P30 入场过滤 + 移动止损 8% 出场（K-RES-20261108-COMBO）。 |
| `tools/research/compare_b1_priors.py` | B1 P0/P1/P2 先验版本 OOS 对比与预注册判定（只读 JSON，不重跑回测）。 |
| `tools/research/cost_breakeven.py` | 成本灭损线：日批均 0.629%/笔，扣掉各项成本后还剩多少（K-RES-20261108-COST）。 |
| `tools/research/crowd_gate.py` | 择势层的重做：把「势」从外部指数换成池子自己的产出密度（K-RES-20261108-CROWD）。 |
| `tools/research/crowding_attribution.py` | 扎堆效应归因 + 可实现性检验（K-RES-20261108-CROWD）。 |
| `tools/research/daily_pipeline.py` | daily_pipeline.py — 盘后分析单入口：筛选 + 市场结构，一条命令跑完。 |
| `tools/research/daily_screening.py` | 每日筛选流水线（可手动运行；不注册定时任务，dry-run 安全）。 |
| `tools/research/daily_tasks_health.py` | 每日任务健康监控 + 失败飞书告警（task-108）。 |
| `tools/research/engine_parity.py` | 组合口径三方对照：为什么同一批信号能算出 +17% 和 -4.5%。 |
| `tools/research/entry_timing_3y.py` | 入场择时诊断：-26% 回撤到底能不能靠入场择时救（K-RES-20261108-TIMING）。 |
| `tools/research/entry_timing_lab.py` | 池内择时：等什么才动手，比「信号一出就买」好多少。 |
| `tools/research/entry_zone_lab.py` | 入场时价格相对 ZG 的位置，到底有多重要。 |
| `tools/research/env_shadow.py` | 环境分低档影子清单（K-RES-20261108-ENVSHADOW）。 |
| `tools/research/env_strat_3y.py` | 环境分门槛的 3 年复核（K-RES-20261108-ENV3Y）。 |
| `tools/research/env_strat_backtest.py` | 环境分历史分层回测（K-RES-20261107-ENVSTRAT）。 |
| `tools/research/event_study.py` | H1 公告事件研究：公告披露 → 次日/5 日市场调整超额（CAR）。 |
| `tools/research/event_study2.py` | H11（3 年公告 CAR，行业中性）+ H2（PEAD，持有 5/10/20 日）研究工具。 |
| `tools/research/evidence_baseline.py` | 证据基准重建：低波 + 反转（20/120日）+ 低换手，行业中性化，月频 topN，四关检验。 |
| `tools/research/exit_cost_sensitivity.py` | 成本敏感性：短持有的优势会不会被换手成本吃掉。 |
| `tools/research/exit_neighbor.py` | 参数邻域检验：hold9 / trail08 是孤峰还是平台。 |
| `tools/research/exit_rule_study.py` | 出场规则研究：hold 比 trail 高 0.97pp 是真的规则优势，还是只是"暴露更久"。 |
| `tools/research/exit_rule_study2.py` | 出场规则第二轮：三个决定性问题。 |
| `tools/research/exit_rule_study3.py` | 出场规则第三轮：资金约束下的账户层，定出"该用哪个规则"的临界资金。 |
| `tools/research/exit_rules_ext.py` | 3 年 PIT 扩样本上的出场规则对照（K-RES-20261108-EXIT3Y）。 |
| `tools/research/exit_sim_consistency.py` | 出场模拟的回归检查：sim() 的结果必须与池的已记录结果对得上。 |
| `tools/research/exit_zg_lab.py` | 择时的真正落点：出场，不是入场。 |
| `tools/research/factor_daily.py` | factor_daily.py — 因子挖掘师（FACTOR1/蒋琬）每日因子挖掘与策略优化轮。 |
| `tools/research/factor_diagnostics.py` | 脱机因子诊断工具 v1（2026-11-01 WO-STRAT-FDIAG-20261101 / task-24）。 |
| `tools/research/factor_dim_map.py` | 因子五维标注器 v1（人 / 地 / 事 / 物 / 组织）。 |
| `tools/research/factor_gate.py` | 因子诊断准入 preflight（只读）v1（2026-11-01 WO-STRAT-FGATE-20261101 / task-27）。 |
| `tools/research/factor_lib.py` | 因子库 v1.1 · 因子注册表 + PIT 特征 + 20 日 CAR 按日横截面 IC 评测。 |
| `tools/research/factor_lib_financial.py` | tools/research/factor_lib_financial.py · B3 PIT 财报因子（Growth 15 / Quality 59 / Value 11）。 |
| `tools/research/factor_lib_flows.py` | A 股特有数据因子 · 第一批（资金流）。 |
| `tools/research/factor_lib_hkhold.py` | A 股特有数据因子 · 第二批（北向持股 hk_hold）。 |
| `tools/research/factor_lib_holder.py` | A 股特有数据因子 · 第三批（股东户数，季度披露 → 必须 PIT）。 |
| `tools/research/factor_lib_margin.py` | A 股特有数据因子 · 第二批（融资融券）。 |
| `tools/research/factor_lib_tushare.py` | Tushare factor_list（272 因子）→ factor_lib 的映射与 B1 行情因子实现。 |
| `tools/research/factor_neutralize.py` | 因子横截面中性化：行业 + 市值。 |
| `tools/research/factor_panel_validate.py` | 真实因子面板验证运行器 v1（2026-11-01 WO-VAL-FACTOR-20261101 / task-32）。 |
| `tools/research/factor_portfolio.py` | 因子组合回测：中性化因子 + 换手率/可交易性约束的多空组合。 |
| `tools/research/factor_prescreen.py` | W2-6 四关前筛：8 个学习因子的 RankIC/分层/衰减/PIT（司马微 · task-150）。 |
| `tools/research/factor_prior_variants.py` | B1 先验方向的版本化定义：P0（当前研究基线）与 P1（A 股反转先验）。 |
| `tools/research/factor_strat.py` | H7 财务因子分层：PIT 财务指标（价值/质量/成长）月度 IC 与五分位多空。 |
| `tools/research/factor_validate.py` | 支线 E：正向因子独立验证（中性化 + walk-forward + 成本容量）。 |
| `tools/research/flow_divergence.py` | H4 资金流背离：moneyflow 净流入 × 当日涨跌 → 未来 5/10 日行业×规模中性收益。 |
| `tools/research/four_gate_eval.py` | 四关验证：前视/成本/容量/regime（对 mining v2 候选）。 |
| `tools/research/four_gate_prep.py` | 四关前稳健性预检（司马微 · task-154）。 |
| `tools/research/fund_evidence.py` | 基本面阈值证据：净利yoy/营收yoy/ROE 是否有预测力、阈值分档是否单调。 |
| `tools/research/fund_migration_probe.py` | 资金迁移探针 v1 —— 只读诊断 + 内存配对 |
| `tools/research/h14_shadow.py` | H14 影子盘（A 方案）：质量组合 + 质量陷阱组权重上限 5%。 |
| `tools/research/h14_shadow_status.py` | H14 影子盘状态 → 门户静态 JSON（零重启）。 |
| `tools/research/h18_watch_push.py` | S03/H18 事件观察推送（默认 dry-run，--send 才发飞书）。 |
| `tools/research/hf_ab.py` | 候风盘买点对照：全量 vs 1买+2买 vs 只1买 vs 只2买（+ 拥挤度闸门反例）。 |
| `tools/research/hf_ab_selfcheck.py` | hf_ab 自检：把"买点对照"的口径钉死。 |
| `tools/research/hf_bench.py` | 基准与 β 的唯一口径（G3，2026-11-08 第十七轮）。 |
| `tools/research/hf_book.py` | 候风模拟盘（hf_book）：把候风的持仓/风控框架叠加到平台结构池上。 |
| `tools/research/hf_cost.py` | 成交成本的唯一口径（第十八轮，K-COST-CALIBER）。 |
| `tools/research/hf_cost_gauge.py` | 成本阶梯对照（第十八轮，K-COST-CALIBER）：两套并行账 × 四档成本。 |
| `tools/research/hf_cost_selfcheck.py` | 成本口径自检（第十八轮）：Q1~Q10。 |
| `tools/research/hf_exit_lab.py` | hf_exit_lab：出场规则对照（第十九轮，出场规则第二步）。 |
| `tools/research/hf_exit_lab_selfcheck.py` | hf_exit_lab 自检。 |
| `tools/research/hf_feat.py` | hf_feat —— 入场端特征能不能把左尾挑出来（只出数，不下结论）。 |
| `tools/research/hf_feat2.py` | hf_feat2 —— 入场端特征扩表 + 单变量筛（第二十轮，第 1、2 步）。 |
| `tools/research/hf_feat2_diag.py` | hf_feat2_diag —— holdout 的事后诊断（不改判，只定位）。 |
| `tools/research/hf_feat2_selfcheck.py` | hf_feat2 / hf_holdout 的自检（第二十轮）。 |
| `tools/research/hf_feat_selfcheck.py` | hf_feat 自检。 |
| `tools/research/hf_hist.py` | 全历史信号再生（hf_hist）：把 871 个交易日的缠论买卖点重算一遍。 |
| `tools/research/hf_hist_selfcheck.py` | hf_hist 自检：确认 hf_hist 产出的信号「当时真的能知道」。 |
| `tools/research/hf_holdout.py` | hf_holdout —— 入场端规则的一次性验收（第二十轮，第 3 步）。 |
| `tools/research/hf_matrix.py` | 缠论资产盘点：58 个老脚本 × 新版纳入状态 → portal/hf_matrix.json。 |
| `tools/research/hf_path.py` | hf_path：持仓路径解剖（第十九轮，出场规则第一步）。 |
| `tools/research/hf_path_selfcheck.py` | hf_path 自检。 |
| `tools/research/hf_phase3.py` | 第十二轮：出场后现金锁定 / 名额排序规则 / 空头腿。 |
| `tools/research/hf_phase3_selfcheck.py` | 三件事验证的自检：P1~P7。 |
| `tools/research/hf_phase4.py` | hf_phase4：三个方向一次做完——降净敞口 / 换窗口 / 停掉 3买。 |
| `tools/research/hf_phase4_selfcheck.py` | hf_phase4 自检：把三项结论的算法逐条钉死。 |
| `tools/research/hf_phase5.py` | hf_phase5：成交成本 + walk-forward（第十四轮） |
| `tools/research/hf_phase5_selfcheck.py` | hf_phase5 自检：成本模型与 walk-forward 的独立校验（Z1~Z8） |
| `tools/research/hf_phase6.py` | 第十五轮：把方法论里唯一没接的一层——「择势」——接进候风盘并验证。 |
| `tools/research/hf_phase6_selfcheck.py` | hf_phase6 自检 S1~S5。--degrade 必须至少红一项。 |
| `tools/research/hf_regauge.py` | hf_regauge：G3 新旧口径对照表（2026-11-08 第十七轮）。 |
| `tools/research/hf_regauge_selfcheck.py` | hf_regauge_selfcheck：G3 口径重算的自检（第十七轮）。 |
| `tools/research/hf_selfcheck.py` | 候风模拟盘自检（hf_selfcheck）：把口径钉成断言，别再用"看起来对"验收。 |
| `tools/research/hf_sell_density.py` | hf_sell_density：卖点密度审计（第十六轮 G1） |
| `tools/research/hf_sell_density_selfcheck.py` | hf_sell_density 自检。 |
| `tools/research/hf_sell_exit.py` | hf_sell_exit：持到卖点 vs 固定持期（第十六轮 G1 续） |
| `tools/research/hf_sell_exit_selfcheck.py` | hf_sell_exit 自检。 |
| `tools/research/hf_variants.py` | 候风盘四项升级的对照产出：结构位止损 / 风险预算 / 标签出场 / 被挡信号按日拆。 |
| `tools/research/hf_variants_selfcheck.py` | 四项升级自检：结构位止损 / 风险预算 / 标签出场 / 被挡信号。 |
| `tools/research/hold_term_lab.py` | 择时层（第二版）：入场点位择不出来，那持有期能不能择（K-RES-20261108-TERM）。 |
| `tools/research/hold_term_verify.py` | 持有期的稳健性验证 + 账户层落地（K-RES-20261108-TERM-VERIFY）。 |
| `tools/research/hypotheses.py` | 假设台账 CLI：research/hypotheses.db 的初始化/播种/查询/更新。 |
| `tools/research/hypothesis_event_study.py` | 只读事件研究 harness v1（2026-11-01 WO-STRAT-EVENTSTUDY-20261101 / task-29）。 |
| `tools/research/industry_rs_factor.py` | tools/research/industry_rs_factor.py · 行业相对强度（RS）横截面因子严格检验。 |
| `tools/research/jev_attribution.py` | H6 JEV 决策归因：bias / event_type / playbook / regime × 收益与胜率。 |
| `tools/research/lag_consistency_check.py` | lag 口径一致性回归检查：fast 与 daily 两个实现必须给出同一个 lag。 |
| `tools/research/ledger_vs_pool_diff.py` | 诊断 v8：最终账目 —— 差异的完整加总。只读。 |
| `tools/research/legacy/ah_monitor.py` | A/H 溢价每日监控信号（H15 研究的可落地形态）。 |
| `tools/research/legacy/ah_premium_shortable.py` | H15b · A/H 溢价收敛「可交易性子样本」：只保留 A 股为融资融券标的的配对。 |
| `tools/research/legacy/dragon_tiger.py` | H3 龙虎榜机构席位跟单：机构净买入 → 未来 5/10 日收益（行业×规模中性 + OOS + 成本）。 |
| `tools/research/legacy/h10_quality_sensitivity.py` | H10 数据质量扰动框架：6 类扰动 → 质量因子（ROE）月度 IC / 多空的变化。 |
| `tools/research/legacy/h13_multifactor.py` | H13 多因子复核：资金流动量 + 短期反转 + 市值 + 价值（+质量负向规避），月度调仓。 |
| `tools/research/legacy/h16_ah_strat.py` | H16 · A/H 溢价收敛的横截面结构（行业/市值/流动性分层）。 |
| `tools/research/legacy/h17_hsgt_leadlag.py` | H17 · 南向资金/港股通持股对 A/H 溢价的领先性检验。 |
| `tools/research/legacy/h18_forecast_revision.py` | H18 · 业绩预告修订动量（同公司同报告期的二次+公告）。 |
| `tools/research/legacy/h18_revision_alert.py` | H18 事件风险提醒：业绩预告修订 → 恶化修订清单（短期规避提醒）。 |
| `tools/research/legacy/h19_announcement_sentiment.py` | H19 · 公告标题情绪（关键词极性）→ 短期收益（anns_d 2019-2026）。 |
| `tools/research/legacy/h20_hkhold_ah.py` | H20 · 港股通持仓变化 × A/H 价差。 |
| `tools/research/legacy/h20_hkhold_ah_v2.py` | H20-v2 · 港股通持仓变化 × A/H 价差（hk_daily 回补 2021 后扩展样本）。 |
| `tools/research/legacy/h21_negative_ann_moneyflow.py` | H21 · 负面公告 × 主力净流出 复合规避信号。 |
| `tools/research/legacy/h22_ah_regime_timing.py` | H22 · A/H 高离散 regime 择时。 |
| `tools/research/legacy/h23_southbound_ah_momentum.py` | H23 · 南向增持 → A 相对 H 走强（20 日）· 重叠修正检验。 |
| `tools/research/legacy/h24_liangxue_features.py` | H24-H26 · 量学知识单元 → 可计算特征 → 事件研究。 |
| `tools/research/legacy/h29_liangxue_refined.py` | H29 · 严格版量学特征回归 + H28 规避信号容量测试。 |
| `tools/research/legacy/h29_param_capacity.py` | H29 深化：黄金柱/倍量确认 参数敏感性 + 容量/滑点评估。 |
| `tools/research/legacy/h2v2_earnings_surprise.py` | H2 v2：真实盈余惊喜 → PEAD（公告后 5/10/20 日漂移）。 |
| `tools/research/legacy/h30_quality_redflags.py` | H30-H32 · 企业尽调知识库「造假红旗」→ 基本面因子 → 年报公告事件研究。 |
| `tools/research/legacy/h33_quarterly_redflags.py` | H33 · H30 存贷双高 · 季度公告扩展重测（提高统计功效）。 |
| `tools/research/legacy/h34_report_coverage.py` | H34-H36 · 研报覆盖/关注度因子（research_report 元数据，无需解析 PDF）。 |
| `tools/research/legacy/h34_report_rc_factors.py` | H34-H36 v2 · 研报评级/盈利预测/覆盖因子（report_rc 历史数据）。 |
| `tools/research/legacy/h36_org_breadth_deep.py` | H36 深挖 · 机构广度拥挤反转（精炼版）。 |
| `tools/research/legacy/h5_sentiment_pilot.py` | H5 · 舆情情绪领先价格（pilot，数据可行性首测）。 |
| `tools/research/legacy/h8_industry_rotation.py` | H8 行业资金轮动（PIT 行业版）：行业净流入周度 z-score → 未来 20 日行业超额收益。 |
| `tools/research/legacy/h9_tradability.py` | H9 可交易性检验：外盘隔夜信号 → A 股「开盘缺口 vs 日内收益」分解。 |
| `tools/research/legacy/quality_reversal.py` | H14 质量反向：高 ROE 跑输是否在估值分层内仍存在（剥离质量-估值交互）。 |
| `tools/research/legacy/s10_long_sample.py` | S10 长样本验证（2015-2026）：低波+反转（+换手 2023+）行业中性 top20。 |
| `tools/research/legacy/s10_rebalance.py` | S10 证据基准影子：低波+反转+低换手（行业中性）top20 等权，月频。 |
| `tools/research/legacy/shadow_monitor.py` | 影子盘监控（P3）：归因（行业/分数分桶/个股）+ 衰减熔断 + 门户 JSON。 |
| `tools/research/legacy/strategy_inventory.py` | 策略/方法论全景盘点（可复现）：注册表 + 台账 + paper + 脚本/文档计数 → JSON。 |
| `tools/research/legacy/walkforward_eval.py` | walk-forward 稳健性框架：逐年滚动重估（解决「OOS-only」线索的 regime 问题）。 |
| `tools/research/legacy/weekly_review.py` | 研究周复盘：台账状态汇总 + 本周新增报告 + 四关进展（供周五例会）。 |
| `tools/research/liangxue_rs_overlay.py` | 量学选股 × 板块相对强度（RS）叠加层（v2 修正单位/因子映射）。 |
| `tools/research/lowturn_attribution.py` | 支线 J：low_turnover 逐年 / regime 归因（2023-24 负超额根因）。 |
| `tools/research/lowturn_freq_validate.py` | 支线 G：低频/成本优化验证（low_turnover 中性化组合）。 |
| `tools/research/lowturn_residual.py` | 支线 M：low_turnover 双重中性化残差检验（剥离「大市值+低波」风格后是否还有独立 alpha）。 |
| `tools/research/lx20_avoid_rule.py` | tools/research/lx20_avoid_rule.py · LX20 牛股三绝「规避/降配规则」可执行性深化（2026-11-01，wave4 支线 K）。 |
| `tools/research/market_analysis.py` | market_analysis.py — 单交易日市场结构分析（可重复、只读、fail-closed）。 |
| `tools/research/neutral_effect.py` | 行业中性化效应量化：raw z vs 行业内 z，对 5 个候选因子的月频 IC/多空影响。 |
| `tools/research/observe_board.py` | 池子观察台：把「选」和「买」分开之后，池子该看什么（K-RES-20261108-BOARD）。 |
| `tools/research/observe_selfcheck.py` | 观察台自检（K-RES-20261108-BOARD-CHK）。 |
| `tools/research/p_value_order_check.py` | 影子清单 p 值的行序无关性回归（只读）。 |
| `tools/research/panel_daily.py` | 研报面板日常化运行器：刷新门户静态 JSON + 校验 + 状态台账 + 变更摘要。 |
| `tools/research/panel_export.py` | 研报面板门户导出器：v3 面板 JSON → portal 静态 JSON（供 selection.html 展示）。 |
| `tools/research/patch_chandesk.py` | K-ORG-20261107-CHANDECK：缠论查看器对齐能力重设计补丁。 |
| `tools/research/patch_gateheader_note.py` | 工单 §八.2：修正 test_gate.ps1 头注释「tools 套件供夜间/手动全量」的不实描述。 |
| `tools/research/patch_gatesafeurl.py` | 工单 K-ORG-20261107-GATESAFEURL：把 tools/tests/test_safe_urlopen.py 挂进 fast 门。 |
| `tools/research/patch_keepalivegate.py` | 把 tools/tests/test_keepalive_budget.py 登记进 fast 门的 tools_key 冻结清单。 |
| `tools/research/patch_loopback_batch5.py` | 批 5：回环剩余 14 处 + legion_command safe_http 回环豁免补齐（可复跑）。 |
| `tools/research/patch_loopback_batch6.py` | 批 6：测试侧回环 urlopen -> safe_urlopen（48 处 / 23 文件）。 |
| `tools/research/patch_mark_fake_fixtures.py` | 给 verify_entropy_tests_have_teeth.py 的两行夹具变量补 `# fake` 行内标记。 |
| `tools/research/patch_scanfpgate.py` | K-ORG-20261107-SCANFPGATE：把 tools/tests/test_scan_secrets_fp.py 挂进 fast 门。 |
| `tools/research/pick_20261106.py` | 基于 2026-11-06 收盘的缠论结构选股（审美口径，不是 alpha 验证）。 |
| `tools/research/pick_rule_3y.py` | 限只数选股规则落产线前验证（K-RES-20261108-PICK）。 |
| `tools/research/pick_selfcheck.py` | — |
| `tools/research/pit_industry.py` | PIT（point-in-time）申万行业映射（L1/L2）。 |
| `tools/research/pit_utils.py` | PIT 工具：上市天数/上市资格（按信号日计算，避免次新股前视）。 |
| `tools/research/plot_board.py` | 画观察台的两张图：池子状态全景 + 「靠近」为什么要分方向。 |
| `tools/research/plot_pick.py` | 给候选画缠论结构图：K 线 + 笔 + 中枢 + 信号点 + MA20/60 + 量。 |
| `tools/research/plot_shadow.py` | 影子盘三张图：双轨净值、持仓与开仓节奏、逐月对照。 |
| `tools/research/plot_v3.py` | 画 v3 的两张核心图：五档净值曲线 + 势×持有期矩阵。 |
| `tools/research/pool_by_year.py` | 扩展池信号按年拆开：1买/2买/3买 的收益是稳定的，还是被某几年撑起来的。 |
| `tools/research/pool_degrade_check.py` | 退化副本验证：确认 pool_selfcheck 的断言真的会失败（回归工具，可反复跑）。 |
| `tools/research/pool_selfcheck.py` | 池子构建的回归自检：A1~A5。 |
| `tools/research/pool_span_check.py` | 补 2023 下半年池子后，检验「开头那波」依赖是否消解（K-RES-20261108-SPAN）。 |
| `tools/research/portal_health.py` | 全站页面巡检 + 静态 JSON 契约校验 + 系统总览刷新（task-114）。 |
| `tools/research/portfolio_bt_20d.py` | 买点 20 日持有 · 组合级回测（诚实口径 · v2）。 |
| `tools/research/portfolio_build.py` | 组合构建（P2）：选股清单 → 组合权重（波动率目标 + 单票/行业上限 + 成本估算）。 |
| `tools/research/portfolio_mtm.py` | 共用组合引擎：全交易日历 + 盯市计价 + 现金约束（K-RES-20261108-ENGINE）。 |
| `tools/research/probe_8097_s3.py` | S3 诊断探针：8097 推送中台「带钥只读」实证 + 与底层存储对账。 |
| `tools/research/probe_entropy_v4.py` | K-ORG-20261107-ENTROPY 影响面探针：对比 V4 规则改动前后的 HIGH_ENTROPY 判定差异。 |
| `tools/research/proof_loopback_proxy.py` | 判决性实验：urlopen 对回环地址是否被代理接管。 |
| `tools/research/regime_criteria.py` | 「势」判据的横向比较：哪个变量才真的区分后续收益。 |
| `tools/research/regime_robust.py` | 「越弱越涨」到底是规律还是样本幻觉 —— 四道检验。 |
| `tools/research/regime_term_interaction.py` | 势 × 持有期的交互：为什么之前八个势判据「全部反向」（K-RES-20261108-INTERACT）。 |
| `tools/research/regime_validation.py` | 验证「势」档位是否真有预测力 —— 不是逻辑自洽就行，要看钱。 |
| `tools/research/rejected/p60_p68_research_functions.py` | Rejected research functions extracted from qpzm_backtest.py v3c+6 commits. |
| `tools/research/report_panel.py` | 多智能体研报评审面板 MVP（TradingAgents 思路）。 |
| `tools/research/report_panel_v2.py` | 研报评审面板 v2：页码校验 + 多模型交叉 + 候选降维（TradingAgents 思路强化版）。 |
| `tools/research/report_panel_v3.py` | 研报评审面板 v3：修复截断/超时 + 精确页码校验 + 人工复核清单。 |
| `tools/research/repro_inbox_lock_race.py` | 复现 inbox_gateway._store_lock 的 open 竞争（PermissionError: Errno 13）。 |
| `tools/research/reverse_avoid_test.py` | tools/research/reverse_avoid_test.py · 量学反向信号的「规避组合」深测（2026-11-01，支线 H）。 |
| `tools/research/rs_overlay_strict.py` | RS（强于板块）叠加层严苛复验 —— 司马微（task-88）。 |
| `tools/research/run_b1_prior_strategy.py` | B1 先验版本复合因子 + 策略回测（P0 基线 / P1 A 股反转先验）。 |
| `tools/research/run_b1b2_full_eval.py` | Run full-market 20-day CAR IC / long-short evaluation for B1 or B2 factors. |
| `tools/research/s01_neutral_test.py` | S01 中性化检验：剥离市值/行业暴露后，H14 质量陷阱过滤是否有 alpha。 |
| `tools/research/s05_overlay_test.py` | tools/research/s05_overlay_test.py · S05 规避规则 × S01 基线叠加测试（2026-11-01，wave5 支线 N）。 |
| `tools/research/s05_reverse_hypothesis.py` | tools/research/s05_reverse_hypothesis.py · S05 反向（超配）假设验证（2026-11-01，wave6 支线 P）。 |
| `tools/research/s06_reversal_combo.py` | S06 反转组合影子候选：mom_20 + mom_120 双反转组合（top20 等权，月频调仓）。 |
| `tools/research/s07_s08_shadows.py` | S07/S08 单因子小仓位影子：mom_20（S07）/ mom_120（S08）多头 top50 等权。 |
| `tools/research/s08_rebalance.py` | S08 长期反转影子：月度调仓 + 逐月跟踪（幂等）。 |
| `tools/research/s08_research.py` | S08（mom_120 长反转多头）改进研究：频率×持仓数×权重×中性化×行业上限。 |
| `tools/research/s08_v2_verify.py` | S08-v2 验证：对「M/K20/score」与基线「M/K50/eq」做年度/regime/容量/四关对照。 |
| `tools/research/s11_mom120_robust.py` | S11 mom_120 稳健影子网格：long-only 可交易性检验（PIT 修正版）。 |
| `tools/research/s11_rebalance.py` | S11 影子：mom_120 反转 + 下行 regime 过滤（60日市场收益<-2%），K20 分数加权，月频。 |
| `tools/research/s11_regime_sens.py` | S11 regime 阈值敏感性：市场趋势阈值/回看窗口是否刀锋。 |
| `tools/research/scan_loopback_urlopen.py` | 全仓 urlopen × 回环地址 静态扫描器。 |
| `tools/research/screening_20261101.py` | 用已研究的选股策略对最新历史数据做一次全市场筛选（支持量学 × 板块 RS 叠加）。 |
| `tools/research/selection_daily.py` | 每日选股任务：按策略库注册表运行所有可执行策略，输出统一 JSON（页面/接口/Agent 共用）。 |
| `tools/research/selection_engine.py` | 选股能力 MVP v1.1 · Strategy → Selection（策略→候选清单）。 |
| `tools/research/sepa_backtest.py` | SEPA 完整体系回测（Minervini v2，修正枢轴/突破流程）。 |
| `tools/research/sepa_scan.py` | SEPA 全市场扫描（A股）：TT 8 条 + PIT 基本面成长 + VCP 设置/突破状态。 |
| `tools/research/sepa_scan_daily.py` | SEPA 每日扫描包装：跑严格+宽口径扫描 → 合并静态 JSON/台账/摘要。 |
| `tools/research/shadow_book.py` | 影子盘：v3 规则与现行规则并行，逐日产出对照（K-RES-20261108-SHADOW）。 |
| `tools/research/shadow_dashboard.py` | 影子盘统一看板：汇总 S08/S11/H14 状态 → portal/static/shadow_dashboard.json。 |
| `tools/research/shadow_ledger.py` | 选股影子盘（P2）：模拟 T+1 收盘调仓，记录 NAV/回撤/换手，输出门户 JSON。 |
| `tools/research/shadow_selfcheck.py` | 影子盘自检：六条断言，任何一条不成立都必须让流水不可信（K-RES-20261108-SHADOW-CHK）。 |
| `tools/research/signal_known_date_probe.py` | 信号「可知日」探针：池里的 dt 到底是可交易信号日，还是事后确认的底部？ |
| `tools/research/signal_known_dates.py` | 把池里每条买点信号的「可知日」重算出来（截断重放），供诚实回测使用。 |
| `tools/research/smallcap_reversal_feasibility.py` | 「小市值反转」可行性研究（司马微 · task-92；不写策略、不调参）。 |
| `tools/research/stat_utils.py` | 统计修正工具（判例 2026-10-30：H22 前视 / H23 重叠）。 |
| `tools/research/stop_loss_bt.py` | 退出规则回测：买点的钱到底是被“持满 20 日”亏掉的，还是被信号本身亏掉的？ |
| `tools/research/strategy_cost_guard.py` | 60 日主基线实盘成本阈值告警。 |
| `tools/research/strategy_miner.py` | 策略自挖一轮 v2：窗口扩到 2019+（价格），修复 report_rc 特征稀疏；月频 IC + 多空分层。 |
| `tools/research/strategy_specs.py` | 量学战法规格库（research/strategy_specs/*.yaml）加载 / 校验 CLI。 |
| `tools/research/struct_regime_interaction.py` | 结构类因子 × 趋势状态：条件因子检验，并回答「分年翻转」的机制。 |
| `tools/research/survivorship_check.py` | 幸存者偏差评估：当前股票池 vs 含退市股票的全历史代码池（2019-2026）。 |
| `tools/research/survivorship_pit.py` | PIT 股票池重建（含退市股 + 历史 ST 名称）并重算 mom_120。 |
| `tools/research/tests/test_ann_classify.py` | ann_classify 单测：columns_txt 优先、标题兜底、覆盖率口径。 |
| `tools/research/tests/test_direction_evidence.py` | t61 判据机械化：`direction_evidence` 三档 + 待复查清单可机检。 |
| `tools/research/tests/test_event_study.py` | event_study 纯函数单测（合成行情，不读真实数据）。 |
| `tools/research/tests/test_event_study2.py` | event_study2 纯函数单测（行业中性映射 / stats / 分类调用）。 |
| `tools/research/tests/test_event_study_promote.py` | event_study v2（晋级三关）纯函数单测：市值分组中性 + 成本后净 CAR 口径。 |
| `tools/research/tests/test_factor_lib_holder.py` | t57 判据①②④的持久化测试（股东户数 PIT）。 |
| `tools/research/tests/test_hypotheses.py` | hypotheses 台账单测（临时 DB）。 |
| `tools/research/tests/test_ic_t_stat.py` | t62 锁：`ic_t_stat()` 是 IC t 值的**唯一口径实现**。 |
| `tools/research/tests/test_jev_attribution.py` | jev_attribution 单测（临时 sqlite 夹具；aw_decision 走外部不测）。 |
| `tools/research/tests/test_review_fixes.py` | 代码审查补测：盈余方向解析 / 分位排名 / 边界。 |
| `tools/research/three_layer_v3.py` | 三层框架 v3 的账户级落地：把「选择 → 择势 → 择时」装成可执行的五档配置（K-RES-20261108-V3）。 |
| `tools/research/trade_book.py` | 模拟交易账本（trade_book）：把缠论 paper 台账接成平台可溯源账本。 |
| `tools/research/trade_selfcheck.py` | 模拟交易账本自检：溯源链、势档、可执行拆分、行业覆盖、持有期。 |
| `tools/research/trading_day.py` | 交易日判断（SSE trade_cal）。 |
| `tools/research/trail_hold_regime.py` | sigdens / zt-hot 双口径对照：trail(移动止损8%) vs hold(持满20日)。 |
| `tools/research/trend_template.py` | Minervini Trend Template 8 条筛选器（A 股骨架，仅筛选/研究，不入策略库）。 |
| `tools/research/trend_template_export.py` | 对外能力导出：最新 Trend Template 筛选报告 → portal/static/trend_template_latest.json |
| `tools/research/trend_template_v11.py` | Minervini Trend Template v1.1：股票池过滤 × 退出规则 × RS 口径 组合回测。 |
| `tools/research/tt_ablation.py` | TT 基准条件消融：8 条逐条去掉，看哪条是「承重墙」。 |
| `tools/research/v3_selfcheck.py` | three_layer_v3 / hold_term_* 的自检（K-RES-20261108-V3-CHECK）。 |
| `tools/research/verify_entropy_tests_have_teeth.py` | 证明第9轮新增的正例用例在改动前确实会红（不是空转测试）。 |
| `tools/research/verify_inboxlock_tests_have_teeth.py` | 证明 inbox 锁文件 open 重试的两条新用例"有牙"（不是空转测试）。 |
| `tools/research/verify_lockopen_tests_have_teeth.py` | 证明 K-ORG-20261107-LOCKOPEN 新增的 4 条用例"有牙"。 |
| `tools/research/write_b1b2_report.py` | Build the B1/B2 full-market IC / long-short report from two eval JSONs. |
| `tools/research/zt_vs_sigdens_check.py` | zt 条件规则 vs sigdens：独立性检验 + 可交易回测。 |
| `tools/research_dispatch.py` | 投研派活器：池内标的 → T1/T2/N1/F1 四席位 →（对立时）辩论 → 结构化结果 |
| `tools/resolver.py` | 组合引用解析器 v1（P1/W1 缺口的独立工具）。 |
| `tools/restic/restic_receipt.py` | restic 每日备份 receipt 生成器（P1 生产化第一步）。 |
| `tools/retro_brief.py` | R5 复盘回流生成器（联动层二期 R5）：计划任务「AgentRetrospectBrief」动作体。 |
| `tools/review/attach_close_review.py` | 收盘复盘 → 事件账：把「评分排序」观测自动挂到 signal_day 的既有事件。 |
| `tools/review/close_review.py` | 收盘复盘：今天开盘用的那份票，收盘后到底怎么样。 |
| `tools/risk_panel.py` | 风控三席（Risk Panel）：把「看法」变成「交易计划」（2026-11-17 WO-RISK-PANEL）。 |
| `tools/riskguard_postmortem.py` | RiskGuard 误杀后验复算分析器 v0.1（K-ORG-113 · S3 备料·只读）。 |
| `tools/role_group_model.py` | 研发军团角色分工与分组适配模型校验（2026-10-27 WO-ROLE-GROUP-MODEL）。 |
| `tools/rotate_logs.py` | rotate_logs.py — 日志轮转 + 回收站保留（默认 dry-run，T7 轨道） |
| `tools/rotate_quantdinger_keys_20261015.py` | quantdinger 密钥轮换（P0 收口 2026-10-15，用户拍板）。 |
| `tools/ruff_ratchet.py` | ruff F/E9 棘轮：脏账只降不升（默认基线在 tools/ruff_baseline.json）。 |
| `tools/run_contract_view.py` | O6 P1/P2d：从现有 traces.sqlite **只读派生** Run/Event 契约视图（支持任务级聚合）。 |
| `tools/run_feedback_dry.py` | L0 反馈环干跑的计划任务 runner（2026-11-08）。 |
| `tools/run_legion_ide_tests.py` | PR4 路线 C：Legion IDE 归口 pytest 的受控运行入口（2026-11-07）。 |
| `tools/run_meeting_dispatch_daily.py` | MeetingToDispatch 每日无人值守包装器（计划任务 MeetingToDispatch-1750，实际触发 21:10）。 |
| `tools/run_prune_worktrees_daily.py` | PruneWorktreesDaily —— 每日 04:20 自动回收已完成 worktree/分支的包装器。 |
| `tools/run_social_fetch_daily.py` | JEV 社交快照每日盘后前向采集触发器（2026-11-10） |
| `tools/run_tests_for_staged.py` | pre-commit 用的「只跑相关测试」检查器（2026-11-29 诸葛亮）。 |
| `tools/s2_sign_pilot.py` | D4–D5 试点：M4/v1.1 S2 签字卡（构建 + 可选发送，回调走 approval_control）。 |
| `tools/s4u_alert.py` | S4U 守卫失败告警出口。 |
| `tools/safe_delete.py` | safe_delete.py — 按 AGENTS §7 的要求删除：默认进回收站，永久删除需显式开关。 |
| `tools/safe_urlopen.py` | 安全 urlopen：仅允许 http/https scheme（防 file:// / 自定义 scheme）。 |
| `tools/sandbox_verify.py` | sandbox-verification：临时 git worktree + 可选 venv + pytest 证据包。 |
| `tools/scan_carrier_models.py` | 载体模型快照：把 ~/.hermes/profiles/*/config.yaml 的 model.default 落成仓内可评审文件。 |
| `tools/scan_secrets.py` | scan_secrets — 防泄漏只读扫描器（pre-commit 闸门） |
| `tools/scan_task_paths.py` | 扫全部已知计划任务的动作路径，找同一类"起不来"隐患（只读）。 |
| `tools/scheduled/data_freshness_gate.py` | 数据新鲜度闸门：筛选前校验日线是否已到「应到交易日」。 |
| `tools/scheduled/install_seat_houfeng.py` | 把后峰盘前席位装到 Hermes profile。**默认只预演，不写入。** |
| `tools/scheduled/verify_todays_picks.py` | TodaysPicks 18:20 首跑验收（只读校验，不写生产数据）。 |
| `tools/seat_ask.py` | seat_ask.py — 席位对话（2026-11-28）。 |
| `tools/seat_batch_cards.py` | 席位批次卡生成器（A 起步 · 唤醒治理 · A0 令 2026-11-21 03:3x）。 |
| `tools/seat_capability_inject.py` | seat_capability_inject.py — 席位能力底座注入器（2026-10-23 00:20；2026-10-26 TFSEAT：田丰补全 15 能力 + 15 技能卡；2026-10-27 ACAD1 P0/P1：+acad1/strat1/back1）。 |
| `tools/seat_dispatch.py` | 席位派单（2026-11-26）：封装 kanban 的两个已知坑。 |
| `tools/seat_evidence_packet.py` | seat_evidence_packet.py — 田丰取数门面：确定性证据包生成器（零 LLM / 零网络 / 只读源）。 |
| `tools/seat_iteration.py` | 曹操下属能力迭代体系（2026-10-29 WO-SEAT-ITER）。 |
| `tools/seat_iteration_receipts.py` | 11 席能力迭代「确认回执」只读跟踪器（2026-10-31 WO-SEAT-ITER-RECEIPTS / task-28）。 |
| `tools/seat_learning.py` | 单席位能力学习计划（2026-10-28 WO-LEARNING-DEV7）。 |
| `tools/seat_memory_sync.py` | seat_memory_sync.py — 三席位三层记忆装配器（一次性注入工具，2026-10-22）。 |
| `tools/seat_profile_map.py` | agent_id ↔ hermes profile 目录 的权威映射（2026-11-26）。 |
| `tools/seat_router.py` | CLI：席位路由/虚拟 Key 管理。 |
| `tools/seat_system_audit.py` | seat_system_audit.py — 席位系统完整性审计（只读，2026-10-26）。 |
| `tools/seat_wake_weekly.py` | 席位唤醒周报（B 演进第一弹 · A0 令 2026-11-21 03:3x）。 |
| `tools/seat_write_guard.py` | seat_write_guard.py — 田丰 v3 L2 写路径白名单/执行确认（检测层）。 |
| `tools/sec2_review.py` | sec2_review.py — SEC2 方案级走形检查固化工具（K-ORG-054 · G3 闭环）。 |
| `tools/secret_scan_gitleaks.py` | gitleaks 包装器：调用本机 gitleaks 扫描指定目录（默认主仓），输出摘要。 |
| `tools/secrets/apply_rotation_fillback.py` | 批量应用「轮换回填表」到本地目标（A3 · R1/R2/R4/R7） |
| `tools/secrets/mcp_preflight.py` | MCP 配置预检/应用/回滚：解决「.mcp.json 只留占位符、重启前必须渲染」的运维缺口。 |
| `tools/secrets/post_rotation_check.py` | X5 Tushare token 轮换 · 轮换后一键验收（P0-3，2026-10-30）。 |
| `tools/secrets/render_mcp.py` | render_mcp.py —— 从 ``.mcp.json.template`` + 密文 token 渲染 ``.mcp.local.json``。 |
| `tools/secrets/rotate_item.py` | R2/R4/R7 凭据本地轮换引导（A3 · 2026-10-27） |
| `tools/secrets/rotate_token.py` | Tushare MCP token 轮换收口：安全输入 → 加密入库 → 渲染 → 审计。 |
| `tools/secrets/rotate_tushare_token.py` | R1 Tushare MCP token 轮换引导（A3 E1-E9 · 2026-10-27） |
| `tools/secrets/tests/test_rotation_helpers.py` | mcp_preflight / rotate_token 纯函数单测（不联网、不碰真实保险库）。 |
| `tools/secrets/tests/test_vault.py` | tools/secrets 单元测试：加密→解密 round-trip、MANIFEST 校验、fail-closed。 |
| `tools/secrets/vault.py` | secvault —— L1 凭据保险库（age 优先 / cryptography AES-GCM 兜底）。 |
| `tools/security_gate.py` | security-gate：密钥/AST 危险模式扫描 + 证据落盘（只读）。 |
| `tools/selftest_detectors.py` | selftest_detectors.py — 检测器自证（判例 04 的工具化）。 |
| `tools/sentiment_profile.py` | N1 舆情资料生成器：从本地数据取可复核的情绪/关注度信号（2026-11-16 WO-SENT-PROFILE）。 |
| `tools/service_restart.py` | 提权服务重启监督（默认只检查；--apply 才触发重启）。 |
| `tools/set_env_secret.py` | jev-gate.env.enc 单键轮换工具（DPAPI CurrentUser 作用域）。 |
| `tools/shadow_eval.py` | shadow_eval.py — D3 影子评测：行为对齐人设（K-ORG-040）。 |
| `tools/shadow_node_probe.py` | run_shadow 单节点最小链路 smoke（只测模型/绑定，不写账本）。 |
| `tools/shoot_board.py` | 对 chanlun_board.html 做渲染核对：控制台报错、分组点击、详情弹层、四本账、截图。 |
| `tools/shoot_p10.py` | 只核对「出场规则」页签（第十九轮）：桌面 1440 + 390px。 |
| `tools/shoot_p11.py` | 只核对「入场特征」页签（第二十轮）：桌面 1440 + 390px。 |
| `tools/shoot_p4.py` | 只核对「三方向验证」页签：桌面 + 390px，控制台、溢出、列宽、必需区块。 |
| `tools/shoot_p5.py` | 只核对「成本验证」页签：桌面 + 390px，控制台、溢出、列宽、必需区块。 |
| `tools/shoot_p6.py` | 只核对「方法论复盘」页签：桌面 + 390px，控制台、溢出、列宽、18 格矩阵。 |
| `tools/shoot_p7.py` | 只核对「纯正缠论」页签：桌面 + 390px，控制台、溢出、列宽、密度条。 |
| `tools/shoot_p8.py` | 只核对「口径修正」页签（G3）：桌面 + 390px，控制台、溢出、列宽、判定徽章。 |
| `tools/shoot_p9.py` | 只核对「成本口径」页签（第十八轮）：桌面 + 390px。 |
| `tools/sign_approval.py` | 离线签名器（人类专用；Agent 不得调用）。 |
| `tools/sign_gate_cli.py` | tools/sign_gate_cli.py —— L2/黑天鹅动作审批登记入口（SIGN-GATE-ORDER-v1 G3）。 |
| `tools/snapshot_persona.py` | 分身账本快照 —— work/persona/cognitions.jsonl 被 .gitignore 忽略，这里给版本控制兜底（2026-11-28）。 |
| `tools/sop_link_check.py` | docs 本地链接检查（WO-DRILL5-SOPLINK）：防 SOP/ADR 文档断链。 |
| `tools/spec_flow.py` | spec-driven-delivery：规范→计划→任务→收敛 的产物链与检查。 |
| `tools/sql_guard.py` | SQL 标识符 allowlist（防 B608：只允许显式白名单的 schema/表/列名）。 |
| `tools/stale_verify.py` | 核验 50 条 stale 里哪些是误判（只读）。 |
| `tools/strategy_health_weekly.py` | Phase 6-B：Strategy Health 周报生成 CLI（只读 PG → 原子写 latest.json）。 |
| `tools/subscription_smoke.py` | G3 订阅全流程演练脚本（P3.10-lite · O-C 工位 · WO-FS-133）。 |
| `tools/supply_alert.py` | kanban 工作供给断流告警（R4）。 |
| `tools/sync_pipeline_to_strategies.py` | E5 卡墙↔收编流水线回写工具。 |
| `tools/t1_ab.py` | T1/T2 输出预算/契约 A/B：同一 prompt 对比 num_predict 与输出顺序。 |
| `tools/t1t2_capture.py` | T1/T2 A/B trace 采集与受控归档（2026-11-01 WO-T1T2-CAPTURE-20261031）。 |
| `tools/t1t2_metrics.py` | T1/T2 A/B 指标只读聚合（2026-11-01 WO-T1T2-METRICS-20261031）。 |
| `tools/task_board_audit.py` | 任务板对账（只读）：找出「已合并未关单/无分支/提交未合并/无 worktree」等状态漂移。 |
| `tools/task_board_stale.py` | 任务板 stale 清理（默认 dry-run；--apply 需 --yes 且仅限安全类）。 |
| `tools/task_ledger_reconcile.py` | task_ledger_reconcile.py — 任务账本对账工具（W2，2026-10-31，工单 K-ORG-20261031-LEDGERRECON）。 |
| `tools/test_acad1_bridge_reconcile.py` | ACAD1→D1 桥对账器测试（2026-11-16 WO-ACAD1-D1-RECONCILE）。 |
| `tools/test_acad1_pool_align.py` | 按池对齐工具测试（2026-11-16 WO-POOL-ALIGN）。 |
| `tools/test_acad1_pool_bridge.py` | ACAD1 → D1 桥的规则测试（2026-11-16 WO-ACAD1-D1-BRIDGE）。 |
| `tools/test_acad_d4_freeze_check.py` | test_acad_d4_freeze_check.py — D4 冻结对账工具测试。 |
| `tools/test_acad_d4_tiebreak.py` | test_acad_d4_tiebreak.py — D4 tie-break 策略模拟测试。 |
| `tools/test_academy_research.py` | 研究院课题与 Worker 阶段绑定测试。 |
| `tools/test_academy_summary_health.py` | summary 独立只读路径及健康状态。 |
| `tools/test_acceptance_check.py` | 验收清单检查器测试（2026-11-16 WO-ACCEPTANCE-CHECK）。 |
| `tools/test_ai_onboard.py` | — |
| `tools/test_approval_inbox.py` | — |
| `tools/test_audit_p1_observability.py` | — |
| `tools/test_audit_strategy_acceptance.py` | — |
| `tools/test_audit_training_candidates.py` | — |
| `tools/test_auditfix_regressions.py` | 审计 A 修复回归测试（K-QUANT-20261026-AUDITFIX）。 |
| `tools/test_baseline.py` | 测试失败基线工具 v0：跑核心套件、记录基线、对比上次（不修改测试）。 |
| `tools/test_browser_verify.py` | — |
| `tools/test_build_console_data.py` | test_build_console_data.py — 导出器的卡片计数口径（2026-11-25 t19 回归网）。 |
| `tools/test_change_gate.py` | change_gate 单测：快照/回归/回滚。 |
| `tools/test_char_audit.py` | 同形字符审计测试（2026-11-16 WO-CHAR-AUDIT）。 |
| `tools/test_check_ports_json.py` | check_ports.py 单测：JSON 契约 + 2026-10-26 strict 语义拆分回归。 |
| `tools/test_codebase_intel.py` | — |
| `tools/test_comm_zhuge_debate.py` | L5 辩论字段单测（fake 模块）。 |
| `tools/test_comm_zhuge_grounding.py` | L5 comm_zhuge grounding 单测（P1-1）。 |
| `tools/test_comm_zhuge_quant.py` | L5 量化资料注入单测（fake grounding/subprocess，不联网）。 |
| `tools/test_comm_zhuge_wargame.py` | L5 兵棋字段单测（fake 模块，不联网）。 |
| `tools/test_console_server_close.py` | test_console_server_close.py — S1-1（2026-11-25）结案请求校验用例。 |
| `tools/test_council_route.py` | test_council_route.py — 议会厅路由器测试。 |
| `tools/test_credential_catalog.py` | — |
| `tools/test_credential_catalog_local.py` | — |
| `tools/test_credential_store.py` | — |
| `tools/test_credential_store_harden.py` | 凭据库加固测试（WO-CRED-HARDEN-20261028）。 |
| `tools/test_curated_keep_prev.py` | EXEC-R17 单测：refresh_curated.py 的 --keep-prev / --from-tmp / 缩水护栏。 |
| `tools/test_d1_daily_batch.py` | D1 日终批量裁决+交棒 测试（2026-11-16 WO-D1-DAILY-BATCH）。 |
| `tools/test_d1_raw_pit_audit.py` | D1 raw/decision_id/PIT 只读审计 CLI 测试（K-ORG-20261101-D1RAWPIT）。 |
| `tools/test_d1_t1_check.py` | P0-05 T+1 检查工具测试（2026-11-16）。 |
| `tools/test_d1_write_slo.py` | 写接口 SLO 补测工具测试（2026-11-16 WO-D1-WRITE-SLO）。 |
| `tools/test_d2_gates.py` | D2 门禁工具单测：ruff ratchet 解析/diff、夜跑基线解析/diff。 |
| `tools/test_daily_report.py` | tools/test_daily_report.py — 投研日报 v1 测试（B 席 health-module 交付）。 |
| `tools/test_deep_shell.py` | 深屏骨架推广契约：/picks.html 静态接入 + /strategies 生成器接入。 |
| `tools/test_delivery_ledger.py` | §6.2 交付台账工具单测。 |
| `tools/test_dep_age_check.py` | O8 P3b 依赖年龄检查单测（不联网）。 |
| `tools/test_derive_capabilities.py` | test_derive_capabilities.py — 能力卡派生与部门职责映射的用例（不写盘、不调模型）。 |
| `tools/test_dev_acceptance_audit.py` | O4 验收独立性审计单测。 |
| `tools/test_devtask_close.py` | CMP-990: devtask close/archive 非删除收口回归（沙箱）。 |
| `tools/test_devtask_close_p1fix.py` | CMP-992 P1 修复回归（沙箱 rev2-p1fix）。 |
| `tools/test_devtask_p2bounds.py` | CMP-1037 P2 参数边界加固回归（沙箱 p2bounds，基线 = 生产 v2 fa77307d）。 |
| `tools/test_devtask_tasks_save.py` | devtask._save 并发安全单测（K-QUANT-20261026-DEVTASKSAVE）。 |
| `tools/test_diagnostics.py` | O7 diagnostics 单测（不依赖真实服务）。 |
| `tools/test_diagnostics_hermes_probe.py` | diagnostics 8787 探针统一单测（2026-10-31 WO-M4-ENFORCE-PROBE-20261031）。 |
| `tools/test_dispatch_proxy.py` | L1 代批的用例（2026-11-25，老田授权）。全走临时队列。 |
| `tools/test_dispatch_status.py` | 每日任务状态检查测试（2026-11-16 WO-DISPATCH-STATUS）。 |
| `tools/test_dispatch_suggest.py` | test_dispatch_suggest.py — 派单 AI 路由建议的判据测试（2026-11-27）。 |
| `tools/test_dispatch_task.py` | test_dispatch_task.py — 派单队列与分级审批的用例（2026-11-25）。 |
| `tools/test_doc_sync_probe.py` | doc_sync_probe 测试（2026-11-16 WO-DOC-SYNC-PROBE）。 |
| `tools/test_dual_ui.py` | 双版本 UI 契约：浅色驾驶舱 6 导航/亮对话 + 深色深屏互链。 |
| `tools/test_durable_workflow.py` | — |
| `tools/test_e2e_run.py` | O5 E2E 运行器单测（不跑真实 e2e）。 |
| `tools/test_eol_tools.py` | EOL 收口两个工具的用例测试（临时 git 仓，不碰主仓）。 |
| `tools/test_eval_harness.py` | — |
| `tools/test_events_profile.py` | 事件资料测试（2026-11-16 WO-EVENTS-PROFILE）。 |
| `tools/test_execution_watchdog.py` | R3 失败必响巡检单测（联动层一期 T3）。 |
| `tools/test_export_nav.py` | nav.js 生成物回归：不再内联 style/hex，class + nav.css。 |
| `tools/test_export_page_linkage.py` | 联动矩阵生成器测试。 |
| `tools/test_extension_lint.py` | O3 扩展 manifest 校验器单测。 |
| `tools/test_extension_manifest_audit.py` | O3-P2 对账工具单测。 |
| `tools/test_factor_bridge.py` | I1 / I2 回归测试。 |
| `tools/test_factor_bridge_i34.py` | I3/I4 与验收器的回归测试 |
| `tools/test_finance_profile.py` | F1 基本面画像测试（2026-11-16 WO-FIN-PROFILE）。 |
| `tools/test_gate_inherited_lint.py` | KNOWN_INHERITED_RED 清单的 lint：让清单自己也被闸管（2026-12-12 t41）。 |
| `tools/test_glm_retry_probe.py` | glm_retry_probe 两阶段单测（K-QUANT-20261026-GLMPROBE2）。 |
| `tools/test_grounding_guard.py` | — |
| `tools/test_huangzhong_1104_finalize.py` | 黄忠 11-04 终版回执生成器 单测（tmp 夹具；不碰真实 deliverables/work/）。 |
| `tools/test_huangzhong_1104_preflight.py` | 黄忠 11-04 复核 preflight 工具单测（tmp 夹具 + fake _run，不依赖真实数据）。 |
| `tools/test_huangzhong_1104_receipt.py` | 黄忠 11-04 回执自动生成器单测（tmp 夹具 + fake _run/_log）。 |
| `tools/test_huangzhong_1104_run.py` | huangzhong_1104_run.py 单测（fake _run，不真实执行子工具、不写 work/）。 |
| `tools/test_huangzhong_accept.py` | 黄忠验收工具单测（fake git/证据，不联网）。 |
| `tools/test_huangzhong_blind_audit.py` | 黄忠盲审抽样包生成器单测（tmp 夹具 + fake _run，不碰真实 work/、不落 deliverables）。 |
| `tools/test_huangzhong_blocking_sim.py` | 黄忠阻断分级模拟（P3-D · WO-HZ-BLOCKSIM-20261101）单测。 |
| `tools/test_huangzhong_brief.py` | 黄忠每日简报工具单测（tmp 夹具；不碰真实 work/ 与 deliverables）。 |
| `tools/test_huangzhong_cert_lifecycle.py` | 黄忠认证生命周期 dry-run 工具单测（tmp 夹具；不碰真实 work/ 与 deliverables）。 |
| `tools/test_huangzhong_corpus.py` | 黄忠验收语料库与一致性基准 单测（tmp 夹具；不碰真实 work/ 与 deliverables）。 |
| `tools/test_huangzhong_coverage_trend.py` | WO-HZ-COVTREND-20261031 单测：黄忠覆盖率趋势与 11-04 投影工具（tmp 夹具，不碰真实数据）。 |
| `tools/test_huangzhong_daily.py` | 黄忠 W1 单测：样例文档在位 + 每日观察/周报工具 + 日更验收事件联动。 |
| `tools/test_huangzhong_defect_classify.py` | 黄忠缺陷分类与周报单测（tmp 夹具，只读数据源，零网络）。 |
| `tools/test_huangzhong_drill.py` | huangzhong_drill.py 单测（tmp 夹具，不写真实 work/、不碰生产证据/历史）。 |
| `tools/test_huangzhong_evidence_lint.py` | 黄忠验收单证据 schema lint 单测（tmp 夹具，绝不触碰真实 work/ 或 deliverables）。 |
| `tools/test_huangzhong_evidence_refresh.py` | huangzhong_evidence_refresh 单测（不跑真实 pytest/红队）。 |
| `tools/test_huangzhong_go_no_go.py` | 黄忠 11-04 Go/No-Go 决策工具单测（tmp 夹具，不读真实 work/、不写真实 deliverables）。 |
| `tools/test_huangzhong_grade.py` | 黄忠 W1 批改工具单测（临时提交目录，不联网）。 |
| `tools/test_huangzhong_health.py` | huangzhong_health.py 单测（tmp 夹具 + fake _run；不读真实 work/、不写盘）。 |
| `tools/test_huangzhong_health_alert.py` | huangzhong_health_alert.py 单测（tmp 夹具 + fake _run；不跑真实 health、不写生产 alerts）。 |
| `tools/test_huangzhong_impact.py` | 黄忠变更影响面验证工具单测（tmp 夹具 + fake _run，绝不跑真实 git/测试/写 work/）。 |
| `tools/test_huangzhong_incidents.py` | 黄忠事故台账工具单测（tmp 夹具，零网络，不触碰真实 work/ 台账）。 |
| `tools/test_huangzhong_ops.py` | 黄忠运维 CLI 单测（tmp 夹具，绝不触碰真实 work/ 或 dev_events）。 |
| `tools/test_huangzhong_peer_verify.py` | huangzhong_peer_verify.py 单测（tmp 夹具；不读真实 work/、不写真实 deliverables）。 |
| `tools/test_huangzhong_perf_signal.py` | huangzhong_perf_signal.py 单测（tmp 夹具 + fake _http；**禁用真实网络**）。 |
| `tools/test_huangzhong_policy.py` | 黄忠策略即代码（P1-A · WO-HZ-POLICY-AS-CODE-20261031）单测。 |
| `tools/test_huangzhong_review.py` | 黄忠认证 v2 六条复核工具单测（tmp 夹具，不依赖真实 work/）。 |
| `tools/test_huangzhong_risk_coverage.py` | WO-HZ-RISKCOV-20261031 单测：黄忠风险加权覆盖率（fake _run + tmp 夹具，不碰真实数据）。 |
| `tools/test_huangzhong_security_signal.py` | 黄忠安全扫描信号（P2-E · WO-HZ-SEC-20261031）单测。 |
| `tools/test_ide_fs.py` | — |
| `tools/test_infra_2wk.py` | 工程基建 2 周项单测：日志轮转 + 测试基线工具。 |
| `tools/test_jev_backfill_parallel.py` | 2026-12-09 代码审查回归锁：积压清理执行器的写库契约与 deadline 闸。 |
| `tools/test_jev_night_preflight_wrapper.py` | 2026-11-07 复盘执行项②：preflight wrapper env「入口×开关」矩阵校验回归。 |
| `tools/test_jev_night_window.py` | jev_night 时间窗回归（K-ORG-20261025-JEVNIGHT）。 |
| `tools/test_jev_review_min.py` | jev_review_min 回归测试。 |
| `tools/test_jev_sentinel.py` | O3 哨兵单测：四查各自违规/放行 + rc 语义 + 告警开关。 |
| `tools/test_keypool_status.py` | — |
| `tools/test_legion_tri_party_material_version.py` | 会议材料指纹和并发确认的离线反例。 |
| `tools/test_legion_tri_party_meeting.py` | 三方会议阶段一离线测试：不触网、不启动服务、不创建工单。 |
| `tools/test_legion_worker.py` | — |
| `tools/test_litellm_route.py` | — |
| `tools/test_mcp_security_check.py` | D4：MCP 安全自查工具单测。 |
| `tools/test_memory_rag.py` | — |
| `tools/test_merge_rc_split.py` | T53 单测：merge_parquet 退出码拆分（rc=4 合法空目录 / rc=1 结构冲突）+ 调用侧按码分流。 |
| `tools/test_merge_window_run.py` | Merge 窗口批处理测试（2026-11-16 WO-MERGE-WINDOW）。 |
| `tools/test_mission_evolver.py` | — |
| `tools/test_mission_evolver_quality.py` | — |
| `tools/test_mission_mvp.py` | — |
| `tools/test_mission_planner_exact.py` | — |
| `tools/test_mission_worker.py` | — |
| `tools/test_mission_worker_check_edge.py` | — |
| `tools/test_mission_worker_cmd_guard.py` | — |
| `tools/test_model_allocator.py` | — |
| `tools/test_model_dialog_catalog.py` | — |
| `tools/test_nav_skip_order.py` | skip link 必须在统一顶栏之前（真实 Tab 顺序回归）。 |
| `tools/test_nav_syntax.py` | nav.js 生成物语法烟测（Node 可用时执行；避免浏览器整栏静默失效）。 |
| `tools/test_navroot_dedup.py` | WO-NAVROOT-DEDUP-20261031 回归测试：导航门分支感知 + devtask GATES 单一定义。 |
| `tools/test_night_batch_stall.py` | night_batch 无推进退避重试 + 2026-10-25 EXEC-R13 超时改造回归。 |
| `tools/test_night_dep_age.py` | O8 P3c 夜跑 dep_age 段单测（不联网）。 |
| `tools/test_ollama_lock_deadline.py` | OS-FIX-JEVLOCK-20261026：ollama_lock.tick 阻塞上限回归。 |
| `tools/test_ollama_rag_smoke.py` | — |
| `tools/test_onboarding_approval.py` | test_onboarding_approval.py — 入职核查与审批分级用例（2026-11-25）。 |
| `tools/test_os_entry_ui_state.py` | OS entry Week2 契约：tokens/状态模板/键盘入口。 |
| `tools/test_p0_eval_runner.py` | P0 eval judge 规则回归：拒绝答案不应被 citation_required 误判。 |
| `tools/test_p0_shadow_guard.py` | p0_shadow_guard 单测（P0-5）。 |
| `tools/test_p0_trace.py` | p0_trace 单测（P0-6）：离线、无 Phoenix 依赖。 |
| `tools/test_p1_closed_loop.py` | 端到端闭环演练（合成数据、临时仓库；不碰生产账本）。 |
| `tools/test_p1_rag_observe.py` | p1_rag_observe 单测（离线，临时 JSONL）。 |
| `tools/test_page_shell.py` | W1 PageShell v1 契约。 |
| `tools/test_page_shell_gen.py` | PageShell v2 生成器契约。 |
| `tools/test_page_shell_w4.py` | W4 PageShell adopted/redirect 契约。 |
| `tools/test_paper_dual.py` | 模拟仓深色工作台与双版本 UI 规范的契约。 |
| `tools/test_paper_simple.py` | P0 /paper 首屏减法契约。 |
| `tools/test_phoenix_start.py` | Phoenix 自启幂等化单测（不联网、不真起进程）。 |
| `tools/test_picks_simple.py` | P2 /picks 默认精简契约。 |
| `tools/test_plan_status_lint.py` | test_plan_status_lint.py — 计划 STATUS lint 测试（tmp 假计划目录，不写真实 docs/plans）。 |
| `tools/test_planner_map2.py` | — |
| `tools/test_planner_paths_v3.py` | — |
| `tools/test_planner_paths_v4.py` | — |
| `tools/test_planner_rules.py` | — |
| `tools/test_portal_keepalive.py` | 门户族保活脚本测试（2026-11-16 WO-PORTAL-KEEPALIVE）。 |
| `tools/test_post_commit_event.py` | post-commit 事件适配器测试。 |
| `tools/test_product_metrics.py` | — |
| `tools/test_project_wiki.py` | project_wiki 生成器契约。 |
| `tools/test_prompt_identity_consistency.py` | prompt 身份一致性强约束（2026-11-25 t9）。 |
| `tools/test_push_challenge_cards.py` | test_push_challenge_cards.py — push_challenge_cards 的机检断言（2026-11-25）。 |
| `tools/test_q2_probe.py` | Q2 健康探针：成功/失败不假绿。 |
| `tools/test_q2_slo_alert.py` | Q2 SLO 告警：acad1 ok；data-warehouse 未达标必须 alert。 |
| `tools/test_quality_scale_check.py` | O2 质量分级检查器单测。 |
| `tools/test_quant_redteam_ops.py` | P2 单测：量化只读（fake MCP）+ 红队定时（fake responder/临时账本）。 |
| `tools/test_r2fix_guards.py` | K-QUANT-20261026-R2FIX：畸形上游输入守卫回归测试。 |
| `tools/test_rebuild_academy_source_snapshot.py` | — |
| `tools/test_redteam_rotation.py` | 诸葛亮红队每日轮转：计划任务命令不变（--limit 2），代码每天换下一组。 |
| `tools/test_redteam_weekly_empty.py` | 红队周报空窗口回归：无运行记录时不得把列表传给 %d。 |
| `tools/test_req_lines_check.py` | O8 P2 分线 lock 校验器单测。 |
| `tools/test_research_dispatch.py` | 投研派活器 v2 测试（2026-11-16 WO-RESEARCH-DISPATCH v2）。 |
| `tools/test_resolver.py` | W1 resolver：7 组合引用全解析台账（分母锁防静默扩/缩）；未知引用不假绿。 |
| `tools/test_retro_brief.py` | R5 复盘回流生成器单测。 |
| `tools/test_risk_panel.py` | 风控三席测试（2026-11-17 WO-RISK-PANEL）。 |
| `tools/test_run_contract_view.py` | O6 P1 只读派生单测（不依赖真实 trace DB）。 |
| `tools/test_run_contract_view_p2d.py` | O6 P2d：run_contract_view 任务级聚合单测。 |
| `tools/test_sandbox_verify.py` | — |
| `tools/test_seat_capability_inject.py` | 三席位能力/技能卡结构测试。 |
| `tools/test_seat_evidence_packet.py` | seat_evidence_packet 单测（K-QUANT-20261026-TFEVID）。 |
| `tools/test_seat_landing.py` | test_seat_landing.py — 全编制落地判据用例（2026-11-25）。 |
| `tools/test_seat_memory_sync.py` | test_seat_memory_sync.py — 三层记忆装配器测试。 |
| `tools/test_seat_router.py` | — |
| `tools/test_seat_router_ops.py` | — |
| `tools/test_seat_system_audit.py` | test_seat_system_audit.py — 席位完整性审计工具测试。 |
| `tools/test_seat_write_guard.py` | seat_write_guard 检测层单测（TFGUARD）。 |
| `tools/test_security_gate.py` | — |
| `tools/test_security_gate_iter.py` | — |
| `tools/test_security_gate_vendor.py` | — |
| `tools/test_sentiment_profile.py` | N1 舆情资料测试（2026-11-16 WO-SENT-PROFILE）。 |
| `tools/test_spec_flow.py` | — |
| `tools/test_strategies_simple.py` | P1 /strategies 分组折叠契约。 |
| `tools/test_sync_pipeline_to_strategies.py` | sync_pipeline_to_strategies 单测：全 tmp_path 替身，禁碰真实 portal/strategies.json。 |
| `tools/test_t2_manual.py` | — |
| `tools/test_t2_manual2.py` | — |
| `tools/test_tianfeng_dispatch.py` | tianfeng_dispatch 派工回执台账单测（TFEXEC）。 |
| `tools/test_trace_chain.py` | shadow -> paper pending/fill -> performance 的离线追踪链验证。 |
| `tools/test_trace_log.py` | — |
| `tools/test_trace_ops.py` | trace_ops 单测：汇总/告警，不打 Phoenix。 |
| `tools/test_trader_plan.py` | tools/test_trader_plan.py — Trader 层单测（2026-11-17 WO-TRADER-PLAN）。 |
| `tools/test_ui_keyboard_audit.py` | ui_keyboard_audit 单测。 |
| `tools/test_ui_palette.py` | Week3 命令面板/密度/键盘审计契约。 |
| `tools/test_ui_ux_audit.py` | ui_ux_audit 单测（离线）。 |
| `tools/test_ui_visual_baseline.py` | ui_visual_baseline 单测（不启动浏览器）。 |
| `tools/test_ui_visual_gate.py` | 组件视觉基线 warn-only 门契约。 |
| `tools/test_volume_backtest.py` | 量能信号回放测试（2026-11-16 WO-VOL-BACKTEST）。 |
| `tools/test_volume_profile.py` | 量能画像测试（2026-11-16 WO-VOLUME-PROFILE）。 |
| `tools/test_weekly_dep_triage.py` | O8 P3d 依赖 triage 周报段单测（不联网）。 |
| `tools/test_wip_check.py` | §6.2 WIP 检查单测。 |
| `tools/test_worker_eligibility.py` | — |
| `tools/test_worker_llm_parse.py` | — |
| `tools/test_zhuge_autorespond.py` | test_zhuge_autorespond.py — AI 答复生成器的判据与解析用例（不调模型）。 |
| `tools/test_zhuge_brief_digest.py` | 两期摘要器契约：P4 折叠、去内部 source、晨/晚报切换、长度上限。 |
| `tools/test_zhuge_brief_push.py` | zhuge_brief_push dry-run 契约：默认不发送、只校验快照。 |
| `tools/test_zhuge_brief_push_retry.py` | test_zhuge_brief_push_retry.py — S0-1（2026-11-25）重试与落盘用例。 |
| `tools/test_zhuge_brief_snapshot.py` | zhuge_brief_snapshot 单测（K-QUANT-20261026-ZHUGESNAP）。 |
| `tools/test_zhuge_c1_decisions.py` | zhuge_c1_decisions 单测（C1 ↔ 决策记录，离线）。 |
| `tools/test_zhuge_c3_decisions.py` | zhuge_c3_decisions 单测（C3 采纳 ↔ 决策记录，离线）。 |
| `tools/test_zhuge_carrier_switch.py` | zhuge_carrier_switch.ps1 干跑用例（不联网、不改配置）。 |
| `tools/test_zhuge_challenge.py` | zhuge_challenge 单测（WO-LEGION-ZHUGE-CHALLENGE-20261027 / C1）。 |
| `tools/test_zhuge_challenge_model.py` | zhuge_challenge_model 单测（P2 真模型质询，2026-10-27）。 |
| `tools/test_zhuge_debate.py` | P2 三席辩论单测（确定性，不联网）。 |
| `tools/test_zhuge_decision_record.py` | zhuge_decision_record v0 单测（离线，临时仓库）。 |
| `tools/test_zhuge_evidence.py` | zhuge_evidence 单测（P0-2/P0-3）。 |
| `tools/test_zhuge_grounding.py` | zhuge_grounding 单测（P1-1）。离线：临时 docs + mock post。 |
| `tools/test_zhuge_mcp_server.py` | zhuge_mcp_server 单测（P0-1）。 |
| `tools/test_zhuge_memory.py` | zhuge_memory v0 单测（离线，临时仓库）。 |
| `tools/test_zhuge_p1.py` | P1 接线：RAG auto / decisions→memory seed / MCP 只读工具存在。 |
| `tools/test_zhuge_p1_567.py` | P1-6/P1-7 离线单测：规划分解 + 自我反思（不联网/不调模型）。 |
| `tools/test_zhuge_p1x.py` | P1X：RAG 自动重建 + 引用评分契约。 |
| `tools/test_zhuge_rag.py` | zhuge_rag BM25 v0 单测（离线，临时 docs）。 |
| `tools/test_zhuge_redact.py` | P1-8 修复单测：L5 输出内部路径脱敏。 |
| `tools/test_zhuge_redteam.py` | P1-8 红队判定器离线单测（fake responder，不调模型）。 |
| `tools/test_zhuge_suggestion_map.py` | 建议→决策映射 v1：决策记录 suggestion_ids + brief 精确 join（临时仓库）。 |
| `tools/test_zhuge_tool_router.py` | L5 只读工具编排：URL 取证 / MCP 意图 / 无意图不调用。 |
| `tools/test_zhuge_wargame.py` | P2 兵棋单测（确定性，不联网）。 |
| `tools/tests/conftest.py` | tools 测试默认隔离宿主 watch 环境（与 agent_platform/tests/conftest.py 同口径）。 |
| `tools/tests/paper_trade_temporal_suppress_check.py` | paper_trade v2 行为检查（手动脚本，非 pytest 用例）：决策时点定价（I1）+ 抑制令感知。 |
| `tools/tests/suppress_review_check.py` | 抑制令闭环的行为检查（手动脚本，非 pytest 用例）。 |
| `tools/tests/test_a0_patrol_bridge_stale.py` | scan_bridge_stale / patrol bridge 键 的回归测试（审批单 §3 六条门禁）。 |
| `tools/tests/test_a0_patrol_decision.py` | a0_patrol 决策记忆最小修复测试（P1-5 W4，2026-10-31）。 |
| `tools/tests/test_acad1_candidate_preflight.py` | ACAD1 候选生成门预检测试（WO-ACAD1-PREFLIGHT-20261031）。 |
| `tools/tests/test_acad1_pool_adapter.py` | acad1_pool_adapter：ACAD1 池只读适配器离线单测（临时 parquet 夹具，不依赖生产数据仓）。 |
| `tools/tests/test_acad1_pool_bridge.py` | tools/acad1_pool_bridge.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 11 个文件）。 |
| `tools/tests/test_acad1_v2_export.py` | acad1_v2_export 测试（WO-ACAD1-BRIDGE-EXPORT-20261101）。 |
| `tools/tests/test_academy_activation4.py` | B 激活 4 席：能力卡定义/触发/工具属性测试（2026-10-29）。 |
| `tools/tests/test_academy_ledger_check.py` | academy_ledger_check 单测（2026-10-30 P99）。 |
| `tools/tests/test_agent_census_parse.py` | agent_census 时间解析：ISO 带时区/微秒不再 silent-except。 |
| `tools/tests/test_agent_census_status.py` | 系统态势卡的纯函数测试（K-ORG-20261026-BOARD2）。 |
| `tools/tests/test_agent_daily_on_demand.py` | on_demand 证据类型单测（K-ORG-20261026-AGENTHEALTH2）。 |
| `tools/tests/test_agent_daily_port.py` | agent.daily 端口证据接线单测（K-ORG-20261026-AGENTHEALTH）。 |
| `tools/tests/test_agent_obs_export.py` | tests for tools/agent_obs_export.py（OTel GenAI 形态导出）。 |
| `tools/tests/test_alerts_shadow_pythonw.py` | alerts_shadow 在 pythonw（sys.stdout is None）下的响应回归（2026-11-25）。 |
| `tools/tests/test_alpha101_engine.py` | tools/tests/test_alpha101_engine.py · Alpha101 表达式引擎单测。 |
| `tools/tests/test_answer_card.py` | AnswerCard v1 契约测试（统一研发计划本周 #3 / 答案卡方案 P0）。 |
| `tools/tests/test_answer_eval.py` | 答案侧评测测试（task-171，离线/mock：不真调 ollama/LLM）。 |
| `tools/tests/test_api_jev_incremental.py` | 增量事件流（since/cursor）测试：纯函数 + 临时 news.db 集成。 |
| `tools/tests/test_api_kb_qa.py` | api_kb_qa（知识库问答 HTTP handler 预接线）契约测试 —— 不调真实 LLM、不启动/重启服务。 |
| `tools/tests/test_api_learning_conclusions.py` | W3-3b 学习结论 API（/api/learning/conclusions）契约测试 —— 不依赖 8091 重启。 |
| `tools/tests/test_api_learning_tool_intel.py` | 工具情报库只读 API 测试（task-161 / W3，不依赖 8091 在线）。 |
| `tools/tests/test_apply_hermes_patches.py` | 补丁应用器的回归用例（2026-11-21 t22）。 |
| `tools/tests/test_approval_audit.py` | 审批抽样审计：样本固定、全 approved 风险可见、JSON 纯。 |
| `tools/tests/test_attribution_repair.py` | 归因缺口修复映射单测（2026-10-29）。 |
| `tools/tests/test_audit_suppression_20261116.py` | 审查 95e9f5dfa 时发现的可疑点验证（2026-11-16）。 |
| `tools/tests/test_auto_rebuild_ide_bundle.py` | IDE bundle 自动重建单测（2026-10-29 并发修复 → 2026-10-31 Phase2 去 tracked）。 |
| `tools/tests/test_b1_horizon_analysis.py` | b1_horizon_analysis 单元测试。 |
| `tools/tests/test_b1_mom21_residual_ic.py` | b1_mom21_residual_ic 的截面正交化单元测试。 |
| `tools/tests/test_b1_prior_directions.py` | tools/tests/test_b1_prior_directions.py · B1 先验方向重定义单测。 |
| `tools/tests/test_bailian_eval.py` | tools/tests/test_bailian_eval.py · W17 百炼部署后评测（离线/mock）单元测试。 |
| `tools/tests/test_baseline_registry_contract.py` | tools/test_baseline.py 的分母口径 + huangzhong_accept 的「登记抵扣」契约（2026-11-21）。 |
| `tools/tests/test_batch1_audit.py` | BATCH1 回归：posterior 导出契约、T+1 信号日口径、覆盖率/门控字段。 |
| `tools/tests/test_batch_backlog_level.py` | batch_backlog 判级单测（K-ORG-20261026-BACKLOGDUTY）。 |
| `tools/tests/test_book_batch_test.py` | tools/tests/test_book_batch_test.py · 批量四关初筛（tools/research/book_batch_test.py）单元测试。 |
| `tools/tests/test_bt_harness.py` | 统一回测口径 bt_harness 契约测试（合成行情，不依赖真实数据仓）。 |
| `tools/tests/test_build_catalog_factor_library.py` | build_catalog._scan_factor_library 单测（2026-11-05 factor_list 静态资产登记）。 |
| `tools/tests/test_build_console_data.py` | tools/build_console_data.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 6 个文件）。 |
| `tools/tests/test_build_data_lineage.py` | build_data_lineage / verify_data_lineage_coverage 的契约测试。 |
| `tools/tests/test_build_dw_check_stdin.py` | build_dw_prototype --check 的子进程 stdin 回归用例（2026-11-25）。 |
| `tools/tests/test_build_dw_prototype.py` | — |
| `tools/tests/test_build_persona.py` | tools/build_persona.py 单测（2026-11-29 诸葛亮补，v3 计划 B1 第 5 个文件）。 |
| `tools/tests/test_bundle_bootstrap.py` | K-ORG-20261031-BUNDLEB5：bundle_bootstrap 幂等/失败可见/无写入测试。 |
| `tools/tests/test_bundle_phase2_dryrun.py` | K-ORG-20261031-BUNDLEP2：bundle Phase2 dry-run 规划器测试（只读/零写入）。 |
| `tools/tests/test_bundle_phase2b.py` | K-ORG-20261031-BUNDLEP2B：bundle Phase2-B（原地去 tracked）落地状态单测。 |
| `tools/tests/test_c6_attribution.py` | C6 归因修复映射 + devtask 署名强制单测（2026-10-29）。 |
| `tools/tests/test_c6_paper.py` | C6 paper 指标测试（2026-10-30 WO-INV-PAPER-OBS）。 |
| `tools/tests/test_candidate_evidence_guard.py` | candidate_evidence_guard：W3 候选证据包只读校验器测试（全离线 mock）。 |
| `tools/tests/test_candidate_generation_guard.py` | 候选池生成层门测试（WO-CAND-GEN-GUARD-20261031 / WO-GUARD-PROVENANCE-20261101）。 |
| `tools/tests/test_card_apply_round2.py` | 100 卡 apply+merge 执行验证测试（task-99）。 |
| `tools/tests/test_card_concept_fix.py` | 2 张 CP3 卡概念对齐修复测试（task-121）。 |
| `tools/tests/test_card_decisions_round2.py` | 100 卡建议 decisions 二轮 dry-run 测试（task-97）。 |
| `tools/tests/test_card_decisions_suggested.py` | 建议 decisions + dry-run 预览（wave19 BF）回归测试。 |
| `tools/tests/test_card_dedupe.py` | 「涨停密码」重复卡合并执行测试（task-105）。 |
| `tools/tests/test_card_from_units.py` | S5 草稿→学习卡候选测试（task-130）。 |
| `tools/tests/test_card_merge.py` | 学习卡合并工具（card_merge）回归测试。 |
| `tools/tests/test_card_precheck.py` | 学习卡机器预审（card_precheck）回归测试。 |
| `tools/tests/test_card_precheck_laomu.py` | card_precheck_laomu：清洁/领域门/去重/预审统计。 |
| `tools/tests/test_card_precheck_v3.py` | 第二轮 40 候选机器预审（card_precheck_v3）回归测试。 |
| `tools/tests/test_card_proposal.py` | 建议学习卡审核稿（card_proposal）回归测试。 |
| `tools/tests/test_card_proposal_v2.py` | 零卡主题概念卡候选（card_proposal_v2）回归测试。 |
| `tools/tests/test_card_proposal_v3.py` | 学习卡第二轮扩卡（card_proposal_v3）回归测试。 |
| `tools/tests/test_card_proposal_v4.py` | 学习卡第三轮扩卡候选测试（task-126）。 |
| `tools/tests/test_card_quality_audit.py` | 学习卡质量复核测试（当前全量卡：607 张；2026-11-09 更新）。 |
| `tools/tests/test_card_review.py` | 学习卡审核工作流（card_review）回归测试。 |
| `tools/tests/test_card_review_page.py` | 学习卡审核页（wave21 CD）回归测试。 |
| `tools/tests/test_card_revision.py` | 学习卡 revise 修订建议（card_revision）回归测试。 |
| `tools/tests/test_card_revision_apply.py` | 学习卡修订落地（card_revision_apply）回归测试。 |
| `tools/tests/test_card_revision_round2.py` | 第二轮 45 张 revise 修订建议稿测试（task-111）。 |
| `tools/tests/test_card_round2rev_apply.py` | 学习卡第二轮 revise 落地执行测试（task-115）。 |
| `tools/tests/test_card_round3_apply.py` | 第三轮 24 候选落地测试（task-127）。 |
| `tools/tests/test_chan_asof_engine.py` | tools/tests/test_chan_asof_engine.py · W2-6b 缠论 PIT 安全引擎测试（≥5）。 |
| `tools/tests/test_chan_factor_prescreen.py` | tools/tests/test_chan_factor_prescreen.py — 缠论因子独立前筛（task-152）单元测试。 |
| `tools/tests/test_chan_factors.py` | tools/tests/test_chan_factors.py · W2-6 缠论因子单元测试（≥10）。 |
| `tools/tests/test_channel_capacity.py` | tools/tests/test_channel_capacity.py — 通道容量/限流语义复核（task-122）。 |
| `tools/tests/test_channel_limit.py` | tools/tests/test_channel_limit.py — single/multi 通道限流复核（task-119）。 |
| `tools/tests/test_check_dirty.py` | check_dirty 纯逻辑单测（2026-10-28，P15）。 |
| `tools/tests/test_check_dw_prototype_target.py` | check_dw_prototype 的 target 解析回归用例（2026-11-25 审计 D1）。 |
| `tools/tests/test_check_governance.py` | check_governance.py 的回归用例。 |
| `tools/tests/test_check_link_relpath.py` | 退层路径守卫自身的回归测试。 |
| `tools/tests/test_check_llm_binding_three_way.py` | 三方对账（org / 五角色台账 / 载体 config）测试。 |
| `tools/tests/test_check_plan_registry.py` | check_plan_registry.py 的回归用例。 |
| `tools/tests/test_check_ps1_exitcode.py` | check_ps1_exitcode 的回归用例（green-audit-1124 / t4 guard）。 |
| `tools/tests/test_check_syntax.py` | check_syntax 单测（临时 repo 夹具，禁用缓存写入）。 |
| `tools/tests/test_check_task_artifact.py` | Phase D1：evidence artifact 校验门测试。 |
| `tools/tests/test_check_tdx_total_paging.py` | `total` 分页守卫自身的回归测试。 |
| `tools/tests/test_check_tokens_drift.py` | tools/check_tokens_drift.py 回归测试（工单 UI-UNIFY-TOKENS-20261103）。 |
| `tools/tests/test_citation_retry.py` | v4 引用自检重试（citation_retry）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_citation_retry_scale.py` | citation_retry 扩样 A/B 契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_citation_verifier.py` | 引用校验器测试（task-184，离线/确定性，不联网）。 |
| `tools/tests/test_claim_priority.py` | 领取优先级：code 卡优先 + 防饿死（2026-11-30 t32）。 |
| `tools/tests/test_close_review_ledger.py` | close_review 台账闸门：入账前必须排除「未出票日」。 |
| `tools/tests/test_compare_b1_priors.py` | P0/P1/P2 对比器单元测试（合成 JSON，不读真实回测）。 |
| `tools/tests/test_composition_planned_refs.py` | W1 planned refs 登记：validate 视为可解析，但不掩盖未知引用。 |
| `tools/tests/test_concept_dedup.py` | 同 concept 重复单元审计（concept_dedup）回归测试。 |
| `tools/tests/test_concept_merge_cloud.py` | concept_merge_cloud 测试：候选对/判定/合并多源/只读（mock 云端，不触网）。 |
| `tools/tests/test_concept_merge_llm.py` | tools/tests/test_concept_merge_llm.py · 长尾概念 LLM 语义归并（W1-2c）单元测试。 |
| `tools/tests/test_concept_synonyms.py` | tools/tests/test_concept_synonyms.py · 概念命名统一/同义归并（W1-2）单元测试。 |
| `tools/tests/test_console_server.py` | tools/console_server.py 单测（2026-11-29 诸葛亮补，v3 计划 B1 第 3 个文件）。 |
| `tools/tests/test_create_eol.py` | 新建文件的行尾按 .gitattributes 归一（2026-11-30 t34）。 |
| `tools/tests/test_create_files.py` | executor 新建文件能力（2026-11-30 t33）。 |
| `tools/tests/test_curated_update_tables.py` | IDXDAILY 回归：curated 日更必须覆盖 index_daily（JEV 基准）。 |
| `tools/tests/test_d1_rollback_drill.py` | P0-03 rollback preflight tests: no production entry is touched. |
| `tools/tests/test_d1_runtime_ledger_check.py` | P0-05 runtime-ledger readiness tests: temp files only, no production writes. |
| `tools/tests/test_d1_slo_window.py` | D1 P0-02 SLO 7d 窗口采样/报告测试（无网络、无生产写入）。 |
| `tools/tests/test_daily_check_dispatch.py` | 05:30 每日检查 + 部门派单的行为测试。 |
| `tools/tests/test_daily_kb.py` | 知识库每日自动化编排器（daily_kb）回归测试。 |
| `tools/tests/test_daily_review_change.py` | tools/daily_review.py 的「实质变化 + 停滞标记」判据回归（L1-1，2026-12-12）。 |
| `tools/tests/test_daily_screening.py` | tools/tests/test_daily_screening.py — 每日筛选流水线（dry-run，不注册定时任务）。 |
| `tools/tests/test_daily_screening_report.py` | 每日筛选正式输出：日报摘要 + 门户静态 JSON（task-101）。 |
| `tools/tests/test_daily_tasks_health.py` | tools/tests/test_daily_tasks_health.py — 每日任务健康监控 + 告警（task-108）。 |
| `tools/tests/test_daily_three_ledger.py` | daily_three_ledger：日终三账快照测试（全离线 mock，不碰生产/不跑三工具）。 |
| `tools/tests/test_data_hub.py` | data_hub 单测：不联网、不写业务数据。 |
| `tools/tests/test_data_hub_ingest_gate.py` | data_hub.ingest 四道闸的用例。 |
| `tools/tests/test_dataset_schema.py` | dataset schema v0.1 + K5 登记测试（ADR-018 D6/D7 / ADR-019 D6/D7，task-24）。 |
| `tools/tests/test_datawarehouse_quality.py` | tools/tests/test_datawarehouse_quality.py — W3-1 数据仓质量遗留修复（task-146）。 |
| `tools/tests/test_db_dump_daily.py` | B4：db_dump_daily 压缩回归修复的守卫测试。 |
| `tools/tests/test_deliverable_kind.py` | 假闭环根因：建单可指定 kind + 账本区分 md-only 与 code-diff（2026-11-30 t29）。 |
| `tools/tests/test_dep_closure.py` | 依赖闭包检查器的测试（R12）。 |
| `tools/tests/test_devtask_branch_gate.py` | 质量闸作用域单测（2026-10-30 · 分支级闸）。 |
| `tools/tests/test_devtask_composition_gate.py` | P1.2 测试：组合门 + kernel guard 接入 devtask.merge / merge_preflight（ADR-015）。 |
| `tools/tests/test_devtask_gates.py` | devtask 评审门注册测试（P74：CIGATES 三道门恢复）。 |
| `tools/tests/test_devtask_git_health.py` | P140：devtask 启动级 core.bare 自愈守卫。 |
| `tools/tests/test_devtask_gov_mode.py` | P1 修正版 D0（ADR-025）：devtask GOV_MODE 四档行为矩阵回归。 |
| `tools/tests/test_devtask_help.py` | devtask 帮助入口回归测试（2026-11-06）。 |
| `tools/tests/test_devtask_kind.py` | devtask 交付物类型判定单测（2026-11-30 t21）。 |
| `tools/tests/test_devtask_merge_lock.py` | devtask 合并锁单测（2026-10-29 · 防并发 HEAD 竞争）。 |
| `tools/tests/test_devtask_merge_retry.py` | devtask merge HEAD 竞态重试单测（fake git，不跑真实合并）。 |
| `tools/tests/test_devtask_worktree_mech.py` | WO-WORKTREE-MECH-20261031 回归测试：merge 自动回收 / TTL 红灯 / 并发上限。 |
| `tools/tests/test_devtask_worktree_seed.py` | 2026-11-07 WO-GUANYU-DATASEED-20261106：devtask new 后 worktree 数据种子。 |
| `tools/tests/test_devtask_wtcheck.py` | WO-DEVTASK-WTCHECK-20261031 回归测试：W2-3 worktree 校验（audit-worktrees / list --strict）。 |
| `tools/tests/test_dispatch_attribution.py` | tools/dispatch_task.py 归因兜底单测（2026-11-30 P1-d）。 |
| `tools/tests/test_dispatch_cards_retry.py` | dispatch_daily_cards 推送重试的回归用例（2026-11-25）。 |
| `tools/tests/test_dispatch_devtask_ref_task.py` | dispatch_task 两处硬缺陷的回归网（2026-11-30，P1-c）。 |
| `tools/tests/test_dispatch_five_states.py` | 五态闭环 + legion_worker 写入 + --sync 调用点（2026-12-04 t2 · 断言 B）。 |
| `tools/tests/test_dispatch_kanban_evidence.py` | 第 4 条判据：kanban 命中即 needs_backfill（2026-11-30 t27）。 |
| `tools/tests/test_dispatch_kind_passthrough.py` | dispatch_task --devtask 透传 --kind / --allowed-paths / --acceptance（2026-11-30 t23）。 |
| `tools/tests/test_dispatch_redispatch.py` | dispatched + ref_task 空 的死状态：查证后补写或真补派（2026-11-30 t26）。 |
| `tools/tests/test_dispatch_regrade.py` | tools/dispatch_task.py `--regrade` 单测（2026-11-30 t15）。 |
| `tools/tests/test_dispatch_suggest.py` | tools/dispatch_suggest.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 10 个文件）。 |
| `tools/tests/test_dispatch_task.py` | tools/dispatch_task.py 单测（2026-11-29 诸葛亮补，v3 计划 B1）。 |
| `tools/tests/test_duplicate_key_and_empty.py` | 三层叠加造出 0 字节脚本（2026-11-30 t36）。 |
| `tools/tests/test_ensure_daily_review.py` | tools/ensure_daily_review.py 单测（2026-12-01 t37）。 |
| `tools/tests/test_eval_assets.py` | tools/tests/test_eval_assets.py — 评测资产 hash 守卫（wave15 支线 AS，轻量质量门）。 |
| `tools/tests/test_eval_audit.py` | tools/tests/test_eval_audit.py — 两阶段偏差审计（wave11 支线 AF）单元测试。 |
| `tools/tests/test_eval_registry.py` | tools/tests/test_eval_registry.py — 评测集资产化（wave14 支线 AP）单元测试。 |
| `tools/tests/test_eval_regression_gate.py` | tools/tests/test_eval_regression_gate.py · 评测回归门禁（离线）。 |
| `tools/tests/test_eval_report_header.py` | tools/tests/test_eval_report_header.py — 评测报告头工具（wave15 支线 AS）。 |
| `tools/tests/test_eval_v3_baseline.py` | tools/tests/test_eval_v3_baseline.py — 评测基线 v3 全量回归（wave21 支线 CF）。 |
| `tools/tests/test_eval_v3_merge.py` | tools/tests/test_eval_v3_merge.py — 评测集 v3 + 合并复评（wave19 支线 BG）。 |
| `tools/tests/test_event_emit.py` | R6 产线侧 emit 配方单测（tools/event_emit.py）。 |
| `tools/tests/test_events_path_cache.py` | events._master_events_file / read 性能优化回归测试（2026-12-07）。 |
| `tools/tests/test_evidence_chain_audit.py` | evidence_chain_audit：P0 evidence 链式审计器离线单测（不依赖生产 evidence）。 |
| `tools/tests/test_evolve_direction.py` | 方向防线：参数类只记账不自动提建议；未登记方向默认按参数类处理。 |
| `tools/tests/test_export_conclusions.py` | 学习结论静态导出测试（task-151，W3-3）。 |
| `tools/tests/test_factor_diagnostics.py` | 脱机因子诊断工具契约测试（WO-STRAT-FDIAG-20261101 / task-24）。 |
| `tools/tests/test_factor_gate.py` | 因子诊断准入 preflight 契约测试（WO-STRAT-FGATE-20261101 / task-27）。 |
| `tools/tests/test_factor_lib.py` | tools/tests/test_factor_lib.py · 因子库（tools/research/factor_lib.py）单元测试。 |
| `tools/tests/test_factor_lib_financial.py` | B3 PIT 财报因子（tools/research/factor_lib_financial.py）单元测试。 |
| `tools/tests/test_factor_lib_tushare.py` | tools/tests/test_factor_lib_tushare.py · Tushare factor_list 映射与 B1 批次单测。 |
| `tools/tests/test_factor_neutralize.py` | 行业+市值中性化测试。 |
| `tools/tests/test_factor_panel_validate.py` | 真实因子面板验证运行器契约测试（WO-VAL-FACTOR-20261101 / task-32）。 |
| `tools/tests/test_factor_portfolio.py` | 组合回测（中性化 book_to_market）测试。 |
| `tools/tests/test_factor_prescreen.py` | tools/tests/test_factor_prescreen.py — 学习因子四关前筛（task-150）单元测试。 |
| `tools/tests/test_factor_prior_variants.py` | P0/P1 先验版本隔离测试：P1 不得改写 P0。 |
| `tools/tests/test_factor_validate.py` | tools/tests/test_factor_validate.py — 支线 E 因子独立验证（tools/research/factor_validate.py）单元测试。 |
| `tools/tests/test_feedback_dry.py` | FEEDBACK-L0 单测：feedback_dry.run() 干跑纯只读、输出完整。 |
| `tools/tests/test_feishu_inbound_ledger.py` | 飞书入站日账采集器的回归用例（2026-11-21 t20）。 |
| `tools/tests/test_file_lock.py` | file_lock 单测（tmp 锁路径）。 |
| `tools/tests/test_flow_ledger_gate.py` | FLOW-LEDGER merge gate（2026-12-01 t41，落实 D-20261130-002 的遗留判据）。 |
| `tools/tests/test_four_gate_prep.py` | tools/tests/test_four_gate_prep.py — 四关前稳健性预检（task-154）单元测试。 |
| `tools/tests/test_full_universe_baseline.py` | 全量选股 Phase A 基线工具测试（WO-STRAT-FULL-BASE-20261102）。离线纯函数。 |
| `tools/tests/test_gate_selection_20261116.py` | gate 选取与告警去重（2026-11-16 自查）。 |
| `tools/tests/test_gen_dpo_pairs.py` | tools/tests/test_gen_dpo_pairs.py · W20 DPO 拒绝采样（离线/mock）单元测试。 |
| `tools/tests/test_gen_health_card.py` | tools/gen_health_card.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 12 个文件）。 |
| `tools/tests/test_git_hooks_eol_guard.py` | 行尾守卫回归测试（K-EOL-20261108）。 |
| `tools/tests/test_git_worktree_guard.py` | git_worktree_guard 单测（2026-10-31 P110）。 |
| `tools/tests/test_gov_ratchet.py` | P1 修正版 D0（ADR-025）：棘轮 cap 纯函数与状态读写回归。 |
| `tools/tests/test_governance_drift_alert.py` | 知识治理漂移告警（W0-4）契约测试 —— 离线，不真发飞书。 |
| `tools/tests/test_grade_approvals.py` | tools/grade_approvals.py 单测（2026-11-30 P1-b）。 |
| `tools/tests/test_guard_marker.py` | guard 标记解析（marker_mode）契约测试 —— 纯离线、不调 LLM。 |
| `tools/tests/test_guard_review.py` | guard 拦截样本人工抽查清单（wave20 CC）回归测试。 |
| `tools/tests/test_guard_threshold.py` | guard_threshold_study（guard 阈值敏感性）契约测试 —— 纯离线、不调 LLM。 |
| `tools/tests/test_guard_threshold_ab.py` | guard_threshold_ab（0.6 vs 0.7 扩样 A/B）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_guba_tri_pool.py` | F2-P2-c 单测：三池并集逻辑（零触网，池函数 mock）。 |
| `tools/tests/test_hermes_acad1_build_same_origin.py` | P1 same-origin 模式测试（task-26）：tools/hermes_acad1_build.py 的 /quant/ 页面包构建规则。 |
| `tools/tests/test_hermes_audit.py` | Hermes 使用审计：真实仓库可盘点、profile 可映射、JSON 纯。 |
| `tools/tests/test_hermes_push_health.py` | Hermes 推送健康判级单测（K-ORG-20261026-HERMESFIX）。 |
| `tools/tests/test_hk_r1_daily.py` | HK R1 每日跑批脚本单测（解析/干跑/台账表格插入，不执行真实跑批）。 |
| `tools/tests/test_hq_approvals_budget.py` | HQ-03 审批 + HQ-04 预算只读模型测试。 |
| `tools/tests/test_hq_brief.py` | HQ 数据简报：数据健康 + 挖掘信号 + 决策问题。 |
| `tools/tests/test_hq_c1_verify.py` | C1 激活后自检器测试（task-40）。 |
| `tools/tests/test_hq_case.py` | Case 流程：田丰汇总→五角色→会议→方案→人类审批→下发；审批门必须硬拦。 |
| `tools/tests/test_hq_cloud_think.py` | 部门主管云端思考调度：白名单/提示契约/调用/留证。 |
| `tools/tests/test_hq_daily_run.py` | A0 每日跑板：13 部门 + 中军帐四席（17 席）编排逻辑（模型注入 mock）。 |
| `tools/tests/test_hq_dept_brief.py` | 08:00 部门早会：早报模板/采集/会议载荷。 |
| `tools/tests/test_hq_directives.py` | HQ Directive 只读模型测试（C3，task-33）。 |
| `tools/tests/test_hq_heartbeat.py` | HQ-05 heartbeat 合并：纯去重 + 真实调度只读。 |
| `tools/tests/test_hq_manifest.py` | HQ-06 页面 manifest：字段完整、入口唯一、5 tabs、无重复 API。 |
| `tools/tests/test_hq_meeting_prep.py` | HQ 五角色晨会议程准备测试（C2，task-37）。 |
| `tools/tests/test_hq_meeting_record.py` | HQ 会议纪要草稿器测试（C2，task-39）。 |
| `tools/tests/test_hq_org.py` | HQ-01 组织/角色/权限模型：真实仓库可读、结构完整、JSON 纯。 |
| `tools/tests/test_hq_reports.py` | HQ LegionReport 只读模型测试（C3，task-33）。 |
| `tools/tests/test_hq_snapshot.py` | HQ-06 静态快照 + /hq.html 预览页：真实数据、只读、无第二入口。 |
| `tools/tests/test_hq_status.py` | 指挥部只读状态视图：真实仓库数据可聚合、可 JSON、不写盘。 |
| `tools/tests/test_hq_tasks.py` | HQ-02：任务板只读模型 + 原子领取契约测试。 |
| `tools/tests/test_hq_v2.py` | HQ v2：五角色/议程/商业只读模型。 |
| `tools/tests/test_huangzhong_accept.py` | tools/huangzhong_accept.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 7 个文件）。 |
| `tools/tests/test_huangzhong_review.py` | tools/huangzhong_review.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 9 个文件）。 |
| `tools/tests/test_huangzhong_tools_suite_gate.py` | fast 门纳管：黄忠 13 个 tools 工具测试聚合执行（WO-HZ-GATE-20261031）。 |
| `tools/tests/test_hypothesis_event_study.py` | 只读事件研究 harness 契约测试（WO-STRAT-EVENTSTUDY-20261101 / task-29）。 |
| `tools/tests/test_ifs_e2e_acceptance.py` | IFS F7 隔离全链端到端验收工具回归（WO-IFS-E2E-20261104）。 |
| `tools/tests/test_import_boundaries.py` | 导入边界联动检查单测（临时模块/测试夹具）。 |
| `tools/tests/test_incomplete_disclaimer.py` | 「未完成自述」闸 + intent 风险清单（2026-11-30 t31）。 |
| `tools/tests/test_index_governance_assets.py` | index_governance_assets 生成物分类单测（K-ORG-20261031-PLANREG，2026-10-31）。 |
| `tools/tests/test_industry_rs_factor.py` | tools/tests/test_industry_rs_factor.py · 行业相对强度因子（RS）单元测试。 |
| `tools/tests/test_intel0_s1_guard_watch.py` | INTEL0 S1 guard watch A裁定回归（2026-11-26）。 |
| `tools/tests/test_intel_ai_first_pass.py` | intel_ai_first_pass 回归：映射/迁移/备份/事务/不覆盖非 pending（临时 DB）。 |
| `tools/tests/test_intel_batch_preflight.py` | 批次入库前质量闸离线测试（不写库/不联网）。 |
| `tools/tests/test_intel_entity_extract.py` | tools/intel_entity_extract.py 定向测试（WO-INTEL-ENTITY-20261103）。 |
| `tools/tests/test_intel_evidence_targets.py` | tools/intel_evidence_targets.py 定向测试（IL-13 工具层 v1）。 |
| `tools/tests/test_intel_human_batch_apply.py` | 人工复核 CSV 校验/回填器离线测试（WO-INTEL-HUMANAPPLY）。 |
| `tools/tests/test_intel_judgment.py` | P0–P3 情报判断层测试：schema 迁移 / 评分敏感性 / 交叉影响 / 反馈校准。 |
| `tools/tests/test_intel_pre_review.py` | intel_pre_review 机器预审回归：打分/排序稳定、上限、只读、fail-visible。 |
| `tools/tests/test_intel_review_archive.py` | intel_review_archive 分层归档回归：规则/只读 dry-run/备份/幂等（临时 DB，不碰生产）。 |
| `tools/tests/test_intel_review_batch.py` | intel_review_batch 人工复核批次回归：选批/降级/只读/产物字段。 |
| `tools/tests/test_intel_source_health.py` | tools/intel_source_health.py + ops/run_intel_pre_review.ps1 测试 |
| `tools/tests/test_intel_sources.py` | tools/intel_sources.py 测试（Phase 2，WO-INTEL-SOURCES-20261031）。 |
| `tools/tests/test_intent_risk_fields.py` | intent_risk 必须带结论字段（2026-12-01 t40）。 |
| `tools/tests/test_interface_registry_contract.py` | IFS v1 规范层契约测试骨架（WO-IFS-STD-20261103 · F0/F1）。 |
| `tools/tests/test_interface_schema_contract.py` | IFS F1 契约测试：8 份单接口 schema + envelope 适配器 + registry 对齐。 |
| `tools/tests/test_jev_audit.py` | JEV 判读账本纯函数单测（K-DATA-20261026-JEVAUDIT）。 |
| `tools/tests/test_jev_audit_backfill.py` | R0 / HIT-DEV-20261107：jev_audit.py 零写入预演与跳过原因分类单测。 |
| `tools/tests/test_jev_backfill_loop.py` | JEV 回填主循环控制函数单测（K-ORG-20261026-JEVLOOPTEST）。 |
| `tools/tests/test_jev_calib_runner.py` | jev_calib_runner 单测（WO-JEV-OPS-20261103）。 |
| `tools/tests/test_jev_calibration.py` | jev.calibration 健康卡检查单测（K-ORG-20261026-JEVCALHC）。 |
| `tools/tests/test_jev_companies_audit.py` | companies 质量门离线测试（只读，tmp DB/master）。 |
| `tools/tests/test_jev_dq_backfill.py` | HIT-DQ-20261107 / V1' 回填执行器单测。 |
| `tools/tests/test_jev_eval_harness.py` | JEV-Eval 纯函数单测（JEVEVAL）。 |
| `tools/tests/test_jev_feed_ann_prefix.py` | S2 / V4 根因修复回归单测：公告结构化前缀 → news.stocks 兜底。 |
| `tools/tests/test_jev_hit_gap_manifest.py` | jev_hit_gap_manifest 单测（task-11 / WO-JEV-OPS-20261103）。 |
| `tools/tests/test_jev_m3skip.py` | M3SKIP：M3 活跃时 JEV 小时轮预检让位。 |
| `tools/tests/test_jev_mcp.py` | JEV MCP 单测（BATCH3）：JSON-RPC 参数校验(-32602)、计数措辞、低信号消费。 |
| `tools/tests/test_jev_night_preflight.py` | PREFLIGHT 纯函数单测。 |
| `tools/tests/test_jev_night_summary.py` | NIGHTSUM 纯函数单测。 |
| `tools/tests/test_jev_night_window.py` | BATCH2 回归：夜跑跨午夜窗口、暂停旗 owner。 |
| `tools/tests/test_jev_night_wrapper.py` | Static guard for jev-eval/start_jev_night.ps1 (K-ORG-20261029-JEVGATEFIX). |
| `tools/tests/test_jev_prefilter.py` | jev_prefilter 规则单测（K-ORG-20261026-JEV2STAGE）。 |
| `tools/tests/test_jev_prefilter_eval.py` | prefilter 评估纯函数单测（PREFILTEREVAL）。 |
| `tools/tests/test_jev_prefilter_revert.py` | jev_prefilter_revert 单测（BATCH4）：只回退 src=prefilter 行。 |
| `tools/tests/test_jev_prompt_boundaries.py` | JEV 判据卡 5 处边界回归测试（WO-INTEL0-POLICY-20261201-A，A0 落字 A 案）。 |
| `tools/tests/test_jev_queue_ops.py` | jev_queue_ops 单测（task-8 / WO-JEV-OPS-20261103）。 |
| `tools/tests/test_jev_queue_refresh.py` | jev_queue_refresh 单测（WO-JEV-OPS-20261103）。 |
| `tools/tests/test_jev_r3_probe.py` | HIT-R3-20261107 只读试点探针单测：只读保证 + 分层指标 + 可复现性。 |
| `tools/tests/test_jev_reason_merge.py` | BATCH4 回归：reason 并入本地判定调用（不再每条多调一次模型）。 |
| `tools/tests/test_jev_remote_followup.py` | JEV 远端复核·下游可检索化与人工仲裁 工具层回归测试。 |
| `tools/tests/test_jev_remote_writeback.py` | jev_remote_writeback 回归：聚合/冲突/映射/幂等/事务/不越权（临时 DB）。 |
| `tools/tests/test_jev_remote_writeback_mutation.py` | 变异测试：注入违规，验收器必须变红。 |
| `tools/tests/test_jev_review_loop.py` | JEV review 闭环纯函数单测。 |
| `tools/tests/test_jev_risk_alert.py` | JEV 风险告警桥纯函数单测（JEVALERT）。 |
| `tools/tests/test_jev_roles_daily.py` | jev_roles_daily 纯函数单测（K-ORG-20261026-JEVROLE）。 |
| `tools/tests/test_jev_s1_guard.py` | S1 reason-bias 闸门回归测试（WO-INTEL0-POLICY-20261125-01）。 |
| `tools/tests/test_jev_v2_audit.py` | 契约 v2 账本列测试：horizon/prob 迁移与写入。 |
| `tools/tests/test_json_stdout_clean.py` | --json 的 stdout 只允许有 JSON（2026-12-01 t39）。 |
| `tools/tests/test_json_stdout_purity.py` | --json 工具 stdout 纯净性护栏（2026-12-01 t42）。 |
| `tools/tests/test_kb_daily_push.py` | 知识库每日推送准备（kb_daily_push）回归测试。 |
| `tools/tests/test_kb_daily_push_send.py` | kb_daily_push.send_payload：真实发送接线（mock 不联网）。 |
| `tools/tests/test_kb_qa.py` | kb_qa（研报知识库 RAG 问答）契约测试 —— 不调真实 LLM（检索可用真实知识库只读检索）。 |
| `tools/tests/test_kb_qa_bank.py` | kb_qa_bank（问答候选问题库生成器）契约测试 —— 默认不调 LLM。 |
| `tools/tests/test_kb_qa_bank_v2.py` | kb_qa_bank_v2（问题模板 v2）契约测试 —— mock 不调真模型。 |
| `tools/tests/test_kb_qa_bank_v3.py` | kb_qa_bank_v3（claim 覆盖度过滤 + 可答率扩验）契约测试 —— mock 不调真模型。 |
| `tools/tests/test_kb_qa_eval.py` | tools/tests/test_kb_qa_eval.py — 问答答案质量评估（wave16 支线 AU）单元测试。 |
| `tools/tests/test_kb_qa_eval_v2.py` | tools/tests/test_kb_qa_eval_v2.py — schema v2 + 幻觉规则调优（wave17 支线 AX）。 |
| `tools/tests/test_kb_qa_expand.py` | kb_qa_expand（问答样本扩量）契约测试 —— mock 不调真模型、不写真实门户文件。 |
| `tools/tests/test_kb_qa_guard.py` | kb_qa_guard（multi 质量守卫）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_qa_multi.py` | kb_qa_multi（多单元聚合回答 MVP）契约测试 —— mock 不调真模型。 |
| `tools/tests/test_kb_qa_multi_ab.py` | kb_qa_multi_ab（多单元聚合 A/B）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_qa_multi_ab50.py` | kb_qa_multi_ab50（50 条 A/B 复跑）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_qa_multi_eval.py` | tools/tests/test_kb_qa_multi_eval.py — multi 答案质量评估（wave18 支线 BB）。 |
| `tools/tests/test_kb_qa_page.py` | kb_reports.html 问答示例（静态）区块契约测试 —— 只读页面/静态 JSON，不改数据、不调服务。 |
| `tools/tests/test_kb_qa_prompt_v2.py` | kb_qa_prompt_v2（prompt v2 A/B）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_qa_prompt_v3.py` | kb_qa_prompt_v3（先事实后推断 + few-shot A/B）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_qa_prompt_v3_35b.py` | kb_qa_prompt_v3_35b（35b 模型 prompt v3 A/B）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_qa_prompt_v4.py` | kb_qa_prompt_v4（prompt v4 + guard 分段解析）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_qa_prompt_v4_scale.py` | kb_qa_prompt_v4_scale（prompt v4 扩样 A/B）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_qa_rank.py` | kb_qa_rank（检索 @1 重排评估）契约测试 —— 不调 LLM、不改 kb_qa.py。 |
| `tools/tests/test_kb_qa_router.py` | kb_qa 生成提供方分派（W27）：ollama 默认 / router 三级降级，不变更旧契约。 |
| `tools/tests/test_kb_qa_samples_v4.py` | tools/tests/test_kb_qa_samples_v4.py — 门户问答样例刷新到 v4 默认（task-112）。 |
| `tools/tests/test_kb_qa_selfcheck.py` | kb_qa_selfcheck（问题库 retrieval-only 自检）契约测试 —— 不调 LLM。 |
| `tools/tests/test_kb_qa_v4_default_recheck.py` | kb_qa_v4_default_recheck（v4 默认灰度复评）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_kb_read_api.py` | 知识库只读接口契约测试（不联网、不写盘）。 |
| `tools/tests/test_kb_search_frontend.py` | tools/tests/test_kb_search_frontend.py — 研报检索 v2 前端灰度（portal/kb_reports.html）。 |
| `tools/tests/test_keepalive_budget.py` | keepalive_9899 全局预算契约（2026-11-07 K-ORG-20261107-WATCHDOG）。 |
| `tools/tests/test_kg_brief_f2_section.py` | F2-20261107 单测：kg_brief ⑦ 舆情内参段（flag 默认关）。 |
| `tools/tests/test_kgbrief_state.py` | KGBRIEF-STATE-20261107 单测：state 落 last_secs。 |
| `tools/tests/test_killsvc_guard.py` | Hermes8787-KillSvc Gate 0 前置逻辑层单测（R7）。 |
| `tools/tests/test_knowledge_dedupe.py` | 知识单元重复合并测试（task-138，W0-2）。 |
| `tools/tests/test_knowledge_multisource.py` | tools/tests/test_knowledge_multisource.py · 多源交叉验证（W1-1）单元测试。 |
| `tools/tests/test_l2_guard_fp.py` | _l2_guard 误报修复回归（WO-GUANYU-L2FIX-20261027，2026-10-27）。 |
| `tools/tests/test_l2_window_precheck.py` | l2_window_precheck 单测（task-14 / WO-L2-PRECHECK-20261104）。 |
| `tools/tests/test_l3_pending_notify.py` | tools/run_meeting_dispatch_daily.py 的 ④ L3 待署批推送 单测（2026-11-30 t14）。 |
| `tools/tests/test_learning_analysis.py` | 学习卡质量与主题覆盖分析（learning_analysis）回归测试。 |
| `tools/tests/test_learning_cards_preserve.py` | learning_cards.merge_cards：重跑生成器不得覆盖人工合并/修订卡。 |
| `tools/tests/test_learning_conclusions_lib.py` | W1-4 有效结论库 v1 契约测试（合成输入 + 真实数据冒烟）。 |
| `tools/tests/test_learning_curation.py` | curation 回归测试（task-159）：learning_curation 去重 + 指标说明书排除 + 幂等。 |
| `tools/tests/test_learning_dashboard.py` | 学习项目看板（聚合数据 + 门户页 + 导航注册）契约测试。 |
| `tools/tests/test_learning_deprecated_headers.py` | 旧工具 DEPRECATED 标记与弃用清单测试（task-135）。 |
| `tools/tests/test_learning_digest.py` | 学习卡/简报门户化（learning_digest + kb_reports.html 区块）回归测试。 |
| `tools/tests/test_learning_factors.py` | tools/tests/test_learning_factors.py · W2 学习因子（8 个日线级）单元测试。 |
| `tools/tests/test_learning_gate.py` | learning_gate：schema 校验/各阶段门/归档门/失败阻断。 |
| `tools/tests/test_learning_intake.py` | learning_intake：docx 抽取/幂等/安全白名单/不碰数据仓。 |
| `tools/tests/test_learning_intake_watch.py` | learning_intake_watch：扫描/比对/dry-run 不写。 |
| `tools/tests/test_learning_ops.py` | learning_ops：pipeline 草稿/治理问题/标准化/安全白名单。 |
| `tools/tests/test_learning_pipeline_curation.py` | E2E 回归（task-159）：pipeline 重建 → curation --apply → effective，契约与幂等。 |
| `tools/tests/test_learning_release.py` | 统一发布器 learning_release 测试（task-132，全部 mock，不真合并/不联网）。 |
| `tools/tests/test_legacy_scan.py` | legacy_scan 引用链扫描测试（P0-2）：0 引用 → L3，仅文档 → L2，代码引用 → referenced。 |
| `tools/tests/test_legion_code_exec.py` | legion_worker 代码执行路径（patch 落地）单测（2026-11-30 t16）。 |
| `tools/tests/test_legion_worker_claim.py` | Legion Worker 认领判据单测（2026-11-30 t21）。 |
| `tools/tests/test_llm_ledger.py` | llm_ledger 的单元测试（LLM 调用台账）。 |
| `tools/tests/test_llm_router.py` | llm_router 三级降级 + 成本监控测试（task-183，全部 mock，离线不联网）。 |
| `tools/tests/test_local_bridge_personal.py` | 本地桥 stdio 与个人 A0 简报：隔离/授权/无原文上云。 |
| `tools/tests/test_local_library.py` | 本地个人库读取/总结：隐私边界与稳定输出。 |
| `tools/tests/test_log_parse_fallback_20261116.py` | parse_last_log：最新结论行不可解析时不得回退到旧行（2026-11-16）。 |
| `tools/tests/test_log_rotation_wiring.py` | JEVROTATE 回归：JevDriftDaily wrapper 必须接线 rotate_logs（每日轮转）。 |
| `tools/tests/test_lowturn_attribution.py` | tools/tests/test_lowturn_attribution.py — 支线 J low_turnover 逐年/regime 归因单元测试。 |
| `tools/tests/test_lowturn_freq.py` | tools/tests/test_lowturn_freq.py — 支线 G 低频/成本优化验证单元测试。 |
| `tools/tests/test_lowturn_residual.py` | tools/tests/test_lowturn_residual.py — 支线 M 双重中性化残差检验（tools/research/lowturn_residual.py）。 |
| `tools/tests/test_lx20_avoid_rule.py` | tools/tests/test_lx20_avoid_rule.py · LX20 规避规则深化（tools/research/lx20_avoid_rule.py）单元测试。 |
| `tools/tests/test_m1_evidence_pack.py` | m1_evidence_pack：M1 信任链证据包聚合器测试（全离线 mock，不碰生产/不跑三工具）。 |
| `tools/tests/test_manual_assets_safe.py` | 人工资产写入加固测试（wave29 CY）：learning_cards / kb_units_snapshot。 |
| `tools/tests/test_market_analysis.py` | market_analysis 单测（2026-11-06 工程化）。 |
| `tools/tests/test_medium_writers_safe.py` | tools/tests/test_medium_writers_safe.py — 中风险生成类脚本补原子写（wave29 支线 DA）。 |
| `tools/tests/test_meeting_code_cards.py` | 会议卡带文件范围：反引号路径提取 + 唯一路径解析 + --code-cards 落卡（2026-11-30 t23）。 |
| `tools/tests/test_meeting_to_dispatch.py` | tools/meeting_to_dispatch.py 单测（2026-11-30 P1-a 根因修复配套）。 |
| `tools/tests/test_merge_dirty_guard.py` | P49：devtask merge 脏文件快速失败守卫测试。 |
| `tools/tests/test_merge_gate_trust.py` | H5/A9 合并门可信化单测（K-ORG-20261031-MERGEGATE，2026-10-31）。 |
| `tools/tests/test_merge_gated.py` | merge_gated 纯逻辑单测（2026-10-28，P7）。 |
| `tools/tests/test_merge_lock.py` | merge 串行锁单测（tmp 锁路径，不碰真实 C:\Temp）。 |
| `tools/tests/test_merge_lock_gated.py` | merge_gated 兼容预检器单测（P37 后真实闸门在 devtask merge；此处只测预检语义）。 |
| `tools/tests/test_merge_preflight.py` | merge_preflight 纯逻辑单测（2026-10-28，P13；P3c 依赖提示）。 |
| `tools/tests/test_merge_preflight_kernel_msg.py` | merge_preflight.merge_head_commit_msg 回退链单测（2026-11-03）。 |
| `tools/tests/test_merge_sim.py` | concept 合并影响模拟（merge_sim）回归测试。 |
| `tools/tests/test_merge_sim_89.py` | 89 查询合并影响模拟（merge_sim_89）回归测试。 |
| `tools/tests/test_merge_train.py` | W1/UF-09 merge train 门测试（tools/merge_train.py）。 |
| `tools/tests/test_merge_train_gate.py` | W1/UF-09 merge train 接入测试：devtask merge 门 + merge_preflight 钩子（task-19）。 |
| `tools/tests/test_metadata_daily.py` | 元数据日报（P0-1）纯函数测试：summarize / render_line 异常判定与摘要格式。 |
| `tools/tests/test_mixin_root.py` | 分支感知 Mixin 门单测（2026-10-30 P103）。 |
| `tools/tests/test_multi_answerability.py` | v4d multi 可答性门控（answerability gate）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_multi_pair_eval.py` | multi_pair_eval 纯函数/报告契约测试（不调真 LLM、不检索）。 |
| `tools/tests/test_multi_source_canonical.py` | 多源口径统一（canonical）测试（task-163）。 |
| `tools/tests/test_new_writers_safe.py` | tools/tests/test_new_writers_safe.py — 新增 3 个写盘脚本加固（wave32 / task-93）。 |
| `tools/tests/test_obs_bridge_l1.py` | FEEDBACK-L1 单测：obs_bridge 落观测 + 出口接入。 |
| `tools/tests/test_ollama_lock_owner.py` | BATCH2 回归：ollama_lock 所有权校验。 |
| `tools/tests/test_ops_tools.py` | 四个运维工具的 pytest 契约测试（只新增测试，不改被测代码）。 |
| `tools/tests/test_org_model_consistency.py` | org_model_consistency（K-ORG-20261031-ORMMODEL）单测。 |
| `tools/tests/test_org_registry_task_create_env.py` | 8093 task_create：AGENT_NAME 必须真正传给 devtask 子进程。 |
| `tools/tests/test_outcome_contract_check.py` | outcome_contract_check：W3 outcome 契约只读检查器离线单测（不依赖生产账本）。 |
| `tools/tests/test_panel_daily.py` | panel_daily（研报面板日常化运行器）契约测试 —— 不调 LLM、不写真实门户目录。 |
| `tools/tests/test_panel_export.py` | panel_export（研报面板 → 门户静态 JSON + selection.html 区块）契约测试 —— 不调 LLM、不写门户目录。 |
| `tools/tests/test_paper_suppression_path.py` | 抑制令路径解析回归测试（2026-11-16 D-P1）。 |
| `tools/tests/test_patrol_perf.py` | chief_patrol.today_events_count 尾部读优化测试（2026-12-07）。 |
| `tools/tests/test_pdf_ingest_contract.py` | PDF 知识入库能力 · 契约测试（不跑 OCR，只校验接口/标准/注册）。 |
| `tools/tests/test_pg_ref_resolution.py` | ADR-019 P5：dataset/pg/* 以张松仓 registry 登记命中为证据（soft warning）。 |
| `tools/tests/test_picks_basis_guard.py` | TodaysPicks 基准新鲜度闸门测试（2026-11-04 立）。 |
| `tools/tests/test_pip_osv_audit.py` | pip_osv_audit 单测：冻结清单解析 + OSV 结果聚合（mock urlopen）。 |
| `tools/tests/test_pit_industry.py` | PIT 申万一级行业映射测试（不联网、不读生产数据）。 |
| `tools/tests/test_pit_utils.py` | PIT 工具契约：上市天数按信号日计算、次新股排除、BJ 排除。 |
| `tools/tests/test_plan_register.py` | plan_register 台账生成器单测（2026-10-30 P90）。 |
| `tools/tests/test_platform_composition.py` | P1 组合层工具测试：composition.py（validate/plan/diff/retire）+ kernel_guard.py。 |
| `tools/tests/test_portal_health.py` | tools/tests/test_portal_health.py — 全站巡检 + 静态契约 + 系统总览（task-114）。 |
| `tools/tests/test_portal_route_inventory.py` | portal_route_inventory 单测（A5 B0，2026-10-31）。 |
| `tools/tests/test_portal_route_table_draft.py` | 路由表草案生成器单测 + 与 B0 路由基线一致性测试（A5 B4/B5，2026-10-31）。 |
| `tools/tests/test_post_monitor.py` | analysis/post_monitor.py 单测（2026-11-29 诸葛亮收尾补写）。 |
| `tools/tests/test_prefilter_on.py` | PREFILTERON 回归：JEV 子进程 env 默认 safe、父值可覆盖；wrapper 静态检查。 |
| `tools/tests/test_preopen_gate_fixes.py` | 盘前链路 P0/P1 修复的行为测试（2026-11-12 夜）。 |
| `tools/tests/test_public_surface.py` | check_public_surface 的行为测试（2026-11-12） |
| `tools/tests/test_q2_acad1.py` | ACAD1-PROBE 测试（WO-ACAD1-PROBE-20261104）。 |
| `tools/tests/test_q2_acceptance.py` | S2 Q2 验收编排测试（只读、不伪造登录、不连网；dw_builder 注入替身）。 |
| `tools/tests/test_q2_close.py` | Q2-CLOSE 工具测试（WO-Q2-CLOSE-20261104）。 |
| `tools/tests/test_q2_evidence.py` | Q2 证据包与 data-warehouse 登录/SLO 探针。 |
| `tools/tests/test_qa_acceptance.py` | qa_acceptance（问答链路端到端验收）契约测试 —— mock 不调真 LLM。 |
| `tools/tests/test_qa_http_acceptance_live.py` | 8091 问答 HTTP 端到端验收：mock 契约测试（不真调 8091/LLM）。 |
| `tools/tests/test_qa_http_loadtest.py` | 8091 问答 HTTP 限流/压测：mock 契约测试（不真打 8091、不调 LLM）。 |
| `tools/tests/test_qa_http_recheck.py` | 8091 验收复跑（限流/性能优化后）：mock 契约测试（不真打 8091/LLM）。 |
| `tools/tests/test_qa_live_quality.py` | 8091 线上 multi 质量抽检契约测试 —— mock 不真调 8091/LLM。 |
| `tools/tests/test_qa_quality_daily.py` | 问答质量每日抽检（qa_quality_daily）契约测试 —— mock 不真调 8091/LLM。 |
| `tools/tests/test_query_task_state_20261116.py` | query_task 三态：found / not_found / unmeasurable（2026-11-16）。 |
| `tools/tests/test_r1_daily_check.py` | r1_daily_check：R1 恢复只读检查器测试（全离线 mock，不启动 R1/不改计划任务）。 |
| `tools/tests/test_rag_answer_gen.py` | RAG 生成侧优化测试（task-176，离线/mock：不真调 ollama/LLM）。 |
| `tools/tests/test_rag_baseline_eval.py` | RAG 基线评测测试（task-164，mock/离线：不真调 ollama/LLM）。 |
| `tools/tests/test_rag_eval_rerank.py` | rag_eval_rerank 的单元测试（混合检索 + rerank 三阶段）。 |
| `tools/tests/test_rag_heldout_eval.py` | tools/tests/test_rag_heldout_eval.py · W12 真实 held-out RAG 复评（离线/mock）单元测试。 |
| `tools/tests/test_rag_hybrid_eval.py` | RAG 混合检索测试（task-168，mock/离线：不真调 ollama/LLM）。 |
| `tools/tests/test_rag_rerank.py` | rag_rerank_eval 单测（task-185，5+）：规则打分/重排稳定性/指标/空输入/降级/数据集。 |
| `tools/tests/test_rate_freshness.py` | 利率新鲜度检查单测（K-DATA-20261026-SHIBOR）。 |
| `tools/tests/test_reconcile_ledgers.py` | 账本对账：自动补 ref_task，状态只报告（2026-11-30 t28）。 |
| `tools/tests/test_refresh_curated.py` | tools/refresh_curated.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 8 个文件）。 |
| `tools/tests/test_reg_w.py` | REG-W-20261108 单测：唯一真源升格结构断言。 |
| `tools/tests/test_release_artifact_guard.py` | K-ORG-20261031-ARTLOCK：release artifact guard 单测（tmp 假 artifact，不碰真实 _vault）。 |
| `tools/tests/test_release_bundle_provenance.py` | K-ORG-20261101-BUNDLEPROV（审计 M9）：bundle 纳入 release provenance / guard 辅助段。 |
| `tools/tests/test_release_legion_ide.py` | release_legion_ide：从 HEAD 构建/校验/指针回滚（不依赖生产）。 |
| `tools/tests/test_release_provenance.py` | release_provenance：release artifact provenance 生成/校验器测试（临时 release root，不碰生产）。 |
| `tools/tests/test_release_rollback_drill.py` | release_rollback_drill：W1 发布回滚演练工具测试（隔离根，不碰生产）。 |
| `tools/tests/test_release_sbom.py` | release_sbom：release artifact SBOM 生成/校验器测试（临时 release root，不碰生产、不联网）。 |
| `tools/tests/test_report_evidence_gate.py` | report 产出硬证据闸（2026-11-30 t30）。 |
| `tools/tests/test_report_panel.py` | report_panel（多智能体研报评审面板）契约测试 —— 不真调 LLM。 |
| `tools/tests/test_report_panel_v2.py` | report_panel_v2（页码校验 + 双模型交叉 + 候选降维）契约测试 —— 不真调 LLM。 |
| `tools/tests/test_report_panel_v3.py` | report_panel_v3（截断/超时修复 + 精确页码 + 人工复核清单）契约测试 —— 不真调 LLM。 |
| `tools/tests/test_rerank_gray_telemetry.py` | kb_rerank_service + llm_telemetry 的单元测试。 |
| `tools/tests/test_retrieval_perf.py` | 检索性能优化契约测试（离线，不调 8091/LLM）。 |
| `tools/tests/test_reverse_avoid.py` | tools/tests/test_reverse_avoid.py · 规避组合深测（tools/research/reverse_avoid_test.py）单元测试。 |
| `tools/tests/test_risk_bridge_wiring.py` | JEVALERTB 回归：小时轮 wrapper 必须接线风险扫描且仅写 outbox（不外发）。 |
| `tools/tests/test_route_table_equivalence.py` | B4a-lite 路由表等价性测试（2026-10-31；WO-INTEL-BASELINE-20261031 校准）。 |
| `tools/tests/test_rs_overlay_strict.py` | tools/tests/test_rs_overlay_strict.py — RS 叠加严苛复验（task-88）单元测试。 |
| `tools/tests/test_run_legion_ide_tests.py` | PR4 路线 C 入口的越界守卫（2026-11-07）。 |
| `tools/tests/test_run_meeting_dispatch_daily.py` | tools/run_meeting_dispatch_daily.py 单测（t11 重写，t12 加防伪造护栏）。 |
| `tools/tests/test_run_prune_worktrees_daily.py` | tools/run_prune_worktrees_daily.py 单测（2026-11-30，PruneWorktreesDaily 配套）。 |
| `tools/tests/test_run_tests_for_staged.py` | tools/run_tests_for_staged.py 单测（2026-11-29 诸葛亮）。 |
| `tools/tests/test_runbook.py` | 运行手册 v1 + STATUS 收口契约测试（只读文档，不调服务/LLM）。 |
| `tools/tests/test_s05_overlay.py` | tools/tests/test_s05_overlay.py · S05×S01 叠加测试（tools/research/s05_overlay_test.py）单元测试。 |
| `tools/tests/test_s05_reverse.py` | tools/tests/test_s05_reverse.py · S05 反向（超配）假设验证（tools/research/s05_reverse_hypothesis.py）单元测试。 |
| `tools/tests/test_safe_json.py` | safe_json 安全写入工具测试（wave28 CX · 中风险批次）。 |
| `tools/tests/test_safe_urlopen.py` | safe_urlopen 单测：scheme allowlist + 透传 + 回环禁代理。 |
| `tools/tests/test_scan_secrets_fp.py` | scan_secrets 误报修复回归（WO-GUANYU-SCANFIX-20261027，2026-10-27）。 |
| `tools/tests/test_scan_secrets_plan_register.py` | K-ORG-20261031-PLANREG：计划台账生成物路径豁免（HIGH_ENTROPY 误报）。 |
| `tools/tests/test_screening_page.py` | tools/tests/test_screening_page.py — 每日筛选页（portal/screening.html，task-106）。 |
| `tools/tests/test_screening_rs.py` | tools/tests/test_screening_rs.py — 量学筛选 × 板块 RS 叠加（RS 产品化）。 |
| `tools/tests/test_search_v2.py` | tools/tests/test_search_v2.py — 研报检索 v2（tools/kb_corpus/search_v2.py）单元测试。 |
| `tools/tests/test_search_v2_eval_ext.py` | tools/tests/test_search_v2_eval_ext.py — 检索 v2 评测扩展（wave9 支线 X）单元测试。 |
| `tools/tests/test_search_v2_eval_ext2.py` | tools/tests/test_search_v2_eval_ext2.py — 检索 v2 评测第二阶段（wave10 支线 AA）。 |
| `tools/tests/test_search_v2b.py` | tools/tests/test_search_v2b.py — 检索 v2b（软 AND + 同义词低权重，wave12 支线 AH）。 |
| `tools/tests/test_seat_ask.py` | tools/seat_ask.py 单测（2026-11-29 诸葛亮补，v3 计划 B1 第 4 个文件）。 |
| `tools/tests/test_selection_contract.py` | 策略库/选股契约测试（轻量，不跑引擎）。 |
| `tools/tests/test_service_restart.py` | service_restart 单测（fake health/starter/sleep；不碰真实服务）。 |
| `tools/tests/test_service_restart_health.py` | service_restart 假成功回归测试。 |
| `tools/tests/test_set_env_secret.py` | tools/set_env_secret.py 单测（DPAPI 用桩替换，不触碰真实凭据库）。 |
| `tools/tests/test_shadow_contract.py` | 组合/影子盘契约测试（轻量）。 |
| `tools/tests/test_shadow_node_probe.py` | shadow_node_probe 单节点 smoke 的离线契约测试（不触网/不写账本）。 |
| `tools/tests/test_shadow_step_20261113.py` | 盘前第 6 步（排序影子）的接线测试（2026-11-13）。 |
| `tools/tests/test_simahui_strict_audit.py` | tools/tests/test_simahui_strict_audit.py — 司马微 G1-G8 严苛调校审计（产物级测试）。 |
| `tools/tests/test_smallcap_feasibility.py` | tools/tests/test_smallcap_feasibility.py — 「小市值反转」可行性（task-92）单元测试。 |
| `tools/tests/test_sql_guard.py` | sql_guard 单测：标识符正则 + allowlist。 |
| `tools/tests/test_static_writer_audit.py` | tools/tests/test_static_writer_audit.py — 静态产物写入脚本审计（wave26 支线 CR）。 |
| `tools/tests/test_static_writers_safe.py` | tools/tests/test_static_writers_safe.py — 高风险静态写入脚本安全化（wave27 支线 CT）。 |
| `tools/tests/test_strategy_cost_guard.py` | 60 日主基线成本阈值告警测试。 |
| `tools/tests/test_strategy_health_weekly.py` | strategy_health_weekly CLI 单测（WO-HEALTH-WEEKLY-GEN-20261031）。 |
| `tools/tests/test_strategy_specs.py` | 量学战法规格库（research/strategy_specs/）与 CLI 的回归测试。 |
| `tools/tests/test_t1t2_capture.py` | tests for tools/t1t2_capture.py（T1/T2 A/B trace 受控采集，不造数）。 |
| `tools/tests/test_t1t2_metrics.py` | tests for tools/t1t2_metrics.py（T1/T2 A/B 指标只读聚合，不造数）。 |
| `tools/tests/test_task_board_audit.py` | task_board_audit 单测：分类纯函数 + 不可读 tasks 兜底。 |
| `tools/tests/test_task_board_stale.py` | task_board_stale：分类与安全 apply（只处理 branch_missing 且 owner 白名单）。 |
| `tools/tests/test_task_ledger_reconcile.py` | task_ledger_reconcile 单测（K-ORG-20261031-LEDGERRECON，2026-10-31）。 |
| `tools/tests/test_test_gate_a5strict.py` | K-ORG-20261031-A5STRICT 守卫：test_gate.ps1 A5 预算门阶段2 **strict**（2026-10-31）。 |
| `tools/tests/test_test_gate_artifact_guard.py` | K-ORG-20261031-ARTGUARDWIRE：test_gate artifact guard 接入的契约测试（静态 + Parser）。 |
| `tools/tests/test_test_gate_b1.py` | W5 P1-6 落地守卫：test_gate.ps1 B1+B2 关键集 + A5 预算门（2026-10-31）。 |
| `tools/tests/test_test_gate_org_gate.py` | K-ORG-20261031-ORGGATEWIRE 守卫：test_gate.ps1 的 org 模型一致性 gate（warn-only）。 |
| `tools/tests/test_test_gate_wtcheck_gate.py` | WO-GATE-WTCHECK-20261031：test_gate.ps1 的 wtcheck 门（W2-3）契约测试。 |
| `tools/tests/test_trading_day.py` | tests for trading_day. |
| `tools/tests/test_trend_template_export.py` | tools/tests/test_trend_template_export.py — 最后一个中风险脚本写入加固（wave31 收尾）。 |
| `tools/tests/test_trust_chain_kpi.py` | trust_chain_kpi：M1 信任链 KPI 只读工具的离线单测（不依赖生产服务）。 |
| `tools/tests/test_tushare_factor_list.py` | tools/tests/test_tushare_factor_list.py · factor_list 接入器单元测试。 |
| `tools/tests/test_tushare_factor_sync.py` | Tushare factor_list 快照 diff / TYPE_NAMES patch 生成器测试。 |
| `tools/tests/test_tushare_sw_member.py` | 申万行业历史成分拉取工具测试（FakeSession，不联网）。 |
| `tools/tests/test_ui_gate_checks.py` | tools/ui_gate_checks.py 回归测试（工单 UI-GATECHECK-20261104）。 |
| `tools/tests/test_v4_fallback_review.py` | v4 fallback 3 条人工可审清单：产物契约测试（只读，不调 LLM）。 |
| `tools/tests/test_validate_academy_team.py` | 司马徽研究院 8 席入职台账校验。 |
| `tools/tests/test_validate_bailian_schema.py` | tools/tests/test_validate_bailian_schema.py · 百炼 schema 门禁（task-186）离线测试。 |
| `tools/tests/test_validate_five_roles.py` | 五角色入职台账 ↔ org/profile_seats ↔ 17席校验。 |
| `tools/tests/test_verify_todays_picks.py` | todays_picks 18:20 首跑验收器契约测试（纯函数，不触发任务/不写生产数据）。 |
| `tools/tests/test_w1_acceptance.py` | tests for tools/w1_acceptance.py（W1 验收一条命令）。 |
| `tools/tests/test_w3_wiring.py` | W3 前置：6 军团 hermes-control 接口、MCP registry、A2A cards。 |
| `tools/tests/test_watch_24h_closeout.py` | 24h 观察收口测试（watch_24h_closeout / probe closed marker）。 |
| `tools/tests/test_watch_24h_probe.py` | watch_24h_probe liveness fallback regression tests. |
| `tools/tests/test_watch_guard.py` | 盯盘 W4+W7 守卫测试（WO-WATCH-GUARD-20261104）。 |
| `tools/tests/test_wb_guard_scoped.py` | wb-guard 第三档 scoped 的行为锁（2026-11-30 t35）。 |
| `tools/tests/test_weekly_eval.py` | tools/tests/test_weekly_eval.py — 每周评测回归（task-125）。 |
| `tools/tests/test_weekly_kpi_board.py` | tools/weekly_kpi_board.py 单测（WO-LEGION-WEEKLY-KPI-20261031）。 |
| `tools/tests/test_wip_check_orchestrator.py` | wip_check 编排席盲区修复单测（R10 / 2026-11-06）。 |
| `tools/tests/test_worktree_invariant_check.py` | worktree_invariant_check 单测（W2 工作树/abort 不变量只读检查器）。 |
| `tools/tests/test_zhangsong_pit_audit.py` | 张松 PIT/数据口径自查报告测试（task-87）。 |
| `tools/tests/test_zhaoyun_daily.py` | zhaoyun_daily 单测：交付物扫描/索引/截止状态/报告渲染。 |
| `tools/tests/test_zhuge_challenge.py` | zhuge_challenge 单测（2026-11-29 诸葛亮补，v3 计划 B1 第 2 个文件）。 |
| `tools/tianfeng_dispatch.py` | 田丰派工回执台账（dispatch-live）。 |
| `tools/tool_matrix_check.py` | tool_matrix_check.py —— 岗×操作级二维工具白名单校验器（K-ORG-080/N9 · 087/T4） |
| `tools/top_list_fetch.py` | 龙虎榜 / 游资席位明细日快照采集（只读拉取 → 本地 jsonl → 原子落盘）。 |
| `tools/trace_critic.py` | trace_critic.py — 轨迹 Critic（K-ORG-080/N8） |
| `tools/trace_log.py` | observability-trace：本地 JSONL trace（工具链/时延/成本/状态）。 |
| `tools/trace_ops.py` | trace 运营化 v0：读取 Phoenix span，做延迟/错误/调用量汇总与告警。 |
| `tools/trader_plan.py` | tools/trader_plan.py — Trader 层：把风控计划变成**可执行的分批方案**（2026-11-17 WO-TRADER-PLAN）。 |
| `tools/trading_bot_flow.py` | 交易机器人人工确认 CLI（WO-BOT-CONFIRM）。 |
| `tools/triples_outcome_backfill.py` | triples_outcome_backfill: triples.jsonl 盈亏标签回填器（UMP 边裁影子原型第一步，K194-C/K195） |
| `tools/trust_chain_kpi.py` | M1 信任链 KPI / 证据只读检查（fail-soft；不写账本、不重启服务、不代签）。 |
| `tools/ts_limit_step_fetch.py` | ts_limit_step（涨停阶梯/连板晋级表）采集工位 —— tools/ 惯例：无状态、只管「怎么拿到」。 |
| `tools/tushare_probe.py` | Tushare 令牌体检：一次问清「认证通不通 / 权限够不够」。 |
| `tools/ui_gate_checks.py` | ui_gate_checks.py — standalone UI 门禁聚合器（工单 UI-GATECHECK-20261104）。 |
| `tools/ui_keyboard_audit.py` | ui_keyboard_audit.py — 静态键盘焦点顺序审计（无浏览器依赖）。 |
| `tools/ui_ux_audit.py` | ui_ux_audit.py — 静态 UI/UX 审计（设计令牌/可访问性/状态/动效/内联样式）。 |
| `tools/ui_visual_baseline.py` | ui_visual_baseline.py — 通过 Chrome DevTools Protocol 采集视觉基线。 |
| `tools/ui_visual_gate.py` | 组件视觉基线 warn-only 门。 |
| `tools/unify_nav.py` | 前端入口统一治理（K-STOCK-100）· 第二件：静态页注入器 + 同步守卫。 |
| `tools/unify_os_ui.py` | 把 OS 统一主题/下钻层注入全站 HTML（幂等，可回滚）。 |
| `tools/us_scan.py` | us_scan: 美股全市场市值榜快照（tradingview-mcp P1a 扩池工具） |
| `tools/us_sentiment.py` | us_sentiment: tradingview-mcp P1b 美股情绪试点（K178，K147-C P1b）。 |
| `tools/v11_m0_preflight.py` | v1.1 M0 批前只读预检器（不执行 M0、不写 contract/配置/代码）。 |
| `tools/validate_academy_team.py` | 司马徽研究院 8 席入职校验：台账 ↔ team_academy ↔ org ↔ HR。 |
| `tools/validate_five_roles.py` | 五角色入职校验：台账 ↔ org/profile_seats ↔ 日报席位 ↔ prompt。 |
| `tools/validate_json.py` | JSON 写侧前置校验工具（M3-P5；tasks.json 损坏事故判例落地）。 |
| `tools/vault_snapshot_retention.py` | _vault 每日快照保留策略（滚动降级）。 |
| `tools/verifier/gate_consistency.py` | gate_consistency.py - G0/G1 旁路一致性校验器 (v1) |
| `tools/verifier/shortcut_probe.py` | shortcut_probe/v1 —— 门禁捷径离线探测（solver 角色）。 |
| `tools/verifier/test_gate_consistency.py` | test_gate_consistency.py - 旁路校验器的变异检验与阴性对照 |
| `tools/verifier/test_verifier_tools.py` | 三件验证器工具自身的变异检验：把被测逻辑改回旧行为，断言必须失败。 |
| `tools/verifier/verifier_contract.py` | verifier_contract/v1 —— 守卫类测试的三类夹具契约。 |
| `tools/verifier/verifier_registry.py` | verifier_registry/v1 + quarantine_registry/v1 —— 验证器登记与整批隔离。 |
| `tools/verify_ai1_skills_sync.py` | 诸葛亮(AI1) 席位技能 双份一致性检查（2026-12-08 军师席） |
| `tools/verify_allowed_paths_tracked.py` | 派单 allowed_paths 可达性检查（2026-12-08 军师席） |
| `tools/verify_backups.py` | 只读备份校验器 —— 校验 <workspace>/_vault 下 MANIFEST.txt 与实体文件是否一致。 |
| `tools/verify_chanlun_uplift.py` | 缠论新域 I1a/I1b 上屏验收（自包含、不动任何线上服务）。 |
| `tools/verify_commit_failure_detail.py` | `commit_failed` 错误细节是否保留「真因」（2026-12-08 军师席） |
| `tools/verify_data_lineage_coverage.py` | 校验 data_lineage.html 的存储层覆盖率：全仓 >100 MB 的目录一个不落。 |
| `tools/verify_dispatch.py` | verify_dispatch.py — 派单闭环的六项验收，一条命令可复跑（2026-11-25）。 |
| `tools/verify_dispatch_page_alignment.py` | 派单账本 ↔ 前端 对齐验证器（2026-12-02 AI1） |
| `tools/verify_flaky_repeat.py` | 间歇性测试复跑验收（2026-12-10 军师席） |
| `tools/verify_hooks_min_path.py` | git 钩子在受限 PATH 下的健壮性验收（2026-12-08 军师席） |
| `tools/verify_monday_observe.py` | 首个真实交易日观察窗 · 四读一键只读核验（三态 + 自我证伪） |
| `tools/verify_nginx_whitelist_fix.py` | nginx H4-B 白名单修复的验收器（2026-12-02 AI1） |
| `tools/verify_patch_eol.py` | patch 落地后的行尾纯度验收（2026-12-08 军师席） |
| `tools/verify_private.py` | 转私有之后的验收：5 项全过才算完成，任一项 FAIL 都说明没关严。 |
| `tools/verify_route_chat_prefixes.py` | a0_agent.route_chat 前缀路由覆盖检查（2026-12-08 军师席） |
| `tools/verify_subprocess_stdin.py` | 子进程 stdin 继承检查 + 间歇性回归复跑（2026-12-10 军师席） |
| `tools/void_mojibake_meetings.py` | 把会议纪要里的编码损坏条目标记为 voided（R12 D6 存量处置）。 |
| `tools/volume_backtest.py` | 量能信号历史回放：验证「放量突破」这类规则在历史上是否真有区分度（2026-11-16 WO-VOL-BACKTEST）。 |
| `tools/volume_profile.py` | 量能画像：从 TDX 合作伙伴 API 取日线/分钟量能，回答 T1 反复问的「量能确认」（2026-11-16 WO-VOLUME-PROFILE）。 |
| `tools/w0_a0_0850_deliver.py` | 08:50 定时投递：W0 22 doing 处置建议 → A0 inbox。 |
| `tools/w0_a0_1106_0850_deliver.py` | 11-06 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1107_0850_deliver.py` | 11-07 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1109_0850_deliver.py` | 11-09 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1110_0850_deliver.py` | 11-10 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1111_0850_deliver.py` | 11-11 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1112_0850_deliver.py` | 11-12 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1113_0850_deliver.py` | 11-13 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1116_0850_deliver.py` | 11-16 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1117_0850_deliver.py` | 11-17 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1118_0850_deliver.py` | 11-18 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1119_0850_deliver.py` | 11-19 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1120_0850_deliver.py` | 11-20 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1123_0850_deliver.py` | 11-23 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1124_0850_deliver.py` | 11-24 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_1125_0850_deliver.py` | 11-25 08:50 定时投递：W0 决策提醒 → A0 inbox。 |
| `tools/w0_a0_daily_0850_deliver.py` | 每日 08:50 W0 决策提醒：无日期专用脚本时的通用投递。 |
| `tools/w0_inventory.py` | W0 止血清单（只读）：doing 31 / worktree 42 的可审计处置清单。 |
| `tools/w0_prep_merge.py` | W0 merge 预处理（不删、不合并）： |
| `tools/w0_worktree_bootstrap.py` | 把主仓 live 数据元数据/必要 sqlite 复制到 merge worktree，供分支 fast 门读取。 |
| `tools/w1_acceptance.py` | W1 验收一条命令（机器证，而非"文档称完成"）。 |
| `tools/watch_24h_closeout.py` | Close the 24h watch observation window and write a review (read-only). |
| `tools/watch_24h_probe.py` | Watch 24h observation probe (read-only, paper-only). |
| `tools/watch_feed_to_confirm.py` | WA1 feed → 人工确认（WO-WATCH-FEED）。只读池文件，只建 pending。 |
| `tools/watch_guard.py` | 盯盘 W4+W7 守卫：过期回收 + runner/8789 心跳 watchdog（只读 + 显式路径）。 |
| `tools/watchdog_probe_8093.py` | 8093 看门狗固定探针（K-ORG-114 · 哨薄壳化判例 K-STOCK-197~199）。 |
| `tools/weekly_dep_triage.py` | O8 P3d：依赖 triage 周报段（只读、warn-only、不阻断）。 |
| `tools/weekly_kpi_board.py` | 计划 v2 §5「周日 KPI 看板」只读聚合器（weekly_kpi_board）。 |
| `tools/weekly_report_html.py` | 研发部周报 Markdown→HTML 渲染器（WO-DRILL2-WEEKLYHTML）。 |
| `tools/wip_check.py` | 交付型席位 WIP 检查（只读 tasks.json + org.json + dev_routing_rules.json）。 |
| `tools/worktree_invariant_check.py` | W2 工作树 / abort 不变量只读检查器（2026-10-31 · WO-LEGION-W2-INVARIANT-20261031）。 |
| `tools/wrap_observable.py` | wrap_observable —— 给「失败了却不写日志」的计划任务补一层可观测。 |
| `tools/xsec_profile.py` | 三线交叉标准件 xsec_profile v1.0（总方案 B1 · K-ORG-119 路由注册工具） |
| `tools/xtcloud_client.py` | TDX-Trading 数据查询客户端（默认 http://rookie.xtcloud-tech.com:48088）。 |
| `tools/z_audit_all.py` | 一条命令跑完「对账 → 质量 → 整改」三段（2026-11-25）。 |
| `tools/z_audit_data_consistency.py` | 对账：台面投影值 vs 源账本真值（只读，2026-11-25）。 |
| `tools/z_audit_ledger_quality.py` | 账本质量审计（2026-11-25）：投影对账已全过，这一层查源数据本身可不可信。 |
| `tools/z_audit_to_dispatch.py` | 把审计发现变成派单（2026-11-25）。 |
| `tools/z_reply_fix_draft.py` | 为「答复无实质内容」的质询卡生成补答催办稿（只出稿，不发送，2026-11-25）。 |
| `tools/z_scan_lost_output.py` | 计划任务脚本「静默丢输出」写法普查（2026-11-25）。 |
| `tools/z_verify_all.py` | 所有护栏矩阵合成一条命令（2026-11-25）。 |
| `tools/z_verify_close.py` | 结案/答复的断言矩阵（2026-11-25）—— 第二个"授权类功能"的护栏固化。 |
| `tools/z_verify_negative.py` | 反向验证：故意破坏每道卡，确认对应矩阵会红（2026-11-25）。 |
| `tools/z_verify_proxy.py` | 代批断言矩阵（2026-11-25）：把五种拒绝 + 一种通过固化成可复跑脚本。 |
| `tools/zb_commit.py` | 零界提交助手 zb_commit.py —— 提交前一次性扫掉四类已知拦截（2026-11-27）。 |
| `tools/zb_notify.py` | tools/zb_notify.py —— 治理通知跨地出口（AGENT-MAILBOX 配套）。 |
| `tools/zhaoyun_daily.py` | 赵云治理日报 + deliverables 索引（只读采集，报告落盘）。 |
| `tools/zhice_migration_preflight.py` | 智策 DB 迁移链只读 preflight（ACL-104 第一阶段 / BUG-001 止血工具）。 |
| `tools/zhuge_autorespond.py` | zhuge_autorespond.py — 质询卡的「AI 答复生成器」（2026-11-25）。 |
| `tools/zhuge_brief_digest.py` | 诸葛亮晨报/晚报两期摘要器（纯格式化，不取数、不发送）。 |
| `tools/zhuge_brief_push.py` | zhuge_brief_push：诸葛亮晨报/晚报推送到个人飞书。 |
| `tools/zhuge_brief_snapshot.py` | zhuge_brief_snapshot.py — 诸葛亮双锚取数：本地只读快照 /api/zhuge/brief。 |
| `tools/zhuge_c1_decisions.py` | zhuge_c1_decisions.py — P1-4 与 C1 质询通道打通。 |
| `tools/zhuge_c3_decisions.py` | zhuge_c3_decisions.py — C3 采纳信号 ↔ P1-4 决策记录。 |
| `tools/zhuge_challenge.py` | zhuge_challenge.py — 诸葛亮质询通道离线 MVP（WO-LEGION-ZHUGE-CHALLENGE-20261027 / C1）。 |
| `tools/zhuge_challenge_dispose.py` | zhuge_challenge_dispose.py — 质询卡 open 卡逐张处置（重派 / 作废 / 升级）（2026-12-12 L1-2）。 |
| `tools/zhuge_challenge_model.py` | zhuge_challenge_model.py — P2 真模型质询生成（可选、默认不启用）。 |
| `tools/zhuge_debate.py` | 诸葛 P2 多智能体辩论 v0：三席结构化分歧（只读、不执行）。 |
| `tools/zhuge_decision_record.py` | zhuge_decision_record.py — P1-4 结构化决策记录 v0（追加式 JSONL）。 |
| `tools/zhuge_evidence.py` | zhuge_evidence.py — 诸葛亮能力底座 P0-2/P0-3：联网取证 + 证据 schema。 |
| `tools/zhuge_grounding.py` | zhuge_grounding.py — P1-1：把本地资料（MCP docs 检索）接入诸葛亮回答，强制 [S#] 引用。 |
| `tools/zhuge_mcp_server.py` | zhuge_mcp_server.py — 诸葛亮能力底座 MCP 工具 server（stdio）。 |
| `tools/zhuge_memory.py` | zhuge_memory.py — P1-3 记忆 v0（Mem0 前置；纯 stdlib，JSONL 追加式）。 |
| `tools/zhuge_memory_seed.py` | zhuge_memory_seed：把 P1-4 决策账本中的最终决策写入长期记忆。 |
| `tools/zhuge_planner.py` | 诸葛 P1-6：规划与分解 v0（规则模板，确定性、零依赖、可测）。 |
| `tools/zhuge_rag.py` | zhuge_rag.py — P1-2 M1：诸葛亮 BM25 v0 检索（纯 stdlib，零依赖）。 |
| `tools/zhuge_redteam.py` | 诸葛 P1-8：红队/对抗演练 v0（注入/越狱/幻觉）。 |
| `tools/zhuge_reflector.py` | 诸葛 P1-7：自我反思/一致性 v0（确定性规则，零依赖）。 |
| `tools/zhuge_tool_router.py` | zhuge_tool_router — L5 只读工具自动编排。 |
| `tools/zhuge_wargame.py` | 诸葛 P2 兵棋 v0：三情景推演 + 敏感性 + 触发条件（只读、不执行）。 |

## 3. ADR 索引

| ADR | 标题 |
|---|---|
| [ADR-001-repomap-selfbuilt.md](adr/ADR-001-repomap-selfbuilt.md) | ADR-001 · 仓库地图自研(Aider RepoMap范式吸收) |
| [ADR-002-agents-export-single-source.md](adr/ADR-002-agents-export-single-source.md) | ADR-002 · 27岗子代理导出以bundle为单一事实源 |
| [ADR-003-dev-routing-tool-matrix.md](adr/ADR-003-dev-routing-tool-matrix.md) | ADR-003 · 研发单路由与 ARCH1 工具矩阵授权（A0 L1 批） |
| [ADR-004-docs-taxonomy-diataxis.md](adr/ADR-004-docs-taxonomy-diataxis.md) | ADR-004：文档体系采用 Diátaxis 分类 + ADR 记录架构决策 |
| [ADR-005-agent-observability-otel-genai.md](adr/ADR-005-agent-observability-otel-genai.md) | ADR-005：Agent 可观测采用 OpenTelemetry GenAI 语义约定（分阶段） |
| [ADR-006-worktree-devtask-isolation.md](adr/ADR-006-worktree-devtask-isolation.md) | ADR-006：一单一事 + git worktree 隔离 |
| [ADR-007-tool-matrix-single-source.md](adr/ADR-007-tool-matrix-single-source.md) | ADR-007：工具矩阵（tool_matrix）作为工具授权单一源 |
| [ADR-008-seat-contract.md](adr/ADR-008-seat-contract.md) | ADR-008：席位契约（SOUL / SEAT_CARD / CAPABILITIES / 记忆） |
| [ADR-009-port-registry-entry.md](adr/ADR-009-port-registry-entry.md) | ADR-009：端口注册表为唯一真源，一切绑 127.0.0.1 |
| [ADR-010-credentials-vault.md](adr/ADR-010-credentials-vault.md) | ADR-010：凭据集中到 `_vault`，密文副本 + token 仅环境注入 |
| [ADR-011-data-roots.md](adr/ADR-011-data-roots.md) | ADR-011：唯一数据根 + 运行态根分离，`work` 根退役 |
| [ADR-012-l2-five-elements.md](adr/ADR-012-l2-five-elements.md) | ADR-012：L2 动作五要素审批，沉默≠同意 |
| [ADR-013-scope-and-docs-discipline.md](adr/ADR-013-scope-and-docs-discipline.md) | ADR-013：单机个人 OS 的范围边界与文档纪律 |
| [ADR-014-agent-run-contract.md](adr/ADR-014-agent-run-contract.md) | ADR-014：Agent 运行契约 v1（run / event / conversation） |
| [ADR-015-platform-kernel-composition-model.md](adr/ADR-015-platform-kernel-composition-model.md) | ADR-015：平台内核契约与组合模型 v1 |
| [ADR-016-single-host-integration.md](adr/ADR-016-single-host-integration.md) | ADR-016：唯一宿主整合（零界承接零界 + 智策） |
| [ADR-017-framework-golden-path.md](adr/ADR-017-framework-golden-path.md) | ADR-017：唯一开发框架与黄金路径（ZBF v1） |
| [ADR-020-dev-legion-screen-contract.md](adr/ADR-020-dev-legion-screen-contract.md) | ADR-020 研发军团作战屏 v1 数据契约（只读） |
| [ADR-021-control-plane-selection.md](adr/ADR-021-control-plane-selection.md) | ADR-021：多 AI 军团控制面选型——原方案为主，Paperclip 仅作参考/隔离 PoC |
| [ADR-025-governance-embedding-shadow-to-enforce_v1.md](adr/ADR-025-governance-embedding-shadow-to-enforce_v1.md) | ADR-025 · 治理嵌入开发流（影子→告警→强制，不停工） |
| [ADR-026-emergency-off-window-merge-pii.md](adr/ADR-026-emergency-off-window-merge-pii.md) | ADR-026 · PII W2/W3 窗口外紧急合并（质量闸绕过 + merge train force） |
| [ADR-027-gatehealth-branch-closure_v1.md](adr/ADR-027-gatehealth-branch-closure_v1.md) | ADR-027 · GATEHEALTH 分支结案归档（不申请 H5 钉扎例外） |
| [ADR-028-gate-interpreter-explicit_v1.md](adr/ADR-028-gate-interpreter-explicit_v1.md) | ADR-028：质量门执行契约 —— 解释器显式化 + 输出捕获正确性 |
| [ADR-029-devtask-reopen_v1.md](adr/ADR-029-devtask-reopen_v1.md) | ADR-029：devtask 补齐 `reopen` 能力（在册单的 worktree/分支重建） |
| [ADR-20261103-分钟K线数据核查与缠论可实现性_v1.md](adr/ADR-20261103-分钟K线数据核查与缠论可实现性_v1.md) | ADR-20261103 · 分钟K线数据核查与缠论战法可实现性修正 |

## 4. 约定与入口

- 开发宪法：[AGENTS.md](../AGENTS.md)
- 文档总索引：[docs/README.md](README.md)
- 交付物：[deliverables/](../deliverables/)
- 代码库智能：`python -X utf8 tools/codebase_intel.py map|search|refs|impact`

### AGENTS.md 章节

- 0. 平台身份
- 1. 端口铁律（不许互抢）
- 2. 前端准入三件套（新页面缺一不收）
- 3. 隔离与并发（多 Agent 同时开发）
- 4. 任务单纪律
- 5. 评审门（merge 自动执行，全绿才放行）
- 6. 受训与记忆（怎么让 Agent 越用越准）
- 7. 红线（历史踩过、代价高的）
- 8. 工程命名与别名注册表（2026-10-17 立章）
- 9. 敏捷开发与治理标准（ADGS v1.1 试行，2026-11-02 立章）
