# DEV7 · 姜维 — L0-1 自证包（IT1 实践载体）

- 迭代目标：标准化交付（L1/L2 已启动）
- 计划载体（`DEV7.json` practice.tid 原文）：WO-P0-DEV7-WIKI-20261027
- 导师：DEV1｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `DEV7.json`。

载体路径：`tools/project_wiki.py`（WO-P0-DEV7-WIKI-20261027 的 wiki 生成器）+ `tools/test_project_wiki.py`；学习台账 `agent_platform/config/seat_learning/DEV7.json`（L1=learning / L2=learning / L3=planned / L4=planned，模块 done 数 0/4；三张实践单 status 均 doing）

验收命令原文：`python -X utf8 -m pytest tools/test_project_wiki.py -q`

实跑输出：rc=1；关键行 `FAILED tools/test_project_wiki.py::test_generated_wiki_is_current - Assertion...` / `1 failed, 2 passed in 46.50s`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：not_done —— 验收命令实跑 rc=1：`FAILED tools/test_project_wiki.py::test_generated_wiki_is_current`（`1 failed, 2 passed`）——载体自带的「生成物为最新」断言是红的：落盘 `docs/project_wiki.md` 269,050 字符、`portal/` 计 650 个文件，当前渲染 308,303 字符、685 个文件，pytest diff 被截断 3,618 行；且 gate「4 模块 + 2 实践单 + 导师 pass」中模块 0/4 done。先补 wiki 重生与模块证据，再谈签。

> 备注：本条是包内唯一的**红**：它不是本任务引入的（本任务全程只读 + 只在 evidence_pack 目录写），属 DEV7 载体自身的陈旧漂移，建议并入 L0「改记录」一并处置。
