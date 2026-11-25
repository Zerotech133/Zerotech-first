"""TdxSync 长尾兜底批（2026-11-05，data_hub 对账后补位）。

背景：11-02 TdxSync 拆四批（A_高频/B_财务/C_低频/D_缺口，17:35-18:05）后，
四批共 73 张表，远端共 183 键——约 110 张长尾表不在任何批次，
11-01 起再无每日增量（govern 对账 84 张 xtcloud 滞后 5-7 天实证）。

设计：不复制四批表单（会与另一位 owner 的任务定义漂移），改按**漂移检测**：
  data/tdx/<table>/ 内最新文件 mtime 落后超过 --max-age-hours（默认 36h）
  且 manifest done=true 且不在 SKIP_DEFAULT 且目录结构可识别
  → 收入本轮 --tables 清单调 tdx_sync.py 增量。
四批覆盖的表每天 17:35 后都是新的，天然不入选；四批漏掉的表第二天早晨被兜住。
用法：
  python tdx_tail_sync.py --dry-run   # 只打印入选表清单
  python tdx_tail_sync.py             # 实跑增量（内部仍幂等，无新数据即 0 行跳过）
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "data" / "tdx"
MANIFEST = OUT / "_manifest.json"
SYNC_SCRIPT = HERE / "tdx_sync.py"

# 与 tdx_sync.py 同口径：深表单独开关，兜底批永不碰
SKIP_DEFAULT = {
    "ts_rt_min",        # 分钟深表 7167 万行
    "tdx_sector_min",   # 分钟深表 3625 万行
    # 2026-11-05：无业务日期列（只有 ts_code/con_code/con_name/_fetched_at），
    # 1559 万行"当前成分快照"，增量无从判定 → 每天被选进来只会 SKIP 刷日志。
    # 正确做法是月级全量快照刷新（3119 页/次），见 reports/data_hub/xtcloud_tail_20261105.md
    "ts_ths_member",
}

LOG = Path(r"C:\Temp\tdx_tail_sync.log")
# 异常专用落点：进程可能在 print 之前就死，stdout 里的 traceback 也会跟着丢
TRACE_LOG = Path(r"C:\Temp\tdx_tail_sync_traceback.log")


def latest_mtime(table: str) -> float:
    """表目录里最新文件的 mtime；目录不存在或为空返回 0。"""
    d = OUT / table
    if not d.is_dir():
        return 0.0
    newest = 0.0
    try:
        for dirpath, _, files in os.walk(d):
            for name in files:
                try:
                    m = os.path.getmtime(os.path.join(dirpath, name))
                except OSError:
                    continue
                if m > newest:
                    newest = m
    except OSError:
        return 0.0
    return newest


# 2026-11-26：verified_stale 之外再加一路判据 —— freshness 超 SLA 也入选。
# 档位与 build_catalog._STALE_DAYS_BY_FREQ / sources.yaml 保持一致。
_SLA_DAYS = {
    "RT": 3, "D": 3, "W": 10, "M": 60, "Q": 150,
    "A": 400, "Y": 400, "EVENT": 15,
}
_SLA_DEFAULT = 7
_CATALOG = HERE / "data" / "catalog.json"
_catalog_cache = None


def _load_catalog():
    """读 catalog.json 的 tables 段（只读、带缓存）。失败返回 None。"""
    global _catalog_cache
    if _catalog_cache is not None:
        return _catalog_cache or None
    try:
        import json as _json
        c = _json.loads(_CATALOG.read_text(encoding="utf-8"))
        _catalog_cache = c.get("tables") or {}
    except Exception:
        _catalog_cache = {}          # 读不到就记空，等于关掉这条判据
    return _catalog_cache or None


def _freshness_exceeds_sla(table: str) -> str | None:
    """若该表 catalog 里的 freshness 落后超过 SLA，返回原因串；否则 None。

    只读 catalog.json，不触发任何重建。catalog 缺失/无 freshness 一律返回 None
    （等于该判据不生效，行为退回改动前）。
    """
    cat = _load_catalog()
    if not cat:
        return None
    meta = cat.get(table) or {}
    if meta.get("static_no_date"):
        return None          # 静态表（板块定义/基础信息）无时间维，不该被当成落后
    f = str(meta.get("freshness") or "")
    if not (len(f) == 8 and f.isdigit()):
        return None
    try:
        y, mo, d = int(f[:4]), int(f[4:6]), int(f[6:8])
        from datetime import date as _date
        lag = (_date.today() - _date(y, mo, d)).days
    except ValueError:
        return None
    freq = str(meta.get("freq") or "").upper()
    sla = _SLA_DAYS.get(freq, _SLA_DEFAULT)
    if lag > sla:
        return "freshness=%s lag=%dd > %s档%d天" % (f, lag, freq or "?", sla)
    return None


def select_stale(manifest: dict, *, max_age_hours: float, now: float | None = None) -> tuple[list[str], list[str]]:
    """→ (入选表, 跳过原因表)。纯函数（mtime 由 latest_mtime 注入前先收集）。"""
    now = now if now is not None else time.time()
    cutoff = now - max_age_hours * 3600
    picked: list[str] = []
    skipped: list[tuple[str, str]] = []
    for table, meta in manifest.items():
        if not isinstance(meta, dict):
            continue
        if table in SKIP_DEFAULT:
            skipped.append((table, "SKIP_DEFAULT"))
            continue
        if not meta.get("done"):
            skipped.append((table, "done=false（未完成初拉，兜底批不接）"))
            continue
        rows = meta.get("rows")
        if isinstance(rows, int) and rows == 0:
            skipped.append((table, "rows=0"))
            continue
        m = latest_mtime(table)
        if m == 0.0:
            skipped.append((table, "无落盘目录（sqlite 外置表或未拉）"))
            continue
        # 2026-11-26：两路判据取并集。
        #   mtime 落后 —— 原来就有，抓「一直没跑」
        #   freshness 超 SLA —— 新加，抓「跑过但没拉到新数据」（mtime 被刷新后
        #     原逻辑会失明 36 小时，上游刚好在那窗口延迟就整轮错过）
        stale_reason = _freshness_exceeds_sla(table)
        if m < cutoff or stale_reason:
            picked.append(table)
    picked.sort()
    return picked, [f"{t} ({r})" for t, r in skipped]


def run(picked: list[str]) -> int:
    """调 tdx_sync.py 增量（沿用其分批/重试/锁语义）。

    子进程输出必须进**同一条流**且**不缓冲**。stdout 被计划任务重定向到文件后
    是块缓冲（不再是 tty），进程若异常终止，缓冲区里的一切会整段丢失，连
    traceback 都读不到 —— 11-17 那轮 rc=1 零输出就是这个形态。因此：
      -u            关掉子进程缓冲，让它写到哪一行就落哪一行
      stderr=STDOUT 把 traceback 并进同一条流，不再分落到 err.log
    返回码语义不变：仍是子进程的返回码。
    """
    if not picked:
        return 0
    cmd = [
        sys.executable,
        "-u",
        "-X",
        "utf8",
        str(SYNC_SCRIPT),
        "--tables",
        ",".join(picked),
    ]
    print("[tail] child %s (-u -X utf8) tables=%d" % (sys.executable, len(picked)), flush=True)
    t0 = time.time()
    rc = subprocess.call(cmd, cwd=str(HERE), stderr=subprocess.STDOUT)
    print("[tail] child rc=%d elapsed=%.1fs" % (rc, time.time() - t0), flush=True)
    return rc


def _dump_traceback(exc: BaseException) -> str:
    """把异常连同现场写进独立文件，返回落点路径。

    不使用 stdout：本脚本被计划任务以重定向方式调用，若进程在 print 之前就死，
    stdout 里的 traceback 一样会丢。文件写入是最后一道可读证据。
    """
    try:
        TRACE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with TRACE_LOG.open("a", encoding="utf-8") as fh:
            fh.write("==== %s ====\n" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            fh.write("argv  : %r\n" % (sys.argv,))
            fh.write("cwd   : %s\n" % os.getcwd())
            fh.write("python: %s\n" % sys.version.replace("\n", " "))
            fh.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
            fh.write("\n")
        return str(TRACE_LOG)
    except OSError:
        return "(写入失败)"


def main() -> int:
    # 与 -u 等效：本进程 stdout 被重定向到文件时是块缓冲，崩溃前的一切都会丢。
    # 行缓冲把「最后一行」当场钉在盘上；输出内容一字未改。
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(line_buffering=True)
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="只打印入选清单，不取数")
    ap.add_argument("--max-age-hours", type=float, default=36.0)
    args = ap.parse_args()

    if not MANIFEST.exists():
        print("manifest 缺失：%s" % MANIFEST)
        return 2
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    picked, skipped = select_stale(manifest, max_age_hours=args.max_age_hours)

    print("兜底批入选 %d 张（mtime 落后 >%.0fh）：" % (len(picked), args.max_age_hours))
    for t in picked:
        print("  +", t)
    if args.dry_run:
        print("dry-run，共 %d 张，未取数。跳过 %d 张（SKIP_DEFAULT/未完成/无目录）。" % (len(picked), len(skipped)))
        return 0

    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("[tail] %s start, %d tables" % (started, len(picked)))
    rc = run(picked)
    line = "tail %s tables=%d rc=%d" % (started, len(picked), rc)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    print(line)
    return rc


if __name__ == "__main__":
    # 返回码语义不变：正常路径原样透传，异常路径仍是 1（此前靠 Python 未捕获
    # 异常的默认 rc=1）；argparse 的 SystemExit(2) 也原样上抛，不吞。
    try:
        _rc = main()
    except SystemExit:
        raise
    except BaseException as _exc:  # noqa: BLE001 - 兜住一切，只为留下证据
        _where = _dump_traceback(_exc)
        try:
            print("[tail] FATAL %s: %s" % (type(_exc).__name__, _exc), flush=True)
            print("[tail] traceback -> %s" % _where, flush=True)
        except Exception:
            pass
        _rc = 1
    raise SystemExit(_rc)
