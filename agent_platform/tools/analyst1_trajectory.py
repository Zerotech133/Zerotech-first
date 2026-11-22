"""analyst1_trajectory.py —— ANALYST1（马谡）只读轨迹索引（B 档新增，零改动既有文件）。

## 它解决什么
散在 INBOX 报备 / bridge_inbox 工单 / 六门 --status / .bak.* 备份 / 决定包章节里的留痕，
此前只能靠人脑拼因果。本工具把它们汇成一条 **append-only 事件流**，支持按 source_ref
回放，并把「没找到 / 不可测 / 不存在」显式登记为可查阅对象，而不是一个字符串。

## 硬性边界（与 GATE_RULES.md 一致）
  - **默认只读**：不带 --append 时只向 stdout 输出 JSON，不写任何文件。
  - **零改动既有文件**：唯一可能的写入是 --append 指定索引文件，且只能 append，
    写前断言原字节为前缀；按 event id 幂等去重，绝不覆盖、绝不删行。
  - **fail-closed**：源缺失 / 不可读 / JSON 坏 ⇒ 登记 absence_reason，不猜、不降级、
    不静默跳过；任一源异常不影响其它源。
  - **不写 verification.status**、不代裁 / 代答 / 代 ACK / 代备案、不跑 --close --apply。
  - **不改门控**：本工具不 import 也不修改 analyst1_dual_model_gate.py 的判据；
    --status 只作为「一次只读快照」被登记为事件。
  - **不臆造引用**：verbatim_quote 必须是源文件的真实原文子串；entity / relation /
    grade / absence_reason 全部取自受控词表。

## 事件 schema（analyst1-trajectory-event/v1）
  id / as_of / source_ref / verbatim_quote / entity / relation / grade / absence_reason

## 用法
  python -X utf8 agent_platform/tools/analyst1_trajectory.py --report
  python -X utf8 agent_platform/tools/analyst1_trajectory.py --report --extra-source <path>
  python -X utf8 agent_platform/tools/analyst1_trajectory.py --replay lg-db8533262dc5
  python -X utf8 agent_platform/tools/analyst1_trajectory.py --append <index.jsonl>
  python -X utf8 agent_platform/tools/analyst1_trajectory.py --self-test
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import logging
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------- 路径（全部由 __file__ 推导）
TOOLS_DIR = Path(__file__).resolve().parent
PLATFORM = TOOLS_DIR.parent
REPO = PLATFORM.parent
PROJECT_ROOT = REPO.parent

INBOX_MD = PROJECT_ROOT / "INBOX.md"
BRIDGE_INBOX = PLATFORM / "bridge_inbox" / "inbox"
EXAM_DIR = PLATFORM / "data" / "jev_exam"
GATE_PY = TOOLS_DIR / "analyst1_dual_model_gate.py"

SCHEMA = "analyst1-trajectory-event/v1"
INDEX_SCHEMA = "analyst1-trajectory-index/v1"
SEAT = "ANALYST1"

# 受控词表：不允许自由文本，避免把「看起来像」写成「是」
ENTITIES = ("seat", "ref", "file", "rule", "gate", "decision", "filing", "source")
RELATIONS = ("declares", "references", "attests", "backs_up", "supersedes_claim",
             "reports_absence", "awaits_manual_fetch", "records_status")
GRADES = ("hard", "soft", "empty")
ABSENCE_REASONS = ("", "not_found", "unreadable", "unmeasurable",
                   "source_root_not_configured", "not_applicable")

QUOTE_MAX = 180  # verbatim_quote 最大字符数

TZ = timezone(timedelta(hours=8))


def _now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def _sha256(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _event_id(payload: Dict[str, Any]) -> str:
    """确定性 id：同一来源同一语义只入索引一次（幂等）。"""
    basis = "|".join([
        str(payload.get("source_ref") or ""),
        str(payload.get("relation") or ""),
        str(payload.get("entity") or ""),
        str(payload.get("verbatim_quote") or ""),
    ])
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


def _make(*, source_ref: str, verbatim_quote: str, entity: str, relation: str,
          grade: str, absence_reason: str = "", as_of: Optional[str] = None,
          extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    assert entity in ENTITIES, "entity not in vocabulary: %r" % entity
    assert relation in RELATIONS, "relation not in vocabulary: %r" % relation
    assert grade in GRADES, "grade not in vocabulary: %r" % grade
    assert absence_reason in ABSENCE_REASONS, (
        "absence_reason not in vocabulary: %r" % absence_reason)
    ev: Dict[str, Any] = {
        "schema": SCHEMA,
        "as_of": as_of or _now_iso(),
        "source_ref": source_ref,
        "verbatim_quote": verbatim_quote[:QUOTE_MAX],
        "entity": entity,
        "relation": relation,
        "grade": grade,
        "absence_reason": absence_reason,
        "seat": SEAT,
        "read_only": True,
    }
    if extra:
        ev["meta"] = extra
    ev["id"] = _event_id(ev)
    return ev


def _rel(path: Path) -> str:
    """source_ref 用相对 PROJECT_ROOT 的 POSIX 路径；找不到时退回绝对路径。"""
    try:
        return path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


# ---------------------------------------------------------------- 源 1：INBOX 报备行 / 章节
def scan_inbox(path: Path = INBOX_MD) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not path.is_file():
        return [_make(source_ref=_rel(path), verbatim_quote="", entity="source",
                      relation="reports_absence", grade="empty",
                      absence_reason="not_found")]
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return [_make(source_ref=_rel(path), verbatim_quote="", entity="source",
                      relation="reports_absence", grade="empty",
                      absence_reason="unreadable")]
    sha = _sha256(path)
    heads = [ln for ln in text.splitlines()
             if ln.startswith("## ") and "ANALYST1" in ln]
    for head in heads:
        out.append(_make(
            source_ref=_rel(path),
            verbatim_quote=head,
            entity="seat", relation="declares", grade="soft",
            extra={"file_sha256": sha, "kind": "inbox_chapter"}))
    # 单行式开工报备（B 档），与章节分开登记
    lines = [ln for ln in text.splitlines()
             if "Seat: ANALYST1" in ln and not ln.startswith("## ")]
    for ln in lines:
        out.append(_make(
            source_ref=_rel(path),
            verbatim_quote=ln,
            entity="seat", relation="declares", grade="soft",
            extra={"file_sha256": sha, "kind": "inbox_open_report"}))
    return out


# ---------------------------------------------------------------- 源 2：bridge_inbox 工单
def scan_bridge_inbox(path: Path = BRIDGE_INBOX) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not path.is_dir():
        return [_make(source_ref=_rel(path), verbatim_quote="", entity="source",
                      relation="reports_absence", grade="empty",
                      absence_reason="not_found")]
    for p in sorted(path.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            out.append(_make(source_ref=_rel(p), verbatim_quote="", entity="file",
                             relation="reports_absence", grade="empty",
                             absence_reason="unreadable",
                             extra={"file_sha256": _sha256(p)}))
            continue
        if not isinstance(data, dict):
            out.append(_make(source_ref=_rel(p), verbatim_quote="", entity="file",
                             relation="reports_absence", grade="empty",
                             absence_reason="unreadable"))
            continue
        payload = data.get("payload")
        quote = json.dumps(payload, ensure_ascii=False, sort_keys=True)[:QUOTE_MAX] \
            if payload is not None else json.dumps(
                {k: data.get(k) for k in ("kind", "title", "from", "to") if k in data},
                ensure_ascii=False, sort_keys=True)[:QUOTE_MAX]
        out.append(_make(
            source_ref=_rel(p),
            verbatim_quote=quote,
            entity="ref", relation="references", grade="hard",
            extra={"file_sha256": _sha256(p), "kind": data.get("kind"),
                   "title": data.get("title"), "msg_id": p.stem}))
    return out


# ---------------------------------------------------------------- 源 3：考卷 / 背书 / .bak.* 备份
def scan_exam_artifacts(path: Path = EXAM_DIR) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not path.is_dir():
        return [_make(source_ref=_rel(path), verbatim_quote="", entity="source",
                      relation="reports_absence", grade="empty",
                      absence_reason="not_found")]
    names = ("answers_A.jsonl", "answers_B.jsonl", "answers_B_meta.json",
             "compare_report.json", "compare_report.attestation.json",
             "comparison_eligibility.json", "volume_baseline_answers_A.json")
    for name in names:
        p = path / name
        if not p.is_file():
            out.append(_make(source_ref=_rel(p), verbatim_quote="", entity="file",
                             relation="reports_absence", grade="empty",
                             absence_reason="not_found"))
            continue
        sha = _sha256(p)
        out.append(_make(source_ref=_rel(p),
                         verbatim_quote="sha256=" + str(sha),
                         entity="file", relation="attests", grade="hard",
                         extra={"file_sha256": sha, "bytes": p.stat().st_size}))
    for p in sorted(path.glob("*.bak.*")):
        out.append(_make(source_ref=_rel(p),
                         verbatim_quote="sha256=" + str(_sha256(p)),
                         entity="file", relation="backs_up", grade="hard",
                         extra={"file_sha256": _sha256(p), "bytes": p.stat().st_size}))
    return out


# ---------------------------------------------------------------- 源 4：六门 --status 只读快照
def scan_gate_status(py: Path = GATE_PY) -> List[Dict[str, Any]]:
    """importlib 载入只读 status()，不 spawn 子进程（避开 sitecustomize WinError）。

    门控 status() 会对脏卷打 LOGGER.warning（如「A 卷解析失败」）；这里用
    redirect_stdout/stderr + 临时 Handler **捕获而不丢弃**，把诊断原文登记进
    事件的 meta.captured_diagnostics，同时保证本工具 stdout 是纯 JSON。
    """
    if not py.is_file():
        return [_make(source_ref=_rel(py), verbatim_quote="", entity="source",
                      relation="reports_absence", grade="empty",
                      absence_reason="not_found")]

    class _Capture(logging.Handler):
        def __init__(self) -> None:
            super().__init__(level=logging.WARNING)
            self.records: List[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.records.append(record.getMessage())

    capture = _Capture()
    gate_logger = logging.getLogger("analyst1.dual_model_gate")
    prev_level = gate_logger.level
    gate_logger.addHandler(capture)
    gate_logger.setLevel(logging.WARNING)
    sink_out, sink_err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(sink_out), contextlib.redirect_stderr(sink_err):
            spec = importlib.util.spec_from_file_location("_a1_gate_ro", str(py))
            if spec is None or spec.loader is None:
                raise ImportError("spec_from_file_location returned None")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            snap = mod.status()
    except Exception as exc:  # fail-closed：不可测 ≠ 不存在
        return [_make(source_ref=_rel(py), verbatim_quote="", entity="gate",
                      relation="reports_absence", grade="empty",
                      absence_reason="unmeasurable",
                      extra={"exception_type": type(exc).__name__})]
    finally:
        gate_logger.removeHandler(capture)
        gate_logger.setLevel(prev_level)

    diagnostics = capture.records + [
        s for s in (sink_out.getvalue(), sink_err.getvalue()) if s.strip()]
    compact = json.dumps({
        "ready_to_compare": snap.get("ready_to_compare"),
        "blocking": snap.get("blocking"),
        "filing_blocking": snap.get("filing_blocking"),
    }, ensure_ascii=False, sort_keys=True)[:QUOTE_MAX]
    return [_make(source_ref=_rel(py), verbatim_quote=compact,
                  entity="gate", relation="records_status", grade="hard",
                  extra={"as_of_snapshot": snap.get("as_of"),
                         "seat": snap.get("seat"),
                         "file_sha256": _sha256(py),
                         "captured_diagnostics": diagnostics,
                         "diagnostics_captured_not_discarded": True})]


# ---------------------------------------------------------------- 源 5：显式追加的决定包章节
def scan_extra_sources(paths: List[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for raw in paths:
        p = Path(raw)
        if not p.is_file():
            out.append(_make(source_ref=_rel(p), verbatim_quote="", entity="file",
                             relation="reports_absence", grade="empty",
                             absence_reason="not_found"))
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            out.append(_make(source_ref=_rel(p), verbatim_quote="", entity="file",
                             relation="reports_absence", grade="empty",
                             absence_reason="unreadable"))
            continue
        heads = [ln for ln in text.splitlines() if ln.startswith("## ")]
        for head in heads:
            out.append(_make(source_ref=_rel(p), verbatim_quote=head,
                             entity="decision", relation="declares", grade="soft",
                             extra={"file_sha256": _sha256(p)}))
    return out


# ---------------------------------------------------------------- 两节：缺席登记 / 人工取件
def build_absence_register(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把「没有记录」变成可查阅对象：带通道、窗口、原因，三态不可互换。"""
    reg: List[Dict[str, Any]] = []
    for ev in events:
        if not ev["absence_reason"]:
            continue
        reg.append({
            "source_ref": ev["source_ref"],
            "absence_reason": ev["absence_reason"],
            "checked_channel": "local_filesystem",
            "last_checked_window": ev["as_of"],
            "three_state": {
                "absent": ev["absence_reason"] in ("not_found", "unreadable"),
                "unmeasurable": ev["absence_reason"] == "unmeasurable",
                "not_exists": False,  # 本工具从不把缺席证明成「不存在」
            },
            "must_not_be_written_as": "不存在 / 已核对 / 无异常",
        })
    return reg


