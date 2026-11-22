# -*- coding: utf-8 -*-
"""ANALYST1 双模型对照闭环门控器（只读优先 / 失败关闭 / 幂等）。

背景
----
2026-11-19 马谡（ANALYST1）已完成 B 侧 100 题答卷并把「双模型对照机制提案 v1」
投给 INTEL0（马超）商定、抄送 A0 备案。老田口谕要求推进三项：
  1. 马超回执 lg-db8533262dc5 并裁定「声明档不可用时降级模型能否进正式对照」；
     若不允，B 侧 100 题须标预跑或按新模型重跑。
  2. A 侧交卷后跑 `tools/jev_exam.py --compare` 出对照报告；商定完成后向 A0 补正式备案。
  3. 三单正式 ACK/consume 需席位本人动作（工具语义下现为 waiting_seat）。

本工具**不代马超裁定、不代 A 侧答卷、不代席位本人做决定层 ACK**，只把三条
外部依赖做成「前置一到即一键闭环、不到位就失败关闭并如实列出负责人」的门控。

六个门控
--------
  ruling          马超对 lg-db8533262dc5 的裁定（allow / deny / undetermined / absent）
  answers_A       A 侧 100 题答卷齐备且字段合法
  answers_B       B 侧 100 题答卷齐备且字段合法（与 A 卷同判据）
  b_eligibility   B 卷口径（official / pilot_not_official / pending_ruling）
  three_receipts  三单已由席位本人正式 ACK（ledger 非 waiting_seat）
  compare_report  对照报告由本门控全绿时产出并带有效背书

`answers_B` 门控专门防「脏卷被静默吞掉」：`jev_exam.py compare()` 的
`_load_answers()` 按 id 覆盖式容错读取，B 卷被 append 成 200 行 / 100 唯一 id
（或含粘连行）时不会报错，只会得到看似正常的 100 个答案。若此时门控放行，
`--close --apply` 会给脏 B 卷写背书指纹，之后按口谕规范重交 B 卷又导致指纹
失配判 `stale`，正式报告反被作废。故 B 卷规范重交必须**先于** `--close --apply`，
且由本门控硬性判据（而非人工记忆时序）兜底。

`compare_report` 门控专门防「旁路凑绿」：2026-11-19 17:06 有并行进程绕过
本门控直接跑 `jev_exam.py --compare`，在 ruling=absent、answers_A 卷面被
重复追加、三单 waiting_seat 时产出 ok=true 的报告。若只判断「报告文件存在」
就算前置到位，等于让无裁定背书的产物冒充正式对照。故正式报告必须由
`--close --apply` 产出，并写 `compare_report.attestation.json` 记录裁定 id/
结论、B 卷口径与 A、B 卷及报告自身的 sha256；任一文件事后被追加或改动，
指纹失配即判 stale，判据链失效。

裁定解析器只在出现**结构化字段**或**明确关键词**时下结论；文本含矛盾线索或
模棱两可一律返回 undetermined，绝不猜测（防「把不可测写成不存在」）。

用法
----
  python agent_platform/tools/analyst1_dual_model_gate.py                 # status（只读）
  python ... --mark-prerun --ruling-ref <msg_id>            # dry-run
  python ... --mark-prerun --ruling-ref <msg_id> --apply    # 写口径工件（幂等）
  python ... --mark-official --ruling-ref <msg_id> --apply  # 须裁定 allow 或声明档可用
  python ... --close                                        # dry-run 门控
  python ... --close --apply                               # 跑 compare + 生成备案草案
  python ... --ack-plan                                     # 三单席位本人 ACK 待办

默认 status 与所有不带 --apply 的调用均为**只读**；任何写操作都必须显式 --apply。
本工具不写 ~/.hermes 运行态、不改 gateway 状态、不改 verification、不重启服务。

兼容 Python 3.9+（from __future__ import annotations）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TOOLS_DIR = Path(__file__).resolve().parent
REPO = TOOLS_DIR.parents[1]
PLATFORM = REPO / "agent_platform"
EXAM_DIR = PLATFORM / "data" / "jev_exam"
INBOX_DIR = PLATFORM / "bridge_inbox" / "inbox"
LEDGER_PATH = PLATFORM / "bridge_inbox" / "seat_receipt" / "ledger.json"
ELIGIBILITY_PATH = EXAM_DIR / "comparison_eligibility.json"
COMPARE_REPORT_PATH = EXAM_DIR / "compare_report.json"
ATTESTATION_NAME = "compare_report.attestation.json"
ATTESTATION_PATH = EXAM_DIR / ATTESTATION_NAME
ATTESTATION_SCHEMA = "analyst1-compare-attestation/v1"
PROPOSAL_REF = "lg-db8533262dc5"
FILING_COPY_REF = "lg-ab85e1c0a66e"
PROPOSAL_DOC = REPO.parent / "deliverables" / (
    "2026-11-19_马超马谡双模型对照机制_提案_v1.md")
FILING_DRAFT_DOC = REPO.parent / "deliverables" / (
    "2026-11-19_双模型对照_商定完成正式备案_草案.md")
JEV_EXAM_PY = REPO / "tools" / "jev_exam.py"

THREE_IDS = (
    "lg-2a3a55a9712d",   # 13:56 question 三段归口
    "lg-725fd004727a",   # 14:53 task 归因工作流
    "lg-e990e50f7ae2",   # 15:07 task JEV-4 B 侧
)
LEGAL_BIAS = ("bull", "bear", "neutral")
EXAM_GLOB = "exam_*.json"
EXPECTED_QUESTIONS = 100

# 裁定关键词：只在明确命中时下结论；两族同时命中 => undetermined（矛盾，不猜）
ALLOW_PAT = re.compile(
    r"允许|可以进入|可进正式|同意降级|同意进入|allow|approve|permit",
    re.IGNORECASE)
DENY_PAT = re.compile(
    r"不允|不得进入|不可进入|禁止|拒绝|须标预跑|应标预跑|标预跑|重跑|"
    r"deny|disallow|reject|prerun|pilot_only",
    re.IGNORECASE)
STRUCTURED_VERDICT_KEYS = (
    "ruling", "decision", "verdict", "degraded_model_in_official_compare",
    "comparison_ruling",
)
STRUCTURED_ALLOW = ("allow", "allowed", "approve", "approved", "yes", "permit")
STRUCTURED_DENY = ("deny", "denied", "disallow", "reject", "no", "forbid",
                   "pilot_only", "prerun")

LOGGER = logging.getLogger("analyst1.dual_model_gate")

# ------------------------------------------------ A7：证据硬度分级
# hard=原始字节/sha256/结构化判据；soft=单一文本来源；empty=仅缺席声明。
# 只做可观测性增强：不参与 blocking / ready_to_compare 判定，
# 不改变 --close --apply 准入，不自动升格。
EVIDENCE_GRADES = ("hard", "soft", "empty")
GRADE_ORDER = {"hard": 2, "soft": 1, "empty": 0}


def grade_gate(name: str, gate: Dict[str, Any]) -> str:
    """只读判定一门证据的硬度；判据不足一律给更低档，不猜、不升格。"""
    if name in ("answers_A", "answers_B", "compare_report"):
        if gate.get("pass") or gate.get("attested"):
            return "hard"
        return "soft" if gate.get("exists") else "empty"
    if name == "ruling":
        return "hard" if gate.get("verdict") in (
            "allow_degraded", "deny_degraded") else "soft"
    if name == "b_eligibility":
        return "hard" if gate.get("state") in (
            "official", "pilot_not_official") else "soft"
    if name == "three_receipts":
        return "hard" if gate.get("pass") else "soft"
    if name == "filing":
        return "hard" if gate.get("pass") else "soft"
    return "empty"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> Optional[Any]:
    """读 JSON；坏件显式告警后返回 None，绝不静默吞异常。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        LOGGER.warning("读取 JSON 失败 %s: %s: %s", path.name,
                       type(exc).__name__, exc)
        return None


