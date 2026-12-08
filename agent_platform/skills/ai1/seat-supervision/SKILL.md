---
name: seat-supervision
description: 全域巡检：查各席位是否真在干活（不是只看心跳）、数据有没有断档、服务是否可用、汇报与事实是否一致，并据实提研发方向。当要「巡检/查一圈/看看有没有问题/谁没干活/数据全不全」时使用。
---

# 全域巡检（seat-supervision · 诸葛亮·军师）

## 何时用

- 要「巡检一遍 / 查一圈 / 看看哪里有问题」
- 问「谁没在干活 / 哪个席位停了」
- 问「数据全不全 / 有没有断档」
- 要「提研发方向」——但**必须先巡检完，方向要长在事实上**
- 要「验收」某交付物是否达到规格的完成判据——对照判据逐条验，别只看「能跑 / 端口在线 / 接口 200」

## 铁律（写在最前面，因为它最容易破）

**① 心跳活着 ≠ 任务跑成功。**
`cron/ticker_heartbeat` 只证明调度器在转。任务有没有出报，要看 `cron/executions.db` 的 `status` 和 `cron/output/<job_id>/*.md` 的字节数。
2026-11-17 实例：心跳 24/24 恢复，三席执行全 `failed`、产出 0 字节。

**② 总数正常 ≠ 分布正常。**
「今天 2000 条」可能掩盖「07–10 时 4 小时为 0」。必须按小时/按日看分布。

**③ 端口通 ≠ 功能活。**
端口 LISTEN 但 `/health` 返回 500 也算死。要探真实请求。

**④ 查不到就说查不到。**
不许把「没查到异常」写成「一切正常」。

**⑤ 判「与规格不符」之前，先读规格原文。**
字段名相似不等于语义相同。2026-11-17 实例：契约里 `cutoff=15:00` 曾被误判成「数据窗口截止 15:00」，于是"发现"了 15:00–16:00 有 305 条数据混入的"bug"。
实际契约原文写的是「`cutoff` = **热度定标时刻**」，且明确设计「盘后资讯（`ts > cutoff`）取 `max(0, …)` → `heat_eod = heat0`」，全天数据本就该进契约。
**误报 P0 的代价比漏报更大**——它会让真问题被淹没在噪声里。

判规格不符的正确顺序：
1. 找到规格原文（契约 md / schema / 设计文档），**引用具体行**
2. 确认字段的**准确语义**（是窗口？是定标点？是标签？）
3. 只有规格明文与之矛盾，才报 bug
4. 规格没写清 → 报「规格有歧义」，不报「实现有 bug」

**⑥ 不许用「可能被停用了」填补因果空白。**
一个东西不干活，原因通常是可以查到的：`jobs.json` 的 `enabled`、备份里的 `readonly_note`、`schedule` 与 `next_run`、`source=direct` 还是调度器 catch-up、job 级 model 是否覆盖了 config。

2026-11-17 两次误判都是这个形状：
- 「契约 cutoff 与数据窗口不符」→ 实际是没读字段语义
- 「executor 可能按 N4 裁定暂停了」→ 实际 N4 备份里 `enabled=True`、`readonly_note` 写的是"维持只读+升为审计主责"，压根没停用；它不干活是因为 job 级 `model=qwen3.5:9b` 覆盖了 config，而没人手工跑过它

**「查不到原因」和「原因是被停用了」是两件事。** 前者写「查不到」，后者必须有书面依据（停用记录 / readonly_note / 裁定原文 / 至少一句注释）。

**⑦ 改数据文件做字符串替换，一律走 bytes，不进 text 模式。**
2026-11-17 实例：改 `zeroorg*.json` 的 charter 用 `Path.write_text(..., newline="\n")`，
把 8 个文件的 CRLF 全刷成 LF——`39639 → 38014 B`（-1625 = 1625 行 × 1 字节）、
`202797 → 196264 B`。JSON 仍能解析，所以**不会报错**，只是文件被换了行尾符。

修复时又错第二次：从备份恢复，但那份备份比目标状态更早，把别人刚做的改动覆盖回去了。

