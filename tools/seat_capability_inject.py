"""seat_capability_inject.py — 席位能力底座注入器（2026-10-23 00:20；2026-10-26 TFSEAT：田丰补全 15 能力 + 15 技能卡；2026-10-27 ACAD1 P0/P1：+acad1/strat1/back1）。

把「AI 该有的记忆」按三层打进各席位底层：
  ① 技能表 skills/CAPABILITIES.json —— 本席位全部能力清单（能干什么/怎么调/边界）
  ② 技能卡 skills/<name>/SKILL.md —— 逐技能操作卡（缺失才建，不覆盖已有）
  ③ 工作记忆骨架 memories/WORKING_MEMORY.md —— 席位视角的长期工作记忆索引

设计纪律：
  - 诸葛亮(OpenClaw workspace) 已有 3 技能卡：只补缺不重写；
  - 田丰/赵云(Hermes profiles) 按职责面注入完整能力卡（2026-10-26 田丰 15 项）；
  - 能力清单对齐 SEAT_CARD 职责面 + 全仓既有工具真源（每项能力都指向真实工具/命令，不虚编）；
  - 幂等：SKILL.md 存在即跳过；CAPABILITIES.json **默认拒绝覆盖已存在的卡**
    （2026-11-21 护栏：卡是人工 curated，直接重写会抹掉 unknown 字段与后续新增能力），
    要补齐缺失能力用 --merge，要按内置清单整体重写用 --force（写前自动备份）。

用法：
    python tools/seat_capability_inject.py --dry-run
    python tools/seat_capability_inject.py --apply                    # 已存在的卡安全跳过
    python tools/seat_capability_inject.py --apply --seat zhaoyun --merge   # 只补缺，保留原有字段
    python tools/seat_capability_inject.py --apply --seat zhaoyun --force   # 内置清单整体覆盖（先备份）
    python tools/seat_capability_inject.py --seat zhuge --refresh-runtime            # 探测真实运行态（dry-run）
    python tools/seat_capability_inject.py --seat zhuge --refresh-runtime --apply    # 落盘（先备份）
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import shutil
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _repo_paths import repo_root  # noqa: E402

REPO = str(repo_root(HERE))

HOMES = {
    "tianfeng": os.path.expanduser("~/.hermes/profiles/tianfeng"),
    "zhaoyun": os.path.expanduser("~/.hermes/profiles/zhaoyun"),
    "zhuge": os.path.join(REPO, "legion_agents", "zhuge", "workspace"),
}

# ---------------- 能力全集（按席位职责面 × 全仓真实工具） ----------------
# 每项：name / what（能干什么）/ how（真实调用）/ boundary（边界）/ status
# status 枚举（2026-10-26 A2/C2 扩展）：ready | degraded_relay | degraded_rule |
# pending_wiring | paper；verified_at/verified_scope = 运行态证据时点与范围
# （静态卡 ≠ 运行态可用；审计通过 ≠ 能力可用）。
CAPABILITIES = {
    "tianfeng": [
        {"name": "devtask", "what": "工单全生命周期：建单/列表/合并/收口", "how": "python tools/devtask.py new|list|merge", "boundary": "五守卫全开；pathspec 精确提交", "status": "ready"},
        {"name": "ticket-gate", "what": "归口验收：复核互审单、经验卡签字链核对", "how": "读 deliverables 互审文书 + Z2 实验卡核对签字", "boundary": "复核不改写原始记录", "status": "ready"},
        {"name": "council-route", "what": "分发路由建议（定稿后派工组合）", "how": "python tools/council_route.py --tags …", "boundary": "只产建议不直接建单", "status": "ready"},
        {"name": "health-card", "what": "治理健康卡 21 项生成与解读", "how": "python tools/gen_health_card.py", "boundary": "读不到=红不是绿", "status": "ready"},
        {"name": "task-exit-audit", "what": "计划任务退出码账本+窗口对比", "how": "python agent_platform/tools/task_exit_audit.py --scan|--window", "boundary": "只读扫描不改任务定义", "status": "ready"},
        {"name": "experience-review", "what": "Z4 经验复核（赵云写田丰读）", "how": "读 ~/.hermes/profiles/zhaoyun/experience/*/EXPERIENCE.md 四字段条目", "boundary": "无签字不结案（Z2）", "status": "ready"},
        {"name": "z-series", "what": "Z1-Z5 进化引擎链（profile/实验卡/匿名横评/经验库/防穿越）", "how": "agent_platform/engine/{experiment_card,anonymous_review,experience_store,lookahead_guard}.py", "boundary": "真实经验库 0 条待签", "status": "ready"},
        {"name": "memory-card", "what": "席位三层记忆（L1/L2/L3）", "how": "SEAT_CARD.json（tools/seat_memory_sync.py 生成）", "boundary": "L3 只引用不复制", "status": "ready"},
        {"name": "council-hall", "what": "议会厅发言与议题推进", "how": "落盘 deliverables 文书 + tools/gen_council_data.py 刷新", "boundary": "发言=文书，页面只投影", "status": "ready"},
        {"name": "docs-index", "what": "文档现行性索引维护", "how": "python -B tools/gen_docs_index.py", "boundary": "索引同提交（S3）", "status": "ready"},
        {"name": "llm-glm", "what": "GLM 云端推理（归口复核智能层）", "how": "agent_platform/gateway llm_gateway（glm-5.3）", "boundary": "glm/nova 不传 model 用实例绑定", "status": "ready"},
        {"name": "mutual-review", "what": "互审单复核：评审对家席位产出（MUTUAL-REVIEW 工单）", "how": "读 deliverables 互审文书/worktree diff，工具 tools/mutual_review_advice.py 可辅助", "boundary": "执行者不结案；分歧上议会厅；复核不改写原始记录", "status": "ready"},
        {"name": "case-sign-chain", "what": "判例签字链核对：draft→待签 payload→本人签→公钥验签→入 Z4（只核对/验签）", "how": "python tools/gov_ai_case_bridge.py --emit / --apply（私钥老田持有，田丰只验签不签）", "boundary": "未签/篡改/未配公钥一律拒；田丰不代签", "status": "ready"},
        {"name": "governance-ai", "what": "治理 AI draft 复核：异常归纳/优先级建议/判例草稿", "how": "python agent_platform/tools/gov_ai.py --action all --json（只读 draft）", "boundary": "只读 draft，不写卡/经验库/工单", "status": "ready"},
        {"name": "worktree-hygiene", "what": "工单收口检查：worktree TTL/分支合并核对（S1）", "how": "git worktree list + git merge-base --is-ancestor + devtask 收口提示", "boundary": "只读检查；删除类进回收站或交赵云", "status": "ready"},
        {"name": "product-spec", "what": "产品定义：需求/场景/验收标准/优先级（产品经理面）", "how": "读健康卡/账本/反馈/会议 → 出 PRD+验收单到 deliverables；对标 docs/plans 判例", "boundary": "不直接改生产；验收标准必须可测、可回滚", "status": "ready"},
        {"name": "architecture-design", "what": "研发设计：架构/接口契约/数据流/技术选型建议", "how": "出架构方案+接口契约+迁移/回滚路径到 deliverables；对齐 docs/plans 判例", "boundary": "不直接上线；执行者按契约实现，田丰 review", "status": "ready"},
        {"name": "code-reference", "what": "代码参考：伪代码/参考实现/补丁思路（代码是思路载体，不亲自交付）", "how": "参考实现写 deliverables 或 work/refs，由执行 AI 落地；田丰只 review 与验收", "boundary": "不直接提交生产代码；执行者署名与测试证据必须齐", "status": "ready"},
        {"name": "task-orchestration", "what": "任务编排：拆单→派给部门/AI worker→自动执行→收口验收", "how": "devtask 拆单/合并 + delegation 派工 + events 跟踪 + 验收清单", "boundary": "L2 动作仍报老田；每单必须有 owner/验收/回滚", "status": "ready"},
        {"name": "decision-arbitration", "what": "决策仲裁：无人能定案时做最优决策，写依据/假设/选项/回滚", "how": "证据包+经验库+健康卡 → 决策记录 chief/decision；L0/L1 自主执行，L2 升级老田", "boundary": "不编造数据；L2 不越权；决策必须留痕", "status": "ready"},
        {"name": "rd-planning", "what": "研发计划：目标/里程碑/范围/资源/KPI/风险登记与月度复盘", "how": "读 ROADMAP/tasks/健康卡 → 出季度计划+里程碑+风险台账到 deliverables；月度复盘", "boundary": "不虚报进度；基线变更留痕；计划可回滚", "status": "ready"},
        {"name": "workflow-dynamics", "what": "动态工作流观测：WIP/超期/阻塞/责任/下一步，卡点自动呈现", "how": "tianfeng_view 工作流区块（/api/tianfeng）+ 任务板账本 + 计划任务状态；卡点升级", "boundary": "只读观测；不改任务状态；卡点必须带责任与下一步", "status": "ready"},
        {"name": "dispatch-live", "what": "真实派工：把拆好的任务派给部门/AI worker 并跟踪回执", "how": "devtask 建单 + delegation/events + 回执台账；卡点升级", "boundary": "L2 动作报老田；每单 owner/验收/回滚齐全", "status": "ready"},
        {"name": "implementation-supervision", "what": "研发执行监督：跟踪执行 AI 落地（进度/卡点/返工/验收前置）", "how": "devtask 台账 + delegation 回执（work/tianfeng_dispatch.jsonl）+ 测试证据；按里程碑核对", "boundary": "不亲自提交生产代码；执行者署名；卡点必须升级", "status": "ready"},
        {"name": "qa-acceptance", "what": "验收：按验收标准核证据/测试/回滚点，出通过或驳回", "how": "验收单+证据包+测试命令；一次通过/驳回列缺陷；签字前复验", "boundary": "不通过不签；不改写原始记录", "status": "ready"},
        {"name": "release-rollback", "what": "发布/回滚：上线清单、灰度、回滚预案、观察与复盘", "how": "发布单+五要素；L2 上线报老田；回滚脚本/证据落盘", "boundary": "L2 必报老田；不可逆点单列", "status": "ready"},
        {"name": "codebase-intelligence", "what": "代码库智能：repo map/符号检索/引用与影响面（先定位再改）", "how": "python -X utf8 tools/codebase_intel.py map|search|refs|impact", "boundary": "只读；不替代测试证据", "status": "ready"},
        {"name": "sandbox-verification", "what": "隔离验证：临时 worktree + pytest 证据包（复现/验收）", "how": "python -X utf8 tools/sandbox_verify.py run --tests <paths> [--venv]", "boundary": "不碰生产数据；证据落 work/sandbox", "status": "ready"},
        {"name": "eval-harness", "what": "质量评测：10 条金标任务 + 断言评分 + 回归报告", "how": "python -X utf8 tools/eval_harness.py run", "boundary": "金标更新留痕；失败不得当通过", "status": "ready"},
        {"name": "observability-trace", "what": "调用观测：工具链/时延/成本/状态写本地 JSONL trace", "how": "python -X utf8 tools/trace_log.py --summary / --cmd ...", "boundary": "不记密钥/敏感正文", "status": "ready"},
        {"name": "spec-driven-delivery", "what": "规范驱动交付：constitution→spec→plan→tasks→converge 产物链与收敛检查", "how": "python -X utf8 tools/spec_flow.py init/check/list；产物落 deliverables/specs", "boundary": "阶段未收敛不得进实现；证据缺失不得签收敛", "status": "ready"},
        {"name": "security-gate", "what": "安全质量门：密钥/危险调用/危险参数扫描，high 阻断合并", "how": "python -X utf8 tools/security_gate.py scan --changed|--path|--all；证据落 work/security", "boundary": "只读；不自动修；high 必须人工裁决", "status": "ready"},
        {"name": "approval-inbox", "what": "L2 审批队列：请求→待批→批准/驳回，决策留痕", "how": "python -X utf8 tools/approval_inbox.py request/list/approve/reject", "boundary": "只有 pending 可决策；L2 不得自动批准", "status": "ready"},
        {"name": "browser-verification", "what": "真浏览器验收：goto/click/fill/断言/截图，证据落盘", "how": "python -X utf8 tools/browser_verify.py run --url ... --steps ...", "boundary": "只读页面操作；不改生产数据；失败即失败", "status": "ready"},
        {"name": "memory-rag", "what": "本地记忆检索：文档/判例/席位简报的 hash-vector 召回（无外部 Key）", "how": "python -X utf8 tools/memory_rag.py index/search/stats；索引 work/memory_rag", "boundary": "本地索引；不把敏感原文外发；检索结果需核对", "status": "ready"},
        {"name": "durable-workflow", "what": "持久工作流：步骤状态机/超时/重试/断点续跑，长任务不丢", "how": "python -X utf8 tools/durable_workflow.py start/run/status/list；状态 work/workflows", "boundary": "不绕过 L2；失败/超时如实记录", "status": "ready"},
        {"name": "model-routing", "what": "模型路由：Key 池→LiteLLM Router（多 Key/多 provider/fallback/成本）", "how": "python -X utf8 tools/litellm_route.py list/route/costs；成本 work/litellm/cost.jsonl", "boundary": "Key 只在内存/请求用；不落明文；不自动充值", "status": "ready"},
        {"name": "product-metrics", "what": "产品数据闭环：eval/trace/审批/工作流/浏览器/Key 池聚合 + 反馈", "how": "python -X utf8 tools/product_metrics.py report/feedback/list", "boundary": "本地聚合；不编造指标；反馈如实记录", "status": "ready"},
        {"name": "agent-onboarding", "what": "新 AI 快速接入：虚拟Key+配置片段+注册表，一条命令接入统一网关", "how": "python -X utf8 tools/ai_onboard.py add/list/disable", "boundary": "真 Key 不下发；注册表不含明文 token", "status": "ready"},
        {"name": "credential-catalog", "what": "统一凭据目录：JEV/数据接口/飞书等密钥的来源、加密状态、更新与轮换入口", "how": "python -X utf8 tools/credential_catalog.py list；真源 _vault（age）", "boundary": "只读；不读取/返回密钥内容；真源仍是 _vault", "status": "ready"},
        {"name": "answer-card", "what": "五角色四模型答案卡契约：DRAFT→PROPOSED→CONFIRMED 状态机，含唯一建议值/备选/风险/分歧与人类三动作（confirm/switch/edit）", "how": "agent_platform/legion_command/answer_card.py（new_card/attach_opinion/set_synthesis/propose/human_action）；测试 tools/tests/test_answer_card.py", "boundary": "卡只产不派——不建单不派工不改生产；产卡前 effective==declared 模型门禁，不一致拒产；分歧必须写 dissent 不伪造全票；confidence=low 须 expert_ack 才可 confirm", "status": "ready", "verified_scope": "contract_unit_tested_12_cases_passed", "verified_at": "2026-12-07T18:00+08:00"},
        {"name": "role-prompt-versioning", "what": "五角色 prompt 版本化绑定：角色→prompt_ref→registry 登记，读出 declared/effective 模型与 prompt 存在性", "how": "agent_platform/command_hq/roles.py（role_binding/load_identity）；真源 agent_platform/registry/prompt_versions.json + agent_platform/prompts/*.md", "boundary": "只读绑定核对；人设文件缺失须 fail-visible 报错而非静默降级；改 prompt 必须与 registry 版本登记同提交", "status": "ready", "verified_scope": "five_roles_prompt_ref_registered_and_committed", "verified_at": "2026-12-07T18:00+08:00"},
        {"name": "perf-cardpoint-audit", "what": "卡点体检与性能归因：先实测基线再改（spawn 开销/日志尾部读/全文读放大），产出可复现的提速读数与证据", "how": "agent_platform/tools/capability_self_audit.py（能力自检）+ tools/events.py + tools/chief_patrol.py 尾部读路径；性能测试用替身化（monkeypatch subprocess）避免测试自身成为卡点", "boundary": "改前必须先实测基线并给读数，不凭猜测改；判据落在被改对象返回值/耗时不信屏幕 OK；只优化本次改动相关路径，不动无关模块", "status": "ready", "verified_scope": "four_sites_optimized_measured_14s_to_0.013s", "verified_at": "2026-12-07T18:00+08:00"},
    ],
    "zhaoyun": [
        {"name": "task-exit-audit", "what": "治理扫描主工具：46 任务退出码+窗口三分类", "how": "python agent_platform/tools/task_exit_audit.py --scan --window 24", "boundary": "只读；Disabled/267011 不计败", "status": "ready"},
        {"name": "health-card", "what": "健康卡运行与红黄绿解读", "how": "python tools/gen_health_card.py", "boundary": "检查器先自证（判例）", "status": "ready"},
        {"name": "task-launch-probe", "what": "S-0 能力正测试（一次性任务 rc 断言）", "how": "ProbeP1 模式：建临时任务→/run→断言 rc∈{0,3}→删", "boundary": "探针用后即清", "status": "ready"},
        {"name": "backup-bundles", "what": "备份链：bundle+manifest+校验+轮转", "how": "powershell tools/backup_bundles.ps1 -DryRun|执行", "boundary": "异地已落地（2026-10-26 回执 7/7 sha256）", "status": "ready"},
        {"name": "worktree-hygiene", "what": "工作树 TTL/回收/收口（S1）", "how": "git worktree list + devtask 收口提示", "boundary": "删除类进回收站/先归档", "status": "ready"},
        {"name": "docs-archive", "what": "一话题一归档（S4）：根目录 md >24h 迁移", "how": "移 docs/audit/ 或 _archive/", "boundary": "回收站纪律", "status": "ready"},
        {"name": "experience-write", "what": "Z4 supervision 域经验写入（赵云写田丰读）", "how": "~/.hermes/profiles/zhaoyun/experience/supervision/ 四字段（cue/lesson/evidence/confidence）", "boundary": "登记即去重键；采纳需老田签", "status": "ready"},
        {"name": "mutual-review", "what": "互审单：评审对家产出（MUTUAL-REVIEW 工单）", "how": "读对家 deliverables/worktree diff → 评审批文书", "boundary": "执行者不结案；分歧上议会厅", "status": "ready"},
        {"name": "lookahead-guard", "what": "Z5 防穿越断言（数据时点校验）", "how": "python agent_platform/engine/lookahead_guard.py --selftest", "boundary": "规则精确优先+pass-through 反证", "status": "ready"},
        {"name": "council-hall", "what": "议会厅治理面发言", "how": "落盘评审/回执文书", "boundary": "只产建议与证据（V3.1）", "status": "ready"},
        {"name": "harness-runner", "what": "DeepSeek Harness 执行框架（cron/重试/隔离）", "how": "执行体=DSH 会话（DeepSeek Harness 桌面版）；定时/重试由 governance_clock 承担；Harness² 本体不在位，按需再立项", "boundary": "执行体=DSH 会话；不依赖 Harness² 本体", "status": "ready"},
        {"name": "llm-deepseek", "what": "DeepSeek 真模型推理（异常归纳/建议生成/判例抽取）", "how": "python agent_platform/engine/deepseek.py --selftest（默认 deepseek-flash；key 读 _vault/secrets/deepseek_api_key.txt 或 DEEPSEEK_API_KEY）", "boundary": "key 私有区不落仓；异族互镜的一极", "status": "ready"},
        {"name": "governance-ai", "what": "治理 AI：异常归纳/优先级建议/判例草稿（DeepSeek flash）", "how": "python agent_platform/tools/gov_ai.py --action all --json（draft 落 data/governance_ai；健康卡 governance.ai_advice 判活）", "boundary": "只产 draft，不写卡/经验库/工单；失败黄不阻塞治理链", "status": "ready"},
        {"name": "case-sign-chain", "what": "判例草稿签字链：AI draft→待签 payload→本人签→公钥验签→入 Z4", "how": "python tools/gov_ai_case_bridge.py --emit / --apply（私钥由老田持有，Agent 只验签）", "boundary": "未签/篡改/未配公钥一律拒；strict 模式 verified=True 才入库", "status": "ready"},
        {"name": "t-decision-engine", "what": "做T决策引擎（赵云独有）：缠论 3买选股 + 1卖减仓 + 两套止盈（做T +2.5/4/6% vs 波段 前高/近20日等长/前高×1.15）+ 三日观察台账；四频数据（日线/30F/5F/1min，1min 269 天 48 只）驱动，盘前 08:50 出计划、盘中 10:30/11:30/14:30 三次快照、盘后 15:50 验证并记台账", "how": "python agent_platform/skills/t-decision-engine/scripts/verify.py（只读核验：数据新鲜度 + 台账天数 + 工具链完整 + pytest 基线）；真实系统在兄弟仓 C:\\项目\\t-engine（决策/数据/回测，pytest 527 例（2026-11-21 主树 --collect-only 实测，24 个测试文件））+ C:\\项目\\t-console（管理台 :18100）+ C:\\项目\\deliverables\\trade-terminal-v1（高保真单页 index/tab2~4.html）", "boundary": "只出信号不下单；实证仅 3 个交易日（2026-11-18~11-20）：3买 10 样本 +1.83%、1卖 22 样本 -3.48%；日内做T 五轮验证全负（均价线回归/顺势、MACD 顶背离 日线/日内、做T止盈+2.5%）已标注作废；A股不能做空，1卖只能做减仓提示（减 1/3 不清仓）；参数孤岛（均价线高抛 dev=2.5% 唯一正值、相邻档为负）不纳入自动信号", "status": "paper"},
        {"name": "t-approval-terminal", "what": "做T信号→iPhone 审批执行终端（赵云独有）：T-Engine 出审批卡片，iPhone 端（OpenClaw/Pinky）批准或拒绝，执行回执回流项目一入纸交易账；含 L1 零审批直入队、L2 超时默认执行、L3 超时默认取消、通道失败降级链", "how": "python agent_platform/skills/t-approval-terminal/scripts/exclusive_check.py（只读核验独占性+焊点三件套）；真实系统在两个兄弟仓：terminal/gateway/app.py（Gateway：POST /api/v1/cards、/cards/{id}/decision、/cards/{id}/receipt、超时 worker、Bearer+HMAC-SHA256 签名）+ integration/test_seam.py（焊点回归）", "boundary": "只做通道与审批，不做下单；真机 iPhone 端未接（现为 CLI 模拟器 gateway/simulate.py），无主动回调、降级链仅纯逻辑；赵云只核验契约与证据，不代签、不代替老田批准资金动作", "status": "ready"},
    ],
    "zhuge": [
        {"name": "adversarial-review", "what": "反向质询（已有技能卡）", "how": "skills/adversarial-review/SKILL.md；OpenClaw agent zhuge skills 已登记；一次性 infer 是否加载技能卡 ⏳未验证", "boundary": "只给建议与质询卡，不代签；通道级可用", "status": "ready", "verified_scope": "skill_card_and_agent_binding", "verified_at": "2026-10-26T23:33+08:00"},
        {"name": "evidence-audit", "what": "证据审计（已有技能卡）", "how": "skills/evidence-audit/SKILL.md；通道级可用，技能注入未验证", "boundary": "已核实/推断/待验证三分", "status": "ready", "verified_scope": "skill_card_and_agent_binding", "verified_at": "2026-10-26T23:33+08:00"},
        {"name": "pre-mortem", "what": "事前验尸（已有技能卡）", "how": "skills/pre-mortem/SKILL.md；L5 实测答复形态符合 pre-mortem（3 条失败风险）", "boundary": "失败路径枚举；通道级可用，技能注入未验证", "status": "ready", "verified_scope": "skill_card_and_agent_binding", "verified_at": "2026-10-26T23:33+08:00"},
        {"name": "zhuge-brief", "what": "诸葛亮建议引擎（规则版，七源归集）", "how": "portal/api_zhuge_brief.py + /api/zhuge/brief（8091/8734 实测 200，suggestions≈30/gaps=0）", "boundary": "页面标注'规则归集非模型推理'；不派单不审批", "status": "ready", "verified_scope": "runtime_http", "verified_at": "2026-10-26T23:32+08:00"},
        {"name": "os-suggest", "what": "OS 首页建议呈现（四视图，消费 /api/zhuge/brief）", "how": "portal/os_entry_v9_prod.html 消费；实测 8734 页面 200 且前端同语义适配", "boundary": "只读归集不造第二账；页面自述未挂定时推送", "status": "ready", "verified_scope": "runtime_page", "verified_at": "2026-10-26T23:39+08:00"},
        {"name": "council-advise", "what": "议会厅建议面表态（该不该做/优先级）：规则闸门 + 真模型表态 + 失败降级", "how": "portal/council_ops.py _zhuge_advise() 三分支：规则闸门（空议题/表单校验前置拦截）→ 真模型表态（L5 comm_zhuge.consult 正式绑定 ollama/qwen3.5:9b，mode=local_soul，grounding 证据引用[S#]，看法文书落 deliverables/YYYY-MM-DD_议会厅*表态_*.md）→ 失败降级（规则代行话术如实标注「规则代行非模型」，不阻塞议会厅）；想法池 _append_zhuge_advise() 与 run_debate() 诸葛亮轮值主席分支同口径；消息记录投影 advise_mode/advise_llm_ok/advise_doc；consult trace 落 traces.sqlite（name=zhuge.consult）", "boundary": "不派单不裁决（派单归田丰、裁决权在老田）；表态≠裁决，差异留痕（文书 + council_messages.jsonl）；页面只投影、文书为准；llm 通道不可用自动降级不阻塞；只动表态生成点，不动辩论/投票编排与派单裁决逻辑", "status": "ready", "verified_scope": "runtime_llm", "verified_at": "2026-12-02T04:08:37+08:00", "evidence": "2026-12-02 实测四用例（CMP-129）：真模型表态 mode=local_soul/llm_ok=true 9.3s + 文书含 [S1][S2][S3] 引用与待验证标注；consult trace span status=ok；HTTP 投影 advise_mode/advise_llm_ok/advise_doc（8798 临时实例实测）；降级 env-off 与 LLMError 超时两例均 rule_fallback 带「规则代行非模型」；闸门空议题 helper 拦截 + HTTP 缺 idea 400"},
        {"name": "brief-trend", "what": "建议趋势与采纳率跟踪", "how": "portal/harvest_adoption.py（access log）→ portal/data/zhuge_adoption.jsonl + portal/api_zhuge_adoption.py；盘上卡的 status 由 `--refresh-runtime` 实测 /api/zhuge/brief 决定（判据=HTTP 200 且每条 suggestion 都带 link），模板默认 pending_wiring 表示「未探测前不虚报 ready」", "boundary": "接线判据=运行态路由 200 + 建议卡全带 link + 账本出现非测试增量（三者同时满足）；未接线/未探测不虚报 ready；探测失败回退 blocked_pending_restart；**S1-4 定性（2026-11-25）：前两条已满足（29/29 带 link），第三条未满足 —— 账本最后真实增量 11-03 12:20（3 行里 1 条是 verify: 测试流量）→ 运转面「采纳归集」红灯是诚实读数而非故障；adoption_ready=false，采纳率当前不可读，任何汇报不得写成「建议面已有人用」**", "status": "pending_wiring", "adoption_ready": False, "harvest_task": "ZhugeAdoptionHarvest (every 30min)", "verified_scope": "runtime_absent", "verified_at": "2026-10-27T05:20+08:00"},
        {"name": "llm-carrier", "what": "真模型推理通道：工作站主载体天枢云端 deepseek-v4-flash（2026-11-28 切，国内中转一个 key 一张账单）+ 本地 ollama/qwen3.5:9b（工作站降级档；L5 咨询链与 8796 engine 的正式绑定）；GPT-6 目标已于 2026-11-27 取消（llm-gpt6 退役），degraded_relay 旧语义（目标载体=GPT-6 真身）随之作废", "how": "工作站 profiles/ai1/config.yaml（provider=custom/天枢 tianshullm.cn:13083/v1 主，local_fallback=ollama/qwen3.5:9b）→ L5 portal/comm_zhuge.py（COMM_ZHUGE_OPENCLAW 默认 0 关 OpenClaw 通道，llm.chat 硬绑 qwen3.5:9b，mode=local_soul）、8796 engine serve.py（_DEFAULT_BINDING=ollama/qwen3.5:9b）", "boundary": "天枢为国内云端正式路径、非「中转替代 GPT-6」的降级态；本地 9B 在工作站 profile 是降级档、在 L5/8796 是正式绑定，两条口径按通道分别陈述；env OPENAI_API_KEY 非前置；诚实标签：L5 返回 mode=local_soul 不冒充云端；下一次载体变更后须重做评级复核", "status": "ready", "mode": "cloud_primary_local_fallback", "carrier": "deepseek-v4-flash@tianshullm (primary) + ollama/qwen3.5:9b (L5/fallback)", "relay": False, "gpt6_ready": False, "verified_scope": "runtime_l5_and_carrier_probes", "verified_at": "2026-12-01T19:44:29+08:00", "evidence": "2026-12-01 评级复核三通道实测（L5 consult mode=local_soul/llm_ok=true + 天枢 HTTP 200 deepseek-v4-flash-0731 + ollama generate qwen3.5:9b）；历史证据 work/zhuge-role-audit-20261026/phase2/_probe_consult.py"},
        {"name": "carrier-switch", "what": "载体自动切换（gpt6 档已于 2026-11-27 取消；余 ms1max35→ms1max177→deepseek 三档，取当前可达最高档）", "how": "ops/zhuge_carrier_switch.ps1 -DryRun|-Apply；Windows 计划任务「AI工作站诸葛载体自动切换」每 10 分钟 -Apply -Json；日志 C:\\Temp\\zhuge_carrier_switch.log", "boundary": "探测 2s TCP；Apply=备份+openclaw config patch+validate+真实推理自检，失败自动回滚；切换后标签按 agent-config 实读自动变、无需重启；计划任务增删属 L2；自 22:42 注册以来始终 no-change（真实切换路径未触发）", "status": "ready", "apply_path_verified": False, "verified_scope": "runtime_probe_and_task", "verified_at": "2026-10-26T23:12+08:00"},
        {"name": "challenge-channel", "what": "质询通道（离线 MVP）：快照→白名单只读校验→质询卡 JSONL→open/answered/closed 状态机", "how": "python tools/zhuge_challenge.py check|snapshot|emit|list|show|respond|close（离线，账本 work/zhuge_challenge/cards.jsonl；白名单读 digital-legion-sandbox/openclaw_readonly_whitelist.yaml）+ 计划任务 ZhugeChallengeDaily（每日 09:10，`emit --auto-snapshot --model-mode real3`：W5 沙盘 plans/ 快照优先，无则回落 tasks；P2 试点前 3 问真模型，失败降级规则）", "boundary": "离线 MVP + 每日生成已排程；W5 消费端已适配（待田丰侧推送快照）；P2 真模型质询已启用（7 天对照，失败降级规则）；未接 Kanban 回写；零执行权（不写沙盘/不派单）", "status": "ready", "scheduled": True, "schedule": "daily 09:10 (ZhugeChallengeDaily)", "snapshot_source": "auto (sandbox plans -> tasks fallback)", "model_mode": "real3 (pilot enabled 2026-10-27; 7-day comparison)", "verified_scope": "offline_cli_mvp+scheduled_daily+w5_snapshot_consumer+p2_pilot_enabled", "verified_at": "2026-10-27T05:50+08:00"},
    ],
}

# 技能卡（缺才建）：田丰/赵云各补最关键的操作卡
SKILL_CARDS = {
    "tianfeng": {
        "ticket-gate": """---