def _atomic_write_json(path: Path, data: Any) -> None:
    """原子写：先写同目录临时文件再 replace，避免半截文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def _norm(value: Any) -> str:
    return str(value or "").strip().lower()


def _sha256_file(path: Path) -> Optional[str]:
    """只读算文件指纹；失败显式告警返回 None，不静默吞异常。"""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        LOGGER.warning("计算 sha256 失败 %s: %s: %s", path.name,
                       type(exc).__name__, exc)
        return None


# ---------------------------------------------------- 对照报告背书（防旁路凑绿）
# 背景：2026-11-19 17:06 有并行进程绕过本门控直接跑 jev_exam.py --compare，
# 产出 ok=true 的 compare_report.json，而此刻 ruling=absent、answers_A 卷面
# 被重复追加（200 行 / 100 唯一 id）、三单 waiting_seat。若 status() 只判断
# 「报告文件存在」就把它算作前置到位，等于让无裁定背书的旁路产物凑绿。
# 故：只有 --close --apply 在本门控全绿时产出、并附带可复核指纹背书工件的
# 报告，才算「对照报告已产出」。背书记录裁定 id/结论、B 卷口径、A/B 卷与
# 报告的 sha256；任一文件事后被追加或改动，指纹即失配，判据链失效。
def write_attestation(gate: Dict[str, Any],
                      exam_dir: Path = EXAM_DIR,
                      report_path: Optional[Path] = None,
                      attestation_path: Optional[Path] = None
                      ) -> Dict[str, Any]:
    """只在 --close --apply 且 --compare 成功后调用；写背书工件。"""
    ruling = gate["gates"]["ruling"]
    eligibility = gate["gates"]["b_eligibility"]
    report = report_path if report_path is not None else (
        exam_dir / "compare_report.json")
    att_path = attestation_path if attestation_path is not None else (
        exam_dir / ATTESTATION_NAME)
    doc = {
        "schema": ATTESTATION_SCHEMA,
        "produced_by": "analyst1_dual_model_gate.py --close --apply",
        "as_of": _now_iso(),
        "seat": "ANALYST1 马谡·军情司",
        "ruling_ref": ruling.get("ruling_ref"),
        "ruling_verdict": ruling.get("verdict"),
        "b_eligibility": eligibility.get("state"),
        "official_compare_permitted": bool(
            eligibility.get("official_compare_permitted")),
        "answers_A_sha256": _sha256_file(exam_dir / "answers_A.jsonl"),
        "answers_B_sha256": _sha256_file(exam_dir / "answers_B.jsonl"),
        "compare_report_sha256": _sha256_file(report),
        "redlines": {"verification_status_written": False,
                     "trading_permitted": False,
                     "strategy_advice_prohibited": True,
                     "filing_submitted": False},
        "evidence_grade_ceiling": gate.get("evidence_grade_ceiling"),
        "conclusion_weight_note": (
            "对照结论重量不得越过最软一环的硬度；hard 仅代表判据可复核，"
            "不代表结论已被批准"),
        "note": "本工件只由门控全绿时的 --close --apply 产出；旁路直接跑 "
                "--compare 的报告无此背书，不算对照前置到位",
    }
    _atomic_write_json(att_path, doc)
    return doc


def check_compare_report(exam_dir: Path = EXAM_DIR,
                         ruling: Optional[Dict[str, Any]] = None,
                         eligibility: Optional[Dict[str, Any]] = None,
                         answers_a: Optional[Dict[str, Any]] = None,
                         report_path: Optional[Path] = None,
                         attestation_path: Optional[Path] = None
                         ) -> Dict[str, Any]:
    """校验对照报告是否有有效背书且与当前门控状态一致；只读。"""
    ruling = ruling if ruling is not None else scan_ruling()
    eligibility = eligibility if eligibility is not None else read_eligibility(exam_dir)
    answers_a = answers_a if answers_a is not None else check_answers_a(exam_dir)
    report = report_path if report_path is not None else (
        exam_dir / "compare_report.json")
    att_path = attestation_path if attestation_path is not None else (
        exam_dir / ATTESTATION_NAME)
    out: Dict[str, Any] = {
        "exists": report.is_file(), "attestation_exists": att_path.is_file(),
        "attested": False, "state": "absent", "problems": [],
        "report_path": str(report), "attestation_path": str(att_path),
    }
    if not out["exists"]:
        out["problems"].append("compare_report_absent")
        return out
    if not out["attestation_exists"]:
        out["state"] = "unattested"
        out["problems"].append("compare_report_unattested")
        return out
    att = _read_json(att_path)
    if not isinstance(att, dict):
        out["state"] = "unattested"
        out["problems"].append("attestation_unreadable")
        return out
    if att.get("schema") != ATTESTATION_SCHEMA:
        out["problems"].append("attestation_schema_mismatch")
    if str(att.get("ruling_ref") or "") != str(ruling.get("ruling_ref") or ""):
        out["problems"].append("attestation_ruling_ref_mismatch")
    if str(att.get("ruling_verdict") or "") != str(ruling.get("verdict") or ""):
        out["problems"].append("attestation_ruling_verdict_mismatch")
    if str(att.get("b_eligibility") or "") != str(eligibility.get("state") or ""):
        out["problems"].append("attestation_eligibility_mismatch")
    if not answers_a.get("pass"):
        out["problems"].append("attestation_answers_A_not_valid")
    for key, name in (("answers_A_sha256", "answers_A.jsonl"),
                      ("answers_B_sha256", "answers_B.jsonl"),
                      ("compare_report_sha256", "compare_report.json")):
        live = _sha256_file(exam_dir / name)
        if live is None or not att.get(key) or live != att[key]:
            out["problems"].append(key + "_mismatch")
    rep = _read_json(report)
    if not isinstance(rep, dict) or rep.get("ok") is not True:
        out["problems"].append("compare_report_not_ok")
    out["attested"] = not out["problems"]
    out["state"] = "attested" if out["attested"] else "stale"
    return out


# ---------------------------------------------------------------- 裁定解析
def _structured_verdict(payload: Dict[str, Any]) -> Optional[str]:
    """优先读取结构化裁定字段；值不在白名单内返回 None（不猜）。"""
    for key in STRUCTURED_VERDICT_KEYS:
        if key not in payload:
            continue
        val = _norm(payload[key])
        if val in STRUCTURED_ALLOW:
            return "allow_degraded"
        if val in STRUCTURED_DENY:
            return "deny_degraded"
        LOGGER.warning("裁定字段 %s 取值无法识别: %r", key, payload[key])
        return None
    return None


def _keyword_verdict(text: str) -> Tuple[str, List[str]]:
    """从自由文本提取裁定；矛盾或未命中一律 undetermined。"""
    allow_hits = sorted({m.group(0) for m in ALLOW_PAT.finditer(text)})
    deny_hits = sorted({m.group(0) for m in DENY_PAT.finditer(text)})
    if allow_hits and deny_hits:
        return "undetermined", allow_hits + deny_hits
    if allow_hits and not deny_hits:
        return "allow_degraded", allow_hits
    if deny_hits and not allow_hits:
        return "deny_degraded", deny_hits
    return "undetermined", []


def scan_ruling(inbox_dir: Path = INBOX_DIR,
                proposal_ref: str = PROPOSAL_REF) -> Dict[str, Any]:
    """扫描 inbox 寻找针对提案的裁定回执；不修改任何文件。

    覆盖两种回执形态：
      A. 新建工单（target=ANALYST1 / source 含 intel0 / 引用 proposal_ref）
      B. 在提案原单 payload 上就地回填结构化裁定字段
    """
    out: Dict[str, Any] = {
        "verdict": "absent", "ruling_ref": None, "evidence": [],
        "candidates": [], "malformed": [], "form": None,
    }
    own_ids = {proposal_ref, FILING_COPY_REF}
    # A8：把「absent」从裸字符串升级为可追溯缺席记录（查过哪个通道、
    # 什么时间窗、实际扫了多少件）；absent 仍不等于 deny，三态不变。
    out["last_checked_window"] = _now_iso()
    out["checked_channel"] = str(inbox_dir)
    out["checked_message_count"] = 0
    if not inbox_dir.is_dir():
        out["malformed"].append("inbox_dir_missing:" + str(inbox_dir))
        out["checked_channel"] = str(inbox_dir)
        return out
    scanned = 0
    for path in sorted(inbox_dir.glob("*.json")):
        scanned += 1
        rec = _read_json(path)
        if not isinstance(rec, dict):
            out["malformed"].append(path.name)
            continue
        payload = rec.get("payload") or {}
        if not isinstance(payload, dict):
            out["malformed"].append(path.name)
            continue
        text = " ".join(str(payload.get(k) or "")
                        for k in ("title", "body", "note", "reply_note"))
        structured = _structured_verdict(payload)
        is_own_proposal = path.stem == proposal_ref
        is_inplace = is_own_proposal and any(
            k in payload for k in STRUCTURED_VERDICT_KEYS)
        source = _norm(rec.get("source"))
        target = _norm(payload.get("target"))
        kind = _norm(rec.get("kind"))
        references = proposal_ref in text or proposal_ref in json.dumps(
            payload, ensure_ascii=False)
        looks_like_reply = (
            "intel0" in source
            or kind in ("question_reply", "decision", "ruling", "reply")
            or (references and target == "analyst1")
        )
        if is_inplace:
            verdict = structured or "undetermined"
            evidence = [k for k in STRUCTURED_VERDICT_KEYS if k in payload]
            out["candidates"].append(
                {"id": path.stem, "form": "inplace", "verdict": verdict})
            out.update({"verdict": verdict, "ruling_ref": path.stem,
                        "evidence": evidence, "form": "inplace"})
            return out
        if path.stem in own_ids or source.startswith("analyst1/"):
            continue
        if not (looks_like_reply and references):
            continue
        if structured:
            verdict, evidence = structured, ["structured_field"]
        else:
            verdict, evidence = _keyword_verdict(text)
        out["candidates"].append(
            {"id": path.stem, "form": "reply", "verdict": verdict,
             "source": rec.get("source"), "target": payload.get("target")})
        # 多条候选且结论不一致时不覆盖为确定值，保持 undetermined
        if out["verdict"] == "absent":
            out.update({"verdict": verdict, "ruling_ref": path.stem,
                        "evidence": evidence, "form": "reply"})
        elif out["verdict"] != verdict:
            out["verdict"] = "undetermined"
            out["evidence"] = out["evidence"] + evidence
    out["checked_message_count"] = scanned
    return out


def _ruling_ref_exists(ref: str, inbox_dir: Path = INBOX_DIR) -> bool:
    """ruling-ref 必须指向 inbox 中真实存在且可解析的工单。"""
    path = inbox_dir / (ref + ".json")
    if not path.is_file():
        return False
    return isinstance(_read_json(path), dict)


# ---------------------------------------------------------------- 门控检查
def _check_answers_volume(side: str, exam_dir: Path) -> Dict[str, Any]:
    """A/B 卷通用完整性检查（判据完全对称，仅问题码前缀按侧区分）。

    文件存在、题数与考卷一致、id 合法且不重复、bias 合法、conf 在 [0,1]。
    粘连行（两个 JSON 挤在一行）由 json.loads 直接判 unparseable；
    重复提交（append 两遍）由 duplicate_ids + row_count_mismatch 拦下。
    """
    if side not in ("A", "B"):
        raise ValueError("side must be A or B, got %r" % side)
    prefix = "answers_" + side
    ans = exam_dir / (prefix + ".jsonl")
    out: Dict[str, Any] = {"pass": False, "exists": ans.is_file(),
                           "rows": 0, "problems": []}
    if not ans.is_file():
        out["problems"].append(prefix + "_missing")
        return out
    exams = sorted(exam_dir.glob(EXAM_GLOB))
    if not exams:
        out["problems"].append("exam_file_missing")
        return out
    exam = _read_json(exams[-1])
    if not isinstance(exam, dict):
        out["problems"].append("exam_file_unreadable")
        return out
    valid_ids = {str(i.get("id")) for i in (exam.get("items") or [])
                 if isinstance(i, dict)}
    expected = len(valid_ids) or EXPECTED_QUESTIONS
    rows: List[Dict[str, Any]] = []
    try:
        for line in ans.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rows.append(json.loads(line))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        LOGGER.warning("%s 卷解析失败: %s: %s", side, type(exc).__name__, exc)
        out["problems"].append(prefix + "_unparseable")
        return out
    out["rows"] = len(rows)
    ids = [str(r.get("id")) for r in rows]
    if len(rows) != expected:
        out["problems"].append("row_count_mismatch")
    if len(set(ids)) != len(ids):
        out["problems"].append("duplicate_ids")
    if not set(ids) <= valid_ids:
        out["problems"].append("unknown_ids")
    if any(_norm(r.get("bias")) not in LEGAL_BIAS for r in rows):
        out["problems"].append("illegal_bias")
    for r in rows:
        try:
            conf = float(r.get("conf"))
        except (TypeError, ValueError) as exc:
            LOGGER.warning("%s 卷 conf 非法 id=%s: %s", side, r.get("id"), exc)
            out["problems"].append("illegal_conf")
            break
        if not 0.0 <= conf <= 1.0:
            out["problems"].append("conf_out_of_range")
            break
    out["pass"] = not out["problems"]
    return out


def check_answers_a(exam_dir: Path = EXAM_DIR) -> Dict[str, Any]:
    """A 卷齐备性（保持对外签名；status 与既有 monkeypatch 均依赖此名字）。"""
    return _check_answers_volume("A", exam_dir)


def check_answers_b(exam_dir: Path = EXAM_DIR) -> Dict[str, Any]:
    """B 卷齐备性：与 A 卷同判据，防 --compare 容错读取静默吞掉脏卷。"""
    return _check_answers_volume("B", exam_dir)


def read_eligibility(exam_dir: Path = EXAM_DIR) -> Dict[str, Any]:
    """B 卷口径工件。文件缺失 = pending_ruling（未裁定，不可进正式对照）。"""
    path = exam_dir / "comparison_eligibility.json"
    if not path.is_file():
        return {"state": "pending_ruling", "path": str(path),
                "official_compare_permitted": False, "exists": False,
                "note": "裁定未到且未标记口径；B 卷不得进正式对照"}
    data = _read_json(path)
    if not isinstance(data, dict):
        return {"state": "undetermined", "path": str(path), "exists": True,
                "official_compare_permitted": False,
                "note": "口径工件不可解析，按失败关闭处理"}
    state = str(data.get("eligibility") or "pending_ruling")
    permitted = state == "official" and bool(
        data.get("official_compare_permitted"))
    return {"state": state, "path": str(path), "exists": True,
            "official_compare_permitted": permitted,
            "ruling_ref": data.get("ruling_ref"),
            "ruling_verdict": data.get("ruling_verdict"),
            "as_of": data.get("as_of")}


def check_three_receipts(ledger_path: Path = LEDGER_PATH) -> Dict[str, Any]:
    """三单是否已由席位本人正式 ACK；waiting_seat 是刻意状态，不代做。"""
    out: Dict[str, Any] = {"pass": False, "items": [], "problems": []}
    data = _read_json(ledger_path)
    if not isinstance(data, dict):
        out["problems"].append("ledger_unreadable")
        return out
    entries = data.get("entries") or {}
    if not isinstance(entries, dict):
        out["problems"].append("ledger_entries_type")
        return out
    for msg_id in THREE_IDS:
        entry = entries.get(msg_id) or {}
        status = str(entry.get("status") or "absent")
        out["items"].append({"msg_id": msg_id, "status": status})
        if status in ("waiting_seat", "claimed", "absent", "failed"):
            out["problems"].append("waiting_seat:" + msg_id)
    out["pass"] = not out["problems"]
    return out


def check_filing(inbox_dir: Path = INBOX_DIR) -> Dict[str, Any]:
    """A0 正式备案是否已投；提案抄送件不算正式备案。"""
    out: Dict[str, Any] = {"pass": False, "proposal_copy": FILING_COPY_REF,
                           "formal_filing_ids": [], "problems": []}
    for path in sorted(inbox_dir.glob("*.json")):
        rec = _read_json(path)
        if not isinstance(rec, dict):
            continue
        payload = rec.get("payload") or {}
        title = str(payload.get("title") or "")
        if ("正式备案" in title or "商定完成" in title) and (
                _norm(payload.get("target")) == "a0"):
            if path.stem != FILING_COPY_REF:
                out["formal_filing_ids"].append(path.stem)
    if not out["formal_filing_ids"]:
        out["problems"].append("formal_filing_absent")
    out["pass"] = bool(out["formal_filing_ids"])
    return out


# ---------------------------------------------------------------- status
def status() -> Dict[str, Any]:
    ruling = scan_ruling()
    answers_a = check_answers_a()
    answers_b = check_answers_b()
    eligibility = read_eligibility()
    receipts = check_three_receipts()
    filing = check_filing()
    compare_report = check_compare_report(
        exam_dir=EXAM_DIR, ruling=ruling, eligibility=eligibility,
        answers_a=answers_a, report_path=COMPARE_REPORT_PATH,
        attestation_path=ATTESTATION_PATH)

    blocking: List[str] = []
    if ruling["verdict"] in ("absent", "undetermined"):
        blocking.append("ruling:" + ruling["verdict"])
    if not answers_a["pass"]:
        blocking.append("answers_A:" + ",".join(answers_a["problems"]))
    if not answers_b["pass"]:
        blocking.append("answers_B:" + ",".join(answers_b["problems"]))
    if eligibility["state"] == "pending_ruling":
        blocking.append("b_eligibility:pending_ruling")
    # 裁定 deny 时必须已标预跑，否则口径与裁定冲突
    if (ruling["verdict"] == "deny_degraded"
            and eligibility["state"] != "pilot_not_official"):
        blocking.append("b_eligibility:deny_but_not_marked_pilot")
    # 裁定 allow 时若被标成预跑，同样不允许进正式对照
    if (ruling["verdict"] == "allow_degraded"
            and eligibility["state"] not in ("official", "pending_ruling")):
        blocking.append("b_eligibility:allow_but_marked_pilot")

    ready_to_compare = not blocking
    filing_blocking = list(blocking)
    if not receipts["pass"]:
        filing_blocking.append("three_receipts:waiting_seat")
    if not compare_report["attested"]:
        filing_blocking.append("compare_report:" + compare_report["state"] +
                               ":" + ",".join(compare_report["problems"]))
    if not filing["pass"]:
        filing_blocking.append("formal_filing_absent")

    return {
        "schema": "analyst1-dual-model-gate-status/v1",
        "seat": "ANALYST1 马谡·军情司",
        "as_of": _now_iso(),
        "proposal_ref": PROPOSAL_REF,
        "gates": {
            "ruling": ruling,
            "answers_A": answers_a,
            "answers_B": answers_b,
            "b_eligibility": eligibility,
            "three_receipts": receipts,
            "compare_report": compare_report,
            "filing": filing,
        },
        "evidence_grades": {
            k: grade_gate(k, v) for k, v in {
                "ruling": ruling, "answers_A": answers_a,
                "answers_B": answers_b, "b_eligibility": eligibility,
                "three_receipts": receipts,
                "compare_report": compare_report, "filing": filing,
            }.items()
        },
        "evidence_grade_ceiling": min(
            (GRADE_ORDER[grade_gate(k, v)] for k, v in {
                "ruling": ruling, "answers_A": answers_a,
                "answers_B": answers_b, "b_eligibility": eligibility,
                "three_receipts": receipts,
                "compare_report": compare_report,
            }.items()), default=0),
        "awaiting": [
            {"item": "ruling", "owner": "INTEL0（马超）",
             "absence_reason": (
                 "not_found" if ruling["verdict"] == "absent"
                 else "not_applicable"),
             "expected_by": None, "escalation_path": None,
             "last_checked_window": ruling.get("last_checked_window"),
             "checked_channel": ruling.get("checked_channel"),
             "checked_message_count": ruling.get("checked_message_count"),
             "auto_remind": False},
            {"item": "three_receipts", "owner": "ANALYST1 席位本人",
             "absence_reason": (
                 "not_applicable" if receipts["pass"] else "not_found"),
             "expected_by": None, "escalation_path": None,
             "auto_remind": False},
            {"item": "filing", "owner": "A0 / 老田",
             "absence_reason": (
                 "not_applicable" if filing["pass"] else "not_found"),
             "expected_by": None, "escalation_path": None,
             "auto_remind": False},
        ],
        "ready_to_compare": ready_to_compare,
        "ready_to_file": ready_to_compare and not filing_blocking,
        "blocking": blocking,
        "filing_blocking": filing_blocking,
        "next_actions": [
            {"owner": "INTEL0（马超）", "item": "ruling",
             "how": "在 bridge_inbox 回执 " + PROPOSAL_REF +
                    "，按催办模板给出 degraded_model_in_official_compare=allow|deny",
             "done": ruling["verdict"] in ("allow_degraded", "deny_degraded")},
            {"owner": "INTEL0（马超 / A 侧）", "item": "answers_A",
             "how": "重新生成干净 100 题 draft 后 "
                    "tools/jev_exam.py --submit A <draft> --replace"
                    "（现有 199 行脏卷当源必被校验拒）",
             "done": answers_a["pass"]},
            {"owner": "ANALYST1（本席）", "item": "answers_B",
             "how": "用已有干净 draft 执行 --submit B <draft> --replace；"
                    "须在裁定到位、并行停写后且先于 --close --apply，"
                    "否则背书记录的卷 sha256 事后失配判 stale",
             "done": answers_b["pass"]},
            {"owner": "ANALYST1（本席，须裁定到位后）", "item": "b_eligibility",
             "how": "--mark-prerun --ruling-ref <回执id> --apply（裁定不允）"
                    " 或 --mark-official --ruling-ref <回执id> --apply（裁定允许）",
             "done": eligibility["state"] != "pending_ruling"},
            {"owner": "ANALYST1 席位本人", "item": "three_receipts",
             "how": "--ack-plan 列出待办；received ≠ ack ≠ decided，本工具不代做",
             "done": receipts["pass"]},
            {"owner": "ANALYST1（本席，门控全绿后）", "item": "compare_report",
             "how": "--close --apply 跑 --compare 并写 compare_report.attestation.json；"
                    "旁路直接跑 --compare 的报告无背书，不算前置到位",
             "done": compare_report["attested"]},
            {"owner": "A0 / 老田", "item": "filing",
             "how": "商定完成且对照报告产出后补正式备案（本工具只生成草案、不投递）",
             "done": filing["pass"]},
        ],
        "boundaries": {
            "hermes_binding": "analyst1:feishu 仍缺专属凭证，保持原阻塞，不与本轮混账",
            "no_proxy_ruling": True,
            "no_proxy_answers_A": True,
            "no_dirty_answers_B": True,
            "no_proxy_seat_ack": True,
        },
    }


# ---------------------------------------------------------------- 口径标记
def mark_eligibility(target_state: str, ruling_ref: str,
                     apply: bool, reason: str = "",
                     exam_dir: Path = EXAM_DIR,
                     inbox_dir: Path = INBOX_DIR) -> Dict[str, Any]:
    """把 B 卷标为 pilot_not_official / official；默认 dry-run，幂等。

    硬闸：ruling_ref 必须指向真实存在的回执工单；裁定 allow 时禁止标预跑；
    标 official 须裁定 allow 或显式 --reason 说明声明档已可用（仍如实登记）。
    """
    out: Dict[str, Any] = {
        "schema": "analyst1-mark-eligibility/v1", "as_of": _now_iso(),
        "target_state": target_state, "ruling_ref": ruling_ref,
        "dry_run": not apply, "ok": False, "path": str(
            exam_dir / "comparison_eligibility.json"),
        "reasons": [],
    }
    if not ruling_ref:
        out["reasons"].append("ruling_ref_required")
        return out
    if not _ruling_ref_exists(ruling_ref, inbox_dir):
        out["reasons"].append("ruling_ref_not_found_in_inbox")
        return out
    ruling = scan_ruling(inbox_dir)
    verdict = ruling["verdict"]
    if target_state not in ("pilot_not_official", "official"):
        out["reasons"].append("unknown_target_state")
        return out
    if target_state == "pilot_not_official":
        # 老田口谕：「若不允，B 侧 100 题须标预跑」。故只有明确 deny 裁定
        # 才允许标预跑；裁定未到/含糊不得擅自标口径，更不得把提案原单
        # 当裁定凭据后把 reason 写成「裁定不允」（汇报失真）。
        if verdict == "allow_degraded":
            out["reasons"].append("ruling_allows_official_cannot_mark_pilot")
            return out
        if verdict != "deny_degraded":
            out["reasons"].append("prerun_requires_deny_ruling")
            return out
    elif verdict != "allow_degraded" and not reason:
        out["reasons"].append(
            "official_requires_allow_ruling_or_explicit_reason")
        return out

    current = read_eligibility(exam_dir)
    if current["exists"] and current["state"] == target_state:
        out.update({"ok": True, "changed": False,
                    "note": "已是目标口径，幂等 no-op"})
        return out
    doc = {
        "schema": "analyst1-comparison-eligibility/v1",
        "side": "B", "seat": "ANALYST1 马谡·军情司", "as_of": _now_iso(),
        "eligibility": target_state,
        "official_compare_permitted": target_state == "official",
        "ruling_ref": ruling_ref,
        "ruling_verdict": verdict,
        "reason": reason or (
            "裁定不允降级模型进正式对照，B 卷仅作预跑，不进正式口径"
            if target_state == "pilot_not_official"
            else ("裁定允许降级模型进正式对照"
                  if verdict == "allow_degraded"
                  else "声明档已可用，按显式 reason 登记正式口径")),
        "exam_answer_file": "answers_B.jsonl",
        "answers_B_meta_modified": False,
        "redlines": {"verification_status_written": False,
                     "trading_permitted": False,
                     "strategy_advice_prohibited": True},
        "note": "本工件是独立口径登记，不改已提交的 answers_B_meta.json 与答卷内容",
    }
    out["document"] = doc
    if not apply:
        out.update({"ok": True, "changed": False,
                    "note": "dry-run：未写任何文件，加 --apply 才落盘"})
        return out
    _atomic_write_json(exam_dir / "comparison_eligibility.json", doc)
    out.update({"ok": True, "changed": True, "note": "口径工件已落盘"})
    return out


# ---------------------------------------------------------------- 闭环
def _run_compare(py_exe: str) -> Dict[str, Any]:
    """调用既有 jev_exam.py --compare；不修改它，超时/非零均如实上报。"""
    try:
        proc = subprocess.run(
            [py_exe, "-X", "utf8", str(JEV_EXAM_PY), "--compare"],
            cwd=str(REPO), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOGGER.warning("调用 --compare 失败: %s: %s", type(exc).__name__, exc)
        return {"ok": False, "error": "compare_invocation_failed:" +
                type(exc).__name__}
    out: Dict[str, Any] = {"ok": proc.returncode == 0,
                           "returncode": proc.returncode,
                           "stdout": (proc.stdout or "").strip()[:400],
                           "stderr": (proc.stderr or "").strip()[:400]}
    try:
        out["parsed"] = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError, AttributeError) as exc:
        LOGGER.warning("--compare 输出不可解析: %s", exc)
        out["parsed"] = None
    if out["parsed"] is not None and not out["parsed"].get("ok", False):
        out["ok"] = False
    return out


def _write_filing_draft(gate: Dict[str, Any],
                        compare: Dict[str, Any]) -> Dict[str, Any]:
    """生成 A0 正式备案**草案**；status=draft、submitted=false，不投递。"""
    lines = [
        "# 双模型对照 · 商定完成正式备案（草案 / 未投递）", "",
        "- status: **draft**", "- submitted: **false**",
        "- as_of: " + _now_iso(),
        "- 提请席位：ANALYST1（马谡·军情司）；收件：A0（主入口）",
        "- 提案原文：" + str(PROPOSAL_DOC),
        "- 裁定回执：ruling_ref=" + str(gate["gates"]["ruling"]["ruling_ref"]) +
        " / verdict=" + str(gate["gates"]["ruling"]["verdict"]),
        "", "## 门控快照", "",
        "```json",
        json.dumps({"ready_to_compare": gate["ready_to_compare"],
                    "ready_to_file": gate["ready_to_file"],
                    "blocking": gate["blocking"],
                    "filing_blocking": gate["filing_blocking"]},
                   ensure_ascii=False, indent=1),
        "```", "",
        "## 对照结果", "",
        "```json",
        json.dumps(compare.get("parsed"), ensure_ascii=False, indent=1),
        "```", "",
        "## 投递前置（未满足不得标为正式备案）", "",
    ]
    for act in gate["next_actions"]:
        lines.append("- [%s] %s — %s（负责人：%s）" % (
            "x" if act["done"] else " ", act["item"], act["how"], act["owner"]))
    lines += ["", "## 边界", "",
        "- 对照报告背书：`compare_report.attestation.json`（裁定 id / 结论 /",
        "  B 卷口径 / A、B 卷与报告 sha256），由本门控全绿时写入。",
        "- 本文件由 `analyst1_dual_model_gate.py --close --apply` 生成，",
        "  **仅草案，未投 bridge_inbox、未升级飞书、未外发**。",
              "- 三单正式 ACK/consume 属席位本人决定层，本工具不代做。",
              "- Hermes `analyst1:feishu` 绑定仍缺专属凭证，保持原阻塞，不混账。",
              "- 红线：不荐股、不下单、不写 verification.status、结论带 as_of。",
              ""]
    FILING_DRAFT_DOC.parent.mkdir(parents=True, exist_ok=True)
    FILING_DRAFT_DOC.write_text("\n".join(lines), encoding="utf-8")
    report = _read_json(COMPARE_REPORT_PATH)
    return {"ok": True, "path": str(FILING_DRAFT_DOC),
            "submitted": False,
            "compare_report_ok": bool(
                isinstance(report, dict) and report.get("ok")),
            "note": "草案已生成；未投递，投递需 A0/席位本人动作"}


def close(apply: bool, py_exe: str = sys.executable) -> Dict[str, Any]:
    """门控全绿才跑 compare + 生成备案草案；否则失败关闭。"""
    gate = status()
    out: Dict[str, Any] = {
        "schema": "analyst1-dual-model-close/v1", "as_of": _now_iso(),
        "dry_run": not apply, "ok": False,
        "ready_to_compare": gate["ready_to_compare"],
        "blocking": gate["blocking"], "filing_blocking": gate["filing_blocking"],
    }
    if not gate["ready_to_compare"]:
        out["error"] = "gate_not_ready"
        out["note"] = "门控未齐，拒绝执行 --compare；不凑绿、不生成对照结论"
        return out
    if not apply:
        out.update({"ok": True, "would_run": [
            "%s -X utf8 %s --compare" % (py_exe, JEV_EXAM_PY),
            "写 compare_report.attestation.json 背书（裁定/口径/A/B 卷指纹）",
            "生成 A0 正式备案草案（不投递）"],
            "note": "dry-run：未执行任何子进程、未写任何文件"})
        return out
    compare = _run_compare(py_exe)
    out["compare"] = compare
    if not compare["ok"]:
        out["error"] = "compare_failed"
        out["note"] = "--compare 未成功，未写背书、未生成备案草案"
        return out
    attestation = write_attestation(
        gate, exam_dir=EXAM_DIR, report_path=COMPARE_REPORT_PATH,
        attestation_path=ATTESTATION_PATH)
    out["attestation"] = {
        "path": str(ATTESTATION_PATH), "schema": attestation["schema"],
        "ruling_ref": attestation["ruling_ref"],
        "ruling_verdict": attestation["ruling_verdict"],
        "b_eligibility": attestation["b_eligibility"],
        "compare_report_sha256": attestation["compare_report_sha256"],
    }
    out["filing_draft"] = _write_filing_draft(gate, compare)
    out.update({"ok": True,
                "evidence_grade_ceiling": gate.get(
                    "evidence_grade_ceiling"),
                "note": "对照报告已产出并写入背书、备案草案已生成（未投递）；结论重量受 evidence_grade_ceiling 约束"})
    return out


def ack_plan() -> Dict[str, Any]:
    """三单席位本人 ACK 待办；只出计划，不执行、不改台账。"""
    receipts = check_three_receipts()
    snippet = (
        "from agent_platform.gateway import inbox_gateway\n"
        "inbox_gateway.set_store(Path('agent_platform/bridge_inbox'))\n"
        "env = inbox_gateway.consume(msg_id, answered_by='ANALYST1',\n"
        "                            answer_ref=<真实回执证据文件>)\n"
        "assert env.get('ok') and env['data']['state'] == 'processed'\n"
        "inbox_gateway.deliver(msg_id, channel='seat_receipt',\n"
        "                      delivered_ref=<真实回执证据文件>)\n"
    )
    return {
        "schema": "analyst1-seat-ack-plan/v1", "as_of": _now_iso(),
        "executed": False,
        "discipline": "received ≠ ack ≠ decided；waiting_seat 是刻意状态，"
                      "正式 ACK/consume 属席位本人决定层，本工具不代做",
        "items": receipts["items"],
        "all_acked": receipts["pass"],
        "note": "seat_receipt.py 的 consume/deliver 当前只对 routine 生效；"
                "needs_ack / needs_answer 无现成正式 ACK 入口，"
                "需席位本人确认内容后按 gateway 语义扩展或手工确认，"
                "不得把 waiting_seat 直接改写成 done",
        "gateway_snippet_for_seat_only": snippet,
    }


# ---------------------------------------------------------------- CLI
def main(argv: Optional[List[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(
        description="ANALYST1 双模型对照闭环门控（默认只读）")
    ap.add_argument("--status", action="store_true", help="输出四门控状态（默认）")
    ap.add_argument("--mark-prerun", action="store_true",
                    help="把 B 卷标为预跑口径（须 --ruling-ref；--apply 才写）")
    ap.add_argument("--mark-official", action="store_true",
                    help="把 B 卷标为正式口径（须裁定 allow 或 --reason）")
    ap.add_argument("--ruling-ref", default="", help="裁定回执工单 id")
    ap.add_argument("--reason", default="", help="标 official 时的显式依据")
    ap.add_argument("--close", action="store_true",
                    help="门控全绿才跑 --compare + 生成备案草案")
    ap.add_argument("--ack-plan", action="store_true",
                    help="输出三单席位本人 ACK 待办（不执行）")
    ap.add_argument("--apply", action="store_true",
                    help="显式允许写操作；不带此项一律只读")
    ap.add_argument("--py-exe", default=sys.executable,
                    help="跑 --compare 的 Python 解释器")
    args = ap.parse_args(argv)

    actions = [args.mark_prerun, args.mark_official, args.close, args.ack_plan]
    if sum(bool(x) for x in actions) > 1:
        print(json.dumps({"ok": False,
                          "error": "mutually_exclusive_actions"},
                         ensure_ascii=False))
        return 2
    if args.mark_prerun or args.mark_official:
        target = "pilot_not_official" if args.mark_prerun else "official"
        res = mark_eligibility(target, args.ruling_ref.strip(), args.apply,
                               args.reason.strip())
    elif args.close:
        res = close(args.apply, args.py_exe)
    elif args.ack_plan:
        res = ack_plan()
    else:
        res = status()
        grades = res.get("evidence_grades") or {}
        if grades:
            LOGGER.info(
                "A7 证据硬度：%s（ceiling=%s）；A8 缺席追溯：ruling %s"
                " @ %s（%s 件）",
                ",".join(grades[k] for k in sorted(grades)),
                res.get("evidence_grade_ceiling"),
                (res.get("awaiting") or [{}])[0].get("absence_reason"),
                (res.get("awaiting") or [{}])[0].get(
                    "last_checked_window"),
                (res.get("awaiting") or [{}])[0].get(
                    "checked_message_count"))
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("ok", True) else 3


if __name__ == "__main__":
    raise SystemExit(main())
