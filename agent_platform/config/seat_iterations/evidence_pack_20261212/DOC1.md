# DOC1 · 陈寿 — L0-1 自证包（IT1 实践载体）

- 迭代目标：文档/索引自动化
- 计划载体（`DOC1.json` practice.tid 原文）：待定（下一任务；计划载体：v1.1 文档 + 索引刷新）
- 导师：DEV5｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `DOC1.json`。

载体路径：`tools/gen_docs_index.py`（DOCS_INDEX.md 生成与 `--check` 比对，扫 5 节：拍板与设计 / 审计与判例 / 运维操作单 / 根目录文档 / 交付与评审产物）+ 测试 `tools/tests/test_ops_tools.py::test_docs_index_*`

验收命令原文：`python -X utf8 -B tools/gen_docs_index.py --check`

实跑输出：rc=0；关键行 `[二、拍板与设计] 无差异（392 份）` / `[三、审计与判例] 无差异（276 份）` / `[四、运维操作单] 无差异（350 份）`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：passed —— 载体存在且验收命令实跑 rc=0：索引 4,987 行 / 693,259 字节，五节「无差异」（392 / 276 / 350 / 60 / 3,810 份），差异合计 新增 0 / 删除 0 / 标题变化 0 / 日期变化 0，输出「结论：生成结果与现有索引一致（退出码 0）」—— 正是 gate 的「索引无漂移」。附证 `pytest tools/tests/test_ops_tools.py -k docs_index` rc=0（3 passed）。

> 备注：`--check` 不写文件（`-B` 不落 .pyc）；它读的是仓外 `C:\项目\DOCS_INDEX.md`，属只读比对，未改仓外索引。
