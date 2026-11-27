# tools/ 判据范式与债清单 —— A 段 5 条系统化

> **责任席位**：曹操（ARCH1，研发部）· **立章日期**：2026-11-27
> **来源**：军师（AI1）2026-11-25/26 修复的 5 处缺陷（`e932c3059` / `246195c77`+`2674acd42` / `ec92fea68` / keepalive 脚本 / `8733dcd12`），交接单 `C:\项目\deliverables\转派单_军师产出交接_20261127.md` §A。
> **kanban 单**：t_686c01a7。
> **本文件的作用**：这 5 条不是 5 个孤立 bug，是同一类判据的系统化 —— 「**一个值或一种状态在多处表达，各处口径不一致**」。本文件把判据固化成后续所有同类代码必须遵守的规矩，并列出 2026-11-27 全仓扫描出的债。**新增服务/推送/生成器/subprocess 前，先对着本表自查。**

---

## 一、六条通范式（5 条判据的提公因式）

| # | 范式 | 防的是 | 对应判据 |
|---|---|---|---|
| P1 | **以真物为准**：校验、探针、排障只认真实物（真实文件、真实 HTTP 响应、真实进程/端口实测）；不信字符串、不信端口 Listen、`rc=0` 不等于任务成功 | health 字符串写死错误端口、TCP 能连≠服务活着 | A1 / A4 |
| P2 | **日志绝不影响主链路**：任何输出（`print` / `log` / `sys.stdout.write`）必须容忍最差的运行时环境（pythonw 下 `sys.stdout is None`）；输出失败要吞掉且不丢主业务 | pythonw 下每请求抛 `AttributeError`，连接被关，4 小时假活 | A1 |
| P3 | **校验对象必须等于生成对象**：任何 `--check` 必须打印「校验了谁」（`check target: ...`），且校验目标与构建器实际落盘目标同类 | 校验人工版 PASS，生成物零覆盖 | A2 |
| P4 | **子进程必须显式继承**：pytest 可达路径的 `subprocess.run` 必须显式 `stdin=subprocess.DEVNULL`；豁免必须显式登记（写明行号+理由），不允许悄悄出现 | Windows pytest 捕获期关 fd 0 → `[WinError 6] 句柄无效`，命令行单跑绿、pytest 里红 | A3 |
| P5 | **链路每层都有上层守护**：服务层有守护，守护本身也有状态/恢复判据；新增服务层必须同步补 keepalive | 上游静默死掉 4 小时无人知 | A4 |
| P6 | **一次性推送必须抗抖动**：重试次数 + 延迟间隔 + 失败原因进 log + dry-run 不碰网络，四件套齐才算收口 | 通道抖动 20 分钟放大成「整天丢一条」 | A5 |

---

## 二、5 条判据逐条落地

### A1 · `pythonw` 下 `sys.stdout is None` 必须防（P1+P2）

**判据**：`pythonw` 启动的常驻 HTTP 服务，`/api/health` 必须回 **HTTP 200 且字节数 >0**（语义，不只端口 Listen）；守护探活必须判 HTTP 语义。

**运行时实测**（2026-11-27，Python311 —— 与线上 `pythonw.exe` 同二进制系）：

| 行为 | stdout=None 时 |
|---|---|
| `print(...)` | **不抛异常**（CPython 把 None 重定向到 devnull，静默丢日志 —— 所以「没崩」不等于「有日志」） |
| `sys.stdout.write(...)` / `.flush()` / `.isatty()` | **抛 `AttributeError: 'NoneType' object has no attribute 'write'`** |

→ 结论：pythonw 下的致命模式是**显式属性访问**（alerts_shadow 的 `log_message` 就是栽在这）；裸 `print` 不炸但**日志静默丢失**，属可观测性债。

**标准写法**（日志/输出一律套这层）：

