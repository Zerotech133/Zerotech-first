# -*- coding: utf-8 -*-
"""从远端 02（10.8.0.2）增量同步产线数据到本机收件箱。

背景（2026-11-26 查清）：
    · 远端 02 的 `_pipeline/data/clean/` 只保留 **3 天**（滚动窗口）
    · 本机上次同步是 2026-11-21，11-21~11-23 的 clean 已被滚掉，不可恢复
    · 所以必须**每天拉**，且本机要**累积保存**（远端会滚掉，本机不能跟着滚）

设计：
    本机 `data/_inbox/vid1/daily_clean/daily_clean.jsonl` 是**累积仓**：
      1. 读本机已有（可能没有）
      2. scp 拉远端所有 clean/*.jsonl
      3. 按 `clean_id` 去重合并
      4. 写回本机
      5. 写 manifest 交给 `ingest --auto`（或 --replace）

不直接写 `_curated/`：走收件箱 → ingest 闸门，血缘与登记一条不变。

用法：
    python ops/sync_from_remote02.py                 # 同步 clean
    python ops/sync_from_remote02.py --dry-run       # 只看会拉什么
    python ops/sync_from_remote02.py --no-ingest     # 只落收件箱不投递
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# 累积仓必须放在 _inbox **外面**：
#   ingest 成功后会把收件箱里的源文件移到 `_accepted/` 留档，累积仓跟着被搬走，
#   下次同步就从 0 行开始 —— 实测第二次跑时日志显示「本机已有: 0 行」，
#   而远端只留 3 天，等于历史永远攒不起来。
# 所以：累积仓常驻 `_sync_cache/`，每次镜像一份到收件箱供 ingest 消费。
CACHE_DS = REPO / "quant_backtest" / "data" / "_sync_cache" / "vid1" / "daily_clean"
ACCUM = CACHE_DS / "daily_clean.jsonl"

INBOX_DS = REPO / "quant_backtest" / "data" / "_inbox" / "vid1" / "daily_clean"
MANIFEST = INBOX_DS / "manifest.json"

KEY_FILE = Path.home() / ".ssh" / "id_ed25519_10_8_0_4"
REMOTE_HOST = "admin@10.8.0.2"
REMOTE_DIR = "C:/Users/admin/Documents/deepseek-harness/default-workspace/_pipeline/data/clean"

SSH_OPTS = [
    "-o", "ConnectTimeout=10",
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=no",
    "-o", "LogLevel=ERROR",
]


_LOG_FILE = REPO / "quant_backtest" / "data" / "_inbox" / "_auto" / (
    "sync_remote02_%s.log" % datetime.now().strftime("%Y%m%d"))


def log(msg: str) -> None:
    """同时打屏与落文件。

    必须落文件：计划任务用 pythonw.exe 跑，无控制台，print 会直接丢掉 ——
    出问题时没有任何线索可查。
    """
    line = "[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_FILE.open("a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _run(args: list[str], timeout: int = 300, cwd: str | None = None) -> tuple[int, str, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL,
                           cwd=cwd)
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def list_remote() -> list[str]:
    """返回远端 clean 目录下的 *.jsonl 文件名列表。"""
    cmd = "dir /b \"%s\\*.jsonl\"" % REMOTE_DIR.replace("/", "\\")
    rc, out, err = _run(["ssh"] + SSH_OPTS + ["-i", str(KEY_FILE), REMOTE_HOST, cmd])
    if rc != 0:
        raise RuntimeError("列远端失败 rc=%d: %s" % (rc, err.strip()[:200]))
    return [ln.strip() for ln in out.splitlines() if ln.strip().endswith(".jsonl")]


def scp_down(remote_name: str, local: Path) -> bool:
    src = "%s:%s/%s" % (REMOTE_HOST, REMOTE_DIR, remote_name)
    rc, out, err = _run(["scp"] + SSH_OPTS + ["-i", str(KEY_FILE), src, str(local)])
    if rc != 0:
        log("  scp %s 失败 rc=%d %s" % (remote_name, rc, err.strip()[:150]))
        return False
    return True


def load_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(o, dict):
                out.append(o)
    return out


def write_jsonl(p: Path, rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        for o in rows:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    tmp.replace(p)


_RE_URL_DATE = re.compile(r"/(20\d{2})/(\d{2})/(\d{2})/")
_RE_ISO_DATE = re.compile(r"^(20\d{2})[-/]?(\d{2})[-/]?(\d{2})")


def normalize_dates(rows: list[dict]) -> tuple[list[dict], dict]:
    """给每行加统一的 `trade_date`（YYYYMMDD）与 `t_quality`。

    为什么必须归一：
      · 远端 `t` 混了 4 种时区（+00:00 216 / Z 495 / 无时区 1291 / +08:00 1352），
        原样存下去下游没法比较
      · 39 行 `t` 为空（全是「海外标题」news），但 url 里有日期
        （https://www.cnbc.com/2026/11/25/xxx）

    处理顺序：t 能解析就用 t → 否则从 url 抽 → 都没有则 trade_date 留空，
    并标 t_quality=missing（由调用方决定丢还是留）。
    """
    stats = {"from_t": 0, "from_url": 0, "missing": 0}
    for o in rows:
        d = None
        t = str(o.get("t") or "").strip()
        if t:
            m = _RE_ISO_DATE.match(t)
            if m:
                d = "%s%s%s" % (m.group(1), m.group(2), m.group(3))
        if d:
            o["trade_date"] = d
            o["t_quality"] = "from_t"
            stats["from_t"] += 1
            continue
        u = str(o.get("url") or "") + " " + str(o.get("clean_id") or "")
        m = _RE_URL_DATE.search(u)
        if m and "19900101" <= "%s%s%s" % (m.group(1), m.group(2), m.group(3)) <= "20991231":
            o["trade_date"] = "%s%s%s" % (m.group(1), m.group(2), m.group(3))
            o["t_quality"] = "from_url"
            stats["from_url"] += 1
            continue
        o["trade_date"] = None
        o["t_quality"] = "missing"
        stats["missing"] += 1
    return rows, stats


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从远端 02 同步产线数据")
    ap.add_argument("--dry-run", action="store_true", help="只看会拉什么，不落盘")
    ap.add_argument("--no-ingest", action="store_true", help="只落收件箱，不投递")
    args = ap.parse_args(argv)

    t0 = time.time()
    if not KEY_FILE.exists():
        log("密钥不存在: %s" % KEY_FILE)
        return 1

    # 1) 远端文件清单
    try:
        remote = sorted(list_remote())
    except RuntimeError as e:
        log(str(e))
        return 1
    log("远端 clean/: %d 个文件 %s" % (len(remote), remote))
    if not remote:
        log("远端没有文件，退出")
        return 0

    # 2) 本机已有
    have = load_jsonl(ACCUM)
    have_keys = {o.get("clean_id") for o in have if o.get("clean_id")}
    log("本机已有: %d 行 / %d 个 clean_id" % (len(have), len(have_keys)))

    if args.dry_run:
        for name in remote:
            log("  会拉: %s" % name)
        log("dry-run，未拉取")
        return 0

    # 3) 逐个 scp，合并去重
    added_files = 0
    added_rows = 0
    merged = dict((o["clean_id"], o) for o in have if o.get("clean_id"))
    # 保留没有 clean_id 的行（极端情况）
    nocid = [o for o in have if not o.get("clean_id")]

    with tempfile.TemporaryDirectory() as td:
        for name in remote:
            tmp = Path(td) / name
            if not scp_down(name, tmp):
                continue
            rows = load_jsonl(tmp)
            added_files += 1
            new_cnt = 0
            for o in rows:
                cid = o.get("clean_id")
                if not cid:
                    nocid.append(o)
                    continue
                if cid not in merged:
                    new_cnt += 1
                merged[cid] = o          # 后者覆盖（远端更新）
            added_rows += new_cnt
            log("  %s -> %d 行（新增 %d）" % (name, len(rows), new_cnt))

    # 4) 归一日期列（远端 t 混 4 种时区、39 行 t 为空需从 url 补）
    all_rows = list(merged.values()) + nocid
    all_rows, dstat = normalize_dates(all_rows)
    log("日期归一: from_t=%d from_url=%d missing=%d" % (
        dstat["from_t"], dstat["from_url"], dstat["missing"]))
    # missing 的丢掉（比例小，且 clean_id 含 url 可回溯）
    if dstat["missing"]:
        all_rows = [o for o in all_rows if o.get("trade_date")]
        log("  丢弃 trade_date 仍为空的 %d 行" % dstat["missing"])
    # 按 t 排序（没有 t 的排后面）
    all_rows.sort(key=lambda o: str(o.get("t") or ""))
    write_jsonl(ACCUM, all_rows)
    log("累积仓: %d 行（本次新增 %d） -> %s" % (len(all_rows), added_rows, ACCUM))

    # 镜像一份到收件箱（ingest 只认 _inbox/<team>/<dataset>/）
    write_jsonl(INBOX_DS / "daily_clean.jsonl", all_rows)
    log("镜像到收件箱: %s" % (INBOX_DS / "daily_clean.jsonl"))

    # 5) 写 manifest
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps({
        "dataset": "daily_clean",
        "team": "vid1",
        "domain": "alt",
        "freq": "D",
        "date_col": "trade_date",
        "key_cols": ["clean_id"],
        "note": "trade_date 由 t 归一（YYYYMMDD），t 缺失时从 url 补；原始 t 保留不动",
        "producer": "张嶷·军情司（VID1）",
        "upstream": ("远端 02（10.8.0.2）_pipeline/data/clean/*.jsonl，"
                     "经 ops/sync_from_remote02.py 增量同步并本机累积"
                     "（远端只留 3 天滚动窗口，本机不跟着滚）"),
        "description": ("产线每日清洗后的线索池：source/kind/ref/时间/标题/正文/URL/权重/flags。"
                        "覆盖 youtube / bilibili / weibo 等来源"),
        "rows": len(all_rows),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log("manifest: rows=%d" % len(all_rows))

    # 6) 投递
    if args.no_ingest:
        log("--no-ingest，跳过投递")
        return 0

    exists = ACCUM.with_name("part_0000.parquet")
    dest = REPO / "quant_backtest" / "data" / "_curated" / "vid1" / "daily_clean"
    replace = dest.exists()
    cmd = [sys.executable, "-X", "utf8", "-m", "data_hub", "ingest",
           "--from", "vid1/daily_clean"]
    if replace:
        cmd.append("--replace")
    # `-m data_hub` 要求 cwd 在 tools/ 下，否则模块找不到
    rc, out, err = _run(cmd, timeout=600, cwd=str(REPO / "tools"))
    log("投递 rc=%d%s" % (rc, "（--replace）" if replace else ""))
    for line in (out + err).splitlines():
        if any(k in line for k in ('"status"', '"rows"', '"gate"', '"issues"')):
            log("  " + line.strip())

    log("完成，用时 %.1fs" % (time.time() - t0))
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
