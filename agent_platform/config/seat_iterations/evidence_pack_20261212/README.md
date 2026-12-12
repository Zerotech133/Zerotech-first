# L0-1 十二席自证包（2026-12-12）

本目录回答一个问题：**十二席的 IT1 实践载体到底存不存在，它自带的验收命令实跑是什么 rc。**

## 口径（先看这里，再看每席文件）

- 每份 `<SEAT>.md` 固定四行：`载体路径` / `验收命令原文` / `实跑输出` / `应标状态`。
- `passed` = 载体存在 **且** 验收命令实跑 rc=0（技术面证据）。gate 文本里「导师评审 / pass / 口径确认」那一项
  不在本包内，它就是 `SIGN_QUEUE.md` 的签名栏。
- `not_done` = 载体缺失 / 产物缺失 / 命令红。理由写具体缺什么，不写「应该可以」。
- **本包不代签、不改任何 `seat_iterations/*.json`、不改 `tools/seat_iteration.py`。**

## 索引

| 席位 | 中文名 | 导师 | 应标状态 | 一句话 |
|---|---|---|---|---|
| ARCH1 | 曹操 | A0 | passed | 载体存在且验收命令实跑 rc=0（`PLAN_OK elements=2`，两要素均生成 `devtask new` + `tianfe… |
| DD1 | 高柔 | DEV3 | not_done | 无载体、无验收命令、无 rc |
| DEV1 | 马钧 | ARCH1 | not_done | gate 是「评审结论有据 + 0 假绿」 |
| DEV2 | 刘晔 | DEV1 | not_done | gate 是「演练记录 + 成本/延迟可解释」，两项均无产物 |
| DEV3 | 蒋济 | DEV5 | passed | 载体存在且验收命令实跑 rc=0（8 passed），测试覆盖 `test_quant_real_aggregate_only`（只聚合… |
| DEV4 | 杜预 | DEV5 | passed | 载体存在且验收命令实跑 rc=0（8 passed），其中 `test_risk_real_aggregate_only` 断言只读 `… |
| DEV5 | 邓艾 | ARCH1 | passed | 载体存在且验收命令实跑 rc=0（4 passed），其中 `test_three_piece` 断言页面引用 `/static/tok… |
| DEV6 | 胡昭 | DEV1 | passed | 载体存在且验收命令实跑 rc=0（4 passed），`test_cli_write_and_check` 走真实 CLI 写+校验（对… |
| DEV7 | 姜维 | DEV1 | not_done | 验收命令实跑 rc=1：`FAILED tools/test_project_wiki.py::test_generated_wiki_… |
| DEV8 | 郝昭 | DEV5 | passed | 载体存在且验收命令实跑 rc=0（23 passed / 1 skipped），两态证据齐：有真源态由 `test_api_real_o… |
| DOC1 | 陈寿 | DEV5 | passed | 载体存在且验收命令实跑 rc=0：索引 4,987 行 / 693,259 字节，五节「无差异」（392 / 276 / 350 / 6… |
| OPS1 | 王基 | DEV1 | not_done | gate 是「一次受控重启演练（审批后）+ 重启前后验证 + 回滚预案」：演练未执行（脚本会 `Stop-Process` 8091 上… |

## 复跑方式（同一解释器、同一 cwd）

```
cd C:\项目\老田的AI助手
"C:\Program Files\Python311\python.exe" -X utf8 <每席 md 里的验收命令原文>
```

批量实跑的原始返回存于 `C:\Temp\seat_evidence_20261212.json`（rc + stdout 尾部），非仓内产物。

## 本次实跑汇总（rc 一览）

| 席位 | 验收命令（简） | rc |
|---|---|---|
| ARCH1 | `tools/plan_dispatch.py --plan docs/dev/plan_dispatch_sample.json` | 0 |
| DD1 | 无法运行（无载体） | — |
| DEV1 | `pytest agent_platform/tests/test_devtask_dev_gate.py -q` | 0（47 passed，非本单产物） |
| DEV2 | `pytest agent_platform/tests/test_seat_fallback.py -q` | 0（26 passed，非演练记录） |
| DEV3 | `pytest agent_platform/tests/test_dev_legion_real.py -q` | 0（8 passed） |
| DEV4 | `pytest agent_platform/tests/test_dev_legion_real.py -q` | 0（8 passed，与 DEV3 同一份输出） |
| DEV5 | `pytest agent_platform/tests/test_dev_legion_ui.py -q` | 0（4 passed）；附证 `tools/check_tokens_drift.py --json` rc=0 |
| DEV6 | `pytest agent_platform/tests/test_dev_metrics_daily.py -q` | 0（4 passed） |
| DEV7 | `pytest tools/test_project_wiki.py -q` | **1**（`test_generated_wiki_is_current` 红） |
| DEV8 | `pytest agent_platform/tests/test_dev_legion_v2_ui.py agent_platform/tests/test_dev_legion_api.py -q` | 0（23 passed / 1 skipped） |
| DOC1 | `tools/gen_docs_index.py --check` | 0（五节无差异）；附证 `-k docs_index` 3 passed |
| OPS1 | 静态语法解析 `Parser::ParseFile` | 0（0 条语法错误，非 gate 验收） |

## 包外侧发现的两处既有红（本包不修，只登记）

1. **DEV7 wiki 陈旧漂移**：`tools/test_project_wiki.py::test_generated_wiki_is_current` rc=1 —— 落盘
   `docs/project_wiki.md` 269,050 字符（`portal/` 计 650 个文件）vs 当前渲染 308,303 字符（685 个文件）。
2. **DD1 建席未同步守卫**：`pytest agent_platform/tests/test_seat_iteration_alignment.py -q` → `1 failed, 5 passed`，
   `AssertionError: 迭代配置席位集合漂移：{'DD1'}`（第 67 行）。2026-12-10 新增的 `DD1.json` 不在该测试的 `SEATS`
   常量里，也不在 `tools/seat_iteration.py` 的 `TARGETS/MENTORS` 里 —— 所以 `--check` 是 PASS 却不覆盖 DD1。
   两项都属 L0「改记录+定性」要处理的对象，本任务只读、无权重写。