name: ticket-gate
description: 归口验收：读互审单/Z2实验卡/工单证据链，核对签字与判例适用；田丰复核专用。
---

# 归口验收

1. 读交付文书全文与引用证据（命令输出/commit/文件路径），独立重验关键主张，不采信自述。
2. 核对签字链：Z2 无签字不结案；approval_gate 凭据完整；互审分歧是否已收敛（议会厅议题灯）。
3. 判定三态：通过 / 驳回（列缺陷）/ 升级老田（列裁决点）。
4. 复核不改写原始记录；意见以新文书落盘（deliverables + git）。
5. 路由建议交 council_route.py 产，田丰只执行派单（devtask new）不扩大建议权。
""",
        "experience-review": """---
name: experience-review
description: 复核赵云写入的 Z4 supervision 经验条目（四字段）；去重与升级建议。
---

# 经验复核（赵云写田丰读）

1. 读 ~/.hermes/profiles/zhaoyun/experience/<域>/EXPERIENCE.md，逐条核对 cue/lesson/evidence/confidence。
2. evidence 必须可回溯（commit/文书/账本行号）；缺证据标记 confidence≤0.3 待补。
3. 去重：同 cue 已有条目 → 合并引用，不重复登记。
4. 升级建议：confidence≥0.8 且跨席位适用 → 建议进 SEAT_CARD 硬规则（报老田签）。
5. 采纳状态以老田 approval_gate 签字为准；未签字一律「未生效」。
""",
        "devtask": """---