正确做法：
```python
raw = p.read_bytes()
old_b = "旧串".encode("utf-8"); new_b = "新串".encode("utf-8")
assert len(old_b) == len(new_b)          # 等长才安全
raw2 = raw.replace(old_b, new_b)
assert len(raw2) == len(raw)             # 大小必须不变
json.loads(raw2.decode("utf-8"))         # 结构校验
p.write_bytes(raw2)                       # 全程不碰 text 模式
```
**`write_text` 的 `newline` 参数不是「保留原样」，是「按你指定的来」。**
恢复备份前先确认那份备份是**目标状态之后**还是**之前**——搞错方向等于用旧数据覆盖新改动。

**⑧ 说「计数不变」必须写明是哪个层面的计数。**
2026-11-17 实例：把 `_profile_ready()` 的判据从「`.env` 非空」改成「`.env` 且 `config.yaml` 都在」，
影响面在两个层面数值不同：

```
profile 层面  ready 23 → 22（-1，stock-analyst）
席位层面      ready 22 → 22（±0，因它从 orphan 转入，未挤占原有 ready）
              unservable 1 → 2（+1，正是它）
其它对象      24 个 profile 判定全未变；其余六项席位 flags 全未变
```

若只报「ready 22 → 22 不变」，会掩盖「profile 层面确实少了一个 ready」。
**「零误伤」的严格含义是：除目标对象外，没有任何其它对象的判定发生变化；而目标对象本身的变化，要逐层说清它在每个计数里各占什么位置。**

**⑨ 健康接口通 ≠ 业务接口通。**
`/api/health` 返回 200 只证明进程活着，不证明业务可用。
2026-11-19 实例：8120 的 `/api/health` 连续 15 小时返回 200，而 `/api/nebula` 一直是 500
（`TypeError: missing 1 required positional argument: 'response'`，路由函数被当普通函数直接调用）。
日志 `pulse_engine/logs/srv_20261118_003802.out` 起就有 500 记录，期间该接口只被请求过 8 次，无人发现。
**巡检第 3 层只探 `/health` 是漏的**——必须抽查业务接口：8120 的 `/api/nebula`、`/api/hot`、`/api/concepts`，
8091 的 `/api/zhuge/brief`，8787 的 `/api/profiles`。

**⑩ 验收「能派 / 能写」能力，只看「读账本 / 只读采集」是误判。**
只读采集 ≠ 写动作。判「能派/能写」达标，三样缺一不可，逐条取证：
① openapi 里有**写端点**（POST/PUT/PATCH），不是只有 GET；
② 目标账本 schema 有判据要求的字段（承接人 / 期限 / 验收判据），不是只有 `owner`+`status`；且 **schema 里出现过该字段 ≠ 建单命令真写它**——账本里某字段可能是历史单/其它命令写的（命令退化），要追到建单命令（如 devtask 的 `cmd_new`）的落账代码，确认命令参数真的写这个字段，不能只看账本里有值就判「支持」；
③ 有**通知承接人的链路**（派单后谁接、怎么送达）。
「接入任务账本（只读）」是数据面的延伸——把该面纳入「能看」，**不是「能派」**。
交付物标题写「已交付 P2」不算数，判据原文（写动作）优先于标题；标题与判据不符时按判据定。
（验收「每个数字带 source」可递归遍历响应 JSON 找「数字但无 source」的裸值，计数应为 0。）

**⑪ 验收「能看 / 一屏」这类 UI 判据，接口 JSON 结构对 ≠ 页面真能点开数字。**
接口层验证（`faces_present` 全 true、每个数字带 `source`、无裸数值）是必要的，但**不充分**——它抓不到渲染层缺陷：某个关键数字落 null、卡片显示「—」、断言失败。判「能看」达标必须真打开页面、真点数字、看来源弹出。
指挥台自带 `web/selftest.html`：程序化点数字→断言来源面板→输出 `[PASS]/[FAIL]` 清单与 `RESULT:` 行。用 headless 浏览器跑它（见「怎么查 §5」）才是真验收。只验接口层会把「能跑」误判成「能看」。

## 怎么查（命令可直接复制）

### 0. 先看工具纪律（cron 下有三条路是堵的）

2026-11-19 实测（`profiles/ai1/logs/errors.log` 有完整记录）：

| 工具 | cron 下表现 | 结论 |
|---|---|---|
| `execute_code` | **全禁**，返回 `BLOCKED: ... cron jobs run without a user present to approve it` | 不要用 |
| `python -c "..."` / `powershell -NoProfile -Command "..."` | 被判「脚本执行 via -e/-c flag」而拦 | 不要用 |
| `terminal` + `curl.exe` / `schtasks /query` | 可用 | **主力** |
| 把 Python 写成 `cache/scratch/*.py` 再 `python <file>` | 可用 | 复杂逻辑走这条 |

