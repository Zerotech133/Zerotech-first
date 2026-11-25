# -*- coding: utf-8 -*-
"""每日「未决派单」飞书卡片：把 `tianfeng_dispatch --my-open` 的结果按席位推给人。

设计（t63 结论：178 条清不掉的最大障碍是"没人来跑"，命令存在 ≠ 有人用）：
  · 一张卡 = 一个席位：名下未决数 + 最老 3 条 + **可直接照抄的处置命令**
  · 分批：默认只推第一批（ARCH1 + A0 = 85 条 ≈ 44%），其余席位等第一批跑通再开
  · 只读派单台账：通过 tianfeng_dispatch 的 `my_open()` 取数（不改它的逻辑）
  · 默认 **--dry-run 只打印不发**；`--send` 才真发；失败写日志 + 退出码非 0（不静默）

用法：
    python -X utf8 tools/dispatch_daily_cards.py                 # dry-run，打印第一批两张卡
    python -X utf8 tools/dispatch_daily_cards.py --batch 2       # 其余席位（等第一批跑通再说）
    python -X utf8 tools/dispatch_daily_cards.py --seats ARCH1   # 只出某个席位的卡
    python -X utf8 tools/dispatch_daily_cards.py --send          # 真发（默认发第一批）
    python -X utf8 tools/dispatch_daily_cards.py --send --seats A0   # 只发 A0 一张（验证格式用）
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DISPATCH_PY = HERE / "tianfeng_dispatch.py"
NOTIFY_CFG = Path(r"C:\Users\t\Documents\deepseek-harness\default-workspace"
                  r"\pulse_engine\tools\notify.local.json")
LOG_DIR = REPO / "work" / "dispatch_cards_logs"

# 第一批：欠账最重的两席，且都有 disputed 裁决权（他们跑的时候顺便把争议定了）
BATCH1 = ["ARCH1", "A0"]
# 第二批：其余仍有未决的席位（按 t63 实测分布），第一批跑通后再开
BATCH2 = ["DEV1", "QA1", "DEV7", "ACAD1", "DATA1", "DEV5", "DEV4", "OPS1",
          "GUANYU", "VERIFY1", "DEV8", "DOC1", "DEV3", "DEV6", "DEV2",
          "A0A", "PM1", "DSGN1", "D1", "DATA3", "DSH-Lead"]
TOP_N = 3


def _load_dispatch():
    spec = importlib.util.spec_from_file_location("td_for_cards", DISPATCH_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _notify_cfg() -> dict:
    try:
        return json.loads(NOTIFY_CFG.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit("读不到推送配置 %s：%s" % (NOTIFY_CFG, exc))


def render_card(td, seat: str) -> tuple[str, dict]:
    """生成一个席位的卡片文本（纯函数，便于 dry-run 与单测）。"""
    r = td.my_open(seat)
    items = r["items"]
    n = len(items)
    today = time.strftime("%Y-%m-%d")
    L = []
    if not n:
        L.append("【未决派单】%s · 0 条 · %s" % (seat, today))
        L.append("")
        L.append("名下没有未决派单 —— 不用操作。")
        return "\n".join(L), {"seat": seat, "count": 0, "items": []}

    L.append("【未决派单】%s · %d 条 · %s" % (seat, n, today))
    L.append("")
    L.append("最老 %d 条：" % min(TOP_N, n))
    for it in items[:TOP_N]:
        od = ("超期 %d 天" % it["overdue_days"]) if it["overdue_days"] else "未到期"
        L.append("  %s  %s  %s" % (it["id"], od, (it["task"] or "")[:44]))
    if n > TOP_N:
        L.append("  …另有 %d 条" % (n - TOP_N))
    L.append("")
    L.append("全部清单：python tools/tianfeng_dispatch.py --my-open --by %s" % seat)
    L.append("逐条处置：--self-report <id> --status done|blocked|disputed")
    L.append("          done 需 --evidence（文件/commit/任务 id）")
    L.append("          disputed 需 --note（为什么不该算你的）")
    L.append("          批量：--self-report-sweep --by %s --from <csv: id,status,evidence>" % seat)
    L.append("")
    L.append("（这些都是默认 dry-run；加 --apply 才写台账。aborted 只有 A0/ARCH1 能走 --close。）")
    return "\n".join(L), {"seat": seat, "count": n, "items": items[:TOP_N]}


def _log(lines: list[str]) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    p = LOG_DIR / ("cards_%s.log" % time.strftime("%Y%m%d_%H%M%S"))
    p.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return p


def _send_via_feishu_client(chat: str, text: str):
    """优先出口：feishu_client 按目标登记的 app 自动选 sender。

    2026-11-20：原写法裸调 lark-cli --as bot（= 零界·指令 cli_aa3e4f1b58f85cdd），
    该 bot 不在量化群 → 230002；此前只能把 chat_id 换到内部测试群绕开，等于把
    派单简报赶出量化群。feishu_client 里量化群登记的 sender 是零界·通知
    bot（cli_aa469ee72af85bc9，在群内），可直发，并统一落 push_flow 流水。
    """
    try:
        nc = str(REPO / "news_collector")
        if nc not in sys.path:
            sys.path.insert(0, nc)
        import feishu_client  # noqa: WPS433

        return feishu_client.send_msg_tracked(
            text[:4000], "text", chat, receive_id_type="chat_id",
            kind="tianfeng:dispatch_cards", critical=False)
    except Exception as exc:  # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, str(exc)[:120]), None


def _push_retry_params() -> tuple:
    """通道抖动重试参数（2026-11-25）。

    默认 3 次、间隔 20s / 60s。可用环境变量覆盖：
      DISPATCH_PUSH_RETRY  = 次数（1..6）
      DISPATCH_PUSH_DELAYS = 逗号分隔秒数（如 "20,60"）
    设为 1 等于关闭重试（退回旧行为）。
    """
    try:
        n = max(1, min(6, int(os.environ.get("DISPATCH_PUSH_RETRY", "3"))))
    except (TypeError, ValueError):
        n = 3
    raw = os.environ.get("DISPATCH_PUSH_DELAYS", "20,60")
    delays = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            delays.append(max(1.0, float(part)))
        except ValueError:
            continue
    if not delays:
        delays = [20.0, 60.0]
    return n, delays


def send_lark(cfg: dict, text: str, dry: bool, log: list[str]) -> bool:
    chat = str(cfg.get("dispatch_chat") or cfg.get("lark_chat") or "").strip()
    cli = str(cfg.get("lark_cli") or "").strip()
    if not chat:
        log.append("配置缺 dispatch_chat / lark_chat：%s" % NOTIFY_CFG)
        return False
    log.append("target chat=%s via=feishu_client(按目标自动选 bot)" % chat)
    if dry:
        log.append("[dry-run] 未发送")
        return True
    # 2026-11-25：通道抖动重试。实证「09:17 恢复、11:21 重发即 SEND_OK」，
    # 一次性调用会把一次抖动放大成「整天丢一条」（6 天挂 3 天就是这个）。
    _n, _delays = _push_retry_params()
    ok = False
    why = ""
    mid = None
    for _i in range(1, _n + 1):
        ok, why, mid = _send_via_feishu_client(chat, text)
        if ok:
            log.append("feishu_client ok message_id=%s%s"
                       % (mid or "", "" if _i == 1 else "（第 %d 次尝试）" % _i))
            return True
        log.append("feishu_client 第 %d/%d 次失败：%s" % (_i, _n, str(why or "")[:220]))
        if _i < _n:
            _wait = _delays[min(_i - 1, len(_delays) - 1)]
            log.append("  %.0fs 后重试（通道抖动是常态，不是代码 bug）" % _wait)
            time.sleep(_wait)
    if not cli:
        log.append("无 lark_cli 可兜底，判定失败")
        return False
    log.append("回退 lark-cli 兜底（bot 可能不在群，多半仍会 230002）")
    cmd = [cli, "im", "+messages-send", "--as", "bot", "--chat-id", chat, "--text", text]
    log.append("$ %s" % " ".join('"%s"' % c if " " in c else c for c in cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        log.append("调用 lark-cli 失败：%s" % exc)
        return False
    ok2 = r.returncode == 0
    log.append("lark-cli rc=%s stdout=%s stderr=%s"
               % (r.returncode, (r.stdout or "").strip()[:300],
                  (r.stderr or "").strip()[:300]))
    return ok2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="每日未决派单飞书卡片")
    ap.add_argument("--seats", default="", help="逗号分隔的席位；缺省按 --batch 选")
    ap.add_argument("--batch", type=int, default=1, choices=(1, 2, 0),
                    help="1=ARCH1+A0（默认）；2=其余席位；0=全部")
    ap.add_argument("--send", action="store_true", help="真的发送（默认只打印/dry-run）")
    ap.add_argument("--json", action="store_true", help="额外输出结构化摘要")
    args = ap.parse_args(argv)

    td = _load_dispatch()
    if args.seats:
        seats = [s.strip() for s in args.seats.replace("，", ",").split(",") if s.strip()]
    elif args.batch == 1:
        seats = list(BATCH1)
    elif args.batch == 2:
        seats = list(BATCH2)
    else:
        seats = list(BATCH1) + list(BATCH2)

    # dry-run 也读配置（只读），这样能在日志里显示目标群；真实发送才调 lark-cli
    cfg = _notify_cfg()
    log, summary, failures = [], [], 0
    log.append("== dispatch_daily_cards %s ==" % time.strftime("%Y-%m-%d %H:%M:%S"))
    log.append("seats=%s send=%s" % (seats, args.send))

    for seat in seats:
        text, meta = render_card(td, seat)
        summary.append(meta)
        print("=" * 66)
        print(text)
        print("=" * 66)
        log.append("\n----- %s -----\n%s" % (seat, text))
        if meta["count"] == 0:
            log.append("skip empty seat %s" % seat)
            continue
        ok = send_lark(cfg, text, dry=not args.send, log=log)
        if not ok:
            failures += 1
            print("[FAIL] %s 发送失败，详见日志" % seat, file=sys.stderr)

    logp = _log(log)
    total = sum(m["count"] for m in summary)
    print("\n[summary] 席位 %d 个 / 未决合计 %d 条 / 发送模式=%s / 失败 %d"
          % (len(seats), total, "send" if args.send else "dry-run", failures), file=sys.stderr)
    print("[log] %s" % logp, file=sys.stderr)
    if args.json:
        print(json.dumps({"seats": seats, "total": total, "sent": args.send,
                          "failures": failures, "log": str(logp),
                          "detail": summary}, ensure_ascii=False, indent=1))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
