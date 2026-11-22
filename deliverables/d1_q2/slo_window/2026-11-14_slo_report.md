# D1 P0-02 SLO 7d 窗口报告

- 窗口：2026-11-07T00:00:00+08:00 → 2026-11-14T00:00:00+08:00
- 生成：2026-11-14T00:05:00+08:00
- 判定：**NO_GO**
- 覆盖：7/10

| interface | class | samples | p50 | p95 | p99 | error | avail | verdict |
|---|---|---:|---:|---:|---:|---:|---:|---|
| d1.research.get | read_heavy | 2004 | 62.6 | 393.9 | 4134.4 | 0.0195 | 0.9805 | FAIL |
| d1.decision.create | write_ledger | - | - | - | - | - | - | NOT_MEASURED |
| d1.decision.list | read_fast | 2004 | 20.7 | 61.0 | 2021.7 | 0.015 | 0.985 | FAIL |
| d1.meeting.get | read_fast | 2004 | 15.9 | 71.7 | 2030.3 | 0.0135 | 0.9865 | FAIL |
| d1.meeting.create | write_gate | - | - | - | - | - | - | NOT_MEASURED |
| d1.handoff.create | write_ledger | - | - | - | - | - | - | NOT_MEASURED |
| d1.handoff.list | read_fast | 2004 | 16.4 | 78.2 | 2020.2 | 0.0135 | 0.9865 | FAIL |
| d1.watch_plans.list | read_fast | 2004 | 16.6 | 113.7 | 2033.0 | 0.0135 | 0.9865 | FAIL |
| training.episode.get | read_fast | 2004 | 15.4 | 88.0 | 2013.1 | 0.0125 | 0.9875 | FAIL |
| war_room.snapshot.get | read_heavy | 2004 | 4552.7 | 5014.3 | 5030.3 | 0.0993 | 0.9007 | FAIL |

## 说明

- threshold breaches: d1.research.get, d1.decision.list, d1.meeting.get, d1.handoff.list, d1.watch_plans.list, training.episode.get, war_room.snapshot.get
- not measured: d1.decision.create, d1.meeting.create, d1.handoff.create

写接口（POST decision/meeting/handoff）未做合成写，需在收窗时用 access log 补测；在此之前 verdict 保守为 NO_GO。