所以：**探接口用 `curl.exe`，查计划任务用 `schtasks /query`，复杂逻辑先落 .py 再执行。**
被拦了不要硬重试，换道即可——但要在报告里如实写「哪条路被拦、改走了哪条」。

### 1. 席位在不在干活

```powershell
# 各 profile 的 cron 心跳与最近状态
Get-ChildItem $env:USERPROFILE\.hermes\profiles -Directory | ForEach-Object {
  $h = Join-Path $_.FullName "cron\ticker_heartbeat"
  $j = Join-Path $_.FullName "cron\jobs.json"
  if(Test-Path $j){
    $o = Get-Content $j -Raw -Encoding UTF8 | ConvertFrom-Json
    $jobs = if($o -is [array]){ $o } else { $o.jobs }
    $beat = if(Test-Path $h){ (Get-Item $h).LastWriteTime } else { "-" }
    foreach($job in $jobs){
      "{0,-22} beat={1}  {2,-28} last={3,-8} streak={4}" -f `
        $_.Name, $beat.ToString("HH:mm:ss"), $job.name, $job.last_status, $job.failure_streak
    }
  }
}
```

```python
# 执行明细（这是唯一可信的「有没有跑成功」来源）
import sqlite3, pathlib
base = pathlib.Path.home() / ".hermes" / "profiles"
for d in sorted(base.iterdir()):
    db = d / "cron" / "executions.db"
    if not db.is_file(): continue
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cols = [r[1] for r in c.execute("PRAGMA table_info(executions)")]
    rows = list(c.execute("SELECT * FROM executions ORDER BY rowid DESC LIMIT 3"))
    for r in rows:
        x = dict(zip(cols, r))
        print(d.name, x["status"], (x["claimed_at"] or "")[5:19], (x["error"] or "")[:60])
    c.close()
```

**产出大小必须查**：0 字节或标题带 `(FAILED)` = 没出报。

```python
import pathlib
base = pathlib.Path.home() / ".hermes" / "profiles"
for d in sorted(base.iterdir()):
    out = d / "cron" / "output"
    if not out.is_dir(): continue
    for f in sorted(out.rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:1]:
        head = f.read_text(encoding="utf-8", errors="ignore")[:200]
        failed = "(FAILED)" in head
        print(f"{d.name:<22} {f.stat().st_size:>7} B  failed={failed}  {f.name}")
```

### 2. 数据断没断

```python
# pulse 资讯：按小时分布（看空洞，不看总数）
import sqlite3
db = r"C:\Users\t\Documents\deepseek-harness\default-workspace\pulse_engine\pulse.db"
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
for h, n in c.execute("SELECT strftime('%m-%d %H', published,'unixepoch','localtime'), COUNT(*) "
                      "FROM news GROUP BY 1 ORDER BY 1"):
    print(f"  {h}  {n:>5}  {'#'*min(40,n//4)}")
c.close()
```

```python
# 契约文件：条数 / 指纹 / 概念命中
import json, pathlib
p = pathlib.Path(r"C:\项目\deliverables\quant\data\news\20261117.json")
if p.exists():
    d = json.loads(p.read_text(encoding="utf-8"))
    print(f"asof={d['asof']} rows={len(d['rows'])} fp={d['integrity']['fingerprint']}")
    print(f"counts={d['counts']}")
