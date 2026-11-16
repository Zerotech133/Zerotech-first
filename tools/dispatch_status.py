# -*- coding: utf-8 -*-
"""一条命令看每日任务跑得怎样（2026-11-16 WO-DISPATCH-STATUS）。

## 为什么

日志和产出都落盘了，但「明天它到底跑没跑、跑成什么样」需要一条命令能回答，
否则等于没有可观测性。这个脚本把三处证据拼成一段结论：

1. `logs/dispatch/<日期>.log` 里的 START / END / exit
2. `agent_platform/data/research/<日期>/*.json` 的数量与档位分布
3. `agent_platform/data/research_index.jsonl` 里当天登记

    python -X utf8 tools/dispatch_status.py            # 今天
    python -X utf8 tools/dispatch_status.py --date 2026-11-17
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOGDIR = REPO / "logs" / "dispatch"
RESEARCH = REPO / "agent_platform" / "data" / "research"
INDEX = REPO / "agent_platform" / "data" / "research_index.jsonl"


def _rel(p: Path) -> str:
    """相对仓库路径；不在仓库内（如测试用临时目录）时回退为绝对路径。"""
    try:
        return str(p.relative_to(REPO))
    except ValueError:
        return str(p)


def _parse_runs(text: str) -> list[dict]:
    """把日志按 `===` 分隔成运行块，逐块取 SCRIPT / START / END。

    同一天里桥（acad1_pool_bridge）与派活（research_dispatch）共用一个日志文件，
    必须分开统计，否则"桥跑了但派活没跑"会被算成正常。
    """
    runs = []
    for block in re.split(r"={70,}", text):
        m_start = re.search(r"START (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", block)
        if not m_start:
            continue
        m_script = re.search(r"SCRIPT (\S+)", block)
        m_end = re.search(r"END\s+(\S+ \S+)\s+exit=(-?\d+)\s+elapsed=([\d.]+)s", block)
        runs.append({
            "script": m_script.group(1) if m_script else "research_dispatch.py",
            "start": m_start.group(1),
            "end": m_end.group(1) if m_end else None,
            "exit": int(m_end.group(2)) if m_end else None,
            "elapsed_s": float(m_end.group(3)) if m_end else None,
        })
    return runs


def check(day: str) -> dict:
    ymd = day.replace("-", "")
    out: dict = {"date": day, "healthy": False, "problems": []}

    # 1) 日志
    log = LOGDIR / ("%s.log" % ymd)
    if not log.is_file():
        out["log"] = {"exists": False}
        out["problems"].append("没有日志文件：任务可能没触发")
    else:
        text = log.read_text(encoding="utf-8", errors="replace")
        runs = _parse_runs(text)
        by_script: dict[str, list[dict]] = {}
        for r in runs:
            by_script.setdefault(r["script"], []).append(r)
        disp = by_script.get("research_dispatch.py") or []
        last_disp = disp[-1] if disp else None
        out["log"] = {
            "exists": True,
            "runs": len(runs),
            "by_script": {k: len(v) for k, v in by_script.items()},
            "last_start": last_disp["start"] if last_disp else None,
            "last_end": last_disp["end"] if last_disp else None,
            "exit": last_disp["exit"] if last_disp else None,
            "elapsed_s": last_disp["elapsed_s"] if last_disp else None,
            "size_kb": round(log.stat().st_size / 1024, 1),
        }
        # 逐脚本判定：桥失败、派活缺席都要报
        for name in ("acad1_pool_bridge.py", "research_dispatch.py"):
            rs = by_script.get(name) or []
            if not rs:
                out["problems"].append("%s 今日无运行记录" % name)
                continue
            last = rs[-1]
            if last["end"] is None:
                out["problems"].append("%s 有 START 无 END（中断或仍在跑）" % name)
            elif last["exit"] == 2:
                out["problems"].append("%s 退出码 2：池内无可处理标的" % name)
            elif last["exit"] != 0:
                out["problems"].append("%s 退出码 %s ≠ 0" % (name, last["exit"]))

    # 2) 产出
    d = RESEARCH / ymd
    files = sorted(d.glob("*.json")) if d.is_dir() else []
    levels, degraded, codes = {}, 0, []
    for f in files:
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            out["problems"].append("无法解析：%s" % f.name)
            continue
        s = doc.get("summary") or {}
        lv = s.get("recommendation_level") or "?"
        levels[lv] = levels.get(lv, 0) + 1
        degraded += int(s.get("seats_degraded") or 0)
        codes.append(doc.get("code"))
    out["output"] = {"dir": _rel(d),
                     "files": len(files), "levels": levels,
                     "degraded_total": degraded, "codes": codes}
    if not files:
        out["problems"].append("当天没有产出 JSON")
    elif degraded:
        out["problems"].append("席位降级累计 %d 次（模型/网络可能抖动）" % degraded)

    # 产出目录可能按 pool_date 归档（≠ 运行日），索引里的 run_date 才是今天跑过哪些
    idx_today = []
    if INDEX.is_file():
        for line in INDEX.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("run_date") == day:
                idx_today.append(r)
    if idx_today and not files:
        out["output"]["index_today"] = len(idx_today)
        out["output"]["note"] = ("今日跑过 %d 只，但产出目录按 pool_date 归档（%s），非 %s"
                                  % (len(idx_today), idx_today[0].get("pool_date"), day))
        out["problems"] = [p for p in out["problems"] if "没有产出" not in p]

    # 3) 索引
    if INDEX.is_file():
        n = 0
        for line in INDEX.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            # 新记录带 run_date（按运行日）；老记录只有 pool_date，按池日期兜底
            if r.get("run_date") == day or (not r.get("run_date") and r.get("pool_date") == day):
                n += 1
        out["index_rows"] = n
        if files and n < len(files):
            out["problems"].append("索引只登记 %d 条，产出 %d 条（不一致）" % (n, len(files)))
    else:
        out["index_rows"] = 0

    out["healthy"] = not out["problems"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="每日任务状态检查")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    r = check(args.date)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r["healthy"] else 1
    lg, op = r.get("log") or {}, r.get("output") or {}
    print("日期      %s" % r["date"])
    if not lg.get("exists"):
        print("日志      无")
    else:
        bs = lg.get("by_script") or {}
        print("日志      %d 次运行 %s" % (lg.get("runs"),
              "|".join("%s×%d" % (k.split('.')[0], v) for k, v in bs.items())))
        print("派活      %s → %s，exit=%s，%.1fs" % (lg.get("last_start") or "未运行",
              lg.get("last_end") or "-", lg.get("exit"), lg.get("elapsed_s") or 0))
    print("产出      %d 只 ｜ %s ｜ 降级合计 %d"
          % (op.get("files") or 0,
             "、".join("%s %d" % (k, v) for k, v in (op.get("levels") or {}).items()) or "—",
             op.get("degraded_total") or 0))
    print("索引      %d 条" % r.get("index_rows", 0))
    if r["healthy"]:
        print("结论      ✅ 正常")
        return 0
    print("结论      ❌ 有问题：")
    for p in r["problems"]:
        print("          · %s" % p)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
