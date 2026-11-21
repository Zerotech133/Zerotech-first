---
name: t-approval-terminal
description: "做T信号/方案→人工审批执行终端（赵云独有）：T-Engine 出信号，终端两条落地——①审批卡片（iPhone 端批准/拒绝，L1 零审批/L2 超时执行/L3 超时取消）；②做T方案（完成回撤或持仓异动时先出分析报告+方案推飞书，人填动态参数——做T仓位占比、止盈后回补比例（50%/30% 任填）、回补条件与窗口、止盈止损——再确认；确认后超窗未回补出二次提醒）"
license: internal
compatibility: Windows, Python 3.12, local-only, no-network-verify
metadata:
  owner: "ZHAOYUN"
  version: "1.0.0"
  risk: "read-only"
  legacy_capability: "t-approval-terminal"
  verify: "scripts/verify.py"
allowed-tools: [read-file, run-python]
---

# t-approval-terminal

## 是什么
做T信号/方案→人工审批执行终端（赵云独有）：T-Engine 出信号，终端两条落地——①审批卡片（iPhone 端批准/拒绝，L1 零审批/L2 超时执行/L3 超时取消）；②做T方案（完成回撤或持仓异动时先出分析报告+方案推飞书，人填动态参数——做T仓位占比、止盈后回补比例（50%/30% 任填）、回补条件与窗口、止盈止损——再确认；确认后超窗未回补出二次提醒）

## 怎么跑
```
python agent_platform/skills/t-approval-terminal/scripts/exclusive_check.py（只读核验独占性+焊点三件套）；真实系统在兄弟仓 C:\项目\terminal（Gateway）：卡片 POST /api/v1/cards、/cards/{id}/decision、/cards/{id}/receipt；做T方案 POST /api/v1/proposals、/proposals/{id}/params、/proposals/{id}/decision、GET /p?k=&id=（人工参数页，默认关闭需 TERMINAL_ENABLE_P_PAGE=1）；飞书通道 gateway/notify.py（lark-cli im +messages-send 或 webhook）；焊点回归 integration/test_seam.py
```

## 边界
只做通道与审批，不做下单；动态参数由人填、系统只做校验与换算（整手向下取整），refill_ratio ≤ t_ratio；回补超窗只出提醒（确认减仓 / 继续等回补），不自动动作；真机 iPhone 端未接（CLI 模拟器），降级链仅纯逻辑；赵云只核验契约与证据，不代签、不代替老田批准资金动作

## 验证
```
python agent_platform/skills/t-approval-terminal/scripts/verify.py
```

## 备注
赵云独有技能：做T 审批卡片→iPhone 端批准/拒绝→执行回执全链路；真实系统在 ../terminal（Gateway）+ ../integration（焊点测试），本仓只登记能力与边界

