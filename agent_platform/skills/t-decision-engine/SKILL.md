---
name: t-decision-engine
description: "做T决策引擎（赵云独有）：缠论 3买选股 + 1卖减仓 + 两套止盈（做T +2.5/4/6% vs 波段 前高/近20日等长/前高×1.15）+ 三日观察台账；四频数据（日线/30F/5F/1min，1min 269 天 48 只）驱动，盘前 08:50 出计划、盘中 10:30/11:30/14:30 三次快照、盘后 15:50 验证并记台账"
license: internal
compatibility: Windows, Python 3.12, local-only, no-network-verify
metadata:
  owner: "ZHAOYUN"
  version: "1.0.0"
  risk: "read-only"
  legacy_capability: "t-decision-engine"
  verify: "scripts/verify.py"
allowed-tools: [read-file, run-python]
---

# t-decision-engine

## 是什么
做T决策引擎（赵云独有）：缠论 3买选股 + 1卖减仓 + 两套止盈（做T +2.5/4/6% vs 波段 前高/近20日等长/前高×1.15）+ 三日观察台账；四频数据（日线/30F/5F/1min，1min 269 天 48 只）驱动，盘前 08:50 出计划、盘中 10:30/11:30/14:30 三次快照、盘后 15:50 验证并记台账

## 怎么跑
```
python agent_platform/skills/t-decision-engine/scripts/verify.py（只读核验：数据新鲜度 + 台账天数 + 工具链完整 + pytest 基线）；真实系统在兄弟仓 C:\项目\t-engine（决策/数据/回测，pytest 527 例（2026-11-21 主树 --collect-only 实测，24 个测试文件））+ C:\项目\t-console（管理台 :18100）+ C:\项目\deliverables\trade-terminal-v1（高保真单页 index/tab2~4.html）
```

## 边界
只出信号不下单；实证仅 3 个交易日（2026-11-18~11-20）：3买 10 样本 +1.83%、1卖 22 样本 -3.48%；日内做T 五轮验证全负（均价线回归/顺势、MACD 顶背离 日线/日内、做T止盈+2.5%）已标注作废；A股不能做空，1卖只能做减仓提示（减 1/3 不清仓）；参数孤岛（均价线高抛 dev=2.5% 唯一正值、相邻档为负）不纳入自动信号

## 验证
```
python agent_platform/skills/t-decision-engine/scripts/verify.py
```

## 备注
未登记 verify 规格，默认存在性检查