```python
def _log(msg: str) -> None:
    try:
        out = sys.stdout
        if out is None:          # pythonw.exe：无控制台，sys.stdout is None
            return
        out.write(msg + "\n")
        out.flush()
    except Exception:            # 日志失败绝不能影响响应
        pass
```

**已修实例**：`tools/alerts_shadow.py` L226 `log_message`（docstring 写明「必须容忍 sys.stdout is None」，`e932c3059`）；`ops/local_gateway/run_alerts_shadow_boot.ps1` 加 `Test-Health`（HTTP 语义探活）。

**2026-11-27 在场 pythonw 服务盘点**（`Win32_Process Name='pythonw.exe'` + `netstat` 实测）：

| 服务 | 状态 | 备注 |
|---|---|---|
| `tools/alerts_shadow.py` (8001) | ✅ 防护已修；实测 `GET /api/health` → **HTTP 200 / 70 字节** | ⚠️ **发现双实例**：PID 50312 与 71568 同挂 8001（见债 L4） |
| `tools/serve_intraday.py` | ⚠️ 防护**未核对**；⚠️ argv 明文 token（见债 L3/L5） | |
| `portal/watch_admin_server.py` | ⚠️ 防护**未核对** | |
| `quant_backtest/k266_clip_watch.py` | ⚠️ L27/L41/L45 裸 `print`：功能正常（py311 print 不炸）但 pythonw 下**日志全静默**（见债 L2） | |
| `uvicorn gateway.app` (18099，airplay 网关) | 由 A4 keepalive 链路覆盖 | |
| 外部仓：`Hermes/hermes-webui-next/server.py` (8787)、`C:\项目\terminal\tools\agent_service.py`、zhice-os-v2 (8105)、CowAgent ×2 | ⚠️ 非本仓代码，修复须走各自仓流程；8787 实测 `GET /` → **HTTP 200 / 2667 字节**，当前判据下是活的 | |

**验证**：`pytest tools/tests/test_alerts_shadow_pythonw.py -q`（7 条，含「stdout=None 下真实 HTTP 仍须 200」端到端）。

---

### A2 · 生成物不得覆盖人工维护版（P3）

**判据**：生成器输出到独立路径（`static/proto/*.generated.html`）；人工版内容不变；`--check` 必须显式打印 `check target: ...`。

**现状锚点**：
- `tools/build_dw_prototype.py` L24-33：`OUT_HTML = .../portal/static/proto/dw_v2.generated.html`，注释写明「不再覆盖人工维护的 dw_v2.html」及两次事故（11-24 / 11-25 06:40 人工增强被模板重建整块砍掉）。
- `tools/check_dw_prototype.py`：`resolve_html_target(argv)` 优先级 `--html 显式 > proto/dw_v2.generated.html > dw_v2.html(人工版)`，校验对象必然打印 —— **不会暗换对象**。
- 同模式参照：`tools/org_chart.py`（`generated` 命名）、`quant_backtest/tools/kgmap1_graph.py`（3 处 `generated`）。

**后续新增「生成物 vs 人工版」分工一律照此**：生成物 `.generated.*` 另存；check 目标显式、可 `--html` 覆盖、打印 target。

**验证**：`pytest tools/tests/test_check_dw_prototype_target.py -q`（7 条；其中 1 条为状态依赖自跳过，见债 L6）。

---

### A3 · pytest 可达路径的 `subprocess` 必须显式 stdin（P4）

**判据**：只要求 **pytest 可达路径**显式 `stdin=subprocess.DEVNULL`；计划任务/命令行一次性脚本可豁免，但**豁免必须显式登记**（行号 + 理由），不得悄悄扩大。

**已修实例**：`tools/build_dw_prototype.py` `--check` 分支的 `subprocess.run`（`ec92fea68`）。

**豁免登记处**（机器可查）：`tools/tests/test_build_dw_check_stdin.py` 的反向探针 `test_build_module_has_no_other_bare_run` 内 `KNOWN_EXEMPT` 字典：