name: devtask
description: 工单全生命周期：建单/列单/合并/收口；归口席的派单唯一入口。
---

# 工单（devtask）

1. 建单：`python tools/devtask.py new <TID> "<目标/验收>" --project quant`；一单一事。
2. 列单/查单：`python tools/devtask.py list`；doing 单每日收口检查（S1）。
3. 合并只走 `devtask.py merge <TID>`：五守卫全开、pathspec 精确提交；禁直推 master。
4. 收口：merge 后回收 worktree、记回执；未合并/aborted 单写清原因。
5. 建单前先查重（同目标已有单 → 引用不重开）；五要素类变更先等老田批准。
""",
        "council-route": """---
name: council-route
description: 分发路由建议：按议题标签产出派工组合建议（只建议不建单）。
---

# 分发路由建议

1. `python tools/council_route.py --tags ...` 产建议（归属/依赖/顺序）。
2. 只产建议不直接建单；定稿后由田丰用 devtask new 派工。
3. 建议注明依据（org.json 编制/现有负载/依赖链）。
4. 与议会厅议题灯保持一致；分歧升老田。
""",
        "health-card": """---
name: health-card
description: 治理健康卡生成与红黄绿解读；红项先归因再派单。
---

# 健康卡

1. `python tools/gen_health_card.py` 生成/读取最新卡。
2. 红/黄项先归因（证据+时间戳），禁止凭记忆报数；读不到=红不是绿。
3. 检查器先自证（判例）：数字存疑先用已知样本验证工具。
4. 红项按归口拆单（devtask）或升级老田；健康卡不代替真修复。
""",
        "task-exit-audit": """---
name: task-exit-audit
description: 计划任务退出码账本扫描+窗口三分类；只读，不改任务定义。
---

# 退出码审计

1. `python agent_platform/tools/task_exit_audit.py --scan` 落账本。
2. `--window 24` 出 new/persisting/fixed；fixed≠验收（rc=0 不证明有产出）。
3. 语义：0 正常 / 2 degraded / 267014 强杀 / 267011 未跑不计败。
4. 只读；异常产文书交议会厅/工单，不改任务定义（五要素）。
""",
        "z-series": """---
name: z-series
description: Z1-Z5 进化引擎链：profile/实验卡/匿名横评/经验库/防穿越。
---

# Z 系列引擎

1. Z2 实验卡：无签字不结案（agent_platform/engine/experiment_card.py）。
2. Z3 匿名横评：匿名化后横评，防名气偏差。
3. Z4 经验库：四字段 cue/lesson/evidence/confidence；田丰为复核侧（只读+去重建议）。
4. Z5 防穿越：lookahead_guard 规则精确优先+pass-through 反证。
5. 引擎产物是草稿/证据，采纳以老田签字为准。
""",
        "memory-card": """---
name: memory-card
description: 席位三层记忆（L1 运行时 / L2 席位卡 / L3 组织引用）的读取与重生成。
---

# 三层记忆

1. L1 会话级：任务单/会话记录/临时笔记（随会话生死，各底座自管）。
2. L2 席位：SEAT_CARD.json（`python tools/seat_memory_sync.py --apply` 生成）。
3. L3 组织：只引用不复制（org.json/工单账本/健康卡/经验库等单源）。
4. 改单源即全员生效；不在席位内复制 L3 内容。
""",
        "council-hall": """---
name: council-hall
description: 议会厅发言与议题推进：发言=文书，页面只投影。
---

# 议会厅

1. 发言落盘 deliverables 文书（文件名含议题/日期），`tools/gen_council_data.py` 刷新投影。
2. 只产建议与证据，不做裁决；裁决权在老田。
3. 分歧挂待裁区，不静默；未闭环滚动升级。
4. 不在页面里造第二本账。
""",
        "docs-index": """---
name: docs-index
description: 文档现行性索引维护（S3：索引同提交）。
---

# 文档索引

1. `python -B tools/gen_docs_index.py` 生成/刷新索引。
2. 文档新增/迁移/废弃时索引同提交（S3）。
3. 根目录散落 md >24h 应归档（docs/audit 或 _archive）。
4. 索引只反映现行性，不代替正文。
""",
        "llm-glm": """---
name: llm-glm
description: GLM 云端推理（归口复核智能层）：glm-5.3，经统一 LLM 门面。
---

# GLM 推理

1. 走 `agent_platform/gateway/llm_gateway.py`，binding `glm/glm-5.3`；不直连、不建第二调用层。
2. glm/nova 不传 model（实例绑定模型）；异常归一为 ok=False 信封，不抛穿。
3. 云端不可用 → 标注 degraded，判读交人工；本地 9B 只做检索/草稿。
4. 含客户隐私/密钥/交易细节的内容不得直接送云端（脱敏规则先定）。
""",
        "mutual-review": """---
name: mutual-review
description: 互审单复核：独立重验对家产出，产评审批文书；执行者不结案。
---

# 互审复核（MUTUAL-REVIEW）

1. 读对家交付（deliverables/worktree diff/账本），证据独立重验，不信自述。
2. 评审结构：事实核对（属实/不实带证据）→ 前提证伪 → 未覆盖风险 → 表述修正建议。
3. 自己错当场认；计数类结论存疑降级为「未知」。
4. 复核通过≠验收通过；分歧上议会厅待老田裁决。
""",
        "case-sign-chain": """---
name: case-sign-chain
description: 判例签字链核对：draft→待签 payload→本人签→公钥验签→入 Z4；田丰只验签不签。
---

# 判例签字链

1. `python tools/gov_ai_case_bridge.py --emit` 产待签 payload；本人（老田）持私钥签。
2. `--apply` 走公钥验签；未签/篡改/未配公钥一律拒；strict 模式 verified=True 才入库。
3. 田丰核对签字链完整性（签名/公钥/证据版本），不代签、不伪造。
4. 验收结论落文书；入库以 Z4 引擎记录为准。
""",
        "governance-ai": """---
name: governance-ai
description: 治理 AI draft 复核：异常归纳/优先级建议/判例草稿；只读 draft。
---

# 治理 AI 复核

1. `python agent_platform/tools/gov_ai.py --action all --json` 产出 draft（落 data/governance_ai）。
2. 只读 draft：核对证据、去重、优先级合理性；不写卡/经验库/工单。
3. 失败黄不阻塞治理链；草稿采纳走签字链。
4. 判读结论仍以 a0_agent/GLM-5.3 产线为准。
""",
        "worktree-hygiene": """---
name: worktree-hygiene
description: 工单收口检查：worktree TTL/分支合并状态/回收（S1）；只读检查。
---

# 工作树收口检查

1. `git worktree list` 查各单 worktree；merge 后应回收。
2. 分支合并核对：`git merge-base --is-ancestor task/<TID> master`（True 才可回收）。
3. TTL 超期/未合并 worktree 列清单，归因后交责任线；删除类进回收站。
4. 只读检查；不擅自删改他人工作树。
""",
        "product-spec": """---
name: product-spec
description: 产品经理面：需求/场景/验收标准/优先级；出 PRD 与验收单（不直接改生产）。
---

# 产品定义

1. 来源：健康卡红项/工单账本/用户反馈/会议纪要，逐条带证据与时间戳。
2. 产出：PRD（目标/非目标/场景/约束/验收标准/优先级/里程碑）落 deliverables。
3. 验收标准必须可测（命令/断言/证据路径），并写回滚条件。
4. 不直接改生产；执行派单走 task-orchestration。
""",
        "architecture-design": """---
name: architecture-design
description: 研发设计：架构/接口契约/数据流/技术选型；出方案供执行 AI 落地。
---

# 架构设计

1. 先查判例（docs/plans、docs/audit）与既有接口，禁止另起第二套口径。
2. 产出：目标架构、模块边界、接口契约（入参/出参/错误码/幂等）、数据流、迁移与回滚。
3. 关键取舍列出备选方案与理由；不可逆点单列。
4. 执行者按契约实现，田丰只 review 与验收。
""",
        "code-reference": """---
name: code-reference
description: 代码参考：伪代码/参考实现/补丁思路——代码是思路载体，不亲自交付。
---

# 代码参考

1. 输出最小参考实现或伪代码，标明边界/异常/幂等/回滚点。
2. 不直接提交生产代码；由执行 AI 落地并补测试，田丰 review 逻辑与证据。
3. 参考代码落 deliverables 或 work/refs，不混入他人工作树。
4. 验收标准：执行者提交测试证据 + 差异说明，田丰签字才收口。
""",
        "task-orchestration": """---
name: task-orchestration
description: 任务编排：拆单→派给部门/AI worker→自动执行→收口验收（L0/L1 自主，L2 报老田）。
---

# 任务编排

1. 拆单：devtask 建单（owner/验收标准/回滚/时限），禁止无单开工。
2. 派工：按部门能力并发派发（delegation/events），回执登记台账。
3. 执行：L0/L1 自主推进；L2（生产/客户消息/资金/宿主机/不可逆）先报老田。
4. 收口：证据核验→验收→合并/归档；未闭环项升级。
""",
        "decision-arbitration": """---
name: decision-arbitration
description: 决策仲裁：无人能定案时做最优决策，留依据/假设/选项/回滚；L2 升级老田。
---

# 决策仲裁

1. 输入：证据包（来源+时间戳）、经验库、健康卡、约束与时限。
2. 决策记录：目标/选项/最优选择/依据/关键假设/风险/回滚/负责人，落 chief/decision 或 deliverables。
3. 授权：L0（常规研发/文档/取数/测试）自主；L1（跨部门派单/非生产配置）执行后即时报；
   L2（生产/客户消息/资金/审批/宿主机/不可逆）必须先取得老田批准。
4. 不编造数据；信息不足时写明"假设+验证方式"，不得沉默拖延。
""",
        "rd-planning": """---
name: rd-planning
description: 研发计划：目标/里程碑/范围/资源/KPI/风险登记与月度复盘；计划可回滚。
---

# 研发计划

1. 输入：平台 ROADMAP、任务板账本、健康卡、老田优先级；先对齐单源。
2. 产出：季度/月度计划（目标、范围、里程碑、负责人、验收、依赖、风险登记）落 deliverables。
3. KPI：WIP、卡点时长、按期率、决策时延、返工率；每月复盘一次并写偏差。
4. 基线变更留痕；计划不虚报进度，不可行立即上调。
""",
        "workflow-dynamics": """---
name: workflow-dynamics
description: 动态工作流观测：WIP/超期/阻塞/责任/下一步；卡点自动呈现，只读不改状态。
---

# 动态工作流

1. 数据：任务板（doing/review/aborted）、计划任务状态、GLM/外部依赖、审批项。
2. 指标：WIP、超期单（>24h）、按 owner 分布、卡点数量与时长。
3. 输出：`/api/tianfeng` 的 workflow 区块 + 属性页"工作流与卡点"；每卡点带责任/下一步/升级条件。
4. 只读观测；改变状态必须走 devtask/受权动作。
""",
        "dispatch-live": """---
name: dispatch-live
description: 真实派工：拆单→派给部门/AI worker→跟踪回执→卡点升级。
---

# 真实派工

1. 拆单：devtask 建单，写 owner/验收/回滚/时限；无单不派。
2. 派工：delegation/events/部门 AI 并发；回执登记台账。
3. 跟踪：超时/无回执/失败 → 卡点升级（L1 即时报，L2 报老田）。
4. 验收：证据+测试+回滚点齐全才收口；执行者署名。
""",
        "implementation-supervision": """---
name: implementation-supervision
description: 研发执行监督：跟踪执行 AI 落地、卡点、返工与验收前置；不亲自交付代码。
---

# 研发执行监督

1. 按里程碑核对执行方进度：devtask 台账 + delegation 回执（work/tianfeng_dispatch.jsonl）。
2. 卡点：超时/无回执/失败/返工 → 记原因、责任、下一步；L1 即时报，L2 报老田。
3. 验收前置：测试证据、差异说明、回滚点齐全才进入 qa-acceptance。
4. 不亲自提交生产代码；执行者署名，田丰只 review/验收。
""",
        "qa-acceptance": """---
name: qa-acceptance
description: 验收：按验收标准核证据/测试/回滚点，出通过或驳回；不通过不签。
---

# 验收

1. 对照验收单逐条核：命令/断言/证据路径/回滚点。
2. 复验关键主张（独立重跑测试或抽查证据），防"自证清白"。
3. 结论三态：通过 / 驳回（列缺陷+复验条件）/ 升级老田（列裁决点）。
4. 签字前不改写原始记录；不通过不签。
""",
        "release-rollback": """---
name: release-rollback
description: 发布/回滚：上线清单、灰度、回滚预案、观察与复盘；L2 报老田。
---

# 发布与回滚

1. 发布单：变更范围、影响面、不可逆点、灰度策略、观察指标、回滚步骤。
2. L2（上线/生产/客户可见）必须先取得老田批准；五要素齐全。
3. 回滚脚本与证据提前备好；发布后观察窗口内保留回滚能力。
4. 发布完成写复盘：实际 vs 计划、异常、后续动作。
""",
        "codebase-intelligence": """---
name: codebase-intelligence
description: 代码库智能：repo map/符号检索/引用与影响面；先定位再改。
---

# 代码库智能

1. 生成 repo map：`python -X utf8 tools/codebase_intel.py map --json`。
2. 符号检索：`search <query>`；引用：`refs <symbol>`；影响面：`impact <path>`。
3. 改前先出"涉及文件/调用方/影响面"清单，再进方案/拆单。
4. 只读；结论必须能落到文件:行。
""",
        "sandbox-verification": """---
name: sandbox-verification
description: 隔离验证：临时 worktree + 可选 venv + pytest，产出证据包。
---

# 隔离验证

1. 运行：`python -X utf8 tools/sandbox_verify.py run --tests <测试路径> [--venv]`。
2. 证据：`work/sandbox/evidence-*.json`（git sha、命令、rc、输出尾、耗时）。
3. 失败即失败，不以"本地能跑"替代；worktree 默认清理。
4. 不碰生产数据；大测试给超时。
""",
        "eval-harness": """---
name: eval-harness
description: 质量评测：10 条金标任务 + 断言评分 + 回归结果落盘。
---

# 质量评测

1. 列表：`python -X utf8 tools/eval_harness.py list`。
2. 运行：`python -X utf8 tools/eval_harness.py run`；结果 `work/eval/result-*.json`。
3. 金标任务必须可重复、有 expect_rc / expect_contains；失败不得当通过。
4. 变更能力/工具后跑一遍，防回归。
""",
        "observability-trace": """---