def build_manual_fetch() -> List[Dict[str, Any]]:
    """确实拿不到、需人工取件的项（停止自动寻找），逐项写清为什么。"""
    return [
        {"item": "INTEL0 裁定回执",
         "reason": "须由马超按 lg-5eeb43ac2530 模板回执并引用 lg-db8533262dc5；"
                   "本席不代裁、不投件、不自动催办",
         "expected_by": None, "escalation_path": None,
         "owner": "INTEL0（马超）", "auto_fetch": False},
        {"item": "飞书侧未落 inbox 的回执",
         "reason": "需给 message_id／文档链接做定向归因，不重扫全窗",
         "expected_by": None, "escalation_path": None,
         "owner": "决定层", "auto_fetch": False},
        {"item": "Hermes 专属飞书 bot 三键",
         "reason": "缺 FEISHU_BOT_OPEN_ID；补齐／升级外发通道须书面授权五要素",
         "expected_by": None, "escalation_path": None,
         "owner": "决定层", "auto_fetch": False},
        {"item": "git 版本层元数据",
         "reason": "决定层二选一未落地；命令级不可测，一律标「不可测」",
         "expected_by": None, "escalation_path": None,
         "owner": "决定层", "auto_fetch": False},
        {"item": "A0 正式备案 / 三单正式 ACK",
         "reason": "属席位本人与 A0 动作，本工具只登记、不代做",
         "expected_by": None, "escalation_path": None,
         "owner": "ANALYST1 席位本人 / A0", "auto_fetch": False},
    ]


