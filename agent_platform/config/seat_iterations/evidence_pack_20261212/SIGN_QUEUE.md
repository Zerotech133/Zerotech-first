# 签名队列 · 十二席 IT1 实践载体（2026-12-12）

> 签名方式：**导师逐席签**（老田 2026-12-12 拍板）。本表只列待签项与证据指针，**签名栏留空、AI 不代签**。
> 签署动作：导师打开对应 `<SEAT>.md`，核对「载体路径 / 验收命令原文 / 实跑输出 rc」三项后签名。
> 状态口径：`passed` = 载体存在且验收命令实跑 rc=0（技术面）；`not_done` = 载体或产物缺失 / 命令红。
> gate 文本里「导师评审 / 导师 pass / 口径确认」那一项，就是本表签名栏要签的东西。
> 实跑环境：`C:\Program Files\Python311\python.exe`，cwd=`C:\项目\老田的AI助手`，2026-12-12。

## 一、DEV5 组（组长 DEV5 邓艾；DD1 的直接导师是 DEV3 蒋济，二级导师 DEV5）

| 席位 | 中文名 | 计划导师 | 应标状态 | 证据文件 | 核证导师 | 签名 / 日期 |
|---|---|---|---|---|---|---|
| DEV3 | 蒋济 | DEV5 | **passed** | `evidence_pack_20261212/DEV3.md` | DEV5 | ________ / ____ |
| DEV4 | 杜预 | DEV5 | **passed** | `evidence_pack_20261212/DEV4.md` | DEV5 | ________ / ____ |
| DEV8 | 郝昭 | DEV5 | **passed** | `evidence_pack_20261212/DEV8.md` | DEV5 | ________ / ____ |
| DOC1 | 陈寿 | DEV5 | **passed** | `evidence_pack_20261212/DOC1.md` | DEV5 | ________ / ____ |
| DD1 | 高柔 | DEV3 | **not_done** | `evidence_pack_20261212/DD1.md` | DEV3 | ________ / ____ |

## 二、ARCH1 组（主官 ARCH1 曹操）

| 席位 | 中文名 | 计划导师 | 应标状态 | 证据文件 | 核证导师 | 签名 / 日期 |
|---|---|---|---|---|---|---|
| DEV1 | 马钧 | ARCH1 | **not_done** | `evidence_pack_20261212/DEV1.md` | ARCH1 | ________ / ____ |
| DEV5 | 邓艾 | ARCH1 | **passed** | `evidence_pack_20261212/DEV5.md` | ARCH1 | ________ / ____ |
| DEV2 | 刘晔 | DEV1 | **not_done** | `evidence_pack_20261212/DEV2.md` | DEV1 | ________ / ____ |
| DEV6 | 胡昭 | DEV1 | **passed** | `evidence_pack_20261212/DEV6.md` | DEV1 | ________ / ____ |
| DEV7 | 姜维 | DEV1 | **not_done** | `evidence_pack_20261212/DEV7.md` | DEV1 | ________ / ____ |
| OPS1 | 王基 | DEV1 | **not_done** | `evidence_pack_20261212/OPS1.md` | DEV1 | ________ / ____ |

## 三、A0 直签（ARCH1 自身）

| 席位 | 中文名 | 计划导师 | 应标状态 | 证据文件 | 核证导师 | 签名 / 日期 |
|---|---|---|---|---|---|---|
| ARCH1 | 曹操 | A0 | **passed** | `evidence_pack_20261212/ARCH1.md` | A0 | ________ / ____ |

## 四、统计与未了项

