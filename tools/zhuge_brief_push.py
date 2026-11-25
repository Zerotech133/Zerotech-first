#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""zhuge_brief_push：诸葛亮晨报/晚报推送到个人飞书。

默认把快照 JSON 格式化为「两期摘要」（晨报/晚报），再进行 dry-run 或发送；
--raw 保留旧的整篇 md 直发作为回退。

边界：默认只 dry-run；--send 才调用既有 news_collector/send_feishu 通道。
不生成新数据、不改页面、不发第二份。
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import io
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_DIR = REPO / "work" / "seat_brief_zhuge"
DEFAULT_KIND = "daily:zhuge_brief"
LOG_PATH = Path(os.environ.get("ZHUGE_PUSH_LOG") or r"C:\Temp\zhuge_brief_push.log")
DEFAULT_RETRY = 3
RETRY_DELAYS = (5, 20)  # 第 2/3 次尝试前的等待秒数


def _retry_delays():
    """等待秒数可由 ZHUGE_PUSH_DELAYS 覆盖（如 "0,0"），便于用例不真睡 25 秒。"""
    raw = (os.environ.get("ZHUGE_PUSH_DELAYS") or "").strip()
    if not raw:
        return RETRY_DELAYS
    try:
        vals = tuple(max(0.0, float(x)) for x in raw.split(",") if x.strip() != "")
    except ValueError:
        return RETRY_DELAYS
    return vals or RETRY_DELAYS


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _log(record: dict) -> None:
    """每次尝试落一行；写盘失败不影响发送主链路。"""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def send_with_retry(send_text, text: str, kind: str):
    """发送失败重试 —— 通道抖动是常态，不是代码 bug。

    实证（2026-11-25）：08:55:03 晨报 openapi 通道 dead_letter，08:56–09:10 又连续
    7 条 dead_letter（comm_patrol / tianfeng:dispatch_cards 同挂），09:17 恢复；
    11:21 手工重发一次即 SEND_OK。原实现只发一次，抖动一次就整天丢一条。

    返回 (attempts, ok, last_error)。send_feishu.send_text 只返回 bool，失败原因
    只打在 stdout，故用 redirect_stdout 捕获原文落日志。
    """
    try:
        retry = max(1, min(5, int(os.environ.get("ZHUGE_PUSH_RETRY", DEFAULT_RETRY))))
    except (TypeError, ValueError):
        retry = DEFAULT_RETRY
    last_error = ""
    delays = _retry_delays()
    for i in range(1, retry + 1):
        buf = io.StringIO()
        ok = False
        try:
            with contextlib.redirect_stdout(buf):
                ok = bool(send_text(text, kind=kind))
        except Exception as exc:  # noqa: BLE001 发送器异常必须留证，不得吞
            last_error = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        detail = (buf.getvalue() or "").strip().replace("\n", " ")[:400]
        if not ok and not last_error:
            last_error = detail or "send_text 返回 False（无原因输出）"
        _log({"ts": _now_iso(), "attempt": i, "of": retry, "ok": ok,
              "chars": len(text), "kind": kind, "detail": detail})
        if ok:
            return i, True, ""
        if i < retry:
            time.sleep(delays[min(i - 1, len(delays) - 1)])
    return retry, False, last_error

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import zhuge_brief_digest as DIGEST  # noqa: E402


def latest_snapshot(out_dir: Path = DEFAULT_DIR) -> Path | None:
    files = [Path(p) for p in glob.glob(str(Path(out_dir) / "zhuge_brief_*.md"))]
    if not files:
        return None
    return sorted(files)[-1]


def latest_json(out_dir: Path = DEFAULT_DIR) -> Path | None:
    files = [Path(p) for p in glob.glob(str(Path(out_dir) / "zhuge_brief_*.json"))]
    if not files:
        return None
    return sorted(files)[-1]


def _resolve_json(snapshot: str, out_dir: Path) -> Path | None:
    if snapshot:
        p = Path(snapshot)
        if p.suffix.lower() == ".json":
            return p if p.is_file() else None
        return DIGEST.find_json_for(p) if p.is_file() else None
    return latest_json(out_dir)


def load_text(path: Path) -> str:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("快照为空")
    if "# 诸葛亮证据快照" not in text:
        raise ValueError("快照头不符（需 # 诸葛亮证据快照）")
    return text


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="诸葛亮晨报/晚报推送（两期摘要）")
    ap.add_argument("--snapshot", default="", help="快照 md/json 路径；缺省取最新")
    ap.add_argument("--out-dir", default=str(DEFAULT_DIR))
    ap.add_argument("--send", action="store_true", help="真实发送（默认 dry-run）")
    ap.add_argument("--dry-run", action="store_true", help="只校验不发送（默认）")
    ap.add_argument("--kind", default=DEFAULT_KIND)
    ap.add_argument("--edition", choices=("auto", "morning", "evening"),
                    default="auto", help="auto=按快照生成时间判断")
    ap.add_argument("--raw", action="store_true", help="回退：整篇 md 直发")
    args = ap.parse_args(argv)

    path = Path(args.snapshot) if args.snapshot else latest_snapshot(Path(args.out_dir))
    if path is None or not path.is_file():
        print("[zhuge_brief_push] 找不到快照：%s" % (args.snapshot or args.out_dir))
        return 2

    edition = args.edition
    payload = None
    if args.raw:
        try:
            text = load_text(path)
        except (OSError, ValueError) as exc:
            print("[zhuge_brief_push] 快照不可用：%s" % exc)
            return 2
    else:
        json_path = _resolve_json(args.snapshot, Path(args.out_dir))
        if json_path is None:
            print("[zhuge_brief_push] 找不到与快照同名的 JSON：%s" % path)
            return 2
        try:
            payload = DIGEST.load_payload(json_path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print("[zhuge_brief_push] 快照 JSON 不可用：%s" % exc)
            return 2
        digest = DIGEST.build_digest(payload, edition)
        text = digest["text"]
        edition = digest["edition"]

    if not args.send or args.dry_run:
        out = {
            "ok": True, "mode": "dry-run", "snapshot": str(path),
            "edition": edition, "chars": len(text), "kind": args.kind,
            "raw": bool(args.raw), "sent": False,
            "preview": text[:1200],
        }
        if payload is not None:
            d = DIGEST.build_digest(payload, edition)
            out["counts"] = d["counts"]
            out["collapsed_p4"] = d["collapsed_p4"]
        print(json.dumps(out, ensure_ascii=False))
        return 0

    news = REPO / "news_collector"
    if str(news) not in sys.path:
        sys.path.insert(0, str(news))
    try:
        from send_feishu import send_text
    except ImportError as exc:
        print("[zhuge_brief_push] 发送器不可用：%s" % exc)
        return 2
    attempts, ok, last_error = send_with_retry(send_text, text, args.kind)
    print(json.dumps({
        "ok": ok, "mode": "send", "snapshot": str(path),
        "edition": edition, "chars": len(text), "kind": args.kind,
        "raw": bool(args.raw), "sent": ok,
        "attempts": attempts, "last_error": last_error, "log": str(LOG_PATH),
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
