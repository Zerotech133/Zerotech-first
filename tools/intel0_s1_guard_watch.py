#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INTEL0 · S1 guard 真实样本只读监视器。

用途：盯 news_collector/logs/ai.log，等生产判读首次打出**真实** guard tag 时告警。
真实 = title 不是 test / remote-test / verify-sample 等测试标记。

硬边界（老田下令）：
  1. 只读 ai.log —— open('rb')，绝不写、不 truncate、不 rotate、不清理。
  2. 不碰任何生产服务 —— 不调 8796/8091、不改计划任务、不重启进程。
  3. 告警只写本脚本自己的状态文件 + stdout，绝不回写 ai.log。
  4. 自身不联网、不调模型。

告警分级（INTEL0 A裁定 2026-11-26：logonly 降 INFO）：
  P1  真实硬矛盾 tag（neg_vs_* / pos_vs_bear，生产会强制回落 neutral）
  P2  真实 tag 或 title 含"增长"（方案A失效——增长误伤回归）
  INFO pos_vs_neutral_logonly 观察档（reason 有正向词但 bias 已 neutral，
      guard 按设计只 logonly 不回落；属生产常态，不计告警）
裁定依据：verify 现场 28 条真实 tag 全部为 logonly 观察档，无一条硬矛盾、
无一条增长回归；旧口径把观察档当 P1 属误报（"真实 tag"≠"真实矛盾"）。

用法：
  python intel0_s1_guard_watch.py --once          # 单次扫描，打印当前结论
  python intel0_s1_guard_watch.py --watch         # 常驻轮询（默认 60s）
  python intel0_s1_guard_watch.py --watch --interval 30
  python intel0_s1_guard_watch.py --status        # 只看状态文件与上次告警

状态文件：.workbuddy/state/intel0_s1_guard_watch.json（默认相对脚本仓库上一级工作区）
可用 --state 覆盖。退出码（A裁定后）：--once 下 0=无告警级(P1/P2)，3=发现告警级，
4=日志缺失。INFO 观察档只计入 last_counts.info，不触发告警与退出码 3。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

# ---- 固定口径 -------------------------------------------------------------
LOG_DEFAULT = Path(r"C:/aios/news_collector/logs/ai.log")
STATE_DEFAULT = Path(
    r"C:/Users/t/WorkBuddy/2026-11-05-02-38-30/.workbuddy/state/"
    r"intel0_s1_guard_watch.json"
)

# 测试标记：这些 title 一律不算真实样本
TEST_TITLES = {"test", "remote-test", "verify-sample"}

# guard 行格式：[MM-DD HH:MM:SS] jev S1 guard S1:xxx:yyy title=...
LINE_RE = re.compile(
    r"^\[(?P<ts>\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]\s+"
    r"jev S1 guard\s+(?P<tag>S1:[A-Za-z0-9_]+:[^\s]+)"
    r"(?:\s+title=(?P<title>\S+))?"
)


def parse_line(line: str):
    m = LINE_RE.match(line)
    if not m:
        return None
    return {
        "ts": m.group("ts"),
        "tag": m.group("tag"),
        "title": m.group("title") or "",
    }


def scan_log(path: Path):
    """只读扫描。返回 (总数, 测试数, 真实样本列表)。"""
    total = 0
    test_n = 0
    real = []
    with open(path, "rb") as f:  # 只读，绝不写
        for raw in f:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            rec = parse_line(line)
            if not rec:
                continue
            total += 1
            if rec["title"] in TEST_TITLES:
                test_n += 1
            else:
                # A裁定三档：增长回归(P2) > logonly观察档(INFO) > 硬矛盾(P1)
                if "增长" in rec["tag"] or "增长" in rec["title"]:
                    rec["severity"] = "P2"
                elif "logonly" in rec["tag"]:
                    rec["severity"] = "INFO"
                else:
                    rec["severity"] = "P1"
                real.append(rec)
    return total, test_n, real


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"alerted": False, "first_real": None, "alerts": [], "last_check": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"alerted": False, "first_real": None, "alerts": [], "last_check": None}
    data.setdefault("alerted", False)
    data.setdefault("first_real", None)
    data.setdefault("alerts", [])
    return data


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)  # 原子替换，避免半写状态


def ts_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def emit(level: str, msg: str, state: dict, path: Path) -> None:
    line = f"[{ts_now()}] [{level}] {msg}"
    print(line, flush=True)
    state["alerts"].append(line)
    save_state(path, state)


def do_once(log: Path, state_path: Path, quiet: bool = False) -> int:
    if not log.exists():
        print(f"[ERROR] log not found: {log}", file=sys.stderr)
        return 4
    total, test_n, real = scan_log(log)
    alerts = [r for r in real if r["severity"] in ("P1", "P2")]
    infos = [r for r in real if r["severity"] == "INFO"]
    state = load_state(state_path)
    state["last_check"] = ts_now()
    state["last_counts"] = {
        "total": total,
        "test": test_n,
        "real": len(real),
        "alert": len(alerts),
        "info": len(infos),
    }

    if alerts:
        first = alerts[0]
        if not state.get("alerted"):
            emit(
                first["severity"],
                f"首次发现告警级 guard tag: ts={first['ts']} tag={first['tag']} "
                f"title={first['title']!r} (告警 {len(alerts)} 条 / 观察档 {len(infos)} 条)",
                state,
                state_path,
            )
            state["alerted"] = True
            state["first_real"] = first
            save_state(state_path, state)
        if not quiet:
            for r in alerts:
                print(
                    f"  [{r['severity']}] ts={r['ts']} tag={r['tag']} title={r['title']!r}"
                )
        return 3

    save_state(state_path, state)
    if not quiet:
        print(
            f"[OK] guard 标记 {total} 条，测试 {test_n} 条；"
            f"告警级 0 条，观察档(INFO) {len(infos)} 条——"
            f"logonly 为方案设计内的只记不改档，不计告警。"
        )
    return 0


def do_status(state_path: Path) -> int:
    if not state_path.exists():
        print("[STATUS] 状态文件不存在，尚未运行过扫描。")
        return 0
    state = load_state(state_path)
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


def do_watch(log: Path, state_path: Path, interval: int) -> int:
    print(f"[WATCH] 启动只读监视：{log}")
    print(f"[WATCH] 状态文件：{state_path}")
    print(f"[WATCH] 轮询间隔 {interval}s；Ctrl+C 退出。不写生产日志、不碰服务。")
    try:
        while True:
            try:
                do_once(log, state_path, quiet=True)
            except OSError as e:
                print(f"[WARN] 扫描失败（下次重试）：{e}", file=sys.stderr)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n[WATCH] 已停止。")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="INTEL0 S1 guard 真实样本只读监视器")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="单次扫描")
    mode.add_argument("--watch", action="store_true", help="常驻轮询")
    mode.add_argument("--status", action="store_true", help="查看状态文件")
    ap.add_argument("--log", type=Path, default=LOG_DEFAULT, help="ai.log 路径（只读）")
    ap.add_argument("--state", type=Path, default=STATE_DEFAULT, help="状态文件路径")
    ap.add_argument("--interval", type=int, default=60, help="--watch 轮询秒数")
    args = ap.parse_args(argv)

    if args.status:
        return do_status(args.state)
    if args.once:
        return do_once(args.log, args.state)
    return do_watch(args.log, args.state, args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
