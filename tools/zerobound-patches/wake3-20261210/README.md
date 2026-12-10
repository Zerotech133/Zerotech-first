# wake3 rev2 补丁资产（2026-12-10 治本入库）

## 背景与目的

wake3 rev2 五文件补丁（补偿唤醒 + 按收件人路由 + 审计留痕，CMP-996）于 2026-12-10 19:07:07
以 dist 直落方式部署到生产：

```
C:\Users\t\AppData\Local\Programs\ZeroBound\resources\app-runtime\server\dist\
  modules/run-dispatch/adapters/postgres.js
  routes/issues.js
  services/issue-thread-interaction-resolution.js
  services/issue-thread-interactions.js
  services/wake3-compensation.js
```

该落点为 `@zerobound/server` 的 **tsc 编译产物**（TS 源仓 zerobound/zerobound monorepo
本机不可达：github.com/zerobound/zerobound 无响应、Zerotech133/zerobound not found，
源仓实际位置待 A0 提供）。**dist 补丁升级/重装会被覆盖**——本目录即补丁原件资产库，
保证补丁永不丢失、可一键重放。

## 内容清单

| 文件 | 说明 |
|---|---|
| `wake3.patch` | rev2 正式补丁（diffroot a→b 生成） |
| `apply.mjs` | 落地器（原字节不动） |
| `diffroot/a/` | 4 文件补丁前原版（postgres.js 未改，故 a 树只有 4 文件） |
| `diffroot/b/` | 5 文件补丁后目标版（重放兜底＝整文件覆盖） |
| `db-schema-proposal.wake3.js` | 迁移 0383 的 schema 提案源 |
| `TEST_REPORT.md` / `sandbox-evidence.txt` | 沙箱证据（G 事务回滚注入 + H lost-race 回调抑制 4/4 PASS） |
| `verify/zb-verify-wake3-landed-20261210.js` | 存续核验哨兵（BOM/CR 归一化口径） |
| `verify/zb-wake3-land-20261210.js` | 落地执行器副本 |

## 重放步骤（dist 被覆盖时）

1. 跑 `verify/zb-verify-wake3-landed-20261210.js` 确认 LOST/OVERRIDDEN 项；
2. 用 `diffroot/b/` 对应文件**整文件覆盖**生产 dist 五文件（比 patch 重放更稳，不受上下文漂移影响）；
3. 重跑哨兵至全部 `OK-PATCH-IN`（比对走归一化口径：去 CR + 去 BOM）；
4. 重启 server-worker 生效；
5. 迁移 0383（`agent_wakeup_requests_assignee_compensation_idempotency_uq`）已在生产 54329 生效，重放不需重跑；drizzle 迁移器止于 idx=382 不重跑 0383，勿手工干预。

## 内容级哨兵锚点

- postgres.js：`compensationWakeReason`、`assignee-compensation` 键前缀
- issues.js：`addresseeAgentId` 路由

## 源仓级治本（待办，blocker）

最终治本需把补丁语义回写 TS 源码（`server/src/routes/issues.ts` 等）并 commit 进
zerobound/zerobound monorepo——**源仓位置待 A0（老田）提供**（疑似在公司服务器）。
提供后由席位执行：diffroot b 树语义 → TS 源码逐锚点回写 → tsc build 对齐 dist → commit。
