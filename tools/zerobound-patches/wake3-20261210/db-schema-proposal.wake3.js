// CMP-996 wake3 · DB 侧幂等栅栏提案（属 @zerobound/db 依赖包，非本 dist 补丁范围）
//
// 目标：为补偿唤醒前缀 `assignee-compensation:%` 增加 partial unique index，
// 让并发重放在数据库层直接去重（配合 postgres.js 的 onConflictDoNothing）。
// 该文件为提案片段，供 db 包 owner / 关羽确认后并入
// node_modules/@zerobound/db/dist/schema/agent_wakeup_requests.js 的表定义；
// 不直接改已安装依赖，也不在本轮 dist 补丁内落地。
//
// 现有同族前缀栅栏（参考 task_retry / review_path_recovery / connection_intent）：
//   uniqueIndex(...).on(companyId, idempotencyKey).where(idempotencyKey LIKE '<prefix>:%' AND status NOT IN (...))
//
// 建议新增（追加到 pgTable 的 (table) => ({ ... }) 返回对象内）：

/*
    assigneeCompensationIdempotencyUq: uniqueIndex("agent_wakeup_requests_assignee_compensation_idempotency_uq")
        .on(table.companyId, table.idempotencyKey)
        .where(sql `${table.idempotencyKey} LIKE 'assignee-compensation:%' AND ${table.status} NOT IN ('skipped', 'failed', 'cancelled')`),
*/

// 说明：
// - 条件排除 skipped/failed/cancelled，与 question-response / connection-intent 同口径，
//   使被 skip 的旧收据不阻塞同一 run 的合法重排。
// - 索引值 (company_id, idempotency_key) 与 app 侧 select 条件一致；
//   app 侧 onConflictDoNothing 依赖此唯一约束生效。
// - 落地须 db 包迁移 + 应用侧同步发布；单独改 dist 无法创建该索引。
