# 每日任务健康监控（20261115）

- 生成：2026-11-15T18:10:01+08:00；dry_run=False；总任务 7，健康 2，告警 5

| 任务 | 状态 | Last Result | 日志时间 | 日志 rc | 日志 age(h) | 产出 | 产出 age(h) |
|---|---|---|---|---|---|---|---|
| ZeroBound_DailyKB（每日知识库）| 🔴 告警 | 0 | 2026-11-14T08:35:02+08:00 | 0 | 33.58 | portal\static\kb_learning_digest.json | 9.58 |
| ZeroBound_DailyScreening（每日筛选）| ✅ | 0 | 2026-11-14T20:50:03+08:00 | 0 | 21.33 | research\reports\daily_screening_20261113.json | 21.32 |
| ZeroBound_DailyPush（每日飞书推送）| ✅ | 0 | 2026-11-14T17:45:02+08:00 | 0 | 24.42 | research\reports\kb_daily_push_send_20261115.json | 0.42 |
| ZeroBound_LearningIntake（学习-入库）| 🔴 告警 | 0 | 2026-11-15T18:03:15+08:00 | 0 | 0.11 | research\reports\learning_gate_20261115_intake.json | 0.11 |
| ZeroBound_LearningPipeline（学习-流水线）| 🔴 告警 | 0 | — | None | None | research\reports\learning_gate_20261115_intake.json | 0.11 |
| ZeroBound_LearningGovernance（学习-治理）| 🔴 告警 | 0 | 2026-11-15T02:00:02+08:00 | 0 | 16.17 | research\reports\learning_gate_20261115_intake.json | 0.11 |
| ZeroBound_LearningStandardize（学习-标准化）| 🔴 告警 | 0 | 2026-11-09T10:00:01+08:00 | 0 | 152.17 | research\reports\learning_gate_20261115_intake.json | 0.11 |

## 告警

### ZeroBound_DailyKB（每日知识库）
- 日志过期 33.58h

### ZeroBound_LearningIntake（学习-入库）
- gate 产出过期 152.17h（>36h）

### ZeroBound_LearningPipeline（学习-流水线）
- 产出过期 53.92h：portal\static\learning_projects_dashboard.json
- gate 产出过期 152.17h（>36h）

### ZeroBound_LearningGovernance（学习-治理）
- gate 产出过期 152.17h（>36h）

### ZeroBound_LearningStandardize（学习-标准化）
- 日志过期 152.17h
- gate 产出过期 152.17h（>36h）

### 告警文本

```
【零界·每日任务健康告警】

⚠️ ZeroBound_DailyKB（每日知识库）
  Last Result: 0
  最后日志: 2026-11-14T08:35:02+08:00
  日志行: 2026-11-14 08:35:02 daily_kb rc=0
  - 日志过期 33.58h

⚠️ ZeroBound_LearningIntake（学习-入库）
  Last Result: 0
  最后日志: 2026-11-15T18:03:15+08:00
  日志行: 2026-11-15 18:03:15 learning_intake_task.ps1 rc_pipeline=0 rc_gate=0
  rc: {'rc_pipeline': 0, 'rc_gate': 0}
  gate: ok=True age=152.17h
  - gate 产出过期 152.17h（>36h）

⚠️ ZeroBound_LearningPipeline（学习-流水线）
  Last Result: 0
  gate: ok=True age=152.17h
  - 产出过期 53.92h：portal\static\learning_projects_dashboard.json
  - gate 产出过期 152.17h（>36h）

⚠️ ZeroBound_LearningGovernance（学习-治理）
  Last Result: 0
  最后日志: 2026-11-15T02:00:02+08:00
  日志行: 2026-11-15 02:00:02 learning_governance_task.ps1 rc_pipeline=0 rc_gate=0
  rc: {'rc_pipeline': 0, 'rc_gate': 0}
  gate: ok=True age=152.17h
  - gate 产出过期 152.17h（>36h）

⚠️ ZeroBound_LearningStandardize（学习-标准化）
  Last Result: 0
  最后日志: 2026-11-09T10:00:01+08:00
  日志行: 2026-11-09 10:00:01 learning_standardize_task.ps1 rc_pipeline=0 rc_gate=0
  rc: {'rc_pipeline': 0, 'rc_gate': 0}
  gate: ok=True age=152.17h
  - 日志过期 152.17h
  - gate 产出过期 152.17h（>36h）

请检查 C:\Temp\zero_daily_*.log 并重跑对应任务；本消息为自动告警。
```

## MCP 协议门

- 状态：合规；PASS 2 / FAIL 0 / SKIP 0；rc=0
- 判据：MCP 握手第二步 `notifications/initialized` 无 id，服务端**不得回包**；回了 `{"id": null, ...}` 严格客户端即判违规中止连接。
- 范围：各 profile `config.yaml` 的 stdio 服务端；**SKIP 是「不可测」，不等于合格**。


## 口径

- 计划任务：`schtasks /query /tn <name> /v /fo LIST` 解析 Last Run Time/Last Result；
- 日志：`C:\Temp\zero_daily_*.log` 最新 `YYYY-MM-DD HH:mm:ss <task> rc=N` 行；
- 新鲜度：产出文件 mtime 超过 `stale_hours`（默认 30h）即过期；
- 默认 dry-run 不发送；`--send` 才调用 news_collector/send_feishu 发送文本告警。