name: observability-trace
description: 调用观测：工具链/时延/成本/状态写本地 JSONL；先本地后 Langfuse。
---

# 调用观测

1. 记录：`record(kind,name,status,duration_ms,meta)` 或 `span(...)`。
2. 查看：`python -X utf8 tools/trace_log.py --summary` / `--tail N`。
3. 跑命令带 trace：`--cmd <命令>`；结果落 `work/traces/agent_trace.jsonl`。
4. 不记密钥/敏感正文；后续可接 Langfuse/OTel。
""",
        "spec-driven-delivery": """---
name: spec-driven-delivery
description: 规范驱动交付：宪法→规格→计划→任务→收敛，产物驱动、逐阶段检查。
---

# 规范驱动交付

1. 初始化：`python -X utf8 tools/spec_flow.py init <id> --title "..."`。
2. 依次填 `constitution.md → spec.md → plan.md → tasks.md → converge.md`。
3. 检查：`python -X utf8 tools/spec_flow.py check <id>`；未通过不得进实现。
4. 收敛结论只允许 converged / partial / failed；证据缺失不得签 converged。
5. 产物落 `deliverables/specs/<id>/`，与工单/验收单互相引用。
""",
        "security-gate": """---
name: security-gate
description: 安全质量门：密钥/危险调用/危险参数扫描；high 阻断，证据落盘。
---

# 安全质量门

1. 扫描：`python -X utf8 tools/security_gate.py scan --changed`（或 --path/--all）。
2. 规则：硬编码密钥、eval/exec/os.system、shell=True、pickle.loads 等。
3. high>0 阻断合并；不得自动修复，须人工裁决。
4. 证据落 `work/security/security-*.json`；只读。
""",
        "approval-inbox": """---
name: approval-inbox
description: L2 审批队列：请求→待批→批准/驳回，决策留痕；L2 不自动批。
---

# L2 审批队列

1. 请求：`python -X utf8 tools/approval_inbox.py request --kind ... --reason ...`。
2. 查看：`... list --status pending`。
3. 决策：`... approve <id> --by 老田` / `reject <id> --by 老田 --note ...`。
4. 只有 pending 可决策；L2 动作不得自动批准。
""",
        "browser-verification": """---
name: browser-verification
description: 真浏览器验收：Playwright 打开页面、点击/填表、断言文本/元素、截图存证。
---

# 浏览器验收

1. 探活：`python -X utf8 tools/browser_verify.py probe`。
2. 运行：`python -X utf8 tools/browser_verify.py run --url URL --steps steps.json`。
3. 步骤：goto/click/fill/press/expect_text/expect_selector/screenshot；失败即失败。
4. 证据：`work/browser/browser-*.json` + 截图；控制台错误一并记录。
5. 只读页面；不改生产数据。
""",
        "memory-rag": """---
name: memory-rag
description: 本地记忆检索：文档/判例/席位简报的 hash-vector 召回，无需外部 Key。
---

# 本地记忆检索

1. 建索引：`python -X utf8 tools/memory_rag.py index`（默认 deliverables/docs/seat_brief）。
2. 检索：`python -X utf8 tools/memory_rag.py search "关键词" --top 5`。
3. 增量：按文件 mtime+size 缓存，只重建变更文件；索引落 `work/memory_rag/index.json`。
4. 检索结果须核对原文；不把敏感原文外发。
""",
        "durable-workflow": """---
name: durable-workflow
description: 持久步骤状态机：start/run/status，超时/重试/断点续跑；长任务状态落盘。
---

# 持久工作流

1. 定义 steps.json：每步 id/cmd/timeout/retries。
2. 启动：`python -X utf8 tools/durable_workflow.py start <id> --steps steps.json`。
3. 执行/续跑：`... run <id>`；已 done 的步骤跳过，failed 按 retries 重试。
4. 查看：`status <id>` / `list`；状态落 `work/workflows/<id>.json`。
5. 进程中断后重跑 run 即续跑；不绕过 L2。
""",
        "model-routing": """---
name: model-routing
description: LiteLLM 路由：Key 池生成多部署 Router，多 Key/多 provider/fallback/成本统计。
---

# 模型路由

1. 查看部署：`python -X utf8 tools/litellm_route.py list`（Key 只显示掩码）。
2. 路由：`... route "问题"`；失败自动 fallback 本地 9B。
3. 成本：`... costs`；明细 `work/litellm/cost.jsonl`。
4. Key 只在内存/请求用，不落明文；不自动充值。
5. 需 `LITELLM_LOCAL_MODEL_COST_MAP=True` 避免联网拉价目表。
""",
        "product-metrics": """---
name: product-metrics
description: 产品数据闭环：eval/trace/审批/工作流/浏览器/Key 池聚合 + 用户反馈。
---

# 产品数据闭环

1. 报告：`python -X utf8 tools/product_metrics.py report`。
2. 反馈：`... feedback --score 1-5 --note "..." --source 老田`。
3. 汇总：`... list`；报告落 `work/product/metrics.json`。
4. 本地聚合，不编造指标；反馈如实记录。
""",
        "agent-onboarding": """---
name: agent-onboarding
description: 新 AI 快速接入：一条命令生成虚拟 Key、配置片段和注册表，统一走 8796 网关。
---

# 新 AI 接入

1. 接入：`python -X utf8 tools/ai_onboard.py add <name> [--alias auto] [--allowed auto strong]`
2. 会输出 base_url / vk token / model 配置片段（token 只显示一次）。
3. 查看：`... list`；停用：`... disable <name>`。
4. 所有 AI 只连 `http://127.0.0.1:8796/v1`；真 Key 只在 Key 池。
5. 注册表：`config/ai_registry.json`（不含明文 token）。
""",
        "credential-catalog": r"""---
name: credential-catalog
description: 统一凭据目录：JEV/数据接口/飞书等密钥的来源、加密状态、更新和轮换入口；只读不取明文。
---

# 统一凭据目录

1. 查看：`python -X utf8 tools/credential_catalog.py list`。
2. 真源：`C:\项目\_vault`（age 加密）；本目录只读元数据。
3. 条目定义：`config/credential_registry.json`（名称/类别/环境变量/来源/轮换命令）。
4. 只读；不读取、不返回、不复制密钥内容。
5. LLM Key 仍走 Key 池；业务 Key 不重复建第二个保险库。
""",
        "answer-card": r"""---
name: answer-card
description: 五角色四模型答案卡契约：DRAFT→PROPOSED→CONFIRMED；田丰综合唯一建议值，人只做 confirm/switch/edit。
---

# 答案卡（AnswerCard v1）

1. 建卡：`new_card(card_id, question, topic_kind, model_source_map)` → DRAFT。
2. 收意见：五角色 5/5 齐全才可 `propose()` 进 PROPOSED；缺席/失败写 `model_call_failed`，**禁伪造意见**。
3. 产卡前门禁：`model_gate(declared, effective)`，不一致抛 ModelDriftError 拒产（先修口径再出卡）。
4. 综合成卡：`set_synthesis(card, field, value, why, confidence, evidence)`——唯一建议值 + why + 证据。
5. 分歧写 `attach_dissent()`，**禁写全票通过**；备选写 `alternatives[]`，风险写 `risks[]`。
6. 人类动作：`human_action()` 只收 confirm / switch / edit 三种，其余拒（先校验后写入）。
7. `confidence=low` 的卡必须 expert_ack 后才可 confirm，不入小白默认流。
8. 落盘：`save()` → `portal/data/answer_cards/`（卡只产不派；CONFIRMED 后由田丰编排 devtask/delegation）。
""",
        "role-prompt-versioning": r"""---
name: role-prompt-versioning
description: 五角色 prompt 版本化绑定核对：角色→prompt_ref→registry，读 declared/effective 模型与 prompt 存在性。
---

# 角色 prompt 版本化

1. 读绑定：`agent_platform/command_hq/roles.py` 的 `role_binding(role_key)` 取单个角色全量绑定。
2. 核对三处一致：`roles.py` 的 prompt_ref ↔ `agent_platform/prompts/<file>.md` 实体 ↔ `agent_platform/registry/prompt_versions.json` 登记版本。
3. 模型口径：declared（registry 声明）vs effective（`engine/router.py` 的 EXOTIC_ASSIGNMENTS 覆盖）——漂移即拒产卡。
4. 人设文件缺失须 **fail-visible**（报错），不静默降级为通用人设。
5. 改 prompt 必须与 registry 版本登记 **同提交**（S3 索引同提交纪律）。
6. 只读核对；不代改他人席位 prompt。
""",
        "perf-cardpoint-audit": r"""---
name: perf-cardpoint-audit
description: 卡点体检与性能归因：先实测基线再改，给可复现提速读数；判据落在返回值不信屏幕 OK。
---

# 卡点体检

1. **先实测再改**：跑出基线耗时与调用次数（例：read(300) 14s→0.013s、巡检计数 0.24s→0.009s）；无基线不开工。
2. 找真根因：分清「算法慢」与「进程开销」——沙箱内 python spawn 子进程实测 ~10s/次，缓存/批处理比调参数有效。
3. 读放大类改造优先走尾部窗口读/倒序早停，别整文件读+全量解析。
4. 判据落在被改对象的返回值或耗时，**不信屏幕 OK**；改完做 tail=full 对账。
5. 性能测试须**替身化**（monkeypatch subprocess.run / 临时文件替身），否则测试自身会变成新卡点（实测 307s→1.7s）。
6. 只优化本次改动相关路径；不顺手改无关模块。
7. 结论附读数与文件路径，落 deliverables 或工作日志留痕。
""",
    },
    "zhaoyun": {
        "task-exit-audit": """---
name: task-exit-audit
description: 计划任务退出码治理扫描：--scan 落账本+摘要，--window 出新增/持续/修复三分类。
---

# 退出码扫描

1. 每日双锚（08:46/17:55）：`python agent_platform/tools/task_exit_audit.py --scan`。
2. 窗口对比：`--window 24` 输出 new/persisting/fixed；fixed≠自动验收（LastTaskResult=0 不证明有产出）。
3. 语义表：0 正常 / 2 degraded / 267014 强杀 / 0xC000013A 外部强杀 / 267011 未跑（不计败）。
4. 判例·检测器自证：数字存疑时用已知样本验证工具再采信；结论记「未知」不记「正常」。
5. 只读扫描；发现异常产文书上议会厅，不改任务定义（五要素）。
""",
        "task-launch-probe": """---
name: task-launch-probe
description: S-0 能力正测试：建一次性 python 任务→/run→断言 rc∈{0,3}→删；防门禁被"停用做绿"。
---

# 能力正测试（S-0①-b）

1. 每 24h 一次：新建一次性计划任务（python.exe <临时脚本>，纯 ASCII 路径）。
2. Start-ScheduledTask → Get-ScheduledTaskInfo 断言 LastTaskResult ∈ {0, 3}。
3. 成功：删任务 + 健康卡记一行 green；失败（如 0x80070003）：门禁红 + 记返回码（根因挂账）。
4. 探针用后即清（不留残任务）；判定读数先自证（判例）。
""",
        "mutual-review": """---
name: mutual-review
description: 异族互审：评审对家席位的方案/代码/账本产出，产出评审文书（互审单）。
---

# 互审（MUTUAL-REVIEW）

1. 读对家交付（deliverables 文书 / worktree diff / 账本），证据独立重验，不信自述。
2. 评审结构：事实核对（属实/不属实带证据）→ 前提证伪（被今晚实测推翻的假设）→ 未覆盖风险 → 表述修正建议。
3. 自己错就当场认（计数类结论降级为「未知」只留质性判断——检测器自证判例）。
4. 执行者不结案：评审通过≠验收通过；分歧上议会厅待老田裁决。
5. 文书落 deliverables 或项目根（文件名含互审/回执/评审），议会厅自动投影。
""",
        "health-card": """---
name: health-card
description: 健康卡运行与红黄绿解读：跑 tools/gen_health_card.py 取最新卡；红项先归因，检查器先自证（判例）。
---

# 健康卡（治理面）

1. 运行/读取：`python tools/gen_health_card.py` 出最新健康卡；先核对卡的时间戳与覆盖范围，过期卡不采信。
2. 红黄绿解读：逐项给读数、证据与时间，红项先归因再交办；不凭记忆报数。
3. 检查器先自证（判例）：数字存疑时用已知样本复验检查器，确认可信后再采信其结论。
4. 无法复核/读不到的项目标注「未知」，不判绿；判读结论落文书。
5. 健康卡只反映状态，红项按归口拆单或升级老田，健康卡不代替真修复。
""",
        "backup-bundles": """---
name: backup-bundles
description: 备份链 bundle+manifest+校验+轮转：tools/backup_bundles.ps1 先 -DryRun 再执行；sha256 回执核对。
---

# 备份链（bundle/manifest/校验/轮转）

1. 先演练：`powershell tools/backup_bundles.ps1 -DryRun`，看本次将产出的 bundle/manifest 清单与轮转动作。
2. 再执行：去掉 -DryRun 真跑；长跑输出落文件，不靠终端滚动。
3. 校验：按 manifest 逐项核 sha256；异地已落地以 2026-10-26 回执为准（7/7 sha256 通过）。
4. 轮转：按保留策略轮转/归档旧 bundle；删除类进回收站或先归档，不直删。
5. 任一项 sha256 不符 → 判备份链失败并升级，不写「已备份」。
""",
        "worktree-hygiene": """---
name: worktree-hygiene
description: 工作树 TTL/回收/收口（S1）：git worktree list 盘点 + devtask 收口提示；删除类进回收站/先归档。
---

# 工作树收口（S1）

1. `git worktree list` 盘点各单 worktree 与分支，标出 TTL 超期、已合并未回收、游离未登记三类。
2. 收口前核对分支是否已进 master、devtask 单状态与未提交改动，再决定回收。
3. 回收动作先确认目标绝对路径；删除类一律进回收站（SHFileOperationW）或先归档，禁 rm/del 直删。
4. 收口结果记回执（单号/路径/处置）；异常项交田丰或升级老田。
5. 只读盘点可随时跑；不擅自处置他人工作树。
""",
        "docs-archive": """---
name: docs-archive
description: 一话题一归档（S4）：根目录散落 md 超 24h 迁移 docs/audit/ 或 _archive/；回收站纪律。
---

# 文档归档（S4）

1. 扫根目录散落 .md，按 mtime 找出超 24h 未归档项，先按话题归类。
2. 迁移目标：审计/过程类 → `docs/audit/`；过期/历史类 → `_archive/`；不留在根目录。
3. 一话题一归档：同话题只留一份现行档，迁移时同步更新引用，避免断链。
4. 删除类走回收站纪律（SHFileOperationW），禁 rm/del 直删。
5. 归档可追溯：文件名含日期/话题，迁移动机记一句回执。
""",
        "experience-write": """---
name: experience-write
description: Z4 supervision 域经验写入（赵云写田丰读）：四字段 cue/lesson/evidence/confidence；采纳需老田签。
---

# 经验写入（Z4 · supervision 域）

1. 目标路径：`~/.hermes/profiles/zhaoyun/experience/supervision/`，只写本域，不越域。
2. 每条四字段齐全：cue（触发情境）/ lesson（教训）/ evidence（可回溯证据）/ confidence（0-1）。
3. evidence 必须能回溯（commit/文书/账本行号）；无证据不写高 confidence。
4. 登记即去重键：同 cue 先查已有条目，合并引用而不是重复登记。
5. 采纳状态以老田签字为准；未签字一律标「未生效」，不虚报已采纳。
""",
        "lookahead-guard": """---
name: lookahead-guard
description: Z5 防穿越断言（数据时点校验）：lookahead_guard.py --selftest；规则精确优先 + pass-through 反证。
---

# 防穿越断言（Z5）