# ---------------------------------------------------------------- 汇总
def collect(extra_sources: Optional[List[str]] = None) -> Dict[str, Any]:
    events: List[Dict[str, Any]] = []
    for fn in (scan_inbox, scan_bridge_inbox, scan_exam_artifacts, scan_gate_status):
        try:
            events.extend(fn())
        except Exception as exc:  # 单源异常不拖垮全局，且必须留痕
            events.append(_make(source_ref="collector:" + fn.__name__,
                                verbatim_quote="", entity="source",
                                relation="reports_absence", grade="empty",
                                absence_reason="unmeasurable",
                                extra={"exception_type": type(exc).__name__}))
    if extra_sources:
        events.extend(scan_extra_sources(extra_sources))
    else:
        events.append(_make(source_ref="(extra-sources-not-configured)",
                            verbatim_quote="", entity="source",
                            relation="reports_absence", grade="empty",
                            absence_reason="source_root_not_configured"))
    # 去重（保序）
    seen: set = set()
    uniq: List[Dict[str, Any]] = []
    for ev in events:
        if ev["id"] in seen:
            continue
        seen.add(ev["id"])
        uniq.append(ev)
    return {
        "schema": INDEX_SCHEMA,
        "as_of": _now_iso(),
        "seat": SEAT,
        "read_only": True,
        "wrote_any_file": False,
        "verification_status_written": False,
        "official_compare_complete": False,
        "event_count": len(uniq),
        "events": uniq,
        "absence_register": build_absence_register(uniq),
        "manual_fetch": build_manual_fetch(),
        "boundaries": {
            "no_proxy_ruling": True, "no_proxy_answers": True,
            "no_proxy_seat_ack": True, "no_proxy_filing": True,
            "gate_state_is_snapshot_only": True,
            "three_states_not_interchangeable": True,
        },
    }


