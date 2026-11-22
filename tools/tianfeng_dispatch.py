# -*- coding: utf-8 -*-
"""田丰派工回执台账（dispatch-live）。

用途：田丰把拆好的任务派给部门/AI worker 后，落一条 JSONL 回执，便于
`/api/tianfeng` 工作流区块与属性页显示"派给谁/状态/超期/卡点"。

边界：
- 只写 `work/tianfeng_dispatch.jsonl`（可 --path 覆盖）；不写生产数据、不发消息；
- 台账 append-only；状态机 dispatched → accepted → done / blocked；
- L2 动作（生产/客户消息/资金/审批/宿主机）不得由本工具放行，仍报老田。

用法：
  python -X utf8 tools/tianfeng_dispatch.py --to "研发部/DEV1" --task K-xxx \
      --acceptance "测试通过+回滚点" --due 2026-10-30 --status dispatched
  python -X utf8 tools/tianfeng_dispatch.py --list [--json]
  python -X utf8 tools/tianfeng_dispatch.py --to ... --dry-run      # 只判不写（t61）
  python -X utf8 tools/tianfeng_dispatch.py --replay               # 时点回放既有台账（只读）
  python -X utf8 tools/tianfeng_dispatch.py --my-open --by 研发部/ARCH1          # 我名下还欠什么（只读）
  python -X utf8 tools/tianfeng_dispatch.py --self-report <id> --status done --evidence <ref> --by DEV1
  python -X utf8 tools/tianfeng_dispatch.py --self-report-sweep --by DEV1 --from <csv:id,status,evidence>
      自报三态：done / blocked / disputed（aborted 不在内，作废仍需 A0/ARCH1 走 --close）
  python -X utf8 tools/tianfeng_dispatch.py --close <id> --status done --evidence <ref>   # dry-run
  python -X utf8 tools/tianfeng_dispatch.py --close <id> --status done --evidence <ref> --apply
      关单=追加 status_event 行（原行不动）；done 限 本人/A0/ARCH1，aborted 限 A0/ARCH1
  门开关：--gate off|warn|block，或环境变量 TIANFENG_GATE（默认取 dev_role_rules.json 的 phase=warn）
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _repo_paths import repo_root  # noqa: E402

REPO = repo_root(HERE)
DEFAULT_PATH = REPO / "work" / "tianfeng_dispatch.jsonl"
VALID_STATUS = ("dispatched", "accepted", "done", "blocked", "aborted", "disputed")   # aborted=t62；disputed=t63（归属争议，待 A0/ARCH1 裁决）
# 2026-11-18 t63：收件人可自报的目标状态（aborted 不在内 —— 作废只给 A0/ARCH1）
SELF_REPORT_STATUS = ("done", "blocked", "disputed")
DISPUTED_RESOLVERS = ("A0", "ARCH1", "TIANFENG", "田丰")
# 2026-11-18 t62：终态集合与"关闭"可用目标（blocked 是受阻、不是终态）
TERMINAL_STATUS = ("done", "aborted")
CLOSABLE_STATUS = ("done", "aborted")
STATUS_EVENT_SCHEMA = "tianfeng_dispatch/status_event/v1"
CLOSE_STRICT_ENV = "TIANFENG_CLOSE_STRICT"
CLOSERS_ANY = ("A0", "ARCH1", "TIANFENG", "田丰")   # done 的上级代确认者
CLOSERS_ABORT = ("A0", "ARCH1", "TIANFENG", "田丰")  # aborted 只给上级
# 2026-11-18 t61 WO-DEV-ROLE-GATE：派单门（与 devtask 同一份规则，不另造第二份）。
# off|warn|block，默认 warn（只告警不拒收）；block 才在写台账**之前**拒收。
GATE_ENV = "TIANFENG_GATE"
GATE_MODES = ("off", "warn", "block")
ROLE_RULES = REPO / "agent_platform" / "config" / "dev_role_rules.json"
DEFAULT_WINDOW_DAYS = 7
DEFAULT_MAX_PER_WINDOW = 8
DEFAULT_GRACE_DAYS = 0


def _read(path: Path) -> list:
    rows = []
    if not path.exists():
        return rows
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict):
            rows.append(d)
    return rows


def _load_gate() -> dict:
    """读门配置：默认取 dev_role_rules.json（与 devtask 同一份）；缺失/坏 JSON → 不启用。

    phase 优先级：环境变量 TIANFENG_GATE > 配置里的 phase > warn。
    """
    try:
        cfg = json.loads(ROLE_RULES.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001  缺文件/坏 JSON → 不启用（fail-safe，不因配置损坏阻断派单）
        return {"enabled": False, "phase": "off"}
    if not isinstance(cfg, dict):
        return {"enabled": False, "phase": "off"}
    phase = str(cfg.get("phase") or "warn").strip().lower()
    env = str(os.environ.get(GATE_ENV) or "").strip().lower()
    if env in GATE_MODES:
        phase = env
    if phase not in GATE_MODES:
        phase = "warn"
    cfg["phase"] = phase
    cfg["enabled"] = phase != "off"
    cfg["window_days"] = int(cfg.get("window_days") or DEFAULT_WINDOW_DAYS)
    cfg["max_per_window"] = int(cfg.get("max_per_window") or DEFAULT_MAX_PER_WINDOW)
    cfg["grace_days"] = int(cfg.get("grace_days") or DEFAULT_GRACE_DAYS)
    return cfg


def _seat_of(to: str) -> str:
    """`研发部/ARCH1` → `ARCH1`；`A0` → `A0`。"""
    return str(to or "").rsplit("/", 1)[-1].strip().upper()


def _counters(seat: str, rows: list, cfg: dict, now=None) -> dict:
    """算该席两个口径：`active_open`（未过期且仍 open）与 `window`（最近 window_days 新增）。

    ``rows`` 是本台账既有行（不含本次待写行）。纯函数，便于回放。
    """
    now_d = now or date.today()
    grace = timedelta(days=int(cfg.get("grace_days") or 0))
    win = timedelta(days=int(cfg.get("window_days") or DEFAULT_WINDOW_DAYS))
    active = window = 0
    for r in rows or []:
        if _seat_of(r.get("to")) != seat:
            continue
        try:
            at = datetime.fromisoformat(str(r.get("at") or "")[:19]).date()
        except ValueError:
            at = None
        if at is not None and (now_d - at) <= win:
            window += 1
        if str(r.get("status") or "") not in ("dispatched", "accepted"):
            continue
        du = None
        try:
            du = datetime.strptime(str(r.get("due") or ""), "%Y-%m-%d").date()
        except ValueError:
            du = None
        if du is not None and du < (now_d - grace):
            continue                      # 已过期 = 历史欠账，不算"有效在制"（否则永久卡死）
        active += 1
    return {"active_open": active, "window": window}


def check(to: str, task: str, note: str = "", rows: list = None,
          cfg: dict = None, now=None) -> tuple:
    """派单门判定（纯函数）：返回 ``(warnings, blocked, hits)``。

    hits 每项 ``{"id","rule","detail","roster"}``，拒收/告警时打印「哪条规则、怎么算出来的」。
    """
    cfg = cfg if isinstance(cfg, dict) else _load_gate()
    if not cfg.get("enabled"):
        return [], False, []
    seat = _seat_of(to)
    seats = cfg.get("seats") if isinstance(cfg.get("seats"), dict) else {}
    spec = next((v for k, v in seats.items() if k.upper() == seat), None)
    if not isinstance(spec, dict):
        return [], False, []              # 非研发席（如 A0/QA1）不在本门管辖
    counters = _counters(seat, rows if rows is not None else _read(Path(DEFAULT_PATH)),
                         cfg, now)
    text = "%s %s %s" % (task or "", note or "", to or "")
    warnings, hits = [], []

    # ① 速率：最近 window_days 天给同一人的新增派单数
    cap_win = int(spec.get("max_per_window") or cfg.get("max_per_window") or DEFAULT_MAX_PER_WINDOW)
    if counters["window"] >= cap_win:
        hits.append({"id": "%s-RATE" % seat, "rule": "max_per_window",
                     "detail": "最近 %d 天已派 %d 单（上限 %d）"
                               % (cfg["window_days"], counters["window"], cap_win),
                     "roster": "避免单点积压：同一收件人 %d 天内派单上限 %d"
                                 % (cfg["window_days"], cap_win)})
        warnings.append("派单门：%s 最近 %d 天已派 %d 单，达上限 %d（先消化再加）"
                        % (seat, cfg["window_days"], counters["window"], cap_win))

    # ② 存量：有效在制（未过期）
    # 存量上限：派单侧默认关闭（dispatch_stock_cap=0）。台账无闭环 → 存量≈近几天派单量，
    # 与速率门重复；devtask 侧的 max_inflight 用的 tasks.json 有闭环，仍然有效。
    cap_open = int(cfg.get("dispatch_stock_cap") or spec.get("dispatch_stock_cap") or 0)
    if cap_open and counters["active_open"] >= cap_open:
        hits.append({"id": "%s-CAP" % seat, "rule": "max_inflight",
                     "detail": "有效在制 %d / 上限 %d（已过期的历史单不计）"
                               % (counters["active_open"], cap_open),
                     "roster": "dev_roster.md 每席在制上限 %d" % cap_open})
        warnings.append("派单门：%s 有效在制 %d 已达上限 %d"
                        % (seat, counters["active_open"], cap_open))

    # ③ 职责 deny：复用 devtask 的判定（同一份规则文件，不复制匹配逻辑）
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("devtask_for_gate", HERE / "devtask.py")
        _dt = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_dt)
        _w, _b, _h = _dt._role_gate_check(task + " " + note, seat, rules=cfg,
                                          inflight={seat: counters["active_open"]})
        for h in _h or []:
            if h.get("rule") == "deny":
                hits.append(h)
                warnings.append("派单门：%s %s" % (seat, h.get("detail", "")))
    except Exception as exc:  # noqa: BLE001  devtask 不可用只降级，不阻断
        warnings.append("派单门：职责规则不可用（%s），本轮只判速率/存量" % type(exc).__name__)

    blocked = bool(hits) and cfg.get("phase") == "block"
    return warnings, blocked, hits


def append(to: str, task: str, acceptance: str = "", due: str = "",
           note: str = "", status: str = "dispatched",
           path: Path | None = None) -> dict:
    """追加一条派工回执；参数不合法直接抛 ValueError（失败可见）。"""
    to = str(to or "").strip()
    task = str(task or "").strip()
    if not to or not task:
        raise ValueError("派工必须提供 to（接收方）与 task（任务/工单）")
    if status not in VALID_STATUS:
        raise ValueError("status 必须是 %s" % (VALID_STATUS,))
    if due:
        try:
            datetime.strptime(due, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("due 格式须 YYYY-MM-DD") from exc
    # 2026-11-18 t61：派单门（默认 warn）。拒收发生在**写台账之前**，不落脏行。
    # 计数按**本次要写的台账**（p）算 —— 用 --path 指向另一个台账时不串源。
    p = Path(path) if path else DEFAULT_PATH
    gate_cfg = _load_gate()
    gate_hits, gate_note = [], ""
    if gate_cfg.get("enabled"):
        g_warn, g_block, gate_hits = check(to, task, note, rows=fold(_read(p)), cfg=gate_cfg)
        for w in g_warn:
            print("[warn] dispatch-gate: %s（phase=%s）"
                  % (w, gate_cfg.get("phase")), file=sys.stderr)
        if gate_hits:
            gate_note = "；".join("%s(%s: %s)" % (h["id"], h["rule"], h.get("detail", ""))
                                  for h in gate_hits)
        if g_block:
            raise ValueError(
                "派单门（phase=block）拒收 to=%s：%s\n依据：%s\n"
                "——台账未写入；如属例外，加 --gate warn 或 desc 写 职责例外=<来源>"
                % (to, "；".join(g_warn or []),
                   "；".join(h.get("roster", "") for h in gate_hits if h.get("roster"))))
    entry = {
        "schema": "tianfeng_dispatch/v1",
        "id": "dsp-%s-%04d" % (time.strftime("%Y%m%d-%H%M%S"), random.randint(0, 9999)),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "to": to, "task": task, "acceptance": acceptance, "due": due,
        "status": status, "note": note,
    }
    if gate_hits:                     # 只在命中时落 gate 字段，干净单字段集不变
        entry["gate"] = {"phase": gate_cfg.get("phase"), "hits": gate_hits,
                        "summary": gate_note}
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def fold(rows: list) -> list:
    """把 status_event 行折叠进目标行：返回**有效视图**（不改原行）。

    - 原生行：`schema=tianfeng_dispatch/v1`，带 id/status；
    - 事件行：`schema=tianfeng_dispatch/status_event/v1`，含 id/from/to/by/at/evidence；
    - 后写覆盖先写（同一 id 多次 close 时，最后一条生效）；
    - 事件行本身不出现在返回列表里（它们是审计轨迹，不是派单）。
    """
    eff = {}
    order = []
    events = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if str(r.get("schema") or "") == STATUS_EVENT_SCHEMA:
            events.append(r)
            continue
        rid = str(r.get("id") or "")
        if rid and rid not in eff:
            order.append(rid)
        if rid:
            eff[rid] = dict(r)
    for ev in events:
        rid = str(ev.get("id") or "")
        if rid in eff:
            eff[rid]["status"] = str(ev.get("to") or eff[rid].get("status"))
            hist = list(eff[rid].get("status_history") or [])
            hist.append({"from": ev.get("from"), "to": ev.get("to"),
                         "by": ev.get("by"), "at": ev.get("at"),
                         "evidence": ev.get("evidence"), "note": ev.get("note"),
                         # t63：本人自报标记；老事件行没有该字段 → None（向后兼容）
                         "self_reported": ev.get("self_reported")})
            eff[rid]["status_history"] = hist
    return [eff[i] for i in order]


def my_open(by: str, path: Path | None = None) -> dict:
    """某席位名下未决的派单（含日期/到期/主题），供收件人逐条过。只读。

    "未决" = 折叠后状态 ∈ {dispatched, accepted, blocked}，且收件席位匹配（`研发部/DEV1`、
    `研发部/DEV1（CC）`、`直属参谋长线/A0` 都算命中同一席）。
    """
    p = Path(path) if path else DEFAULT_PATH
    want = str(by or "").strip().upper()
    # 席位归一：研发部/ARCH1 → ARCH1，研发部/DEV1（CC） → DEV1（与 to 侧同口径）
    want = want.rsplit("/", 1)[-1].split("（")[0].split("(")[0].strip()
    rows = fold(_read(p))
    today = time.strftime("%Y-%m-%d")
    mine = []
    for r in rows:
        if str(r.get("status") or "") not in ("dispatched", "accepted", "blocked"):
            continue
        seat = str(r.get("to") or "").rsplit("/", 1)[-1].strip().upper()
        seat = seat.split("（")[0].split("(")[0].strip()      # 去掉（CC）后缀
        if want and want != seat:
            continue
        due = str(r.get("due") or "")
        mine.append({"id": r.get("id"), "to": r.get("to"), "at": str(r.get("at") or "")[:10],
                     "due": due, "status": r.get("status"),
                     "overdue_days": ((datetime.strptime(today, "%Y-%m-%d")
                                       - datetime.strptime(due, "%Y-%m-%d")).days
                                      if due and due < today else 0),
                     "task": r.get("task") or "", "note": r.get("note") or ""})
    mine.sort(key=lambda x: (-x["overdue_days"], x["at"]))
    return {"by": by, "path": str(p), "count": len(mine), "items": mine}


def self_report(dispatch_id: str, status: str, evidence: str = "", by: str = "",
                note: str = "", path: Path | None = None, apply: bool = False) -> dict:
    """收件人对**自己名下**的一条派单自报状态（done / blocked / disputed）。

    - `done` 事件行标 `self_reported: true`（与 A0/ARCH1 代确认区分）
    - `aborted` 不接受（作废只给 A0/ARCH1，t62 界线）
    - `disputed` = "这条不该算我的"，等 A0/ARCH1 裁决
    - 只有收件席位本人可报；A0/ARCH1 也可代报 done/blocked（代报不标 self_reported）
    """
    p = Path(path) if path else DEFAULT_PATH
    rows = _read(p)
    eff = {str(r.get("id")): r for r in fold(rows)}
    tid = str(dispatch_id or "").strip()
    status = str(status or "").strip().lower()
    by = str(by or os.environ.get("AGENT_NAME") or "unknown").strip()
    evidence = str(evidence or "").strip()
    warnings, reject = [], ""
    if tid not in eff:
        reject = "台账里没有 id=%s" % tid
    elif status not in SELF_REPORT_STATUS:
        reject = ("status 只能 %s%s" % (SELF_REPORT_STATUS,
                  "；aborted 需 A0/ARCH1 走 --close" if status == "aborted" else ""))
    elif status == "done" and not evidence:
        reject = "自报 done 必须给 --evidence（commit/文件/一句话凭证），否则等于把账做平"
    elif status == "disputed" and not str(note or "").strip():
        reject = "自报 disputed 必须给 --note（说明为什么不该算你的）"
    else:
        cur = str(eff[tid].get("status") or "")
        owner_seat = str(eff[tid].get("to") or "").rsplit("/", 1)[-1].strip().upper()
        owner_seat = owner_seat.split("（")[0].split("(")[0].strip()
        who = by.upper()
        is_owner = (who == owner_seat) or who.endswith("/" + owner_seat)
        is_resolver = who.split("/")[-1] in [x.upper() for x in DISPUTED_RESOLVERS]
        if cur in TERMINAL_STATUS:
            reject = "id=%s 已是终态 %s" % (tid, cur)
        elif status == "disputed" and not (is_owner or is_resolver):
            reject = "disputed 只能由收件席位本人（%s）或 A0/ARCH1 提出" % owner_seat
        elif not (is_owner or is_resolver):
            msg = "自报只能针对自己名下：%s 不是收件席位 %s" % (by, owner_seat)
            if os.environ.get("TIANFENG_REPORT_STRICT") == "1":
                reject = msg
            else:
                warnings.append(msg + "（warn：未拒收）")
    if reject:
        return {"ok": False, "dry_run": not apply, "rejected": reject,
                "warnings": warnings, "event": None}
    self_flag = str(eff[tid].get("to") or "").rsplit("/", 1)[-1].strip().upper()
    self_flag = self_flag.split("（")[0].split("(")[0].strip()
    ev = {
        "schema": STATUS_EVENT_SCHEMA,
        "id": tid, "from": str(eff[tid].get("status") or ""), "to": status,
        "by": by, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "evidence": evidence, "note": note,
        # 本人给自己名下报的才标 true；A0/ARCH1 代报保持 false（可区分"核实"与"自述"）
        "self_reported": bool(by.upper().split("/")[-1] == self_flag),
    }
    if apply:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return {"ok": True, "dry_run": not apply, "event": ev, "warnings": warnings,
            "rejected": ""}


def _parse_sweep_csv(text: str) -> list:
    """解析自报清单 CSV：`id,status,evidence`（首行可为表头）。容错：多余列并进 evidence。"""
    out = []
    text = str(text or "").lstrip("\ufeff")          # 兼容 Excel/PS 导出的 UTF-8 BOM
    for i, line in enumerate(text.splitlines()):
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        parts = [x.strip() for x in line.split(",")]
        if i == 0 and parts and parts[0].lower() in ("id", "派单id"):
            continue
        if len(parts) < 2:
            out.append({"id": parts[0] if parts else "", "status": "", "evidence": "",
                        "bad": "列数不足（需 id,status[,evidence]）"})
            continue
        out.append({"id": parts[0], "status": parts[1].lower(),
                    "evidence": ",".join(parts[2:]).strip(), "bad": ""})
    return out


def self_report_sweep(by: str, csv_text: str, path: Path | None = None,
                      apply: bool = False) -> dict:
    """批量自报：逐行预判 → 汇总；**默认 dry-run**，`apply=True` 才逐条追加事件行。"""
    rows_in = _parse_sweep_csv(csv_text)
    results = []
    for item in rows_in:
        if item.get("bad"):
            results.append({"id": item["id"], "accept": False, "reason": item["bad"]})
            continue
        r = self_report(item["id"], item["status"], item["evidence"], by=by,
                        note="（批量自报）", path=path, apply=apply)
        results.append({"id": item["id"], "status": item["status"],
                        "accept": bool(r.get("ok")),
                        "reason": r.get("rejected") or "；".join(r.get("warnings") or []) or "ok"})
    ok = sum(1 for x in results if x["accept"])
    return {"by": by, "total": len(results), "accepted": ok,
            "rejected": len(results) - ok, "dry_run": not apply, "results": results}


def close(dispatch_id: str, status: str, evidence: str, by: str = "",
          note: str = "", path: Path | None = None, apply: bool = False) -> dict:
    """把一条派单关到终态（done/aborted）：**追加状态事件行**，原行不动。

    返回 ``{"ok","dry_run","event","warnings","rejected"}``；``rejected`` 非空表示拒收（未写）。
    """
    p = Path(path) if path else DEFAULT_PATH
    rows = _read(p)
    eff = {str(r.get("id")): r for r in fold(rows)}
    tid = str(dispatch_id or "").strip()
    status = str(status or "").strip().lower()
    by = str(by or os.environ.get("AGENT_NAME") or "unknown").strip()
    evidence = str(evidence or "").strip()
    warnings, reject = [], ""

    if tid not in eff:
        reject = "台账里没有 id=%s" % tid
    elif status not in CLOSABLE_STATUS:
        reject = "status 只能 %s（blocked 是受阻态，不走 close）" % (CLOSABLE_STATUS,)
    elif not evidence:
        reject = "必须给 --evidence（文件/commit/任务 id），否则等于把账做平"
    else:
        cur = str(eff[tid].get("status") or "")
        if cur in TERMINAL_STATUS:
            reject = "id=%s 已是终态 %s，不能再关闭（要改只能追加 reopened）" % (tid, cur)
        if not reject:
            owner = str(eff[tid].get("to") or "").rsplit("/", 1)[-1].strip().upper()
            who = by.upper()
            if status == "aborted" and who not in [x.upper() for x in CLOSERS_ABORT]:
                msg = "作废需 A0/ARCH1：--by %s 越权（本条只作废他人任务）" % by
                if os.environ.get(CLOSE_STRICT_ENV) == "1":
                    reject = msg
                else:
                    warnings.append(msg + "（warn：未拒收）")
            if status == "done" and who not in [x.upper() for x in CLOSERS_ANY] \
                    and who != owner:
                msg = "关闭者 %s 既不是收件席位 %s，也不是 A0/ARCH1" % (by, owner)
                if os.environ.get(CLOSE_STRICT_ENV) == "1":
                    reject = msg
                else:
                    warnings.append(msg + "（warn：未拒收）")
    if reject:
        return {"ok": False, "dry_run": not apply, "rejected": reject,
                "warnings": warnings, "event": None}

    ev = {
        "schema": STATUS_EVENT_SCHEMA,
        "id": tid, "from": str(eff[tid].get("status") or ""), "to": status,
        "by": by, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "evidence": evidence, "note": note,
    }
    if apply:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return {"ok": True, "dry_run": not apply, "event": ev, "warnings": warnings,
            "rejected": ""}


def summary(path: Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_PATH
    rows = fold(_read(p))          # t62：状态事件折叠后的有效视图
    today = time.strftime("%Y-%m-%d")
    open_rows = [r for r in rows if r.get("status") in ("dispatched", "accepted")]
    blocked = [r for r in rows if r.get("status") == "blocked"]
    done = [r for r in rows if r.get("status") == "done"]
    overdue = [r for r in open_rows
               if r.get("due") and str(r.get("due")) < today]
    return {"path": str(p), "total": len(rows),
            "open": len(open_rows), "blocked": len(blocked), "done": len(done),
            "aborted": sum(1 for r in rows if r.get("status") == "aborted"),
            # t63：归属争议单列 —— 它不是"在制"也不是"做完"，是"待裁决"
            "disputed": sum(1 for r in rows if r.get("status") == "disputed"),
            "overdue": overdue[-10:], "recent": rows[-8:],
            "by_to": {t: sum(1 for r in open_rows if r.get("to") == t)
                      for t in {r.get("to") for r in open_rows}}}


def _replay(path: Path | None = None, limit: int = 0, as_json: bool = False) -> int:
    """时点回放：按台账时间顺序，用"该行写入之前"的计数判门（只读，不写任何东西）。"""
    cfg = _load_gate()
    p = Path(path) if path else DEFAULT_PATH
    rows = fold(_read(p))      # t63：状态事件行不是派单，回放前先折叠（否则它们会被当成 to=done 的派单）
    rows.sort(key=lambda r: str(r.get("at") or ""))
    hist, flagged = [], []
    for r in rows:
        try:                              # 评估时点 = 该行自己的日期（时点回放，不是"按今天回看"）
            _now = datetime.fromisoformat(str(r.get("at") or "")[:19]).date()
        except ValueError:
            _now = None
        warns, blocked, hits = check(r.get("to"), r.get("task"), r.get("note"),
                                     rows=hist, cfg=cfg, now=_now)
        if hits:
            flagged.append({"id": r.get("id"), "to": r.get("to"),
                            "task": r.get("task"), "hits": hits, "blocked": blocked})
        hist.append(r)
    if limit:
        rows = rows[:limit]
    out = {"phase": cfg.get("phase"), "enabled": cfg.get("enabled"),
           "rule_file": str(ROLE_RULES), "total": len(rows),
           "flagged": len(flagged),
           "rate": round(len(flagged) / len(rows), 4) if rows else None,
           "items": flagged}
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    print("[dispatch-gate] phase=%s enabled=%s 规则=%s"
          % (out["phase"], out["enabled"], ROLE_RULES))
    print("[dispatch-gate] 回放 %d 条，命中 %d 条（%.1f%%）%s"
          % (out["total"], out["flagged"], 100 * (out["rate"] or 0),
             "，block 会拒收" if out["phase"] == "block" else "，warn 只告警"))
    for it in flagged[:40]:
        print("  - %s → %s  %s" % (it["id"], it["to"], (it["task"] or "")[:50]))
        for h in it["hits"]:
            print("      · %s (%s) %s｜%s" % (h["id"], h["rule"], h.get("detail", ""),
                                               h.get("roster", "")))
    return 0


def _dry_run(args, path) -> int:
    """只判不写：打印门结论（含 counters），不落台账。"""
    cfg = _load_gate()
    rows = _read(Path(path) if path else DEFAULT_PATH)
    warns, blocked, hits = check(args.to, args.task, args.note, rows=rows, cfg=cfg)
    seat = _seat_of(args.to)
    cnt = _counters(seat, rows, cfg) if cfg.get("enabled") else {}
    print(json.dumps({"ok": True, "dry_run": True, "phase": cfg.get("phase"),
                      "seat": seat, "counters": cnt, "warnings": warns,
                      "hits": hits, "blocked": blocked},
                     ensure_ascii=False, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="田丰派工回执台账（append-only JSONL）")
    ap.add_argument("--to", default="", help="接收方（部门/AI worker）")
    ap.add_argument("--task", default="", help="任务/工单号/一句话")
    ap.add_argument("--acceptance", default="", help="验收标准")
    ap.add_argument("--due", default="", help="期望完成日 YYYY-MM-DD")
    ap.add_argument("--status", default="dispatched", choices=VALID_STATUS)
    ap.add_argument("--note", default="")
    ap.add_argument("--path", default="", help="台账路径（默认 work/tianfeng_dispatch.jsonl）")
    ap.add_argument("--list", action="store_true", help="查看回执摘要")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    ap.add_argument("--gate", default="", choices=("", "off", "warn", "block"),
                    help="覆盖门 phase（默认取 dev_role_rules.json / TIANFENG_GATE）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只判不写：打印门结论，不落台账")
    ap.add_argument("--replay", action="store_true",
                    help="回放既有台账（时点口径），只读：看会拦几条")
    ap.add_argument("--limit", type=int, default=0, help="回放上限条数")
    ap.add_argument("--close", default="", help='关单：--close <id> --status done|aborted --evidence <ref> [--by 席位]（默认 dry-run，--apply 才写）')
    ap.add_argument("--evidence", default="", help='关闭依据（文件/commit/任务 id），必填')
    ap.add_argument("--by", default="", help='关闭者席位（缺省取 AGENT_NAME）')
    ap.add_argument("--apply", action="store_true", help="真的追加事件行（默认只 dry-run）")
    ap.add_argument("--my-open", action="store_true",
                    help="列出 --by 席位名下未决派单（只读）")
    ap.add_argument("--self-report", default="",
                    help="收件人自报：--self-report <id> --status done|blocked|disputed [--evidence|--note]")
    ap.add_argument("--self-report-sweep", action="store_true",
                    help="批量自报：配合 --by 与 --from <csv:id,status,evidence>（默认 dry-run）")
    ap.add_argument("--from", dest="csv_path", default="", help="批量自报的 CSV 路径")
    args = ap.parse_args(argv)
    p = Path(args.path) if args.path else None
    if args.gate:
        os.environ[GATE_ENV] = args.gate
    if args.my_open:
        r = my_open(args.by, p)
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
        else:
            print("[my-open] %s：名下未决 %d 条（%s）" % (r["by"] or "全部", r["count"], r["path"]))
            for it in r["items"]:
                od = ("超期 %d 天" % it["overdue_days"]) if it["overdue_days"] else "未到期"
                print("  %s  %s  due=%s %-9s %s"
                      % (it["id"], it["at"], it["due"] or "-", od, (it["task"] or "")[:52]))
                if it["note"]:
                    print("      note: %s" % it["note"][:80])
            print("  → 逐条用 --self-report <id> --status done|blocked|disputed 回执；"
                  "或写 CSV 用 --self-report-sweep --from <csv>")
        return 0
    if args.self_report or args.self_report_sweep:
        if args.self_report_sweep:
            if not args.csv_path:
                print("批量自报需 --from <csv>"); return 2
            try:
                csv_text = Path(args.csv_path).read_text(encoding="utf-8")
            except OSError as exc:
                print("CSV 读不到：%s" % exc); return 2
            r = self_report_sweep(args.by, csv_text, p, apply=args.apply)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=1))
            else:
                print("[sweep] by=%s 共 %d 条：可接受 %d / 拒收 %d%s"
                      % (r["by"], r["total"], r["accepted"], r["rejected"],
                         "【dry-run，未写入】" if r["dry_run"] else "【已写入】"))
                for it in r["results"]:
                    print("  %s %s %s%s" % ("OK " if it["accept"] else "NO ", it["id"],
                                            it.get("status") or "",
                                            "" if it["accept"] else "  ← " + it["reason"]))
            return 0 if not r["rejected"] else 1
        r = self_report(args.self_report, args.status, args.evidence, by=args.by,
                        note=args.note, path=p, apply=args.apply)
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
        elif not r.get("ok"):
            print("拒收：%s" % r.get("rejected"))
        else:
            ev = r["event"]
            print("[self-report] %s %s -> %s (by=%s%s) %s"
                  % (ev["id"], ev["from"], ev["to"], ev["by"],
                     "，本人自报" if ev.get("self_reported") else "，代报",
                     "【dry-run，未写入】" if r["dry_run"] else "【已写入】"))
            for w in r.get("warnings") or []:
                print("  [warn] %s" % w)
        return 0 if r.get("ok") else 2
    if args.close:
        r = close(args.close, args.status, args.evidence, by=args.by,
                   note=args.note, path=p, apply=args.apply)
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
        elif not r.get("ok"):
            print("拒收：%s" % r.get("rejected"))
        else:
            print("[close] %s %s -> %s (by=%s) %s"
                  % (r["event"]["id"], r["event"]["from"], r["event"]["to"],
                     r["event"]["by"], "[dry-run，未写入]" if r["dry_run"] else "[已写入]"))
            for w in r.get("warnings") or []:
                print("  [warn] %s" % w)
        return 0 if r.get("ok") else 2
    if args.replay:
        return _replay(p, args.limit, args.json)
    if args.dry_run:
        return _dry_run(args, p)
    if args.list:
        s = summary(p)
        if args.json:
            print(json.dumps(s, ensure_ascii=False, indent=1))
        else:
            print("total=%d open=%d blocked=%d done=%d overdue=%d path=%s"
                  % (s["total"], s["open"], s["blocked"], s["done"],
                     len(s["overdue"]), s["path"]))
            for r in s["recent"]:
                print("- %s [%s] %s → %s due=%s" % (r.get("id"), r.get("status"),
                                                    r.get("task"), r.get("to"), r.get("due")))
        return 0
    try:
        e = append(args.to, args.task, args.acceptance, args.due,
                   args.note, args.status, p)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, "entry": e}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
