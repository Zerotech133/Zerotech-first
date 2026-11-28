# 留痕：CMP-4 优化池收口 —— 黄忠 verify 归档兜底 + KgDailySync 治本复核 v1

> 席位：田丰 · 2026-11-28 20:11 · 来源：CMP-4 会话老板指令「下一步」（20:04）。
> 性质：③优化池处置留痕（A/B 档动作），含两项「已完成」复核证据与一项 PS5.1 实证记录。

## 一 huangzhong verify.py 归档兜底（本轮修复）

- 症状（CMP-44 ③B 遗留）：verify 8/10，`charter` / `skills_doc` 两项 fail —— 两文档 2026-11-10 已被 S4 归档迁入 `docs/plans/_archive_20261110\`，verify.py 仍按 `docs/plans` 旧路径找。
- 修复：`agent_platform/skills/huangzhong/scripts/verify.py` 的 `_find()` 增加归档兜底 —— candidates 未命中时在 `(repo/docs/plans)` 树内 rglob 按文件名找回（+4 行，其余逻辑未动）。
- 复跑：`ok=True, failed=[]`，charter/skills_doc 均 ok（输出快照 `C:\Temp\hz_verify_after.json`）。

## 二 KgDailySync 0x41306 治本复核：已在位，非悬案

- 代码证据：`quant_backtest/pull_global_idx.py` L73-108「2026-11-27 修」——① `ts_call` 显式 `retry=1 timeout=15`（默认 `retry=4, timeout=60`，签名见 `tushare_sync.py` L65）；② 外层重试 3→2；③ 连续 2 个年窗失败熔断放弃该指数。单指数最坏耗时降到分钟级，不再可能烧 83 分钟。
- 产线证据：11-28 06:36:26 pull_global_idx 15 秒 exit=0（缺陷单 §二 已录）。
- 结论：缺陷单建议#1 的第二选项（治本）已落地，与提额（PT2H30M）构成双保险。此前会话把它列为「可选优化池待办」系信息滞后，本轮更正。

## 三 kg_brief 飞书推送重试：产线已完成

- 提交 `ed0ce7e70`「fix(kg_brief): 飞书推送加 3 次重试 —— 挡住 DNS 列表里死服务器引起的瞬时失败」（`kg_brief.py` +57/-20）。缺陷单建议#2 的可选加固已被覆盖。

## 四 PS5.1 实证记录（给未来编排器改造者的路标）

- 实验（临时区脚本 pstest2.ps1，2026-11-28 20:05 前后）：`Start-Process -PassThru` **不带 `-Wait`** 时，子进程退出后 `$p.ExitCode` 恒为空 —— `WaitForExit(ms)` 返回 true 后无效，补无参 `WaitForExit()` 收尾仍无效（三例 rc 均 `[]`）。
- 超时杀路径本身可靠：60s 挂起进程在 1.5s 预算耗尽后 `Kill()` 成功。
- 工程结论：`start_kg_sync.ps1` 若未来要加循环级单步超时，不能简单把 `-Wait` 换成 `WaitForExit(ms)`；需换 `[System.Diagnostics.Process]::Start` 或 cmd rc-file 桥并重新实证。本轮不做——治本已在 py 层落地（§二），编排器改动风险不成比例。

## 五 剩余观察点与边界

- 观察点：11-29 06:20 KgDailySync 新限值首跑（Last Result + `C:\Temp\kg_sync_task.log`，task-exit-audit 当日汇总覆盖）。
- 边界：未碰裁决链路/冻结区；未做 C1~C7 类动作；`_vault`/`.env`/`*key*` 未触碰；本次提交只含 `verify.py` 与本留痕文件两个文件。