```python
KNOWN_EXEMPT = {
    399: "powershell 采任务状态，DWFrontendSnapshot 计划任务调用",
}
```

→ **当前全仓唯一已登记豁免 = `build_dw_prototype.py` L399**。新增豁免：先加字典条目（行号+理由）再合入；反向探针会拦「既没 stdin 又没登记」的调用。

**为什么用 AST 不用 grep**：多行调用 `subprocess.run([\n ... \n], stdin=...)` 用 grep 命中第一行必误报；AST 看整个 Call 节点 keywords。

**自查扫描结果（2026-11-27）**：第一方 5 目录（`tools/` 372 + `quant_backtest/` 174 + `agent_platform/` 86 + `news_collector/` 33 + `ops/` 17）共 **682 个无 `stdin=` 的 `subprocess.run/call/Popen` 调用点**。其中绝大多数是命令行/计划任务脚本（豁免域，**不需要补**，也不该为了「统一」硬补）；当前被测试实际覆盖的只有 `build_dw_prototype.py`（已守）。**新增测试开始覆盖哪个文件，就把该文件的反向探针按 `test_build_dw_check_stdin.py` 模式补上**（这是唯一正确触发时机 —— 见债 L7）。

AST 自查片段（复制即用，`<repo>` 换成仓根）：

```python
import ast, os
root = r"<repo>"
for dp, dns, fns in os.walk(root):
    dns[:] = [d for d in dns if d not in (".git", ".worktrees", "node_modules", "__pycache__")]
    for fn in fns:
        if not fn.endswith(".py"): continue
        p = os.path.join(dp, fn)
        try: tree = ast.parse(open(p, encoding="utf-8", errors="replace").read())
        except Exception: continue
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess"
                    and n.func.attr in ("run", "call", "Popen")
                    and not any(k.arg == "stdin" for k in n.keywords)):
                print(f"{os.path.relpath(p, root)}:{n.lineno}")
```

---

### A4 · 多段链路每层都要有守护（P1+P5）

**判据**（airplay 链路为基准）：
1. `keepalive --status` **全 UP**；
2. 健康时跑一次守护：`rc=0` 且日志字节数不变（**幂等**，不刷日志）;
3. **杀掉上游能在 ~1s 内恢复**（拉起判据是「不在岗就拉」，不是「重启已存在」）；
4. 端口以 `Get-NetTCPConnection -OwningProcess <PID>` 实测为准，**不信** `/api/health` 里的字符串 —— 实证：`vision_service` 的 health 返回 `"ws":"ws://127.0.0.1:9000"`，但那是程序内写死的字符串，实际 WS 是 **19000**（原 9000 被 wslrelay 占用，见 `airplay-receiver/README-本机部署-20261120.md`）。

**现状锚点**：
- 守护脚本：`C:\项目\airplay-receiver\tools\airplay_keepalive.py` + 计划任务 `AirplayUpstream-Keepalive`（每 5 分钟）。**2026-11-27 实测**：
  ```
  18090  AirPlayReceiver    UP
  18080  vision_service     UP      (rc=0)
  ```
- 链路三层 = `18090 AirPlayReceiver` / `18080 vision_service` / `18099 uvicorn gateway`；网关进程在 pythonw 场（见 A1 盘点）。
- 同范式先例：`tools/portal_keepalive.py`、`ops/keepalive_8094.py`、`ops/keepalive_9899.py`、`ops/local_gateway/proc_watchdog.py`。

**维护义务**：这条链路后续新增任何服务层，**提交里必须同步补一条 keepalive 目标**，缺了就是评审门拒收（P5）。

**已知缺口**：`airplay-receiver` **不是 git 仓** —— `airplay_keepalive.py` 只落盘、无版本控制、无回滚路径。是否建仓需 A0 拍板（涉及新增物理目录 + 引用链纪律，见 AGENTS §8），见债 L1。

