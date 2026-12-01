# -*- coding: utf-8 -*-
"""备份回执核对（只读）：最新备份代、产物齐全、异地 receipt、断档小时数。

用法：python tools/datawarehouse/backup_receipt_check.py --json
退出码：0=正常 / 1=断档或缺件 / 2=备份根缺失
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

# 时序前提修复（2026-12-01 t_761cddcf）：查 Windows 计划任务最近一次运行状态。
# 绑定到模块名便于测试 monkeypatch（backup_receipt_check.task_state）。
task_state = common.task_state

BACKUP_ROOT = common.MAIN_REPO / "backups"
OFFSITE_DIR = common.WORKSPACE / "_offsite"
EXPECTED_PRODUCTS = ["jev_eval", "neo4j_kg", "quant_code", "quant_data", "zhice_db", "offsite_remote_receipt"]
MAX_AGE_HOURS = 26.0
# 2026-12-01 (t_761cddcf)：写 offsite_remote_receipt.txt 的上游计划任务 ——
# BackupDaily(07:45) 建当日备份代后链式调 tools/offsite_push_remote.ps1 推异地，
# 实测 14:34 才写 receipt；aios-offsite-catchup 只补历史缺日（当天不算 gap）。
# backup 段缺 receipt 时读它判断「push 是否已覆盖本代」。
PUSH_TASK_NAME = "BackupDaily"


def clean_receipt(raw: bytes, limit: int = 400) -> str:
    """回执文本清洗：去 BOM/控制字符，非 ASCII 转义，防止 GBK 控制台崩溃。"""
    text = raw.decode("utf-8-sig", "replace")
    out = []
    for ch in text[:limit]:
        if ch in "\r\n\t" or 32 <= ord(ch) < 127:
            out.append(ch)
        elif ord(ch) > 127:
            out.append("?")
    return "".join(out)[:limit]

def latest_generation(root: Path) -> Path | None:
    if not root.is_dir():
        return None
    gens = [p for p in root.iterdir() if p.is_dir() and re.match(r"\d{4}-\d{2}-\d{2}_\d{2,4}", p.name)]
    return max(gens, key=lambda p: p.name) if gens else None


def age_hours(ts: float, now: float | None = None) -> float:
    now = now if now is not None else dt.datetime.now().timestamp()
    return round((now - ts) / 3600.0, 2)


def collect() -> dict:
    if not BACKUP_ROOT.is_dir():
        return {"tool": "backup_receipt_check", "code": common.EXIT_NOT_READY,
                "error": "备份根不存在", "path": str(BACKUP_ROOT)}
    gen = latest_generation(BACKUP_ROOT)
    if gen is None:
        return {"tool": "backup_receipt_check", "code": common.EXIT_NOT_READY, "error": "无备份代目录"}
    products = [p.name for p in gen.iterdir() if p.is_file()]
    present = [k for k in EXPECTED_PRODUCTS if any(k in n for n in products)]
    missing = [k for k in EXPECTED_PRODUCTS if k not in present]
    latest_mtime = max((p.stat().st_mtime for p in gen.iterdir() if p.is_file()), default=gen.stat().st_mtime)
    hours = age_hours(latest_mtime)
    receipt = gen / "offsite_remote_receipt.txt"
    receipt_text = ""
    if receipt.is_file():
        try:
            receipt_text = clean_receipt(receipt.read_bytes())
        except Exception:  # noqa: BLE001
            receipt_text = "<unreadable>"
    offsite_files = len(list(OFFSITE_DIR.glob("*"))) if OFFSITE_DIR.is_dir() else -1
    issues = []
    # ── 2026-12-01 (t_761cddcf)：缺 receipt 的时序前提 ─────────────────────
    # BackupDaily 07:45 建代、异地 push 14:34 才写 receipt；06:30/10:00 检查时
    # push 尚未覆盖本代 → 缺 receipt 只是时序，不是断链：
    #   - push 任务正在运行（State=Running）                       → pending_upstream
    #   - push 最近一次运行早于本代生成时刻（尚未覆盖本代）        → pending_upstream
    #   - push 已结束但本代仍缺 receipt                            → 真断链，判红
    #   - 任务查询失败/任务不存在/本代时刻无法解析                 → fail-closed 判红
    # 阈值（MAX_AGE_HOURS / EXPECTED_PRODUCTS 等）一律不变。
    pending_upstream = {}
    push_state = None
    if not receipt.is_file():
        push_state = task_state(PUSH_TASK_NAME)
        gen_dt = None
        try:
            gen_dt = dt.datetime.strptime(gen.name, "%Y-%m-%d_%H%M")
        except ValueError:
            gen_dt = None
        if push_state is not None and push_state.get("last_run") and gen_dt is not None:
            try:
                push_last = dt.datetime.strptime(push_state["last_run"], "%Y-%m-%dT%H:%M:%S")
            except ValueError:
                push_last = None
            if push_state.get("state") == "Running" or (push_last is not None and push_last < gen_dt):
                pending_upstream = {
                    "task": PUSH_TASK_NAME,
                    "reason": "异地推送尚未覆盖本备份代（push 运行中或最近一次早于本代生成时刻）",
                    "task_state": push_state,
                    "generation": gen.name,
                }
    gated_missing = [k for k in missing if not (k == "offsite_remote_receipt" and pending_upstream)]
    if gated_missing:
        issues.append("备份代缺产物: %s" % ",".join(gated_missing))
    if hours > MAX_AGE_HOURS:
        issues.append("备份断档 %.1f 小时（阈值 %.0f）" % (hours, MAX_AGE_HOURS))
    if not receipt.is_file():
        if not pending_upstream:
            issues.append("备份代缺 offsite_remote_receipt.txt")
    else:
        # 2026-11-28 AI1：receipt 存在不等于异地备份成功，必须解析内容。
        # 格式示例：... | files=9 ok=2 mismatch=1 missing=6 pruned=1 at=2026-11-28T21:44:25
        _m = re.search(r"files=(\d+)\s+ok=(\d+)\s+mismatch=(\d+)\s+missing=(\d+)", receipt_text)
        if _m:
            _files, _ok, _mismatch, _miss = (int(x) for x in _m.groups())
            if _miss > 0 or _mismatch > 0 or _ok < _files:
                issues.append(
                    "异地备份不完整: files=%d ok=%d mismatch=%d missing=%d"
                    % (_files, _ok, _mismatch, _miss))
        else:
            issues.append("receipt 内容无法解析（应含 files=/ok=/mismatch=/missing=）")
    return {"tool": "backup_receipt_check", "code": common.EXIT_WARN if issues else common.EXIT_OK,
            "latest_generation": gen.name, "generation_size_mb": round(
                sum(p.stat().st_size for p in gen.iterdir() if p.is_file()) / 1048576, 1),
            "products": len(products), "present": present, "missing": missing,
            "age_hours": hours, "receipt_present": receipt.is_file(),
            "receipt_head": receipt_text, "offsite_local_files": offsite_files,
            "pending_upstream": pending_upstream or None,
            "push_task_state": push_state,
            "issues": issues}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="备份回执核对（只读）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    return common.emit(collect(), as_json=a.json, title="backup_receipt_check")


if __name__ == "__main__":
    raise SystemExit(main())
