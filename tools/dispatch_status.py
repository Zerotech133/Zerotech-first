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
        starts = re.findall(r"^START (\S+ \S+)", text, re.M)
        ends = re.findall(r"^END\s+(\S+ \S+)\s+exit=(-?\d+)\s+elapsed=([\d.]+)s", text, re.M)
        out["log"] = {
            "exists": True,
            "runs": len(starts),
            "last_start": starts[-1] if starts else None,
            "last_end": ends[-1][0] if ends else None,
            "exit": int(ends[-1][1]) if ends else None,
            "elapsed_s": float(ends[-1][2]) if ends else None,
            "size_kb": round(log.stat().st_size / 1024, 1),
        }
        if not ends:
            out["problems"].append("日志有 START 但没有 END：进程可能被中断或仍在运行")
        elif int(ends[-1][1]) == 2:
            out["problems"].append("退出码 2：池内无可处理标的（池为空/池日期未更新），本次未产出")
        elif int(ends[-1][1]) != 0:
            out["problems"].append("上次退出码 %s ≠ 0" % ends[-1][1])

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

    # 3) 索引
    if INDEX.is_file():
        n = 0
        for line in INDEX.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                if json.loads(line).get("pool_date") == day:
                    n += 1
            except ValueError:
                continue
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
    print("日志      %s" % ("无" if not lg.get("exists") else
                            "%d 次运行，最近 %s → %s，exit=%s，%.1fs，%.1fKB"
                            % (lg["runs"], lg.get("last_start"), lg.get("last_end"),
                               lg.get("exit"), lg.get("elapsed_s") or 0, lg.get("size_kb") or 0)))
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
