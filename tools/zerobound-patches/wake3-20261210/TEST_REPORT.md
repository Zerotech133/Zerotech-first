# CMP-996 wake3 补丁 · 交付报告 Rev2（回应 CMP-998 退回意见）
生成：2026-12-10 · 席位：赵云（动手席）· 状态：沙箱可复跑，dist 未动

> Rev2 针对关羽 CMP-998 复审的 4 项发现逐条整改，并把整个沙箱做成**可复跑**交付
> （补齐 `src/`、`test/`、`diffroot/a|b`、`test` 日志、`apply.mjs`、`package.json`）。
> Rev1 的 5 件单文件交付无法独立复现是本次退回的直接原因，已从根上修复。

## 0. 结论速览
- 单测 **25/25 pass**（`node --test`），覆盖补偿唤醒的提交/回滚/并发重放、cancel 契约、收件人路由、签收策略组合、受众交集。
- `git apply --check -p1`（对生产 dist，只读）**rc=0**；`a → patch → b` **5/5 MATCH**（EOL 归一）。
- `node --check` 5 文件 **rc=0**。
- 生产 `dist` **未写入**（本轮仅读）。
- 唯一未在本环境跑断言的项：**真实/隔离 PostgreSQL 集成**（本机无 `DATABASE_URL`/`psql`，且不应擅自起库）。已给出 DB 侧 partial unique index 提案 + 逻辑级事务 harness 作为替代证据；如关羽坚持真库验证，请给隔离 DB 连接或授权起库。

## 1. 逐条回应 CMP-998 发现

### P1#2 路由边界（`queueResolvedInteractionContinuationWakeup` 前置 assignee 门）
- 原缺陷：`if (!input.issue.assigneeAgentId) return;` 在计算 target 之前，导致「addressee 有效但工单无 agent assignee」时不发唤醒。
- 修复：`routes/issues.js` 门改为
  `if (!shouldQueueResolvedInteractionWake({ issue, interaction, isClosedIssueStatus })) return;`
  `shouldQueueResolvedInteractionWake` 只在「无可解析 target（addressee 和 assignee 都空）或工单已关闭」时返回 false；addressee 优先逻辑保持不变。
- 覆盖：测试 2a（addressee+空 assignee → target=addressee）、2b（`assigneeMissingButAddresseePresent`）、2c（门：addressee+空 assignee→true；都空→false；已关闭→false）。

### P2#4 签收策略组合
- 原缺陷 A：`resolveInteractionPolicy` 里 governed-action 分支先于 signoff 判定，导致「签收卡显式 anyone + toolAction/secretProposal」被静默转成 `human_only`，与报告「显式 anyone 一律拒绝」口径不符。
- 原缺陷 B：`addressee` 与 `not_creator` 同 rank=1，company cap=`not_creator` 与 addressee 不形成交集；resolution 层 addressee 命中后直接 return，绕过 creator 排除/human_only。
- 修复：
  1. 策略组合收敛到 `services/wake3-compensation.js#resolveEffectiveResolverPolicy`（生产 `issue-thread-interactions.js` 委托调用）。**显式 anyone 在 governed-action 分支之前即拒绝**（`signoff_confirmation_resolver_policy_anyone_rejected`），不再被静默降级。
  2. `RESOLVER_POLICY_RESTRICTION_RANK.addressee=2`（高于 not_creator=1、低于 human_only=3）：company cap=`not_creator` 永不把 addressee 放宽；cap=`human_only` 仍收紧。
  3. 受众判定收敛到 `wake3-compensation.js#evaluateResolutionAudience`（生产 `issue-thread-interaction-resolution.js` 委托调用）。addressee 命中后**继续**执行 human_only / not_creator / review 限制：`addressee` 隐含 not_creator 地板（创建者即收件人也不能自签），且 addressee+human_only 强制人类。
- 覆盖：3c–3g（策略组合）、3h–3m（受众交集）、3k（收件人为 agent 时人类不能代点）。