**验证**：`python -X utf8 C:\项目\airplay-receiver\tools\airplay_keepalive.py --status`（两行 UP）。

---

### A5 · 「一天一次」的推送必须抗抖动（P6）

**判据**：通道抖动时自动重试；每次失败**原因进 log**（不吞）；dry-run 不碰网络；重试可用环境变量关（回滚开关）。

**两实现口径对照（2026-11-27 核对，语义同构 ✅）**：

| 维度 | `tools/dispatch_daily_cards.py`（Tianfeng-DispatchCards，`8733dcd12`） | `tools/zhuge_brief_push.py::send_with_retry`（ZhugeBriefPush） |
|---|---|---|
| 默认重试 | 3 次（`DISPATCH_PUSH_RETRY` 关，越界夹 1..6） | `DEFAULT_RETRY`（`ZHUGE_PUSH_RETRY` 覆盖，夹 1..5） |
| 延迟 | 20s + 60s（`DISPATCH_PUSH_DELAYS` 可压到 0.01 供测试） | `_retry_delays()`，`ZHUGE_PUSH_DELAYS` 可覆盖（"0,0" 供测试） |
| 失败 log | 「第 N/3 次失败」+ 原因（dead_letter 等）逐次落 log | 每 attempt `_log({attempt, of, ok, detail})` |
| 假绿 | 全失败返回 False | 全失败返回 `(retry, False, last_error)` |
| 用例 | `tools/tests/test_dispatch_cards_retry.py`（6 条，含 dry-run 0 次调用发送函数） | `tools/test_zhuge_brief_push_retry.py` |

→ 结论口径一致，**env 名按服务命名空间区分是有意为之，不要强行统一**；新推送照「次数 env + 延迟 env + 逐次 log + False 不假绿」四件套写。

**根因回顾**：dispatch_cards 6 天挂 3 天（11-20/11-23/11-25），根因不是代码 —— `zhuge_brief_push.py` docstring 实证「08:55:03 起 openapi 通道 dead_letter，09:17 恢复，11:21 重发即 SEND_OK」。**飞书通道抖动是常态**。

**验证**：`pytest tools/tests/test_dispatch_cards_retry.py tools/test_zhuge_brief_push_retry.py -q`。

---

## 三、债清单（2026-11-27 ARCH1 全仓扫描，只列不改）

> 纪律：以下债**未动任何一行代码**。修复归属与优先级待 A0 派单；跨部门项只提建议。