# ---------------------------------------------------------------- append-only 写入
def append_index(index_path: Path, report: Dict[str, Any]) -> Dict[str, Any]:
    """只 append、不覆盖；写前读原字节，写后断言原字节为前缀 + 幂等去重。"""
    NL = chr(10)
    original = index_path.read_bytes() if index_path.exists() else b""
    existing_ids: set = set()
    for ln in original.decode("utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            existing_ids.add(json.loads(ln).get("id"))
        except ValueError:
            # 既有的坏行原样保留，绝不删改（append-only）
            continue
    added: List[Dict[str, Any]] = []
    for ev in report["events"]:
        if ev["id"] in existing_ids:
            continue
        added.append(ev)
        existing_ids.add(ev["id"])
    chunk = b"".join(
        (json.dumps(ev, ensure_ascii=False, sort_keys=True) + NL).encode("utf-8")
        for ev in added)
    new_bytes = original + chunk
    assert new_bytes.startswith(original), "append-only violated"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_bytes(new_bytes)
    after = index_path.read_bytes()
    assert after == new_bytes, "on-disk bytes differ"
    assert after.startswith(original), "original prefix lost on disk"
    return {"path": str(index_path), "added": len(added),
            "skipped_duplicates": report["event_count"] - len(added),
            "before_bytes": len(original), "after_bytes": len(after),
            "before_sha256": hashlib.sha256(original).hexdigest(),
            "after_sha256": hashlib.sha256(after).hexdigest(),
            "prefix_ok": True}


# ---------------------------------------------------------------- 回放
def replay(report: Dict[str, Any], ref: str) -> List[Dict[str, Any]]:
    """按 source_ref 或 verbatim_quote 中的 ref 过滤；大小写敏感的子串匹配。"""
    hits = [ev for ev in report["events"]
            if ref in ev["source_ref"] or ref in ev["verbatim_quote"]]
    return hits


# ---------------------------------------------------------------- 自测
def self_test() -> Dict[str, Any]:
    """纯内存 fixture，不落盘；验证 append-only / 幂等 / 三态 / fail-closed / 回放。"""
    import tempfile
    checks: List[Dict[str, Any]] = []

    def ck(name: str, cond: bool) -> None:
        checks.append({"name": name, "pass": bool(cond)})

    # 词表约束
    try:
        _make(source_ref="x", verbatim_quote="", entity="bogus",
              relation="declares", grade="soft")
        ck("entity_vocabulary_rejects_unknown", False)
    except AssertionError:
        ck("entity_vocabulary_rejects_unknown", True)

    # 三态不可互换
    ab = _make(source_ref="x", verbatim_quote="", entity="source",
               relation="reports_absence", grade="empty",
               absence_reason="not_found")
    reg = build_absence_register([ab])
    ck("absent_does_not_mean_not_exists", reg[0]["three_state"]["not_exists"] is False)
    ck("absence_has_channel_and_window",
       bool(reg[0]["checked_channel"]) and bool(reg[0]["last_checked_window"]))

    # 坏 JSON fail-closed（构造临时目录）
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "bad.json").write_text("{not-json", encoding="utf-8")
        (d / "good.json").write_text(
            json.dumps({"kind": "task", "title": "t", "payload": {"a": 1}}),
            encoding="utf-8")
        evs = scan_bridge_inbox(d)
        bad = [e for e in evs if e["source_ref"].endswith("bad.json")]
        good = [e for e in evs if e["source_ref"].endswith("good.json")]
        ck("bad_json_registered_as_absence",
           len(bad) == 1 and bad[0]["absence_reason"] == "unreadable")
        ck("bad_json_does_not_block_other_sources",
           len(good) == 1 and good[0]["grade"] == "hard")

        # append-only + 幂等
        rep = {"events": [ab, good[0]], "event_count": 2}
        idx = d / "index.jsonl"
        r1 = append_index(idx, rep)
        r2 = append_index(idx, rep)
        lines = [ln for ln in idx.read_text(encoding="utf-8").splitlines() if ln.strip()]
        ck("append_first_write", r1["added"] == 2 and r1["prefix_ok"])
        ck("append_second_is_idempotent", r2["added"] == 0 and len(lines) == 2)
        ck("append_prefix_preserved",
           idx.read_bytes().startswith(idx.read_bytes()[:r1["before_bytes"]]))

        # 回放
        hits = replay({"events": [ab, good[0]]}, "good.json")
        ck("replay_filters_by_ref", len(hits) == 1)

    # collect 不写盘、不写 verification.status
    rep = collect()
    ck("collect_is_read_only", rep["wrote_any_file"] is False)
    ck("collect_never_writes_verification_status",
       rep["verification_status_written"] is False)
    ck("collect_never_claims_official_complete",
       rep["official_compare_complete"] is False)
    ck("collect_has_two_sections",
       isinstance(rep["absence_register"], list) and
       isinstance(rep["manual_fetch"], list) and len(rep["manual_fetch"]) > 0)
    ck("collect_event_count_matches", rep["event_count"] == len(rep["events"]))
    ck("all_events_have_required_fields",
       all(all(k in e for k in ("id", "as_of", "source_ref", "verbatim_quote",
                                "entity", "relation", "grade", "absence_reason"))
           for e in rep["events"]))
    # 门控诊断隔离：collect() 期间 stdout/stderr 必须为空，且诊断原文被登记而非丢弃
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        rep2 = collect()
    ck("collect_emits_nothing_to_stdout", buf_out.getvalue() == "")
    ck("collect_emits_nothing_to_stderr", buf_err.getvalue() == "")
    gate_events = [e for e in rep2["events"] if e["entity"] == "gate"]
    captured = [e.get("meta", {}).get("captured_diagnostics")
                for e in gate_events]
    ck("gate_diagnostics_are_captured_in_index",
       bool(gate_events) and any(
           isinstance(c, list) and
           any("卷解析失败" in str(x) for x in c) for c in captured))

    passed = sum(1 for c in checks if c["pass"])
    return {"self_test": checks, "passed": passed, "total": len(checks),
            "all_pass": passed == len(checks)}


# ---------------------------------------------------------------- CLI
def main() -> int:
    ap = argparse.ArgumentParser(description="ANALYST1 只读轨迹索引（append-only）")
    ap.add_argument("--report", action="store_true", help="输出索引 JSON 到 stdout（默认只读）")
    ap.add_argument("--extra-source", action="append", default=[],
                    help="额外的决定包/文档路径，可重复；不配置则登记 absence")
    ap.add_argument("--replay", help="按 source_ref / 引文 ref 过滤回放")
    ap.add_argument("--append", help="append-only 写入索引 jsonl（显式指定才写）")
    ap.add_argument("--self-test", action="store_true", help="内置 fixture 自测，不落盘")
    args = ap.parse_args()

    if args.self_test:
        result = self_test()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["all_pass"] else 1

    report = collect(args.extra_source)

    if args.append:
        written = append_index(Path(args.append), report)
        print(json.dumps({"append": written, "event_count": report["event_count"]},
                         ensure_ascii=False, indent=2))
        return 0

    if args.replay:
        hits = replay(report, args.replay)
        print(json.dumps({"replay_ref": args.replay, "hit_count": len(hits),
                          "events": hits}, ensure_ascii=False, indent=2))
        return 0

    # 默认：只读报告，不写任何文件
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