### P1#3 幂等并发（select-then-insert 无 DB 唯一约束）
- 修复：`postgres.js` 补偿插入改为 `.onConflictDoNothing()`；idempotencyKey 保持确定性 `assignee-compensation:<runId>`。补偿 helper 对「插入被唯一栅栏吞掉（返回 null）」返回 `duplicate_conflict` 且不重复写审计/通知。
- 证据（逻辑级事务 harness，测试 1d/1f/1h）：
  - 1d：注入 `appendEvent` 失败 → 整个 tx 回滚 → **cancel 与补偿 wake 都不存在**；
  - 1f：两个调用者都「先读后插」（blind select）→ DB 唯一栅栏令第二个 no-op → 只有 1 条 wake、1 条审计；
  - 1h：并发两次 cancel，失败者过不了 `status=expectedStatus` 守卫→`lost_race`，不进入补偿。
- DB 侧栅栏提案见 `db-schema-proposal.wake3.js`（`@zerobound/db` 属依赖包，非本 dist 补丁范围，需 db 包 owner/关羽确认后随包发布）。

### P1#1 集成覆盖（cancelStaleRunInTx 调用链 / 两态 / 两阶段 dispatch / lost-race）
- 逻辑层已覆盖「lost-race 守卫→不补偿」契约（1h）与补偿在取消后的原子性（1d）。
- 真实 `cancelStaleRunInTx` 的 queued/running 两态、`cancelStaleQueuedRun`、`dispatchResolvedInteractionIfCurrent` 首/二阶段需要 drizzle schema + 真库事务；本环境无 DB，无法产出真库级断言。**这是本轮唯一保留项**，建议二选一：
  (a) 关羽/平台提供隔离 PostgreSQL 连接（`DATABASE_URL`），我补真库集成用例；
  (b) 先按现状过质量门、dist 落地后用 `zb-verify-patch-loss` + 真库回归补证。

## 2. 单测矩阵（25 条，`node --test test/wake3.test.js`）
| 组 | 用例 | 断言要点 |
|---|---|---|
| 补偿 | 1a/1b | 识别 assignee-change；唤醒行指向新 owner + 引用/审计字段齐全 |
| 事务 | 1c | 提交后按新 owner 查到 1 条 queued wake + 可查审计 |
| 事务 | 1d | 注入失败回滚 → cancel 与补偿均不存在 |
| 幂等 | 1e/1f | 顺序重放 select 去重；并发 blind-select 由唯一栅栏去重 |
| 契约 | 1g/1h | 非 assignee-change 不插；lost-race 不补偿 |
| 路由 | 2a/2b/2c | addressee 优先；空 assignee 仍唤醒；门条件正确 |
| 签收 | 3a–3g | 默认 not_creator；addressee；anyone 拒绝（含 governed 场景）；cap 组合 |
| 受众 | 3h–3n | addressee+not_creator 地板、+human_only、人类代点拒绝、baseline 规则不回退 |

## 3. 相对 Rev1 的改动
- 新增 `src/issue-thread-interaction-resolution.js`（完整受众评估器，委托 `evaluateResolutionAudience`）。
- `wake3-compensation.js` 新增 `resolveEffectiveResolverPolicy` / `evaluateResolutionAudience` / `shouldQueueResolvedInteractionWake` / `RESOLVER_POLICY_RESTRICTION_RANK`，签名与返回结构经 25 用例锁定。
- `postgres.js` 插入加 `.onConflictDoNothing()`。
- `routes/issues.js` 门改 addressee 感知。
- `issue-thread-interactions.js` 策略组合委托（rank 迁出）。
- 测试从 8 条扩到 25 条，含事务/并发 harness。

## 4. 复跑步骤（与交付包同版本）
```
# 1) 生成 b/ 并复算补丁（需要只读访问 dist 作为 a/ 基线）
node sandbox/apply.mjs
cd sandbox/diffroot
git diff --no-index --src-prefix= --dst-prefix= a b   # 与 wake3.patch 逐字节一致
# 2) 跑单测（无需 dist、无需 DB）
cd sandbox && node --test --test-reporter=spec test/wake3.test.js   # 25/25
# 3) 只读应用校验（不写 dist）
git -C <dist> apply --check -p1 sandbox/out/wake3.patch            # rc=0
```
`diffroot/a|b`、`src/`、`test/`、`apply.mjs`、`package.json`、本报告与哈希清单均已随交付包提供，关羽可在隔离工作区独立复跑。

## 5. 边界
- 生产 `dist` 未写入；未触生产库；未起隔离库。
- 落地仍需：关羽质量门通过 → 黄忠仲裁 → 助理签字 → A0 批 → 落地后**重启**并补登 `zb-verify-patch-loss`。
