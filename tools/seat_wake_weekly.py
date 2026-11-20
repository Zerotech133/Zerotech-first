"""席位唤醒周报（B 演进第一弹 · A0 令 2026-11-21 03:3x）。

机制：每周两醒（周二/周五 08:30）扫马谡/郑玄两席待办 → 生成批次卡 →
推送老田飞书（zb_notify）：「该开谁的生活会话了」。
这是唤醒的「铃」，不是代执行——签名/图谱仍须席位会话面（A 起步路径），
本工具只保证老田知道「再不唤醒，工龄就要超红线」。

用法（legion_scheduler @local: 挂载，同 mailbox_digest 先例）：
  python tools/seat_wake_weekly.py
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = ROOT / "agent_platform"
STORE = PLATFORM / "bridge_inbox"

# 每周两醒的重点席（§85 裁定：真需要席位面的两席）
WAKE_SEATS = ["ANALYST1", "KGMAP1"]
RED_LINE_H = 72  # 工龄红线：3 天


def _pending(seat: str, now: float) -> list:
    rows = []
    for f in (STORE / "inbox").glob("*.json"):
        try:
            o = json.loads(f.read_bytes())
        except Exception:
            continue
        if (o.get("payload") or {}).get("target") != seat:
            continue
        rows.append({"age_h": (now - f.stat().st_mtime) / 3600,
                     "title": str((o.get("payload") or {}).get("title") or "")[:50],
                     "mid": o.get("id") or f.stem})
    rows.sort(key=lambda r: -r["age_h"])
    return rows


def run() -> dict:
    now = time.time()
    report, over = {}, []
    for seat in WAKE_SEATS:
        rows = _pending(seat, now)
        report[seat] = rows
        if any(r["age_h"] > RED_LINE_H for r in rows):
            over.append(seat)
    # 落档
    out_dir = PLATFORM / "data" / "seat_batch_cards"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / ("wake_weekly_%s.md" % time.strftime("%Y%m%d"))
    L = ["# 席位唤醒周报（%s）" % time.strftime("%Y-%m-%d %H:%M"), ""]
    for seat, rows in report.items():
        L.append("## %s（%d 件待办）" % (seat, len(rows)))
        for r in rows[:6]:
            L.append("- %dh | %s | `%s`" % (round(r["age_h"]), r["title"], r["mid"]))
        L.append("")
    out.write_text("\n".join(L), encoding="utf-8")
    # 推老田飞书（旁路，失败不阻塞）
    notify = {"ok": None}
    try:
        sys.path.insert(0, str(ROOT))
        from tools import zb_notify  # noqa: WPS433
        body = []
        for seat, rows in report.items():
            worst = round(max((r["age_h"] for r in rows), default=0))
            body.append("%s：%d 件待办，最老 %dh%s" % (
                seat, len(rows), worst, " ⚠️超红线" if seat in over else ""))
        body.append("——该开生活会话了：打开该席 WorkBuddy 会话，贴入其批次卡（agent_platform/data/seat_batch_cards/）")
        notify = zb_notify.send("[席位唤醒] 周二/周五提醒", "\n".join(body))
    except Exception as exc:  # noqa: BLE001
        notify = {"ok": False, "detail": str(exc)[:100]}
    return {"ok": True, "seats": {k: len(v) for k, v in report.items()},
            "over_redline": over, "report": str(out),
            "notify": {k: notify.get(k) for k in ("ok", "mode")}}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1))
