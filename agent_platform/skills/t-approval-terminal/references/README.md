# t-approval-terminal 参考材料

- 能力卡源：`~/.hermes/profiles/zhaoyun/skills/CAPABILITIES.json`
- 状态：ready
- 边界：只做通道与审批，不做下单；动态参数由人填、系统只做校验与换算（整手向下取整），refill_ratio ≤ t_ratio；回补超窗只出提醒（确认减仓 / 继续等回补），不自动动作；真机 iPhone 端未接（CLI 模拟器），降级链仅纯逻辑；赵云只核验契约与证据，不代签、不代替老田批准资金动作
