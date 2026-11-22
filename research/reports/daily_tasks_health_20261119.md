# 每日任务健康监控（20261119）

- 生成：2026-11-19T18:10:02+08:00；dry_run=False；总任务 7，健康 1，告警 6

| 任务 | 状态 | Last Result | 日志时间 | 日志 rc | 日志 age(h) | 产出 | 产出 age(h) |
|---|---|---|---|---|---|---|---|
| ZeroBound_DailyKB（每日知识库）| ✅ | 0 | 2026-11-19T08:35:02+08:00 | 0 | 9.58 | portal\static\kb_learning_digest.json | 9.58 |
| ZeroBound_DailyScreening（每日筛选）| 🔴 告警 | 0 | 2026-11-18T20:50:02+08:00 | None | 21.33 | research\reports\daily_screening_20261113.json | 117.32 |
| ZeroBound_DailyPush（每日飞书推送）| 🔴 告警 | 0 | 2026-11-19T17:45:02+08:00 | None | 0.42 | research\reports\kb_daily_push_send_20261119.json | 0.42 |
| ZeroBound_LearningIntake（学习-入库）| 🔴 告警 | 0 | 2026-11-19T18:03:16+08:00 | 0 | 0.11 | research\reports\learning_gate_20261119_intake.json | 0.11 |
| ZeroBound_LearningPipeline（学习-流水线）| 🔴 告警 | 0 | — | None | None | research\reports\learning_gate_20261119_intake.json | 0.11 |
| ZeroBound_LearningGovernance（学习-治理）| 🔴 告警 | 0 | 2026-11-19T02:00:02+08:00 | 0 | 16.17 | research\reports\learning_gate_20261119_intake.json | 0.11 |
| ZeroBound_LearningStandardize（学习-标准化）| 🔴 告警 | 1 | 2026-11-16T10:00:01+08:00 | 1 | 80.17 | research\reports\learning_gate_20261119_intake.json | 0.11 |

## 告警

### ZeroBound_DailyScreening（每日筛选）
- 日志退出码缺失：2026-11-18 20:50:02 daily_screening SKIPPED rc= (data not fresh; refuse to emit stale report)（最新日志行退出码缺失（rc 后无数字：多为启动器未取到退出码））
- 产出过期 117.32h：research\reports\daily_screening_20261113.json

### ZeroBound_DailyPush（每日飞书推送）
- 日志退出码缺失：2026-11-19 17:45:02 daily_push rc=（最新日志行退出码缺失（rc 后无数字：多为启动器未取到退出码））

### ZeroBound_LearningIntake（学习-入库）
- gate(intake) 未通过：ok=False fail=1

### ZeroBound_LearningPipeline（学习-流水线）
- 产出过期 73.72h：portal\static\learning_projects_dashboard.json
- gate(intake) 未通过：ok=False fail=1

### ZeroBound_LearningStandardize（学习-标准化）
- Last Result=1
- 日志 rc_pipeline=0 rc_gate=1（2026-11-16 10:00:01 learning_standardize_task.ps1 rc_pipeline=0 rc_gate=1）
- 日志 rc=1（2026-11-16 10:00:01 learning_standardize_task.ps1 rc_pipeline=0 rc_gate=1）
- 日志过期 80.17h
- gate(intake) 未通过：ok=False fail=1

### 告警文本

```
【零界·每日任务健康告警】

⚠️ ZeroBound_DailyScreening（每日筛选）
  Last Result: 0
  最后日志: 2026-11-18T20:50:02+08:00
  日志行: 2026-11-18 20:50:02 daily_screening SKIPPED rc= (data not fresh; refuse to emit stale report)
  - 日志退出码缺失：2026-11-18 20:50:02 daily_screening SKIPPED rc= (data not fresh; refuse to emit stale report)（最新日志行退出码缺失（rc 后无数字：多为启动器未取到退出码））
  - 产出过期 117.32h：research\reports\daily_screening_20261113.json

⚠️ ZeroBound_DailyPush（每日飞书推送）
  Last Result: 0
  最后日志: 2026-11-19T17:45:02+08:00
  日志行: 2026-11-19 17:45:02 daily_push rc=
  - 日志退出码缺失：2026-11-19 17:45:02 daily_push rc=（最新日志行退出码缺失（rc 后无数字：多为启动器未取到退出码））

⚠️ ZeroBound_LearningIntake（学习-入库）
  同类 2 项：ZeroBound_LearningIntake / ZeroBound_LearningGovernance
  Last Result: 0
  最后日志: 2026-11-19T18:03:16+08:00
  日志行: 2026-11-19 18:03:16 learning_intake_task.ps1 rc_pipeline=0 rc_gate=0
  rc: {'rc_pipeline': 0, 'rc_gate': 0}
  gate: ok=False age=0.11h
  - gate(intake) 未通过：ok=False fail=1

⚠️ ZeroBound_LearningPipeline（学习-流水线）
  Last Result: 0
  gate: ok=False age=0.11h
  - 产出过期 73.72h：portal\static\learning_projects_dashboard.json
  - gate(intake) 未通过：ok=False fail=1

⚠️ ZeroBound_LearningStandardize（学习-标准化）
  Last Result: 1
  最后日志: 2026-11-16T10:00:01+08:00
  日志行: 2026-11-16 10:00:01 learning_standardize_task.ps1 rc_pipeline=0 rc_gate=1
  rc: {'rc_pipeline': 0, 'rc_gate': 1}
  gate: ok=False age=0.11h
  - Last Result=1
  - 日志 rc_pipeline=0 rc_gate=1（2026-11-16 10:00:01 learning_standardize_task.ps1 rc_pipeline=0 rc_gate=1）
  - 日志 rc=1（2026-11-16 10:00:01 learning_standardize_task.ps1 rc_pipeline=0 rc_gate=1）
  - 日志过期 80.17h
  - gate(intake) 未通过：ok=False fail=1

请检查 C:\Temp\zero_daily_*.log 并重跑对应任务；本消息为自动告警。
```

## MCP 协议门

- 状态：合规；PASS 7 / FAIL 0 / SKIP 0；rc=0
- 判据：MCP 握手第二步 `notifications/initialized` 无 id，服务端**不得回包**；回了 `{"id": null, ...}` 严格客户端即判违规中止连接。
- 范围：各 profile `config.yaml` 的 stdio 服务端；**SKIP 是「不可测」，不等于合格**。


## 口径

- 计划任务：`schtasks /query /tn <name> /v /fo LIST` 解析 Last Run Time/Last Result；
- 日志：`C:\Temp\zero_daily_*.log` 最新 `YYYY-MM-DD HH:mm:ss <task> rc=N` 行；
- 新鲜度：产出文件 mtime 超过 `stale_hours`（默认 30h）即过期；
- 默认 dry-run 不发送；`--send` 才调用 news_collector/send_feishu 发送文本告警。