- 12 席：**passed 7**（ARCH1、DEV3、DEV4、DEV5、DEV6、DEV8、DOC1）/ **not_done 5**（DD1、DEV1、DEV2、DEV7、OPS1）
- 先补产再签（导师 signing 前置）：
  1. **DEV1** —— 三张工单 review 结论落盘（10-30 回执记 MONDAY 单 done 但 merged=无、无证据）；
  2. **DEV2** —— 「选 1 席做 fallback 演练」演练记录 + 成本/延迟解释落盘；
  3. **DEV7** —— `docs/project_wiki.md` 已陈旧漂移（落盘 269,050 字符 / `portal/` 650 个文件，当前渲染 308,303 字符 / 685 个文件，`tools/test_project_wiki.py::test_generated_wiki_is_current` rc=1），先重生 wiki；模块台账仍 0/4 done；
  4. **OPS1** —— 申请一次受控重启窗口，落「重启前 / 重启后 / 回滚步骤」三段证据；
  5. **DD1** —— 整条载体缺（`hr/DD1/resume.yaml` 自我声明「载体现建，尚无 hermes profile」），`multi-dim-drawdown t6/t7` 在仓内无实现。
- 口径冲突待裁（不改配置，只登记）：`DD1.json` 在 `git status` 里是未跟踪文件；**实跑 `pytest agent_platform/tests/test_seat_iteration_alignment.py -q` 现在是红的**（`1 failed, 5 passed`，`AssertionError: 迭代配置席位集合漂移：{'DD1'}`，失败点 `test_all_seats_present_and_schema_valid` 第 67 行，`Extra items in the left set: 'DD1'`）—— 2026-12-10 C5 建席加了 DD1.json，但该守卫的 `SEATS`、以及 `tools/seat_iteration.py` 的 `TARGETS/MENTORS` 都还是 11 席，`--check` 因此不覆盖 DD1。此项属 L0「改记录」范围，本任务无权改（禁改 seat_iterations/*.json 与 tools/seat_iteration.py），仅登记。

## 五、签署时须一并裁决：载体已绿但 `practice.tid` 待定（4 席）

> 这 4 席的**载体已实现且验收命令 rc=0**，但 `seat_iterations/<SEAT>.json` 的 `practice.tid` 仍写「待定」或指向已 aborted 的单。
> 本任务禁改 JSON，故**不回写**；请导师在签名时一并裁定：①认不认这条载体 ②回写哪个 tid ③是否随之把 status 改 passed（改 JSON 是 C5 动作，须按编制变更流程走）。

| 席位 | 当前 practice.tid 原文 | 实际载体（已绿） | 验收 rc | 待裁决点 |
|---|---|---|---|---|
| DEV3 | 待定（下一任务；计划载体：v1.1 策略适配器（LV-02）） | `portal/dev_legion_quant_real.py` | 0（8 passed） | 是否回写 tid=LV-02 载体 |
| DEV4 | 待定（下一任务；计划载体：v1.1 风控适配器（LV-03）） | `portal/dev_legion_risk_real.py` | 0（8 passed） | 同上，LV-03 |
| DEV5 | 待定（v1.1 补证；原载体 WO-P0-DEV5-EVALCASES-20261027 已 aborted） | 三件套 `tokens.css`/`nav.js`/`shortscreen.js` | 0（4 passed） | 三件套是否算「1 个页面组件化改造」 |
| DEV6 | 待定（v1.1 补证；原载体 WO-P0-DEV6-TRACE-20261027 已 aborted） | `tools/dev_metrics_daily.py` | 0（4 passed） | 载体 docstring 自称属 DEV8 的 `WO-P0-DEV8-METRICS`，归属需确认 |

## 六、签署时容易误读的两条 rc

1. **DEV3 与 DEV4 共用同一条验收命令**：`python -X utf8 -m pytest agent_platform/tests/test_dev_legion_real.py -q`
   —— 该文件同时覆盖 LV-02（quant）与 LV-03（risk）。两席各跑一次得到的是**同一份 8 passed 输出**，
   不是两套独立证据；签署时不要当成「两条独立命令各自绿」。
2. **DEV8 的 `1 skipped` 不是缺陷**：`test_dev_legion_v2_ui.py:258` 明确「设 `CAOCAO_PW=1` 才跑 Playwright 证据（默认不依赖浏览器）」。
   本轮只跳过浏览器实拍，DOM/契约层 23 项全绿；如需浏览器证据，另设 `CAOCAO_PW=1` 复跑。
