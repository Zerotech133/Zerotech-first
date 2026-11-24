---
name: t-sanchao
description: "长坂阵·独立手法（赵云独有）：平时5成/极端日7成，盘中跌超3%在最低价加仓，收盘仓位超目标就减回，三条底线保护（3.10停加/2.90减3成/2.70清1成）；附完整复现页（K线+三角标注买卖点）与多策略框架，任意策略×任意标的×任意区间都能复现"
license: internal
compatibility: Windows, Python 3.12, local-only, no-network-verify
metadata:
  owner: "ZHAOYUN"
  version: "1.0.0"
  risk: "read-only"
  legacy_capability: "t-sanchao"
  verify: "scripts/verify.py"
allowed-tools: [read-file, run-python]
---

# t-sanchao

## 是什么
长坂阵·独立手法（赵云独有）：平时5成/极端日7成，盘中跌超3%在最低价加仓，收盘仓位超目标就减回，三条底线保护（3.10停加/2.90减3成/2.70清1成）；附完整复现页（K线+三角标注买卖点）与多策略框架，任意策略×任意标的×任意区间都能复现

## 怎么跑
```
python agent_platform/skills/t-sanchao/scripts/verify.py；系统在 C:\项目\terminal（gateway/watch/strategies/ 策略注册表 + gateway/watch/sanchao_page.py 复现页）；页面 http://127.0.0.1:18099/sanchao?k=<TERMINAL_TOKEN>；API /api/v1/strategies（列策略）、/api/v1/book（列账本）、/api/v1/replay?strategy=&symbol=&from=&to=（复现）
```

## 边界
只出信号不自动下单；回测基于 600337 单票 22 个交易日（10-23→11-23），期末 193,154 元、+43,154（+28.8%），对接连不动 +22,468，但这是「按规则完美执行」的上界，真实执行有滑点折扣；换票需重新验证（同一套参数在震荡票上可能不成立）；三条底线（3.10/2.90/2.70）是按 600337 的历史支撑位定的，换标的必须重设

## 验证
```
python agent_platform/skills/t-sanchao/scripts/verify.py
```

## 备注
长坂阵·独立手法（赵云独有，2026-11-24 12:26 随 terminal 72f585e 策略框架登记）：靠仓位管理压成本 + 大跌抄底，不赚日内差价。实体：terminal/gateway/watch/{sanchao.py, sanchao_page.py, strategies/sanchao.py}；复现页 /sanchao?k=<TOKEN>。status=paper 的原因：回测只有 600337 单票 22 个交易日（10-23→11-23）的『按规则完美执行』上界，真实成交有滑点折扣；三条底线（3.10/2.90/2.70）按该票历史支撑位定，换标的必须重设。已知文案滞后：卡片写『跌超 3% 加仓』，代码 2026-11-25 968a95b 已改为 2%（verify.py 会以 warn 提示，卡片更新另立账）。

