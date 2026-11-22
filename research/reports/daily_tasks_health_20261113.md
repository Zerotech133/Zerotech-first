# 每日任务健康监控（20261113）

- 生成：2026-11-13T18:10:04+08:00；dry_run=False；总任务 7，健康 2，告警 5

| 任务 | 状态 | Last Result | 日志时间 | 日志 rc | 日志 age(h) | 产出 | 产出 age(h) |
|---|---|---|---|---|---|---|---|
| ZeroBound_DailyKB（每日知识库）| ✅ | 0 | 2026-11-13T08:35:01+08:00 | 0 | 9.58 | portal\static\kb_learning_digest.json | 9.58 |
| ZeroBound_DailyScreening（每日筛选）| 🔴 告警 | 2 | 2026-11-11T20:50:02+08:00 | 0 | 45.33 | research\reports\daily_screening_20261111.json | 25.47 |
| ZeroBound_DailyPush（每日飞书推送）| ✅ | 0 | 2026-11-13T17:45:05+08:00 | 0 | 0.42 | research\reports\kb_daily_push_send_20261113.json | 0.42 |
| ZeroBound_LearningIntake（学习-入库）| 🔴 告警 | 0 | 2026-11-13T18:03:18+08:00 | 0 | 0.11 | research\reports\learning_gate_20261113_intake.json | 0.11 |
| ZeroBound_LearningPipeline（学习-流水线）| 🔴 告警 | 0 | — | None | None | research\reports\learning_gate_20261113_intake.json | 0.11 |
| ZeroBound_LearningGovernance（学习-治理）| 🔴 告警 | 0 | 2026-11-13T02:00:03+08:00 | 0 | 16.17 | research\reports\learning_gate_20261113_intake.json | 0.11 |
| ZeroBound_LearningStandardize（学习-标准化）| 🔴 告警 | 0 | 2026-11-09T10:00:01+08:00 | 0 | 104.17 | research\reports\learning_gate_20261113_intake.json | 0.11 |

## 告警

### ZeroBound_DailyScreening（每日筛选）
- Last Result=2
- 日志过期 45.33h

### ZeroBound_LearningIntake（学习-入库）
- gate 产出过期 104.17h（>36h）

### ZeroBound_LearningPipeline（学习-流水线）
- gate 产出过期 104.17h（>36h）

### ZeroBound_LearningGovernance（学习-治理）
- gate 产出过期 104.17h（>36h）

### ZeroBound_LearningStandardize（学习-标准化）
- 日志过期 104.17h
- gate 产出过期 104.17h（>36h）

### 告警文本

```
【零界·每日任务健康告警】

⚠️ ZeroBound_DailyScreening（每日筛选）
  Last Result: 2
  最后日志: 2026-11-11T20:50:02+08:00
  日志行: 2026-11-11 20:50:02 daily_screening rc=0
  - Last Result=2
  - 日志过期 45.33h

⚠️ ZeroBound_LearningIntake（学习-入库）
  Last Result: 0
  最后日志: 2026-11-13T18:03:18+08:00
  日志行: 2026-11-13 18:03:18 learning_intake_task.ps1 rc_pipeline=0 rc_gate=0
  rc: {'rc_pipeline': 0, 'rc_gate': 0}
  gate: ok=True age=104.17h
  - gate 产出过期 104.17h（>36h）

⚠️ ZeroBound_LearningPipeline（学习-流水线）
  Last Result: 0
  gate: ok=True age=104.17h
  - gate 产出过期 104.17h（>36h）

⚠️ ZeroBound_LearningGovernance（学习-治理）
  Last Result: 0
  最后日志: 2026-11-13T02:00:03+08:00
  日志行: 2026-11-13 02:00:03 learning_governance_task.ps1 rc_pipeline=0 rc_gate=0
  rc: {'rc_pipeline': 0, 'rc_gate': 0}
  gate: ok=True age=104.17h
  - gate 产出过期 104.17h（>36h）

⚠️ ZeroBound_LearningStandardize（学习-标准化）
  Last Result: 0
  最后日志: 2026-11-09T10:00:01+08:00
  日志行: 2026-11-09 10:00:01 learning_standardize_task.ps1 rc_pipeline=0 rc_gate=0
  rc: {'rc_pipeline': 0, 'rc_gate': 0}
  gate: ok=True age=104.17h
  - 日志过期 104.17h
  - gate 产出过期 104.17h（>36h）

请检查 C:\Temp\zero_daily_*.log 并重跑对应任务；本消息为自动告警。
```

## 口径

- 计划任务：`schtasks /query /tn <name> /v /fo LIST` 解析 Last Run Time/Last Result；
- 日志：`C:\Temp\zero_daily_*.log` 最新 `YYYY-MM-DD HH:mm:ss <task> rc=N` 行；
- 新鲜度：产出文件 mtime 超过 `stale_hours`（默认 30h）即过期；
- 默认 dry-run 不发送；`--send` 才调用 news_collector/send_feishu 发送文本告警。