| # | 债 | 证据 | 建议归属 |
|---|---|---|---|
| L1 | `airplay-receiver` 无 git 仓：`airplay_keepalive.py` 无版本控制、无回滚 | 交接单 §A4「已知缺口」；目录无 `.git`（本次核实） | A0 拍板建仓 or 迁入本仓 ops/ |
| L2 | `k266_clip_watch.py` pythonw 下日志全静默（`print` 不炸 = 无日志）：L27/L41/L45 裸 print | 进程实测在岗（PID 29780，py311 pythonw）；`print(None-stdout)` devnull 静默实证 | 研发部（改 `_log` 套 A1 标准写法 + 落文件） |
| L3 | `tools/serve_intraday.py` A1 防护未核对（pythonw 常驻） | 进程实测在岗（py311 pythonw，argv `--token ...`） | 研发部（核对 log_message/stdout 路径） |
| L4 | `alerts_shadow.py` **双实例同挂 8001**（PID 50312 / 71568，netstat 双 LISTENING） | 2026-11-27 netstat + Win32_Process 实测 | 研发部（保留一实例；确认 boot ps1 单实例锁） |
| L5 | `serve_intraday.py` 命令行明文 token（进程列表可见） | 同上 cmdline 实测（token 不在此复述） | 密钥/治理线（改 env 或凭据文件） |
| L6 | `test_check_dw_prototype_target.py::test_fallback_to_human_curated_is_stated` **live 环境恒 skip**：生成物（每日 06:40 重建）存在时回落分支不可测 → 回落逻辑长期零覆盖，也导致「23 passed」在 live 仓不可复现（实测 22 passed + 1 skipped, 0 failed） | 用例 L59-63 `pytest.skip("生成物存在，测不到回落分支")`；2026-11-27 实测 | 研发部（改 monkeypatch `C.REPO` 指向 tmp 仓，两态皆可测） |
| L7 | 682 个无 `stdin=`  subprocess 调用点散在第一方目录；未来任何一条路径进了 pytest 覆盖范围就会踩 WinError 6；目前仅 `build_dw_prototype.py` 有反向探针 | AST 扫描（方法见 A3 节片段）：tools 372 / quant_backtest 174 / agent_platform 86 / news_collector 33 / ops 17 | 研发部（**触发式**补探针：不预修，哪个文件被新用例覆盖就给哪个文件加 KNOWN_EXEMPT 模式反向探针） |
| L8 | 其他「一天一次」推送的重试口径未核对：`kb_corpus/morning_brief_push.py`、`kb_corpus/learning_card_push.py`、`research/h18_watch_push.py`、`pool_intraday_push.py` 等（扫描时见名，未逐一验证） | A3 扫描清单中的推送类脚本 | 各脚本归属部门（按 A5 四件套核对） |
| L9 | **仓库级评审门漂移（阻塞所有 devtask merge）**：`portal/portal_api.py` 11-25 提交 `a59de3e4b`（v4 Phase 2 六端点，新增 `parse_request` handler + 70 模块级函数）未按规矩**同一提交重跑 `--baseline`**（`portal/mixin_baseline.json` 停在 11-09 `61f069cfc`）→ `_mixin_integrity --check` 在 master 上恒红，任何 devtask 评审门被结构性拒绝 | `git log -1 -- portal/portal_api.py`=11-25 vs `-- portal/mixin_baseline.json`=11-09；2026-11-27 两次 merge 均被 Mixin 门拒绝（纯文档单也被夹带） | portal 所属席（重跑 `--baseline` 并补单说明）+ A0 周知 |

---

## 四、维护移交声明

自 **2026-11-27** 起，A1–A5 五处的**判据所有权**在 ARCH1（研发部）；军师保留「判据打架时」的裁定权（交接单 §三）。

- 新增常驻服务 → A1（stdout 防护）+ A4（keepalive）双自查；
- 新增生成器 → A2（`.generated.*` + check target）；
- 新增 `subprocess.run` → A3（AST 自查 + 豁免登记）；
- 新增日报类推送 → A5（四件套）。
- **评审门执行**：上述 4 类新代码，review 时对照本文件逐条过；缺一条即缺 DOD。

## 五、机检判据与 2026-11-27 实测读数

```bash
cd C:\项目\老田的AI助手
pytest tools/tests/test_alerts_shadow_pythonw.py tools/tests/test_check_dw_prototype_target.py \
       tools/tests/test_build_dw_check_stdin.py tools/tests/test_dispatch_cards_retry.py -q
# 2026-11-27 实测：22 passed, 1 skipped（0 failed）—— skip 为用例自身状态依赖（见债 L6），非红

python -X utf8 C:\项目\airplay-receiver\tools\airplay_keepalive.py --status
# 2026-11-27 实测：两行 UP（18090 AirPlayReceiver / 18080 vision_service），rc=0

# 范式说明存在性（军师原判据，bash 等价式）：
grep -Ec "pythonw|sys.stdout is None|DEVNULL" tools/README.md
# 2026-11-27 实测：>>3 类全命中（本文件 A1/A3/A4 节）

# A1 语义探针（守护判据示范）：
#   GET http://127.0.0.1:8001/api/health -> HTTP 200, 70 bytes   （alerts_shadow）
#   GET http://127.0.0.1:8787/           -> HTTP 200, 2667 bytes （hermes webui）
```

*—— 曹操（ARCH1），2026-11-27，t_686c01a7*
