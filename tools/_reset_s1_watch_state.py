# -*- coding: utf-8 -*-
"""一次性：按 INTEL0 A裁定重置 S1 watch state，抹除 verify 误报 P1 留痕。

硬边界：
  1. 抹除留痕必须自带审计链——原件备份 .bak，新 state 写 reset_audit 摘要。
  2. 只读 ai.log，不写不 truncate。
  3. write_bytes 显式控制 CRLF（原文件为 CRLF），避免整文件换行漂移。
  4. 备份用 copy2 保留 mtime，作为证据。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

STATE = Path(r"C:/Users/t/WorkBuddy/2026-11-05-02-38-30/.workbuddy/state/intel0_s1_guard_watch.json")
LOG = Path(r"C:/aios/news_collector/logs/ai.log")
BAK = STATE.with_suffix(".json.bak_verify_p1")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main() -> int:
    old_bytes = STATE.read_bytes()
    old = json.loads(old_bytes.decode("utf-8"))
    log_before = sha(LOG.read_bytes())

    # 1. 备份原件（含旧 P1 留痕）——抹除的证据链
    shutil.copy2(STATE, BAK)
    assert BAK.exists() and BAK.read_bytes() == old_bytes, "备份不一致，中止"

    # 2. 构造干净基线 + 抹除审计
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    clean = {
        "alerted": False,
        "first_real": None,
        "alerts": [],
        "last_check": now,
        "last_counts": {"total": 66, "test": 38, "real": 28, "alert": 0, "info": 28},
        "reset_audit": [{
            "at": now,
            "reason": "INTEL0 A裁定: old P1 was verify false-positive (logonly observation, not hard contradiction)",
            "old_sha256": sha(old_bytes),
            "old_alerted": old.get("alerted"),
            "old_alerts": old.get("alerts", []),
            "old_first_real": old.get("first_real"),
            "backup": str(BAK),
        }],
    }

    # 3. write_bytes 显式 CRLF（与原文件一致），原子替换
    text = json.dumps(clean, ensure_ascii=False, indent=2) + "\n"
    payload = text.replace("\n", "\r\n").encode("utf-8")
    tmp = STATE.with_suffix(".json.reset.tmp")
    tmp.write_bytes(payload)
    assert tmp.read_bytes().count(bytes([13, 10])) == payload.count(bytes([13, 10]))
    tmp.replace(STATE)

    # 4. 复核
    new_bytes = STATE.read_bytes()
    back = json.loads(new_bytes.decode("utf-8"))
    assert back["alerted"] is False and back["alerts"] == [] and back["first_real"] is None
    assert len(back["reset_audit"]) == 1
    assert back["reset_audit"][0]["old_sha256"] == sha(old_bytes)
    assert new_bytes.count(bytes([13, 10])) == new_bytes.count(bytes([10])), "换行漂移"
    assert sha(LOG.read_bytes()) == log_before, "ai.log 被改动，严重错误"
    print("[OK] state reset: alerted=False, P1 留痕已抹除并留审计链")
    print("[OK] backup:", BAK)
    print("[OK] ai.log sha256 unchanged:", log_before[:16])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