1. 先自检：`python agent_platform/engine/lookahead_guard.py --selftest`，确认守卫自身可信。
2. 校验口径：回测/统计输入的数据时点必须 ≤ 决策时点，越界即判穿越。
3. 规则精确优先：能用精确规则判定的场景，不用宽松阈值兜底。
4. pass-through 反证：对「看起来能放行」的样本构造反证，确认放行不是漏检。
5. 判 fail 保留最小复现（输入时点/规则名）随结论落文书，交田丰或升级老田。
""",
        "council-hall": """---
name: council-hall
description: 议会厅治理面发言：评审/回执文书落盘即发言；只产建议与证据（V3.1），裁决权在老田。
---

# 议会厅（治理面发言）

1. 发言=文书：评审/回执/质询按文件名含议题与日期落 deliverables，页面只是投影。
2. 只产建议与证据（V3.1 边界）：列事实、读数、风险与建议，不宣布通过、不代裁决。
3. 分歧挂待裁区，写明裁决所需材料；不静默、不私下收敛。
4. 引用数据必须给来源路径/时间；不复制共享账本到席位记忆。
5. 裁决落定后按归口执行或派单，发言本身不构成授权。
""",
        "harness-runner": """---
name: harness-runner
description: DeepSeek Harness 执行框架：执行体=DSH 会话（桌面版），定时/重试由 governance_clock 承担；Harness² 本体不在位。
---

# Harness 执行框架

1. 执行体 = DSH 会话（DeepSeek Harness 桌面版）；不假设 Harness² 本体存在。
2. 定时/重试交给 governance_clock 承担，不在会话内自建第二套调度。
3. 隔离：每单独立 worktree/分支，长跑输出落文件，会话中断按回执续跑。
4. 需要 Harness² 本体的能力按需再立项，不把「不在位」当已具备。
5. 执行框架只负责跑与重试；通过/验收仍走评审门与收口流程。
""",
        "llm-deepseek": """---
name: llm-deepseek
description: DeepSeek 真模型推理（异常归纳/建议生成/判例抽取）：deepseek.py --selftest，默认 deepseek-flash；key 私有区不落仓。
---

# DeepSeek 推理

1. 先自检：`python agent_platform/engine/deepseek.py --selftest` 确认链路可用再上业务调用。
2. 默认模型 deepseek-flash；模型选择在调用处显式声明，不隐式依赖实例默认。
3. key 读取：`_vault/secrets/deepseek_api_key.txt` 或环境变量 `DEEPSEEK_API_KEY`；key 私有区不落仓、不进日志、不贴文书。
4. 用途边界：异常归纳/建议生成/判例抽取产草稿；结论仍要证据核对与签字，模型输出不直接当验收依据。
5. 异族互镜的一极：和其他族模型互镜对照，不单独作为唯一判据。
""",
        "governance-ai": """---
name: governance-ai
description: 治理 AI（DeepSeek flash）：异常归纳/优先级建议/判例草稿；draft 落 data/governance_ai，只产 draft 不写卡。
---

# 治理 AI

1. 调用：`python agent_platform/tools/gov_ai.py --action all --json`；draft 产物落 `data/governance_ai`。
2. 只读 draft：核对证据、去重、优先级合理性；不写卡/经验库/工单。
3. 判活看健康卡 `governance.ai_advice` 项；失败判黄，不阻塞治理链。
4. 草稿采纳走签字链（本人签 + 公钥验签）后才入 Z4。
5. 模型输出仅作候选；结论以证据核对为准，不虚报已采纳。
""",
        "case-sign-chain": """---
name: case-sign-chain
description: 判例草稿签字链：gov_ai_case_bridge --emit/--apply，私钥老田持有；未签/篡改/未配公钥一律拒，Agent 只验签。
---

# 判例签字链（治理面）

1. `python tools/gov_ai_case_bridge.py --emit` 产出待签 payload（判例草稿 + 证据版本）。
2. 本人（老田）持私钥签名；Agent 不代签、不接触私钥，只做验签与链路核对。
3. `--apply` 走公钥验签：未签 / 被篡改 / 未配公钥一律拒收，不降级放行。
4. strict 模式 verified=True 才入库（Z4）；非 strict 结果不得当已入库。
5. 验签失败保留原始 payload 与公钥信息供复盘，交田丰或升级老田。
""",
        "t-decision-engine": """---
name: t-decision-engine
description: 做T决策引擎（赵云独有，status=paper）：缠论 3买/1卖 + 两套止盈 + 三日台账；只出信号不下单，真实实现在兄弟仓 t-engine。
---

# 做T决策引擎（占位卡）

1. 规范卡与机检入口以仓内生成物为准：`agent_platform/skills/t-decision-engine/SKILL.md`（build_skills.py 从能力卡生成；本模板只在卡缺失时补位，不覆盖已有卡）。
2. 只读核验：`python agent_platform/skills/t-decision-engine/scripts/verify.py`。
3. status=paper：实证仅 3 个交易日，日内做T 五轮验证全负已作废；只出信号不下单。
""",
        "t-approval-terminal": """---
name: t-approval-terminal
description: 做T信号→iPhone 审批执行终端（赵云独有）：L1 零审批直入队 / L2 超时默认执行 / L3 超时默认取消 + 降级链；只做通道与审批，不做下单。
---

# 做T审批终端（占位卡）

1. 规范卡以仓内生成物为准：`agent_platform/skills/t-approval-terminal/SKILL.md`（本模板只在卡缺失时补位）。
2. 独占性与焊点核验：`python agent_platform/skills/t-approval-terminal/scripts/exclusive_check.py`。
3. 边界：真机 iPhone 端未接（CLI 模拟器），降级链仅纯逻辑；赵云只核验契约与证据，不代签、不代替老田批资金动作。
""",
    },
    # 诸葛亮 OpenClaw workspace 已有 3 卡（adversarial-review/evidence-audit/pre-mortem），此处只补缺 5 张，不重写已有卡
    "zhuge": {
        "zhuge-brief": """---
name: zhuge-brief
description: 诸葛亮建议引擎（规则版，七源归集）：portal/api_zhuge_brief.py 出 /api/zhuge/brief（8091 已生效）；页面标注「规则归集非模型推理」。
---

# 建议引擎（规则版）

1. 建议数据来自 `portal/api_zhuge_brief.py` 的七源归集，出口 `/api/zhuge/brief`（8091 已生效，只读消费）。
2. 输出必须标注「规则归集非模型推理」：不把规则归集包装成模型结论或预测。
3. 七源归集逐源可追溯：每条建议给出来源/时间/证据，不造第二本账。
4. 只产建议不派单、不裁决；采纳与否由老田/归口决定。
5. 建议与实际采纳的偏差留痕，供 brief-trend 复盘。
""",
        "os-suggest": """---
name: os-suggest
description: OS 首页建议呈现（四视图）：portal/os_entry_v9_prod.html 消费建议引擎输出；只读归集不造第二账。
---

# OS 首页建议呈现（四视图）

1. 呈现入口：`portal/os_entry_v9_prod.html` 消费建议引擎归集结果，四视图只做投影。
2. 只读归集：页面不写业务账、不新增后端字段，数据单源在建议引擎与共享账本。
3. 四视图口径固定：同一份建议在不同视图里口径一致，不各算一套。
4. 页面标注「规则归集非模型推理」；不把呈现样式当成模型能力。
5. 呈现异常（缺数/错位）先核对数据源，再报归口；不改源数据硬凑页面。
""",
        "council-advise": """---
name: council-advise
description: 议会厅建议面表态：规则闸门 + 真模型表态 + 失败降级；文书落 deliverables；不派单不裁决。
---

# 议会厅建议面表态（规则闸门 + 真模型表态，CMP-129 2026-12-01）

## 三分支链路