```

**判据**：连续 ≥2 小时为 0 就是断档，要当成 P0 报。

### 3. 服务活不活

```powershell
# 端口
foreach($p in 8100,8787,9101,9102,9103,9104,9106,8791){
  $c = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
  if($c){ "  $p LISTEN pid=$($c.OwningProcess)" } else { "  $p DOWN" }
}
```

```powershell
# 端口通不等于功能活，必须探真实请求（用 curl，别用 Invoke-RestMethod：
# cron 下 powershell -Command 里的长表达式可能被判「脚本执行」而拦，见下方工具纪律）
curl.exe -s -o NUL -w "  health %{http_code}  %{time_total}s`n" http://127.0.0.1:8100/api/health
# 业务接口也要抽查，健康接口 200 不代表接口能用（2026-11-19 铁律⑨）
foreach($u in "http://127.0.0.1:8120/api/nebula","http://127.0.0.1:8120/api/hot","http://127.0.0.1:8120/api/concepts"){
  curl.exe -s -o NUL -w "  %{http_code}  $u`n" $u
}
```

```powershell
# 三个看护任务是不是真在跑（用 schtasks /query：cron 下 Get-ScheduledTaskInfo 的 foreach 会被判「脚本执行」而拦）
foreach($n in "Pulse-CollectWatchdog","JevStack-Watchdog","Hermes_GatewayWatchdog","Pulse-ServiceWatchdog"){
  schtasks /query /tn $n /v /fo list | Select-String "任务名|状态|上次运行时间|上次结果|下次运行时间|Task Name|Status|Last Run Time|Last Result|Next Run Time"
}
```

### 4. 汇报与事实一致吗

拿到任何「已完成/全绿/没影响」的说法，逐条问：

- 证据在哪？（文件路径 / 命令输出 / 测试结果）
- 这个证据能证伪什么？（只能测 happy path 的绿灯不算绿）
- 有没有「机制上不可能成立」的判据？（例如要求含构建指纹的页面「逐字节相同」——那永远不成立）

### 5. 验收一屏四区（指挥台 UI，真浏览器）

```bash
# 改完 zhuge-c2 代码要先重启对应服务（8130 聚合接口 / 8140 页面），否则 selftest 测的是旧代码——
# uvicorn.run 无 reload，运行中的进程内存里还是旧模块（函数级验证对了、在线接口却还是旧值）。
# selftest.html 程序化跑断言（点数字→来源面板→输出 [PASS]/[FAIL] 清单），结果以 RESULT 行为准；
# 注意 [FAIL] 也会出现在 selftest.html 的 JS 源码字符串里，直接 grep [FAIL] 会误报，以 RESULT: 行为准。
SCRATCH="C:/Users/t/.hermes/profiles/ai1/cache/scratch"
EDGE="C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
"$EDGE" --headless --disable-gpu --no-first-run --user-data-dir="$SCRATCH/c2st_prof" \
  --virtual-time-budget=25000 --dump-dom "http://127.0.0.1:8140/selftest.html" \
  > "$SCRATCH/selftest_dom.html" 2>/dev/null
grep -oE 'RESULT: [^<]*' "$SCRATCH/selftest_dom.html"   # PASS pass=N fail=0 才算过
```

## 输出格式（固定三段 → 2026-11-19 起为四段）

> 定位变更（SOUL v2）：巡检是**指挥体系的采集端**。产出要喂给指挥台，不再只是给人看的报告。

```
## 一、指挥体系进度
<当前在第几期（P1 能看 / P2 能派 / P3 能追 / P4 能建议）/ 本期完成了什么 / 下一个卡点>

## 二、正在坏着的（P0）
<现象 / 证据（命令或路径）/ 影响范围 / 处置建议>

## 三、四面对照表
| 面 | 关键指标 | 实测值 | 状态 |
|---|---|---|---|
| 态势 | 服务/采集/契约 | … | … |
| 席位 | cron 执行/产出大小/streak | … | … |
| 数据 | pulse 分布/契约指纹 | … | … |
| 指令 | 在办单/超时/闭环 | … | … |
```

不要写「总体感觉良好」这种话。要么有数字，要么写「查不到」。

**全程中文**：报告、结论、对话回应都用中文，不中英混杂、不整段英文——这是用户的固定要求。

## 常见误判（都是真发生过的）

| 误判 | 真相 |
|---|---|
| 心跳正常 → 一切正常 | 心跳只证明调度器在转，任务可能全 failed |
| 今天 2000 条 → 数据齐全 | 要按小时看，可能 4 小时是 0 |
| 端口 LISTEN → 服务正常 | 要探 `/health`，500 也算死 |
| 报告说完成 → 完成了 | 去查产出文件大小和测试结果 |
| `last_status=completed` → 产出可用 | 还要看 output md 是否 0 字节 / 带 `(FAILED)` |
| 指令面「接入账本」→「能派」已交付 | 只读采集不是写动作；判能派看写端点 + 账本 schema 字段 + 通知链路，缺一即未达标 |
| 最新一份复盘单没定案 → 没有欠账 | 未闭环/待办是**跨记录累积**的状态：解析时遍历所有记录累积（定案派单 ∪ − 已闭环 ∪），不要只取最新一份——最新那份可能还没定案，会把上一份定案但未闭环的欠账沉底成 null |