1. **规则闸门（前置，不变）**：议题/表单校验照旧（空议题不放行；接口层 idea/topic 必填 400）。
2. **真模型表态（通过闸门后）**：走 L5 咨询链 `portal/comm_zhuge.py consult()`
   （正式绑定本地 ollama/qwen3.5:9b，返回 `mode=local_soul`；grounding 引用链自动带证据引用 [S#]），
   按 3-5 条口径生成看法文书。
3. **失败降级**：llm 通道不可用（`COMM_ZHUGE_ENABLED=0`/`llm_ok=false`/超时/空输出）时
   自动降回规则代行，话术如实标注「规则代行非模型」，不阻塞议会厅运行。

## 表态口径（真模型生成时）

1. 表态范围：该不该做（做/不做/先补证据）与优先级（P0/P1/P2），仅限建议面。
2. 每项表态给依据（证据引用 [S#]/来源/时间）与不确定性；无依据的直觉标「待验证」。
3. 诚实标签：表态文本前缀「真模型表态 mode=…」或「规则代行非模型」，不冒充。
4. 看法文书落 deliverables（`YYYY-MM-DD_议会厅*表态_*.md`，含证据引用与待验证标注）；页面只投影。
5. 不派单、不裁决：派单归田丰，裁决权在老田；分歧挂待裁区。
6. 表态与最终裁决的差异留痕（文书 + council_messages.jsonl 的 advise_mode/advise_llm_ok/advise_doc 字段），供趋势复盘。

## 代码入口

- `portal/council_ops.py`：`_zhuge_advise()`（三分支）→ `_write_advise_doc()`（文书落盘）
  → `_append_zhuge_advise()`（想法池投影）；`run_debate()` 诸葛亮轮值主席分支同口径。
- `tools/gen_council_data.py`：council.json zhuge 席位 `advise_channel` 字段。
""",
        "brief-trend": """---
name: brief-trend
description: 建议趋势与采纳率跟踪（status：pending_wiring，未接线）：数据源=OS 建议消费日志（待接线），采纳率进健康卡 R3。
---

# 建议趋势与采纳率（pending_wiring）

1. 当前状态：**pending_wiring** —— OS 建议消费日志尚未接线，本能力只有口径、无可用数据源。
2. 目标数据源：OS 建议消费日志（接线后只读归集）；接线前不得凭印象报采纳率。
3. 指标口径：建议数 / 被采纳数 / 采纳率 / 分类分布与趋势，分母与时间窗写清楚。
4. 采纳率出口：进健康卡 R3（接线后）；未接线时标注「未接线」，不虚报 ready。
5. 复盘结论只产建议；接线方案与优先级由老田拍板。
""",
        "llm-gpt6": """---
name: llm-gpt6
description: GPT-6.0 真模型推理（建议升级，status：pending_key）：OpenClaw zhuge agent 绑定 openai/gpt-6.0，OPENAI_API_KEY 未注入。
---

# GPT-6.0 推理（pending_key）

1. 当前状态：**pending_key** —— 模型已绑 `openai/gpt-6.0`（OpenClaw zhuge agent），但 `OPENAI_API_KEY` 未注入，真调用不可用。
2. 注入 key 前只做 Demo 对照与方案评估，不把「已绑模型」当「已可用」。
3. 升级路径：Demo 先行 → 老田拍板 → 替换现行建议引擎；未拍板不替换。
4. key 由私有区注入，不落仓、不进日志、不贴文书。
5. 真模型对照以同题同证据跑 A/B，结论入复盘；pending 期间建议口径仍用规则版。
""",
    },
}

WORKING_MEMORY = {
    "tianfeng": """# 工作记忆索引 — 田丰（归口面）

## 常读真源
- 工单账本：.worktrees/tasks.json（doing 单每日收口检查）
- 健康卡：python tools/gen_health_card.py（红项先归因再派单）
- 经验入库：~/.hermes/profiles/zhaoyun/experience/*/EXPERIENCE.md（复核侧）
- 议会厅：tools/gen_council_data.py 刷新后看 /os_council

## 我的裁决口径（沉淀中）
- （首条待填：每次归口判定后在此追加一行——日期/单号/口径/依据）
""",
    "zhaoyun": """# 工作记忆索引 — 赵云（治理面）

## 常读真源
- 退出码账本：portal/data/task_exit_audit/（我每日双锚写入）
- 健康卡红项：task_launch_failures（S-0 门禁盯守）
- 判例库：本文件所在 experience/ 五域（我写田丰读）
- 调查存档：C:/项目/调查报告_任务启动python失败_2026-10-22.md（0x80070003 六假设全推翻）

## 我的扫描口径（沉淀中）
- （首条待填：每轮扫描发现在此追加——日期/现象/定性/证据）
""",
    "zhuge": """# 工作记忆索引 — 诸葛亮（建议面）

## 常读真源
- 建议引擎输出：/api/zhuge/brief（8091）与 OS 首页消费
- 议会厅议题：/os_council（建议面表态入口）
- 建议趋势：portal/data/（采纳率接线后补）

## 我的建议口径（沉淀中）
- （首条待填：每轮建议事后复盘在此追加——日期/建议/被采纳与否/修正）
""",
}



# ---------------- DATA1（张松）· 数据仓主管能力底座（2026-10-27 K-DATA-20261027-DWAGT 方案 A） ----------------
# 只读日检七工具 + 能力卡；写操作走 devtask（L1 评审门）/ 计划任务与系统变更（L2 人工批）。
HOMES["data1"] = os.path.join(REPO, "legion_agents", "DATA1", "workspace")

CAPABILITIES["data1"] = [
    {"name": "catalog_snapshot", "what": "catalog v12 与 registry 一致性（sha256）+ 物理漂移抽样（按 layout 计数/分级）",
     "how": "python tools/datawarehouse/catalog_snapshot.py --json", "boundary": "只读；抽样 25 表", "status": "ready"},
    {"name": "schema_diff", "what": "登记 files 与实际文件数漂移识别（按 layout 选扩展名，diff≤1 归 info）",
     "how": "python tools/datawarehouse/catalog_snapshot.py --json --limit 50", "boundary": "只读；不读表内容", "status": "ready"},
    {"name": "freshness_report", "what": "六表 prod_max（footer）+ 4 库停摆（quant/ann/warehouse_runs/jev_audit）",
     "how": "python tools/datawarehouse/freshness_report.py --json", "boundary": "sqlite 只读；pyarrow 缺失降级标 degraded", "status": "ready"},
    {"name": "manifest_check", "what": "4 个 _manifest.json 键 ∩ catalog 表名（覆盖基线 tdx166/tushare30/xueqiu7/cnopendata6）",
     "how": "python tools/datawarehouse/manifest_check.py --json", "boundary": "只读", "status": "ready"},
    {"name": "quality_test", "what": "空分片/分区重复/行数为零等确定性检查",
     "how": "python tools/datawarehouse/quality_test.py --json [--table daily]", "boundary": "只读；不做业务口径判断", "status": "ready"},
    {"name": "lineage_impact", "what": "改表前影响清单（catalog→store→alias→消费方静态检索）",
     "how": "python tools/datawarehouse/lineage_impact.py --table <name> --json", "boundary": "静态文本检索，非运行时血缘；精确血缘待 OpenLineage（二期）", "status": "degraded_rule"},
    {"name": "backup_receipt_check", "what": "最新备份代/产物齐全/异地 receipt/断档小时",
     "how": "python tools/datawarehouse/backup_receipt_check.py --json", "boundary": "只读；不触发备份", "status": "ready"},
    {"name": "db_instance_probe", "what": "15 个数据/服务端口只读探活（不连库、不用凭据）",
     "how": "python tools/datawarehouse/db_instance_probe.py --json", "boundary": "仅 TCP 探活", "status": "ready"},
    {"name": "daily_run_all", "what": "日检总入口（weekly/monthly 子集；--emit-memory 写 dept/data/observation）",
     "how": "python tools/datawarehouse/run_all.py --json --emit-memory", "boundary": "默认 dry-run 不落盘；写记忆走 MemoryStore RBAC", "status": "ready"},
    {"name": "contract_lint", "what": "ODCS 数据契约 lint/test（20 张核心表）",
     "how": "python -m datacontract test contracts/*.odcs.yaml", "boundary": "datacontract-cli 未安装；安装属 L2 工具引入", "status": "pending_wiring"},
    {"name": "capacity_report", "what": "容量与可回收账（数据根分层/镜像/卷/僵尸实例）",
     "how": "python tools/datawarehouse/run_all.py --monthly --json（容量段二期补）", "boundary": "只读统计；清理属 L2", "status": "pending_wiring"},
    {"name": "escalation_routing", "what": "超出 9b 判读能力的问题升级云端裁决并留痕",
     "how": "经 a0_agent.route_chat 云端通道；结论回写 dept/data/observation", "boundary": "只给证据与建议，不裁决业务口径", "status": "degraded_rule"},
]

SKILL_CARDS["data1"] = {
    "catalog-snapshot": """---
name: catalog-snapshot
description: DATA1 数据仓登记一致性检查：catalog sha256 vs registry、抽样物理漂移、manifest 覆盖、新鲜度与备份回执。
---

# 数据仓日检（只读）

## 命令
```
python tools/datawarehouse/run_all.py --json            # 日检汇总（dry-run）
python tools/datawarehouse/run_all.py --json --emit-memory  # 写 dept/data/observation
python tools/datawarehouse/catalog_snapshot.py --json   # 单独看登记一致性
```

## 判据
- registry.catalog_sha256 与当前 catalog 一致；
- 六表 prod_max 滞后 ≤2 天；4 库停摆不超阈值；
- 备份代 ≤26h 且产物齐全、receipt 在；
- 端口探活 down 列表为空。

## 边界
只读；不修登记、不触发采集/发布；需变更时开 devtask 工单（L1），计划任务/系统变更走 L2 人工批。
""",
    "freshness-check": """---
name: freshness-check
description: 六表 prod_max（parquet footer）与 4 库停摆检查，识别静默停摆。
---

# 新鲜度检查

```
python tools/datawarehouse/freshness_report.py --json
```

- 六表：daily / adj_factor / daily_basic / index_daily / moneyflow / margin_detail
- 4 库：quant.db(chanlun_pool) / ann_history.db(ann) / warehouse_runs.sqlite3(runs) / jev_audit.db(dec_audit)
- 不凭 mtime 推业务日；pyarrow 缺失时退化文件名并标 `filename_degraded`。
""",
    "backup-receipt": """---
name: backup-receipt
description: 备份链回执核对：最新备份代、6 产物齐全、异地 receipt、断档小时数。
---

# 备份回执核对

```
python tools/datawarehouse/backup_receipt_check.py --json
```

- 判据：最新代 ≤26h、产物含 jev_eval/neo4j_kg/quant_code/quant_data/zhice_db/receipt；
- 断档即报 A0/DATA1；修复动作属 L2（备份链改造）。
""",
    "lineage-impact": """---
name: lineage-impact
description: 改表/改口径前的影响清单（静态检索消费方）。
---

# 影响分析（静态）

```
python tools/datawarehouse/lineage_impact.py --table daily --json
```

输出 catalog store / alias / manifest / 仓内消费方文件清单。精确运行时血缘待 OpenLineage（二期，L2）。
""",
}

WORKING_MEMORY["data1"] = """# 工作记忆索引 — DATA1 张松（数据仓主管 / 数据治理部主官）

## 常读真源
- 数据册：agent_platform/catalogs/data_catalog.yaml（v2 22 条，2026-10-27 起；登记纪律=黑户）
- 表登记：quant_backtest/data/catalog.json（v12/245 表）+ warehouse_registry.json（245/92）
- 发布：data/*/_manifest.json 4 个 + .warehouse-publication.lock（pending 应为 0）
- 新鲜度：tools/datawarehouse/freshness_report.py；备份：backup_receipt_check.py
- 工单：tools/devtask.py（L1 变更必须挂单）；计划任务/系统变更=L2 需老田五要素批准

## 日检节奏（方案 A；任务注册属 L2-A 待批）
- 06:30 日检：run_all.py --json --emit-memory → 有告警才升级 A0
- 周日 10:00 周检：--weekly（含质量检查）
- 每月 1 日 10:00 月检：--monthly（容量/备份/回收清单）

## 口径纪律（沉淀中）
- 只治理不裁决业务口径；业务口径争议交投研席裁决；
- 「rc=0 ≠ 有产出」：任何"已更新"结论必须带 prod_max/产物证据；
- 不凭 mtime 推业务日期（判例：curated 假红、Tushare 静默断更 7 交易日）。
"""

# ── ACAD1（研究院院长·司马徽）能力底座（2026-10-27 WO-LEGION-ACAD1-P0）─────────
# 全仓真实工具：academy_ops（本项目新增，立项/评审/周报三件套）、academy_wiring
# （8 段阶段机唯一写路径）、只读数据工具（quant_backtest/agent_tools.py，org 已授权）、
# events/devtask（平台内置）、capability_self_audit（能力卡自检）、install_academy_ops.ps1。
# 注：trigger-ops 的 status 由 inject() 动态判定（三计划任务是否已注册），静态卡不虚报 ready。
HOMES["acad1"] = os.path.join(REPO, "legion_agents", "ACAD1", "workspace")

CAPABILITIES["acad1"] = [
    {"name": "research-intake", "what": "研究课题立项：读登记簿→立项简报（候选/缺项/建议动作）→research_intake 事件",
     "how": "python -X utf8 agent_platform/tools/academy_ops.py intake（简报落 agent_platform/data/academy/briefs/）；阶段推进走 agent_platform/domains/academy_wiring.py list|move",
     "boundary": "只读登记簿；立项不等于批准，阶段推进 ±1 步且不得跳级", "status": "ready",
     "verified_scope": "cli_smoke+pytest", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "research-review", "what": "方法论评审：读待评审课题→评审清单（八字段缺项+回测登记+检查表）→research_review 事件",
     "how": "python -X utf8 agent_platform/tools/academy_ops.py review（清单落 data/academy/reviews/）；结题裁决走 agent_platform/domains/academy_wiring.py approve decision|closed（需人签凭据）",
     "boundary": "评审≠裁决；→decision/→closed 必须持 Approval 凭据，AI 不代签", "status": "ready",
     "verified_scope": "cli_smoke+pytest", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "research-weekly", "what": "研究院周报：课题/评审/回测/事件统计+KPI 对照+下周动作，报 A0 田丰",
     "how": "python -X utf8 agent_platform/tools/academy_ops.py weekly（周报落 data/academy/reports/）→research_report 事件",
     "boundary": "只读登记统计，不替代评审记录与 Go/No-Go 结论", "status": "ready",
     "verified_scope": "cli_smoke+pytest", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "evidence-readonly", "what": "证据采集与口径核验：数据中台读层/新鲜度/市场快照/个股身份/事件/信号先例（只读）",
     "how": "org tools 已授：datamart_read/datamart_latest/datamart_ready、market_snapshot、data_health、stock_info、recent_events、signal_precedents、pool_rows、paper_positions；实现 quant_backtest/agent_tools.py（冒烟：python -X utf8 -c \"import sys;sys.path.insert(0,'quant_backtest');import agent_tools;print(agent_tools.call('datamart_latest',table='ts_daily'))\"）",
     "boundary": "只读、幂等；不写数据根；取不到=未取得，不编造", "status": "ready",
     "verified_scope": "tool_grant+cli_smoke", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "cross-dept-coordination", "what": "跨部门协同：立项/评审/联评留痕与派单（投研/数据/研发/产品/市场/法务）",
     "how": "python tools/events.py emit --kind research_review --task ACAD1 --agent ACAD1 --detail ...；派单走 python tools/devtask.py new",
     "boundary": "只留痕与建议，不代替 A0/老田拍板；L2 动作照旧报批", "status": "ready",
     "verified_scope": "cli_smoke", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "outcome-adjudication", "what": "成果裁决：组织评审→Go/No-Go 建议→结题/关闭审批凭据登记",
     "how": "python -X utf8 agent_platform/domains/academy_wiring.py approve <topic_id> decision|closed --by laotian --reason ...（需先推进至 joint_review；approvals 账本留凭据）",
     "boundary": "AI 只组织与出建议，签字权归老田；无数据冻结/验收证据不得输出 Go", "status": "ready",
     "verified_scope": "cli_smoke+domain_tests", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "capability-self-audit", "what": "能力自检：能力卡 vs 真实工具/新鲜度，drift 即报警（本卡验收工具）",
     "how": "python -X utf8 agent_platform/tools/capability_self_audit.py --profile legion_agents/ACAD1/workspace --json",
     "boundary": "只读；纸面能力（引用脚本缺失/卡过期）必须报 drift", "status": "ready",
     "verified_scope": "cli_smoke", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "trigger-ops", "what": "研究运营触发：立项简报（周一 09:30）/评审清单（周三 15:00）/周报（周五 16:00）三计划任务",
     "how": "tools/install_academy_ops.ps1（Windows 计划任务注册，L2 五要素人工批准后安装；-Uninstall 回滚；-DryRun 预演）；任务体=agent_platform/tools/academy_ops.py",
     "boundary": "计划任务增删=L2 宿主级动作，未获批不装；装了才有 trigger 维审计", "status": "pending_wiring",
     "tasks": ["AcademyIntakeBrief", "AcademyReview", "AcademyWeeklyReport"], "installed": False,
     "verified_scope": "installer_dry_run", "verified_at": "2026-10-27T08:00+08:00"},
]


def _task_exists(name: str) -> bool:
    """只查（不建）计划任务是否存在；失败按不存在处理。"""
    try:
        import subprocess
        return subprocess.run(["schtasks", "/Query", "/TN", name],
                              capture_output=True, timeout=10).returncode == 0
    except Exception:  # noqa: BLE001
        return False


# 席位 → 触发任务清单（trigger-ops 状态按运行态动态判定）
SEAT_TRIGGER_TASKS = {
    "acad1": ("AcademyIntakeBrief", "AcademyReview", "AcademyWeeklyReport"),
    "strat1": ("STRAT1Brief", "SeatsWeekly"),
    "back1": ("BACK1Check", "SeatsWeekly"),
}


def _with_trigger_status(items, targets):
    """trigger-ops 状态按运行态动态判定：targets 全在=ready，否则 pending_wiring。"""
    installed = all(_task_exists(t) for t in targets)
    out = []
    for c in items:
        c = dict(c)
        if c.get("name") == "trigger-ops":
            c["installed"] = installed
            c["status"] = "ready" if installed else "pending_wiring"
            if installed:
                c["verified_scope"] = "scheduled_tasks"
                c["verified_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        out.append(c)
    return out


WORKING_MEMORY["acad1"] = """# 工作记忆索引 — ACAD1 司马徽（研究院院长 / 太学）

## 常读真源
- 研究登记簿：agent_platform/data/academy/research_topics.json（阶段唯一真源）
- 回测登记：agent_platform/data/academy/backtests.jsonl
- 阶段机唯一写路径：agent_platform/domains/academy_wiring.py（8 段 ±1；→decision/closed 需审批凭据）
- 触发三件套：agent_platform/tools/academy_ops.py intake|review|weekly（简报/清单/周报落 data/academy/）
- 能力卡：legion_agents/ACAD1/workspace/skills/CAPABILITIES.json（本注入器生成）
- 舆情/情报：INTEL1；数据口径：DATA1；实现：DEV3/DEV4；执行：TR1；裁决：D1→A0→老田

## 日/周节奏（计划任务装后自动）
- 周一 09:30 立项简报（intake）｜周三 15:00 评审清单（review）｜周五 16:00 周报（weekly，报 A0）
- 未装任务前：手动 python -X utf8 agent_platform/tools/academy_ops.py <action>

## 口径纪律（沉淀中）
- 研究必须可复现/可证伪/可转化；没有数据冻结与验收证据不得输出 Go 或产品化结论；
- 阶段只能逐级推进，不得跳级；AI 不代签，裁决权归老田；
- 能力卡 status 要如实：pending_wiring 不冒充 ready，装任务后由注入器动态翻绿。
"""

# ── STRAT1 / BACK1 能力底座（2026-10-27 WO-LEGION-ACAD1-P1）──────────────────
# 只读工具授权见组织档（events + datamart_*/market_snapshot/data_health/stock_info/
# recent_events/signal_precedents/pool_rows）；能力项全部映射仓内真实脚本/命令。
HOMES["strat1"] = os.path.join(REPO, "legion_agents", "STRAT1", "workspace")
HOMES["back1"] = os.path.join(REPO, "legion_agents", "BACK1", "workspace")

CAPABILITIES["strat1"] = [
    {"name": "strategy-hypothesis", "what": "策略假设卡：把投研市场问题转成可证伪假设（问题/对象/假设/证据口径/验证方法/结论等级/行动/风险）",
     "how": "python -X utf8 agent_platform/domains/academy_wiring.py list|move（研究台账真源；阶段 ±1）；模板字段见 agent_platform/data/academy/research_topics.json",
     "boundary": "只产假设与建议，不执行交易；阶段推进不得跳级", "status": "ready",
     "verified_scope": "static_cli", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "lcs1-graph", "what": "LCS-1 图形推演：缠论三类买卖点/分型笔段/结构指纹的图形先验假设",
     "how": "quant_backtest/chanlun_signal.py（三类买卖点）+ quant_backtest/chanlun_scan.py（全市场扫描池，只读产物 data/chanlun_pool*.jsonl）",
     "boundary": "图形假设须交数据/回测验证；不得以图形替代证据", "status": "ready",
     "verified_scope": "static_tool", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "factor-hypothesis", "what": "因子假设：RPS 共振/九维多因子/波动率目标等可证伪因子研究",
     "how": "quant_backtest/rps_resonance.py（RPS 共振）+ quant_backtest/nine_dim.py（九维评分）+ quant_backtest/backtest.py（经典因子回测）",
     "boundary": "因子结论须标注样本/窗口/成本口径；不得过拟合表述", "status": "ready",
     "verified_scope": "static_tool", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "strategy-registry", "what": "策略研究台账：课题登记、阶段追踪、策略归属与版本记录",
     "how": "python -X utf8 agent_platform/domains/academy_wiring.py list|report（真源 agent_platform/data/academy/research_topics.json；阶段唯一写路径）",
     "boundary": "只维护研究台账，不改策略代码/权重", "status": "ready",
     "verified_scope": "static_cli", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "research-report", "what": "研究报告：按评审口径出署名研究结论（数据口径/证据/Go-NoGo 建议）",
     "how": "python -X utf8 agent_platform/tools/academy_ops.py review（评审清单口径）/ weekly（周报口径）；报告落 deliverables 并由 ACAD1 评审",
     "boundary": "研究报告≠裁决；无数据冻结与回测证据不得出 Go", "status": "ready",
     "verified_scope": "static_cli", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "evidence-readonly", "what": "证据采集：数据中台读层/市场快照/事件/信号先例只读核验",
     "how": "quant_backtest/agent_tools.py（datamart_read/latest/ready、market_snapshot、data_health、stock_info、recent_events、signal_precedents、pool_rows；org 已授权）",
     "boundary": "只读幂等；取不到=未取得，不编造", "status": "ready",
     "verified_scope": "tool_grant", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "trigger-ops", "what": "研究值守触发：周一 09:40 策略假设值守 / 周五 16:10 双席周报（计划任务）",
     "how": "tools/install_research_seat_ops.ps1（Windows 计划任务注册，L2 五要素人工批准后安装；-Uninstall 回滚；-DryRun 预演）；任务体=agent_platform/tools/research_seat_ops.py strat1",
     "boundary": "计划任务增删=L2 宿主级动作，未获批不装；装了才有 trigger 维审计", "status": "pending_wiring",
     "tasks": ["STRAT1Brief", "SeatsWeekly"], "installed": False,
     "verified_scope": "installer_dry_run", "verified_at": "2026-10-27T09:55+08:00"},
]

CAPABILITIES["back1"] = [
    {"name": "backtest-engine", "what": "回测执行：BacktestEngine 按冻结口径跑策略/组合，输出可追溯成绩",
     "how": "quant_backtest/backtest_engine_v2.py（引擎）+ quant_backtest/backtest.py（经典策略回测）",
     "boundary": "不改策略本体；参数与数据版本必须登记", "status": "ready",
     "verified_scope": "static_tool", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "oos-validation", "what": "样本外验证：滚动/走查/PIT 选样，防过拟合",
     "how": "quant_backtest/walk_forward.py（滚动样本外）+ quant_backtest/chanlun_pit_select.py（PIT 选样）",
     "boundary": "样本外窗口不得与调参窗口重叠；n<30 不出结论", "status": "ready",
     "verified_scope": "static_tool", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "cost-slippage", "what": "成本与滑点：费用/冲击/成交模型，输出成本压力测试",
     "how": "quant_backtest/fee_schedule.py（费用表）+ quant_backtest/fill_model.py（成交/滑点模型）",
     "boundary": "成本口径须与冻结登记一致；缺成本证据不得出 Go", "status": "ready",
     "verified_scope": "static_tool", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "result-registry", "what": "回测登记：结果登记到 backtests.jsonl（status/go_no_go/数据版本）",
     "how": "python -X utf8 agent_platform/tools/academy_ops.py review（冻结跟踪表/登记展示）+ agent_platform/data/academy/backtests.jsonl（登记真源）",
     "boundary": "登记可选；无证据不填 go_no_go=go", "status": "ready",
     "verified_scope": "static_cli", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "reconcile-evidence", "what": "对账与证据：回放对账（S3 一致率）+ 策略账本三方对账",
     "how": "quant_backtest/strategy_layer/onboarding/replay_reconcile.py（回放对账）+ tools/verify_strategy_ledger.py（账本三方对账）",
     "boundary": "对账不一致即 fail-visible，不得静默通过", "status": "ready",
     "verified_scope": "static_tool", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "data-freeze-check", "what": "数据冻结前置核验：data_version/sample_in/sample_out/cost_model 四字段未冻结即拒跑",
     "how": "python -X utf8 agent_platform/tools/academy_ops.py review（数据冻结跟踪表，命中待*/空值=未冻结）+ quant_backtest/agent_tools.py（datamart_ready/latest 只读核验）",
     "boundary": "未冻结拒跑回测并回报 DATA1，不自行改口径", "status": "ready",
     "verified_scope": "static_cli+tool_grant", "verified_at": "2026-10-27T08:00+08:00"},
    {"name": "trigger-ops", "what": "研究值守触发：周三 15:10 冻结/回测值守 / 周五 16:10 双席周报（计划任务）",
     "how": "tools/install_research_seat_ops.ps1（Windows 计划任务注册，L2 五要素人工批准后安装；-Uninstall 回滚；-DryRun 预演）；任务体=agent_platform/tools/research_seat_ops.py back1",
     "boundary": "计划任务增删=L2 宿主级动作，未获批不装；装了才有 trigger 维审计", "status": "pending_wiring",
     "tasks": ["BACK1Check", "SeatsWeekly"], "installed": False,
     "verified_scope": "installer_dry_run", "verified_at": "2026-10-27T09:55+08:00"},
]

WORKING_MEMORY["strat1"] = """# 工作记忆索引 — STRAT1 徐庶（策略研究员 / 研究院）

## 常读真源
- 研究登记簿：agent_platform/data/academy/research_topics.json（阶段唯一真源）
- 阶段机：agent_platform/domains/academy_wiring.py（±1 步；→decision/closed 需老田签）
- 战术工具：quant_backtest/chanlun_signal.py、chanlun_scan.py、rps_resonance.py、nine_dim.py
- 数据证据（只读）：quant_backtest/agent_tools.py 的 datamart_*/market_snapshot/recent_events/signal_precedents/pool_rows
- 评审与周报口径：agent_platform/tools/academy_ops.py intake|review|weekly

## 纪律
- 只产假设与研究建议，不执行交易、不写策略权重；无数据冻结与回测证据不出 Go；
- 结论必须区分事实/佐证/证伪/存疑/未知；假设必须可证伪、可复现。
"""

WORKING_MEMORY["back1"] = """# 工作记忆索引 — BACK1 陆逊（量化回测研究员 / 研究院）

## 常读真源
- 回测登记：agent_platform/data/academy/backtests.jsonl（status/go_no_go/data_version/sample_in/sample_out/cost_model）
- 冻结跟踪：python -X utf8 agent_platform/tools/academy_ops.py review（数据冻结跟踪表）
- 引擎与模型：quant_backtest/backtest_engine_v2.py、backtest.py、walk_forward.py、fee_schedule.py、fill_model.py
- 对账：quant_backtest/strategy_layer/onboarding/replay_reconcile.py、tools/verify_strategy_ledger.py

## 纪律
- 数据未冻结（四字段空/待*）拒跑并回报 DATA1；样本外窗口不得与调参重叠；n<30 不出结论；
- 对账不一致 fail-visible；回测结论只交 ACAD1/联评，不自判 Go。
"""



# ── COMM1 / INTEL1 / AI1 / PROD1 能力底座（2026-10-29 WO-ACAD-ACTIVATE4 B 方案）──
# 只读工具授权见组织档；触发走已安装的 SeatsWeekly（research_seat_ops.py weekly），
# 不新增 L2 计划任务。每项能力都映射仓内真实命令/文件。
def _seat(seat, name, cn, duty, tools, caps, tasks=("SeatsWeekly",)):
    home = os.path.join(REPO, "legion_agents", seat, "workspace")
    HOMES[seat.lower()] = home
    items = []
    for c in caps:
        c = dict(c)
        c.setdefault("status", "ready")
        c.setdefault("verified_scope", "static_tool")
        c.setdefault("verified_at", "2026-10-29T08:30+08:00")
        items.append(c)
    items.append({
        "name": "trigger-ops",
        "what": "研究值守触发：周五 16:10 SeatsWeekly 共享周报（已安装任务，零新增 L2）",
        "how": "agent_platform/tools/research_seat_ops.py weekly（SeatsWeekly 任务体；输出 ops/weekly）；如需每席独立日/周任务再走 L2",
        "boundary": "共享周报不替代每席独立触发；要独立任务须另批 L2",
        "status": "pending_wiring", "tasks": list(tasks), "installed": False,
        "verified_scope": "shared_weekly_task", "verified_at": "2026-10-29T08:30+08:00",
    })
    CAPABILITIES[seat.lower()] = items
    SEAT_TRIGGER_TASKS[seat.lower()] = tuple(tasks)
    WORKING_MEMORY[seat.lower()] = (
        "# 工作记忆索引 — %s %s（%s / 研究院）\n\n"
        "## 职责\n%s\n\n"
        "## 常读\n- 研究登记：agent_platform/data/academy/research_topics.json\n"
        "- 评审/周报：agent_platform/tools/academy_ops.py review|weekly\n"
        "- 只读证据：quant_backtest/agent_tools.py（%s）\n"
        "- 触发：SeatsWeekly（周五 16:10，共享；独立任务需 L2）\n\n"
        "## 纪律\n- 只读、可追溯；无证据不编造；不代签；不写数据根/交易链。\n"
    ) % (seat, cn, duty, duty, "、".join(tools))


def _caps_common(seat, tools):
    return {"name": "evidence-readonly", "what": "证据采集与口径核验（只读）",
            "how": "quant_backtest/agent_tools.py：" + "、".join(tools) + "（org 已授权）",
            "boundary": "只读幂等；取不到=未取得，不编造；不写数据根", "status": "ready",
            "verified_scope": "tool_grant", "verified_at": "2026-10-29T08:30+08:00"}


_seat("COMM1", "commercialization_researcher", "马良",
      "商业化研究员：算法商品/策略市场/对外服务/客户场景/交付边界/定价与试点",
      ["datamart_read", "datamart_latest", "market_snapshot", "data_health", "stock_info", "recent_events"],
      [
       {"name": "commercial-model", "what": "商业模式卡：客户/价值/交付/成本/价格/合规边界",
        "how": "读 agent_platform/data/academy/research_topics.json + deliverables 判例；模板见 agent_platform/tools/academy_ops.py review；产出落 deliverables/",
        "boundary": "不把概念包装成收入结论；无客户/成本证据只出假设"},
       {"name": "customer-scenario", "what": "客户场景与需求假设（可验证、可分层）",
        "how": "读 agent_platform/data/academy/research_topics.json + agent_platform/tools/academy_ops.py review；客户画像与验证问题清单落 deliverables/",
        "boundary": "未核验信息只作线索；不得冒充已访谈"},
       {"name": "delivery-boundary", "what": "交付边界卡：可交付/不可交付/依赖/回滚",
        "how": "读 deliverables 与 tools/devtask.py 工单；交付清单落 deliverables/",
        "boundary": "不承诺未实现能力；L2 动作报批"},
       {"name": "cost-price", "what": "成本与定价假设：费用/边际/价格敏感区间",
        "how": "quant_backtest/fee_schedule.py + backtest.py 成本口径；产出假设卡",
        "boundary": "成本口径须可复算；不得用单点样本外推"},
       {"name": "pilot-plan", "what": "试点方案：范围/指标/验收/退出条件",
        "how": "agent_platform/domains/academy_wiring.py 阶段 + deliverables 试点单；经 ACAD1 评审",
        "boundary": "试点不等于产品化；未评审不对外"},
       _caps_common("COMM1", ["datamart_read", "datamart_latest", "market_snapshot", "data_health", "stock_info", "recent_events"]),
      ])

_seat("INTEL1", "competitive_intelligence_researcher", "郭嘉",
      "竞争情报研究员：行业/竞品/开源社区/政策/客户需求情报，事实-推断-线索分层",
      ["market_snapshot", "data_health", "stock_info", "recent_events", "signal_precedents", "pool_rows"],
      [
       {"name": "intel-brief", "what": "情报简报：来源/时间/事实/推断/未知分层",
        "how": "quant_backtest/agent_tools.py recent_events/signal_precedents + tools/events.py；简报落 deliverables/",
        "boundary": "未核验消息只作线索；不把二手转述当事实"},
       {"name": "competitor-matrix", "what": "竞品矩阵：能力/价格/渠道/证据等级",
        "how": "读公开资料/仓库文档 + deliverables 判例；矩阵落 deliverables/",
        "boundary": "必须标来源与时间；不编造竞品数据"},
       {"name": "source-grading", "what": "来源分级：事实/佐证/证伪/存疑/未知",
        "how": "按 org.research_language.evidence_states 标注；落简报",
        "boundary": "无来源不得升级为事实"},
       {"name": "impact-analysis", "what": "影响分析：对策略/产品/组织的机会与威胁",
        "how": "读 research_topics + academy_wiring 阶段；输出影响清单",
        "boundary": "影响判断标证据等级；不替代 A0 决策"},
       _caps_common("INTEL1", ["market_snapshot", "data_health", "stock_info", "recent_events", "signal_precedents", "pool_rows"]),
      ])

_seat("AI1", "ai_methodology_researcher", "诸葛亮",
      "AI方法论研究员：Agent能力/评测/Prompt/路由/知识反哺，须证据审查+版本+回滚",
      ["datamart_read", "datamart_latest", "datamart_ready", "data_health", "recent_events", "signal_precedents"],
      [
       {"name": "methodology-capture", "what": "方法论提炼：从研究/执行经验抽取可复用规则（候选→验证→批准）",
        "how": "agent_platform/tools/seat_eval.py + capability_self_audit.py + memory/store.py；产出落 deliverables/",
        "boundary": "一次成功不升级通用规则；候选/已批准/已验证分层"},
       {"name": "eval-design", "what": "评测设计：黄金集/断言/通过率口径",
        "how": "agent_platform/evals/seat_golden.json + agent_platform/tools/seat_eval.py",
        "boundary": "评测失败不得当通过；黄金集变更留痕"},
       {"name": "prompt-change", "what": "Prompt变更提案：理由/对照/回滚点",
        "how": "读 agent_platform/prompts/*；提案落 deliverables/，变更走工单",
        "boundary": "不直接改生产 prompt；须对照评测"},
       {"name": "routing-rule", "what": "路由规则提案：场景/模型/成本/回退",
        "how": "读 agent_platform/registry 与 config/planner_paths.json；提案落 deliverables/",
        "boundary": "不直接改生产路由；须回滚与对照"},
       {"name": "knowledge-capture", "what": "知识入库：条目/来源/有效期/引用",
        "how": "agent_platform/memory/store.py + tools/gen_docs_index.py",
        "boundary": "不入未验证结论；不覆盖历史"},
       _caps_common("AI1", ["datamart_read", "datamart_latest", "datamart_ready", "data_health", "recent_events", "signal_precedents"]),
      ])

_seat("PROD1", "strategy_product_manager", "产品经理",
      "策略产品经理：需求定义/验收标准/试点设计/跨部门交付/产品指标",
      ["market_snapshot", "data_health", "stock_info", "pool_rows", "paper_positions", "recent_events"],
      [
       {"name": "product-spec", "what": "产品定义：需求/场景/优先级/验收标准（可测）",
        "how": "tools/spec_flow.py + deliverables/specs；对齐 docs/plans 判例",
        "boundary": "不直接改生产；验收标准必须可测、可回滚"},
       {"name": "acceptance-criteria", "what": "验收标准：通过/驳回判据、证据清单",
        "how": "agent_platform/tools/seat_eval.py + tools/test_gate.ps1；验收单落 deliverables/",
        "boundary": "不通过不签；不改写原始记录"},
       {"name": "pilot-design", "what": "试点设计：范围/样本/指标/退出条件",
        "how": "agent_platform/domains/academy_wiring.py 阶段 + deliverables 试点单；ACAD1 评审",
        "boundary": "试点不等于产品化；未评审不对外"},
       {"name": "cross-dept-delivery", "what": "跨部门交付：接口人/依赖/里程碑",
        "how": "python tools/devtask.py new/list/merge + deliverables 交付清单",
        "boundary": "L2 报批；每单有 owner/验收/回滚"},
       {"name": "product-metrics", "what": "产品指标：使用/反馈/失败率/成本",
        "how": "python tools/product_metrics.py report/feedback/list（本地聚合）",
        "boundary": "不编造指标；反馈如实记录"},
       _caps_common("PROD1", ["market_snapshot", "data_health", "stock_info", "pool_rows", "paper_positions", "recent_events"]),
      ])

CAP_STATUS_KEYS = ("ready", "degraded_relay", "degraded_rule",
                   "pending_wiring", "pending_key", "paper")


def _merge_payload(cap_path: str, items: list, seat: str) -> dict:
    """把内置清单里**缺失**的能力补进已在盘的能力卡，保留原有顺序/字段/未知顶层键。

    纪律（2026-11-21）：卡是人工 curated 产物，合并只做加法——已有条目一字不改，
    未知顶层字段（如 domains/tiers/reorg）原样保留；计数按合并后的清单重算。
    """
    with open(cap_path, encoding="utf-8") as f:
        old = json.load(f)
    if old.get("schema") not in (None, "seat_capabilities/v1"):
        raise ValueError("目标卡 schema=%r 非 seat_capabilities/v1，拒绝合并" % old.get("schema"))
    old_caps = [c for c in (old.get("capabilities") or []) if isinstance(c, dict)]
    have = {str(c.get("name") or "") for c in old_caps}
    added = [c for c in items if str(c.get("name") or "") not in have]
    merged = dict(old)                      # 未知顶层字段全部保留
    merged["capabilities"] = old_caps + added
    caps = merged["capabilities"]
    merged["total"] = len(caps)
    for k in CAP_STATUS_KEYS:
        merged[k] = sum(1 for c in caps if c.get("status") == k)
    merged.setdefault("schema", "seat_capabilities/v1")
    merged.setdefault("seat", seat)
    merged["generated_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    if added:
        print("[merge] 补入缺失能力：%s" % ", ".join(c["name"] for c in added))
    else:
        print("[merge] 无缺失能力（原有条目与字段原样保留）")
    return merged


def _force_losses(cap_path: str, payload: dict) -> dict:
    """--force 覆盖前清点会丢掉什么：顶层字段（如 domains/tiers/reorg）+ 条目级字段（如 domain/tier）。"""
    try:
        with open(cap_path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"top": [], "cap_fields": []}
    lost_top = sorted(k for k in old if k not in payload and k != "generated_at")
    old_caps = {str(c.get("name")): c for c in (old.get("capabilities") or []) if isinstance(c, dict)}
    new_caps = {str(c.get("name")): c for c in (payload.get("capabilities") or []) if isinstance(c, dict)}
    lost_fields = set()
    for name, oc in old_caps.items():
        nc = new_caps.get(name)
        if isinstance(nc, dict):
            lost_fields |= {k for k in oc if k not in nc}
    return {"top": lost_top, "cap_fields": sorted(lost_fields)}


# ── 运行态探测（2026-11-25 T2）────────────────────────────────────────────────
# 病根：卡里出现过期状态——brief-trend 写死 blocked_pending_restart（注释「8091 需重启」），
# 而 8091 已重启、/api/zhuge/brief 28/28 条 suggestions 全带 link，blocked 却挂了 17 小时；
# 同时 generated_at 停在 2026-10-27（手改卡不改 generated_at），卡被判 stale 48h+。
# 纪律：状态判定必须读真实运行态，不写死；探测结果与证据一起落卡（runtime_probe + note）。
RUNTIME_PROBE_SCOPE = "runtime_http_with_link"
BLOCKED_PENDING_RESTART = "blocked_pending_restart"
ZHUGE_BRIEF_URLS = (
    "http://127.0.0.1:8091/api/zhuge/brief",   # portal_api.py 主端口
    "http://127.0.0.1:8734/api/zhuge/brief",   # nginx 反代口
)


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def probe_zhuge_brief_link(urls=None, timeout: float = 8.0) -> dict:
    """探测 /api/zhuge/brief：HTTP 200 且**每条** suggestion 都带 link 才算通过。

    判据来源：采纳信号=建议卡下钻；没有 link 就没有可点入口，采集链第一环即断。
    返回 dict（ok/endpoint/http/n_suggestions/n_with_link/checked_at/detail），
    任何异常都不抛，只如实记 detail（探测失败=卡不该 ready）。
    """
    res = {
        "probe": "zhuge_brief_link",
        "ok": False,
        "endpoint": None,
        "http": None,
        "n_suggestions": 0,
        "n_with_link": 0,
        "checked_at": _now_iso(),
        "detail": "",
    }
    for url in tuple(urls or ZHUGE_BRIEF_URLS):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                status = getattr(r, "status", None) or r.getcode()
                body = r.read()
        except Exception as exc:  # noqa: BLE001 — 探测失败本身就是证据
            res["detail"] = "%s 不可达：%r" % (url, exc)
            continue
        res["endpoint"] = url
        try:
            res["http"] = int(status) if status else None
        except (TypeError, ValueError):
            res["http"] = None
        try:
            data = json.loads(body.decode("utf-8"))
        except ValueError:
            res["detail"] = "%s 返回非 JSON（%d 字节）" % (url, len(body))
            continue
        sug = [s for s in (data.get("suggestions") or []) if isinstance(s, dict)]
        res["n_suggestions"] = len(sug)
        res["n_with_link"] = sum(1 for s in sug if str(s.get("link") or "").strip())
        res["ok"] = (res["http"] == 200 and res["n_suggestions"] > 0
                     and res["n_with_link"] == res["n_suggestions"])
        res["detail"] = "%s HTTP %s；suggestions=%d，带 link=%d" % (
            url, res["http"], res["n_suggestions"], res["n_with_link"])
        return res
    return res


# 席位 → 能力名 → 探测函数（只覆盖「状态依赖真实运行态」的条目，其余条目一字不动）
RUNTIME_PROBES = {
    "zhuge": {"brief-trend": probe_zhuge_brief_link},
}


def _apply_probe(cap: dict, res: dict) -> str:
    """按探测结果改**单条**能力的状态与证据；返回动作说明（no-op 也返回原因）。

    通过 → ready + verified_scope=runtime_http_with_link + verified_at=探测时刻 + note 记证据；
    失败 → 只有「本来是本次探测给的 ready」才回退 blocked_pending_restart，
           其它状态原样保留（不在探测失败时顺手改别人的判定）。
    """
    old = str(cap.get("status") or "")
    cap["runtime_probe"] = res
    stamp = "探测 %s：%s" % (res.get("checked_at"), res.get("detail"))
    if res.get("ok"):
        cap["status"] = "ready"
        cap["verified_scope"] = RUNTIME_PROBE_SCOPE
        cap["verified_at"] = res.get("checked_at")
        cap["note"] = ("运行态探测通过（%s）：建议卡已带可点 link，采纳埋点可用；"
                       "原 blocked_pending_restart / pending_wiring 判定作废。%s"
                       % (RUNTIME_PROBE_SCOPE, stamp))
        return "ready" if old != "ready" else "ready(unchanged)"
    if old == "ready" and str(cap.get("verified_scope") or "") == RUNTIME_PROBE_SCOPE:
        cap["status"] = BLOCKED_PENDING_RESTART
        cap["verified_scope"] = "runtime_probe_failed"
        cap["verified_at"] = res.get("checked_at")
        cap["note"] = "运行态探测失败，ready 证据失效，改判 %s。%s" % (BLOCKED_PENDING_RESTART, stamp)
        return BLOCKED_PENDING_RESTART
    cap["note"] = "运行态探测失败，状态保持 %s（不在探测失败时改判）。%s" % (old or "unknown", stamp)
    return "%s(unchanged)" % (old or "unknown")


def refresh_runtime(seats=None, dry_run: bool = False, probes=None) -> int:
    """按真实运行态刷新**已在盘**能力卡的状态（不重写文案、不建卡、不动 SKILL.md）。

    只动 RUNTIME_PROBES 登记的条目：状态/证据/note 按探测结果更新，
    其它条目与未知顶层字段原样保留；generated_at 刷成当前时刻，汇总计数重算。
    """
    probes = RUNTIME_PROBES if probes is None else probes
    targets = [s for s in (seats or list(HOMES)) if s in HOMES]
    touched = 0
    for seat in targets:
        cap_path = os.path.join(HOMES[seat], "skills", "CAPABILITIES.json")
        seat_probes = probes.get(seat) or {}
        if not seat_probes:
            print("[probe] %s：无登记探测项，跳过" % seat)
            continue
        if not os.path.isfile(cap_path):
            print("[probe] %s：能力卡不存在，跳过（本命令不建卡）：%s" % (seat, cap_path))
            continue
        with open(cap_path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if data.get("schema") not in (None, "seat_capabilities/v1"):
            print("[probe] %s：schema=%r 非 seat_capabilities/v1，拒绝刷新"
                  % (seat, data.get("schema")))
            continue
        caps = [c for c in (data.get("capabilities") or []) if isinstance(c, dict)]
        old_gen = data.get("generated_at")
        actions = []
        for cap in caps:
            name = str(cap.get("name") or "")
            fn = seat_probes.get(name)
            if fn is None:
                continue
            res = fn()
            actions.append("%s: %s → %s" % (name, cap.get("status"), _apply_probe(cap, res)))
        if not actions:
            print("[probe] %s：卡内没有探测项对应的能力，未改动" % seat)
            continue
        counts = {k: sum(1 for c in caps if c.get("status") == k) for k in CAP_STATUS_KEYS}
        data["total"] = len(caps)
        for k in CAP_STATUS_KEYS:
            data[k] = counts[k]
        data["generated_at"] = _now_iso()
        print("[probe] %s → %s" % (cap_path, "; ".join(actions)))
        print("[probe] generated_at %s → %s；total=%s %s" % (
            old_gen, data["generated_at"], data["total"],
            " ".join("%s=%s" % (k, data[k]) for k in CAP_STATUS_KEYS)))
        if dry_run:
            print("[probe] DRY-RUN：未写盘（加 --apply 落盘）")
            continue
        backup = cap_path + ".bak-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shutil.copy2(cap_path, backup)
        print("[bak ] %s" % backup)
        tmp = cap_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, cap_path)
        print("[ok] %s（%s 项）" % (cap_path, data["total"]))
        touched += 1
    print("probe 完成：写入 %d 张卡" % touched)
    return 0


def inject(dry_run: bool, seats=None, force: bool = False, merge: bool = False,
           accept_field_loss: bool = False) -> int:
    wrote, skipped = 0, 0
    targets = [s for s in (seats or list(HOMES)) if s in HOMES]
    for seat in targets:
        home = HOMES[seat]
        skills_dir = os.path.join(home, "skills")
        if not dry_run:
            os.makedirs(skills_dir, exist_ok=True)
        # ① 能力清单
        cap_path = os.path.join(skills_dir, "CAPABILITIES.json")
        items = CAPABILITIES[seat]
        if seat in SEAT_TRIGGER_TASKS:
            items = _with_trigger_status(items, SEAT_TRIGGER_TASKS[seat])

        def _count(status):
            return sum(1 for c in items if c.get("status") == status)

        payload = {
            "schema": "seat_capabilities/v1",
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "seat": seat,
            "total": len(items),
            "ready": _count("ready"),
            "degraded_relay": _count("degraded_relay"),
            "degraded_rule": _count("degraded_rule"),
            "pending_wiring": _count("pending_wiring"),
            "pending_key": _count("pending_key"),
            "paper": _count("paper"),
            "capabilities": items,
            "note": "能力全部指向真实工具/命令；status=ready|degraded_relay|degraded_rule|"
                    "pending_wiring|paper；verified_at/verified_scope=运行态证据时点与范围"
                    "（静态卡≠运行态可用；审计通过≠能力可用）。",
        }
        existed = os.path.isfile(cap_path)
        blocked = existed and not force and not merge
        if dry_run:
            action = ("拒绝覆盖（卡已存在；--merge 补缺 / --force 重写）" if blocked
                      else "将合并（只补缺）" if (existed and merge) else "将写入")
            if existed and force:
                loss = _force_losses(cap_path, payload)
                if loss["top"] or loss["cap_fields"]:
                    action += ("；注意 force 将丢弃 顶层%s 条目级%s（需 --accept-field-loss 才落盘）"
                               % (loss["top"], loss["cap_fields"]))
            # 2026-11-25 审计修：被拒时打印磁盘现状，不是「将写入」的模板分布。
            # 原实现一律打 payload（内置模板）的分布；卡已存在会 blocked，那句
            # 「将写入 ready 7 / wiring 1」既不发生、又与磁盘 ready 8 / wiring 0 不符。
            if blocked and os.path.isfile(cap_path):
                try:
                    cur = json.load(io.open(cap_path, encoding="utf-8"))
                    cur_items = cur.get("capabilities") or cur.get("entries") or []
                    _c = lambda k: sum(1 for x in cur_items if isinstance(x, dict) and x.get("status") == k)
                    print(f"[dry] {cap_path}（磁盘现有 {len(cur_items)} 项：ready {_c('ready')} / "
                          f"relay {_c('degraded_relay')} / rule {_c('degraded_rule')} / "
                          f"wiring {_c('pending_wiring')}）→ {action}")
                except (OSError, ValueError) as _exc:
                    print(f"[dry] {cap_path}（磁盘卡解析失败：{_exc}）→ {action}")
            else:
                print(f"[dry] {cap_path}（将写入 {payload['total']} 项：ready {payload['ready']} / "
                      f"relay {payload['degraded_relay']} / rule {payload['degraded_rule']} / "
                      f"wiring {payload['pending_wiring']}）→ {action}")
        elif blocked:
            print(f"[skip] {cap_path} 已存在：拒绝覆盖（保住人工 curated 的字段与顺序）。"
                  f"要补齐缺失能力用 --merge；要按内置清单整体重写用 --force（写前自动备份）")
            skipped += 1
        else:
            if existed and force:
                loss = _force_losses(cap_path, payload)
                if (loss["top"] or loss["cap_fields"]) and not accept_field_loss:
                    print(f"[skip] {cap_path}：--force 按内置清单整体重写会丢弃 "
                          f"顶层字段 {loss['top']} 与条目级字段 {loss['cap_fields']}；"
                          f"确认要丢请加 --accept-field-loss（如只想补缺用 --merge）")
                    skipped += 1
                    continue
            try:
                target_payload = (_merge_payload(cap_path, items, seat)
                                  if (existed and merge) else payload)
            except ValueError as e:
                print(f"[skip] {cap_path}：{e}")
                skipped += 1
                continue
            if existed:
                backup = cap_path + ".bak-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                shutil.copy2(cap_path, backup)
                print(f"[bak ] {backup}")
            tmp = cap_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(target_payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, cap_path)
            print(f"[ok] {cap_path}（{target_payload['total']} 项）")
            wrote += 1
        # ② 技能卡（缺才建）
        for name, body in SKILL_CARDS.get(seat, {}).items():
            p = os.path.join(skills_dir, name, "SKILL.md")
            if os.path.isfile(p):
                skipped += 1
                continue
            if dry_run:
                print(f"[dry] 新技能卡 {p}")
            else:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(body)
                print(f"[ok] 技能卡 {name}")
                wrote += 1
        # ③ 工作记忆骨架
        mem_dir = os.path.join(home, "memories")
        if not dry_run:
            os.makedirs(mem_dir, exist_ok=True)
        wm = os.path.join(mem_dir, "WORKING_MEMORY.md")
        if os.path.isfile(wm):
            skipped += 1
        elif dry_run:
            print(f"[dry] {wm}")
        else:
            with open(wm, "w", encoding="utf-8") as f:
                f.write(WORKING_MEMORY[seat])
            print(f"[ok] 工作记忆 {seat}")
            wrote += 1
    print(f"完成：写入 {wrote} / 跳过已有 {skipped}（能力卡默认不覆盖；技能卡与工作记忆缺才建）")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="席位能力底座注入器（tianfeng/zhaoyun/zhuge/data1/acad1/strat1/back1/comm1/intel1/ai1/prod1）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--seat", default=None,
                    help="只注入指定席位（逗号分隔，如 data1）；缺省=全部（兼容旧行为）")
    ap.add_argument("--merge", action="store_true",
                    help="能力卡已存在时只补入内置清单里缺失的能力，保留原有条目/顺序/未知字段")
    ap.add_argument("--force", action="store_true",
                    help="能力卡已存在时按内置清单整体重写（写前自动备份 .bak-<ts>）")
    ap.add_argument("--accept-field-loss", action="store_true",
                    help="配合 --force：确认接受丢弃内置清单不认识的顶层/条目级字段（如 domains/tier）")
    ap.add_argument("--refresh-runtime", action="store_true",
                    help="只按真实运行态刷新已在盘能力卡的状态/证据/generated_at（不重写文案、不建卡）")
    args = ap.parse_args(argv)
    if not args.dry_run and not args.apply:
        ap.print_help()
        return 2
    if args.merge and args.force:
        ap.error("--merge 与 --force 互斥：合并只补缺，force 整体重写")
    seats = [s.strip() for s in str(args.seat).split(",")] if args.seat else None
    if args.refresh_runtime:
        if args.merge or args.force:
            ap.error("--refresh-runtime 与 --merge/--force 互斥：前者只刷新状态，后者重写清单")
        return refresh_runtime(seats, dry_run=not args.apply)
    return inject(args.dry_run, seats, force=args.force, merge=args.merge,
                  accept_field_loss=args.accept_field_loss)


if __name__ == "__main__":
    raise SystemExit(main())
