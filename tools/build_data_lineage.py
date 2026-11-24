# -*- coding: utf-8 -*-
"""生成「数据怎么来」全景页：源 → 探活 → 适配器 → 落盘 → 调度 → 目录 → 对账。

与 portal/static/dw_v2.html 的分工：
  dw_v2    = 数据仓「有什么」（261 目录表 / 75 源 / 质量 / 部门）
  本页      = 数据仓「怎么来」（31 登记源 → 5 适配器 → 5 落盘 → 3 调度 → 对账缺口）

用法：
    python tools/build_data_lineage.py            # 生成 portal/static/data_lineage.html
    python tools/build_data_lineage.py --json     # 只打印采集到的数据

设计：单文件 HTML，数据全部内联（无 fetch / 无 CDN），双击 file:// 即可打开。
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "quant_backtest"))

OUT = REPO / "portal" / "static" / "data_lineage.html"
DH = REPO / "tools" / "data_hub"
LANDING = REPO / "data_hub_landing"
REPORTS = REPO / "reports" / "data_hub"
CATALOG = REPO / "quant_backtest" / "data" / "catalog.json"
WH = REPO / "quant_backtest" / "data" / "warehouse_registry.json"

# 采集适配器：与 tools/data_hub/collect.py 的 ADAPTERS 对应（人工登记用途说明）
ADAPTERS = [
    {"id": "eastmoney", "label": "东财日 K", "target": "东财 K 线 JSON",
     "writing": "data_hub_landing/eastmoney/<secid>/", "status_note": "API 域被连接重置（见探活）"},
    {"id": "sina", "label": "新浪实时快照", "target": "hq.sinajs.cn（需 Referer）",
     "writing": "data_hub_landing/sina/<codes>/", "status_note": "已在跑（每日 15:05）"},
    {"id": "guba", "label": "股吧帖子流", "target": "guba.eastmoney.com/list,<code>.html",
     "writing": "data_hub_landing/guba/<code>/", "status_note": "已在跑（每日 08:20，白天窗口）"},
    {"id": "stooq", "label": "Stooq 海外日线", "target": "stooq CSV",
     "writing": "data_hub_landing/stooq/", "status_note": "站返回 JavaScript 挑战页，已降级 guarded"},
    {"id": "binance_square", "label": "币安广场", "target": "binance square",
     "writing": "data_hub_landing/binance_square/", "status_note": "本机出口 ProxyError"},
]


def run_ps(cmd: str, timeout: int = 60) -> str:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return (r.stdout or "").strip()
    except Exception as e:  # noqa: BLE001
        return "__ERR__ %s: %s" % (type(e).__name__, e)


def load_sources() -> list[dict]:
    sys.path.insert(0, str(REPO))
    from tools.data_hub import registry
    data = registry.load()
    out = []
    for s in data.get("sources") or []:
        probe = s.get("probe") or {}
        out.append({
            "id": s.get("id"), "name": s.get("name"), "domain": s.get("domain"),
            "status": s.get("status"), "freq": s.get("freq"),
            "proxy": s.get("proxy_policy"), "adapter": s.get("adapter"),
            "license": s.get("license"),
            "probe_url": probe.get("url") or "",
            "note": (s.get("note") or "")[:120],
        })
    return out


def load_landing() -> list[dict]:
    out = []
    if not LANDING.exists():
        return out
    for man in sorted(LANDING.rglob("_manifest.json")):
        try:
            m = json.loads(man.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        parts = {k: v for k, v in m.items() if k.startswith("part_")}
        ds_name = "%s/%s" % (man.parent.parent.name, man.parent.name)
        if not parts:
            # 单文件型（如 sentiment_daily）：manifest 结构是 {file, writes:[...]}
            writes = m.get("writes") or []
            if not writes:
                continue
            last_w = writes[-1] or {}
            out.append({
                "dataset": ds_name + "（单文件）",
                "adapter": man.parent.parent.name,
                "code": man.parent.name,
                "parts": 1,
                "rows": int(last_w.get("rows") or 0),
                "last_fetch": str(last_w.get("at") or "")[:19].replace("T", " "),
                "source_url": "重算覆盖写（%d 次历史写入）" % len(writes),
                "policy": "os.replace 原子替换",
                "columns": 0,
            })
            continue
        rows = sum(int((v or {}).get("rows") or 0) for v in parts.values())
        fetched = [(v or {}).get("fetched_at") or "" for v in parts.values()]
        last = max(fetched) if fetched else ""
        first = next(iter(parts.values())) or {}
        out.append({
            "dataset": ds_name,
            "adapter": man.parent.parent.name,
            "code": man.parent.name,
            "parts": len(parts), "rows": rows,
            "last_fetch": last[:19].replace("T", " "),
            "source_url": (first.get("source_url") or "")[:80],
            "policy": first.get("policy") or "",
            "columns": len(first.get("columns") or []),
        })
    out.sort(key=lambda x: x["last_fetch"], reverse=True)
    return out


def load_tasks() -> list[dict]:
    # 注意：PowerShell 的 if 不能当表达式内联进哈希表字面量，必须先把值算进变量。
    cmd = (
        "Get-ScheduledTask | Where-Object { $_.TaskName -match 'DataHub' } | ForEach-Object { "
        "$i = Get-ScheduledTaskInfo -TaskName $_.TaskName -TaskPath $_.TaskPath -ErrorAction SilentlyContinue; "
        "$tr = ($_.Triggers | ForEach-Object { if ($_.StartBoundary) { ([datetime]$_.StartBoundary).ToString('HH:mm') } }) -join ','; "
        "$lr = if ($i.LastRunTime) { $i.LastRunTime.ToString('MM-dd HH:mm') } else { '-' }; "
        "$nx = if ($i.NextRunTime) { $i.NextRunTime.ToString('MM-dd HH:mm') } else { '-' }; "
        "[PSCustomObject]@{ name=$_.TaskName; state=$_.State; at=$tr; limit=$_.Settings.ExecutionTimeLimit; "
        "lastrun=$lr; result=$i.LastTaskResult; next=$nx; logon=$_.Principal.LogonType } } | ConvertTo-Json -Compress"
    )
    raw = run_ps(cmd)
    if raw.startswith("__ERR__") or not raw:
        return []
    try:
        d = json.loads(raw)
    except Exception:  # noqa: BLE001
        return []
    if isinstance(d, dict):
        d = [d]
    out = []
    for t in d:
        rc = t.get("result")
        out.append({
            "name": t.get("name"), "state": t.get("state"), "at": t.get("at"),
            "limit": t.get("limit"), "lastrun": t.get("lastrun"),
            "result": ("0x%08X" % rc) if isinstance(rc, int) and rc >= 0 else str(rc),
            "result_ok": rc == 0, "next": t.get("next"), "logon": t.get("logon"),
        })
    out.sort(key=lambda x: x["at"] or "")
    return out


def load_probe() -> dict:
    """最新一次探活的逐源结论。"""
    files = sorted(REPORTS.glob("probe_*.jsonl"))
    if not files:
        return {"as_of": "", "rows": [], "counts": {}}
    f = files[-1]
    rows = []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        # 字段名以 probe.py 实际写出的为准：source / name / verdict / status /
        # latency_ms / policy_used / error。早期这里读的是 r["id"]，而 jsonl 里没有
        # id 字段 —— 导致页面探活表的源名一列全是空。2026-11-25 修。
        rows.append({
            "id": r.get("source") or r.get("id") or "?",
            "name": r.get("name") or "",
            "verdict": r.get("verdict"), "status": r.get("status"),
            "latency": r.get("latency_ms"),
            "policy": r.get("policy_used") or r.get("policy"),
            "note": (r.get("error") or r.get("detail") or r.get("note") or "")[:90],
        })
    counts = {}
    for r in rows:
        v = r.get("verdict")
        if v:
            counts[v] = counts.get(v, 0) + 1
    return {"as_of": f.stem.replace("probe_", ""), "file": f.name, "rows": rows, "counts": counts}


def load_govern() -> dict:
    from tools.data_hub import govern
    from datetime import date
    rep = govern.audit(today=date.today())
    by_channel = {}
    for name, meta in (json.loads(CATALOG.read_text(encoding="utf-8")).get("tables") or {}).items():
        ch = str((meta or {}).get("source") or "?")
        by_channel[ch] = by_channel.get(ch, 0) + 1
    return {
        "scale": rep["scale"],
        "stale": [{k: r.get(k) for k in ("table", "source", "freq", "freshness",
                                         "lag_days", "sla_days", "lag_basis", "grade")}
                  for r in rep["stale"]],
        "orphan": rep["orphan_tables"],
        "unregistered": rep["unregistered"],
        "skipped_lifecycle": len(rep.get("skipped_by_lifecycle") or []),
        "by_channel": sorted(by_channel.items(), key=lambda kv: -kv[1]),
    }


def _is_reparse(p: Path) -> bool:
    """Windows junction / symlink / mount point 都带 REPARSE_POINT 属性。

    必须跳过：仓内 `zerobound-kg` 是指向 C:\\项目\\zerobound-kg 的 Junction，
    实测 os.walk 会走进去，把同一个 18.9 GB 算两遍（体积虚高）。
    """
    try:
        st = os.stat(p, follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def _dir_size(p: Path) -> tuple[int, int]:
    """(文件数, 字节数)。跳过 reparse point，其余全算。"""
    n = 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(p):
        dirnames[:] = [d for d in dirnames if not _is_reparse(Path(dirpath) / d)]
        for f in filenames:
            fp = Path(dirpath) / f
            try:
                total += fp.lstat().st_size
                n += 1
            except OSError:
                continue
    return n, total


# 存储层：数据仓的「数据在哪」。
# 2026-11-25 三改：前两版都覆盖不全——
#   第一版只列 5 个根（64 GB），漏了 zerobound-kg/data 13.3 GB；
#   第二版补到 7 个根（77.2 GB），但仍然只覆盖全仓 >100MB 目录里的 16/37。
# 全仓实测：37 个 >100 MB 目录、合计 173 GB（已扣除 junction 重复的 18.9 GB）。
# 故改为 6 组全量列，任何 >100 MB 的目录都必须能在其中找到位置。
STORAGE_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    ("数据根（真正被消费的数据）", [
        ("quant_backtest/data", "主仓：261 目录表的数据本体（parquet/sqlite 分片）"),
        ("../zerobound-kg/data", "知识图谱与公告历史（零界 KG 数据根）"),
        ("knowledge/00_数据仓", "语料层（对外知识库数据仓）"),
        ("news_collector", "news 顶层数据文件（news.db 等库，非 data 子目录）"),
        ("news_collector/data", "新闻 / 情绪 / 回测产物"),
        ("agent_platform/data", "情报与审计事实库（intel_facts / jev_audit）"),
        ("data_hub_landing", "data_hub 采集落地区（第五节逐数据集展开）"),
        ("portal/data", "门户运行态（选股明细 / 任务审计）"),
    ]),
    ("语料与知识库层（知识库/ 下的分层）", [
        ("knowledge/01_数据分包", "原始数据分包"),
        ("knowledge/10_规范化", "规范化层"),
        ("knowledge/20_清洗", "清洗层"),
        ("knowledge/30_知识单元", "知识单元层"),
        ("knowledge/40_索引", "索引层"),
        ("knowledge/50_RAG", "RAG 检索层"),
        ("knowledge/95_KG", "知识图谱导出"),
        ("knowledge/_attic_20261118", "归档（attic）"),
    ]),
    ("备份与归档", [
        ("backups", "每日全量备份（2026-11-21/22/23/24 各一份 + db / neo4j / kgap）"),
        ("news_collector/backups", "news 库备份"),
        ("../zerobound-kg/backups", "KG 库备份"),
    ]),
    ("模型与权重", [
        ("news_collector/models", "情绪/新闻模型权重"),
        ("models", "通用模型目录"),
        ("quant_backtest/.models", "量化模型目录"),
    ]),
    ("产物（数据仓的产出，不是源）", [
        ("reports", "各类报告产物（含 data_hub 的 govern/probe）"),
        ("research", "研究产物"),
        ("automation_runs", "自动化运行留痕"),
        ("outputs", "输出目录"),
        ("deliverables", "交付文档"),
        ("work", "临时工作区"),
        ("osint_video", "OSINT 视频产物"),
        ("quant_backtest/reports", "量化报告"),
        ("quant_backtest/_qpzm_rd_20261106", "研发批次产物"),
        ("../zerobound-kg/reports", "KG 报告"),
    ]),
    ("代码与工具（不计入数据仓）", [
        ("tools", "工具脚本与内嵌资源"),
        ("CowAgent", "外部 agent 工具目录"),
        ("Hermes", "Hermes 运行目录"),
        ("inbox", "收件 / 下载"),
        ("bin", "二进制"),
        ("../zerobound-kg/deploy", "KG 部署产物"),
        ("../zerobound-kg/factor_proto", "因子原型"),
        ("../zerobound-kg/.testinfra", "测试基础设施"),
    ]),
    # 第七组：校验脚本（tools/verify_data_lineage_coverage.py）抓到的第三处遗漏 ——
    # .git / .worktrees / .venvs / .venv_czsc 共 12.4 GB，前三版全被「排除法」扔掉了。
    # 它们不属于数据仓，但既然是全量扫出来的，就必须有归属（否则就是「归不了类」）。
    ("基础设施（版本控制 / 工作副本 / 虚拟环境，不计入数据仓）", [
        (".worktrees", "git worktree 副本（20 个分支的完整副本，内容高度重复）"),
        (".git", "git 元数据"),
        (".venvs", "Python 虚拟环境"),
        ("quant_backtest/.venv_czsc", "czsc 虚拟环境"),
    ]),
]
# 兼容旧变量名（render 里用到 roots）
STORAGE_ROOTS = STORAGE_GROUPS[0][1]
KB_ROOT = Path(r"C:\项目\知识库\00_数据仓")


def resolve_storage_path(rel: str) -> Path:
    """组定义里的相对路径 → 绝对路径。

    三种前缀：
      knowledge/xxx  → C:\\项目\\知识库\\xxx（语料层不在 AI助手 下）
      ../xxx         → C:\\项目\\xxx（仓外，如 zerobound-kg）
      其他           → 仓内相对路径
    **生成器与校验脚本共用这一个函数**，避免两边各写一套路径规则后互相不认。
    """
    if rel.startswith("knowledge/"):
        return (KB_ROOT.parent / rel.split("/", 1)[1]).resolve()
    return (REPO / rel).resolve()


def all_storage_entries() -> list[tuple[str, str, str]]:
    """(组名, 相对路径, 说明) 的全量清单，供校验与统计复用。"""
    return [(label, rel, desc)
            for label, items in STORAGE_GROUPS
            for rel, desc in items]


def load_storage() -> dict:
    """文件系统体积 + 数据库连通。体积扫描慢，缓存在 %TEMP%（派生物，不入库）。"""
    # 缓存刻意放 %TEMP% 而不是 portal/static：它是纯派生物，
    # 放发布目录会变成未跟踪文件（实测 .data_lineage_sizes.json 直接被 git 看到）。
    cache_file = Path(os.environ.get("TEMP") or "/tmp") / "data_lineage_sizes.json"
    cache = {}
    if cache_file.exists():
        try:
            c = json.loads(cache_file.read_text(encoding="utf-8"))
            if (datetime.now().timestamp() - float(c.get("_at") or 0)) < 86400:
                cache = c.get("dirs") or {}
        except Exception:  # noqa: BLE001
            cache = {}

    roots, subdirs = [], []
    total_bytes = 0
    total_files = 0
    all_mb = 0.0

    def _measure(p: Path) -> tuple[int, int]:
        key = str(p)
        if key in cache:
            return cache[key]["files"], cache[key]["bytes"]
        n, b = _dir_size(p)
        cache[key] = {"files": n, "bytes": b}
        return n, b

    def _resolve(rel: str) -> Path:
        return resolve_storage_path(rel)

    # 六组全量：任何 >100 MB 的目录都必须能在其中找到位置
    groups = []
    for label, items in STORAGE_GROUPS:
        rows = []
        for rel, desc in items:
            p = _resolve(rel)
            if not p.exists():
                rows.append({"path": rel, "desc": desc, "files": None, "mb": None, "exists": False})
                continue
            n, b = _measure(p)
            mb = round(b / 1048576, 1)
            all_mb += mb
            rows.append({"path": rel, "desc": desc, "files": n, "mb": mb, "exists": True})
            if label.startswith("数据根"):
                total_bytes += b
                total_files += n
            # 二级目录 top（只对主仓做，避免噪音）
            if rel == "quant_backtest/data":
                subs = []
                for d in sorted(p.iterdir()):
                    if not d.is_dir():
                        continue
                    sn, sb = _measure(d)
                    subs.append({"dir": d.name, "files": sn, "mb": round(sb / 1048576, 1)})
                subdirs = sorted(subs, key=lambda x: -x["mb"])[:12]
        groups.append({"label": label, "rows": rows,
                       "total_mb": round(sum(x["mb"] or 0 for x in rows), 1)})
    roots = groups[0]["rows"] if groups else []

    try:
        cache_file.write_text(json.dumps({"_at": datetime.now().timestamp(), "dirs": cache},
                                         ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    # 非文件型存储：只做端口连通，不猜内容
    import socket as _s
    dbs = []
    for name, port, note in (("PostgreSQL zhice_os_v2", 5446, "容器 zhice-db"),
                             ("Neo4j KG", 7687, "容器 neo4j-kg，知识图谱"),
                             ("Redis", 6379, "容器 docker-redis-1")):
        ok = False
        try:
            with _s.create_connection(("127.0.0.1", port), timeout=2):
                ok = True
        except OSError:
            ok = False
        dbs.append({"name": name, "port": port, "note": note, "ok": ok})

    # SQLite 库清单
    sqlites = []
    for f in REPO.rglob("*.db"):
        if any(x in str(f) for x in (".worktrees", "node_modules", ".venv", "site-packages")):
            continue
        try:
            sqlites.append({"rel": str(f.relative_to(REPO)), "mb": round(f.stat().st_size / 1048576, 1)})
        except OSError:
            continue
    sqlites = sorted(sqlites, key=lambda x: -x["mb"])[:8]

    return {"roots": roots, "subdirs": subdirs, "dbs": dbs, "sqlites": sqlites,
            "groups": groups, "all_mb": round(all_mb, 1),
            "total_mb": round(total_bytes / 1048576, 1), "total_files": total_files}


def collect() -> dict:
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sources": load_sources(),
        "adapters": ADAPTERS,
        "landing": load_landing(),
        "tasks": load_tasks(),
        "probe": load_probe(),
        "govern": load_govern(),
        "storage": load_storage(),
    }


HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>数据仓 · 数据怎么来</title>
<style>
  :root{--bg:#0f1115;--card:#171a21;--line:#262b36;--fg:#e6e9ef;--dim:#8b93a5;
        --ok:#3fb950;--warn:#d29922;--bad:#f85149;--acc:#58a6ff;}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--fg);
       font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
  .wrap{max-width:1360px;margin:0 auto;padding:28px 22px 60px}
  h1{font-size:22px;margin:0 0 4px}
  .sub{color:var(--dim);font-size:12px;margin-bottom:22px}
  h2{font-size:15px;margin:30px 0 10px;padding-left:9px;border-left:3px solid var(--acc)}
  .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(132px,1fr));gap:10px}
  .kpi{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px}
  .kpi b{display:block;font-size:24px;line-height:1.2}
  .kpi span{color:var(--dim);font-size:11px}
  .flow{display:flex;gap:0;align-items:stretch;flex-wrap:wrap;margin:6px 0 4px}
  .step{flex:1 1 190px;min-width:190px;background:var(--card);border:1px solid var(--line);
        border-radius:8px;padding:12px 14px;position:relative}
  .step:not(:last-child){margin-right:26px}
  .step:not(:last-child)::after{content:"→";position:absolute;right:-21px;top:50%;
        transform:translateY(-50%);color:var(--acc);font-size:18px}
  .step h4{margin:0 0 6px;font-size:12px;color:var(--acc);font-weight:600}
  .step p{margin:0;font-size:12px;color:var(--dim)}
  .step em{color:var(--fg);font-style:normal;font-weight:600}
  table{width:100%;border-collapse:collapse;background:var(--card);
        border:1px solid var(--line);border-radius:8px;overflow:hidden;font-size:12.5px}
  th,td{padding:7px 10px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
  th{background:#1c2029;color:var(--dim);font-weight:600;font-size:11.5px;white-space:nowrap}
  tr:last-child td{border-bottom:none}
  tr:hover td{background:#1b1f27}
  .tag{display:inline-block;padding:1px 7px;border-radius:10px;font-size:11px;white-space:nowrap}
  .t-ok{background:#12351c;color:var(--ok)} .t-warn{background:#3a2d0c;color:var(--warn)}
  .t-bad{background:#3d1519;color:var(--bad)} .t-dim{background:#22262e;color:var(--dim)}
  .mono{font-family:Consolas,"Courier New",monospace;font-size:11.5px;color:var(--dim)}
  .note{background:#141821;border:1px solid var(--line);border-left:3px solid var(--warn);
        border-radius:6px;padding:10px 14px;font-size:12px;color:var(--dim);margin:10px 0}
  .note b{color:var(--fg)}
  .grp{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0}
  .chip{background:var(--card);border:1px solid var(--line);border-radius:6px;
        padding:4px 10px;font-size:12px}
  .chip b{color:var(--acc)}
  footer{margin-top:38px;color:var(--dim);font-size:11.5px;border-top:1px solid var(--line);padding-top:14px}
  code{background:#22262e;padding:1px 5px;border-radius:4px;font-size:11.5px}
</style>
</head>
<body>
<div class="wrap">
  <h1>数据仓全景 · 数据在哪 + 怎么来</h1>
  <div class="sub">存储层（数据在哪）＋ 采集链路（源→探活→适配器→落盘→调度）＋ 目录与对账　|　生成于 __GEN__</div>

  <h2>一、关键数字</h2>
  <div class="kpis">__KPI__</div>

  <h2>二、数据在哪：存储层</h2>
  __STORAGE__

  <h2>三、采集链路（从左到右就是一份数据进来的全过程）</h2>
  <div class="flow">__FLOW__</div>
  <div class="note">
    <b>怎么读这张图：</b>左边是「源在哪登记」，中间是「谁去取、取回来写哪」，右边是「谁在定时触发」。
    一个源要真正产出数据，必须四段都通：<b>登记 → 探活通过 → 有适配器 → 有调度</b>。
    缺任何一段，它就是一个「看着登记了、其实不会自己产出」的源。
  </div>

  <h2>四、登记源 31 条（<code>tools/data_hub/sources.yaml</code>）</h2>
  __SRC_TABLE__

  <h2>五、采集适配器 5 个（<code>tools/data_hub/collect.py</code>）</h2>
  __ADP_TABLE__

  <h2>六、实际落盘 5 个数据集（<code>data_hub_landing/</code>）</h2>
  __LAND_TABLE__

  <h2>七、调度任务（计划任务，谁在定时触发）</h2>
  __TASK_TABLE__

  <h2>八、来源分布：261 张目录表分别挂在哪个渠道</h2>
  <div class="grp">__CHANNEL_CHIPS__</div>
  __CHANNEL_TABLE__

  <h2>九、时效欠账 __STALE_N__ 张（口径已分流）</h2>
  <div class="note">
    <b>口径：</b><code>trading</code> = 日频表按交易日数（周末不算）；
    <code>natural</code> = 周/月/季频表或 SLA 被人为抬高过，按自然日数。
    日历不可用时一律退化成 natural。
  </div>
  __STALE_TABLE__

  <h2>十、缺口</h2>
  __GAP_BLOCKS__

  <footer>
    数据来源：<code>tools/data_hub/sources.yaml</code>（登记）· <code>data_hub_landing/*/_manifest.json</code>（落盘）·
    <code>reports/data_hub/probe_*.jsonl</code>（探活）· 计划任务（调度）·
    <code>quant_backtest/data/catalog.json</code> + <code>warehouse_registry.json</code>（目录与物理表）<br>
    重建：<code>python tools/build_data_lineage.py</code>　|　本页单文件、数据内联，可直接双击打开。
  </footer>
</div>
</body>
</html>
"""


def esc(s) -> str:
    return (str(s if s is not None else "—")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def tag(text, cls) -> str:
    return '<span class="tag %s">%s</span>' % (cls, esc(text))


STATUS_CLS = {
    "verified": "t-ok", "reachable_guarded": "t-warn",
    "unreachable": "t-bad", "planned": "t-dim",
}
VERDICT_CLS = {"ok": "t-ok", "slow": "t-warn", "guarded": "t-warn",
               "skipped": "t-dim", "unreachable": "t-bad"}
GRADE_CN = {"stopped": "A 停产", "broken": "B 断更", "lagging": "C 滞后"}


def render(d: dict) -> str:
    gov = d["govern"]
    s = gov["scale"]
    probe = d["probe"]
    verdict = {r["id"]: r for r in probe["rows"]}
    landing_by_adapter = {}
    for l in d["landing"]:
        landing_by_adapter.setdefault(l["adapter"], []).append(l)

    # ---- KPI
    st0 = d.get("storage") or {}
    kpi = [
        (("%.1f GB" % (st0.get("total_mb", 0) / 1024)) if st0.get("total_mb") else "—", "数据总量"),
        (len(d["sources"]), "登记源"),
        (len(d["adapters"]), "采集适配器"),
        (len(d["landing"]), "落盘数据集"),
        (len(d["tasks"]), "调度任务"),
        (s.get("catalog_tables"), "目录表"),
        (s.get("physical_tables"), "物理表"),
        (len(gov["stale"]), "时效欠账"),
        (len(gov["unregistered"]), "未登记物理表"),
    ]
    kpi_html = "".join('<div class="kpi"><b>%s</b><span>%s</span></div>'
                       % (esc(v if v is not None else "—"), esc(k)) for v, k in kpi)

    # ---- 链路
    ok_src = sum(1 for x in d["sources"] if x["status"] == "verified")
    probed = len(probe["rows"])
    flow = [
        ("① 登记", "%d 条源" % len(d["sources"]),
         "sources.yaml<br>status=verified %d 条" % ok_src),
        ("② 探活", "%d 条已测" % probed,
         "结论 " + ("、".join("%s %d" % (k, v) for k, v in sorted(probe["counts"].items())) or "未跑")),
        ("③ 适配器", "%d 个" % len(d["adapters"]),
         "取数 + 归一 + 三道校验闸门"),
        ("④ 落盘", "%d 个数据集" % len(d["landing"]),
         "parquet + _manifest（记 URL / 出口 / 哈希）"),
        ("⑤ 调度", "%d 个任务" % len(d["tasks"]),
         "最低 %s / 最高 %s" % (d["tasks"][0]["at"] if d["tasks"] else "—",
                               d["tasks"][-1]["at"] if d["tasks"] else "—")),
    ]
    flow_html = "".join('<div class="step"><h4>%s</h4><p><em>%s</em><br>%s</p></div>'
                        % (esc(a), esc(b), c) for a, b, c in flow)

    # ---- 源表
    rows = []
    for x in sorted(d["sources"], key=lambda y: (y["status"] != "unreachable", y["id"] or "")):
        p = verdict.get(x["id"]) or {}
        vtxt = p.get("verdict") or "未测"
        lat = p.get("latency")
        rows.append(
            "<tr><td class='mono'>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
            "<td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                esc(x["id"]), esc(x["name"]), esc(x["domain"]),
                tag(x["status"], STATUS_CLS.get(x["status"], "t-dim")),
                esc(x["freq"]), esc(x["adapter"]), esc(x["proxy"]),
                tag(vtxt, VERDICT_CLS.get(vtxt, "t-dim")) + (
                    " <span class='mono'>%sms</span>" % lat if lat else ""),
                ("<span class='mono'>%s</span>" % esc(x["note"])) if x["note"] else "—"))
    src_table = ("<table><tr><th>id</th><th>名称</th><th>域</th><th>登记状态</th><th>频率</th>"
                 "<th>适配器</th><th>出口</th><th>探活</th><th>备注</th></tr>%s</table>"
                 % "".join(rows))

    # ---- 适配器表
    rows = []
    for a in d["adapters"]:
        got = landing_by_adapter.get(a["id"]) or []
        rows.append(
            "<tr><td class='mono'>%s</td><td>%s</td><td>%s</td><td class='mono'>%s</td>"
            "<td>%s</td><td>%s</td></tr>" % (
                esc(a["id"]), esc(a["label"]), esc(a["target"]), esc(a["writing"]),
                (tag("已落盘 %d 个" % len(got), "t-ok") if got
                 else tag("无落盘", "t-dim")),
                esc(a["status_note"])))
    adp_table = ("<table><tr><th>adapter</th><th>用途</th><th>取哪个接口</th><th>写到哪</th>"
                 "<th>实际产出</th><th>状态</th></tr>%s</table>" % "".join(rows))

    # ---- 落盘表
    rows = []
    for l in d["landing"]:
        rows.append(
            "<tr><td class='mono'>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
            "<td class='mono'>%s</td><td>%s</td><td>%s</td></tr>" % (
                esc(l["dataset"]), esc(l["parts"]), esc(l["rows"]),
                esc(l["last_fetch"] or "—"), esc(l["columns"]),
                esc(l["source_url"] or "—"), esc(l["policy"]),
                tag("新鲜" if l["last_fetch"] else "无时间戳", "t-ok" if l["last_fetch"] else "t-dim")))
    land_table = ("<table><tr><th>数据集</th><th>分片</th><th>行数</th><th>最后抓取</th>"
                  "<th>列数</th><th>来源 URL</th><th>出口</th><th>状态</th></tr>%s</table>"
                  % "".join(rows))

    # ---- 任务表
    rows = []
    for t in d["tasks"]:
        rows.append(
            "<tr><td class='mono'>%s</td><td>%s</td><td>%s</td><td>%s</td>"
            "<td class='mono'>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                esc(t["name"]), tag(t["state"], "t-ok" if t["state"] == "Ready" else "t-warn"),
                esc(t["at"]), esc(t["limit"]), esc(t["lastrun"]),
                tag(t["result"], "t-ok" if t["result_ok"] else "t-bad"),
                esc(t["next"]), esc(t["logon"])))
    task_table = ("<table><tr><th>任务</th><th>状态</th><th>每日</th><th>时限</th>"
                  "<th>上次运行</th><th>上次结果</th><th>下次</th><th>登录类型</th></tr>%s</table>"
                  % "".join(rows))

    # ---- 渠道
    ch = gov["by_channel"]
    chips = "".join('<span class="chip">%s <b>%d</b></span>' % (esc(k), v) for k, v in ch)
    ch_rows = "".join("<tr><td class='mono'>%s</td><td>%s</td><td>%s</td></tr>"
                      % (esc(k), esc(v), tag("已登记", "t-ok") if k in {
                          x["id"] for x in d["sources"]} else tag("有表无源", "t-bad"))
                      for k, v in ch)
    ch_table = ("<table><tr><th>渠道（catalog.tables[].source）</th><th>表数</th>"
                "<th>是否在 31 条登记里</th></tr>%s</table>" % ch_rows)

    # ---- 欠账
    rows = []
    for r in sorted(gov["stale"], key=lambda x: -(x.get("lag_days") or 0)):
        rows.append(
            "<tr><td class='mono'>%s</td><td>%s</td><td>%s</td><td class='mono'>%s</td>"
            "<td>%sd</td><td>%s</td><td>%sd</td><td>%s</td></tr>" % (
                esc(r["table"]), esc(r["source"]), esc(r["freq"]), esc(r["freshness"]),
                esc(r["lag_days"]), tag(r.get("lag_basis"), "t-warn" if r.get("lag_basis") == "natural" else "t-ok"),
                esc(r["sla_days"]),
                tag(GRADE_CN.get(r.get("grade"), r.get("grade")),
                    "t-bad" if r.get("grade") == "broken" else "t-warn")))
    stale_table = ("<table><tr><th>表</th><th>源</th><th>频率</th><th>最新数据</th>"
                   "<th>滞后</th><th>口径</th><th>SLA</th><th>分级</th></tr>%s</table>"
                   % "".join(rows)) if rows else "<div class='note'>当前无欠账。</div>"

    # ---- 缺口
    gaps = []
    if gov["orphan"]:
        items = "".join("<tr><td class='mono'>%s</td><td>%s</td><td class='mono'>%s</td></tr>"
                        % (esc(k), esc(v.get("count")), esc(", ".join(v.get("sample") or [])))
                        for k, v in gov["orphan"].items())
        gaps.append("<div class='note'><b>有表无源 %d 个渠道</b>：目录里有表，但 31 条登记里找不到对应源，"
                    "来源不可追溯。</div><table><tr><th>渠道</th><th>表数</th><th>样例</th></tr>%s</table>"
                    % (len(gov["orphan"]), items))
    unreg = gov["unregistered"]
    if unreg:
        gaps.append("<div class='note'><b>未登记物理表 %d 张</b>：磁盘上有数据，目录里看不见 —— "
                    "这些数据在跑，但治理面上是黑的。<br>样例：<span class='mono'>%s</span></div>"
                    % (len(unreg), esc(", ".join(unreg[:24]))))
    bad = [r for r in probe["rows"] if r["verdict"] == "unreachable"]
    if bad:
        items = "".join("<tr><td class='mono'>%s</td><td>%s</td><td class='mono'>%s</td></tr>"
                        % (esc(r["id"]), tag("unreachable", "t-bad"), esc(r["note"]))
                        for r in bad)
        gaps.append("<div class='note'><b>探活不通 %d 个源</b>（探活文件 %s）：</div>"
                    "<table><tr><th>源</th><th>结论</th><th>原因</th></tr>%s</table>"
                    % (len(bad), esc(probe.get("file") or "—"), items))
    gap_html = "".join(gaps) if gaps else "<div class='note'>本轮未发现结构性缺口。</div>"

    # ---- 存储层（数据在哪）
    st = d.get("storage") or {}
    st_rows = []
    for r in st.get("roots") or []:
        st_rows.append(
            "<tr><td class='mono'>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                esc(r["path"]), esc(r["desc"]),
                esc("{:,}".format(r["files"]) if r.get("files") is not None else "—"),
                esc(("%.1f GB" % (r["mb"] / 1024)) if (r.get("mb") or 0) >= 1024
                    else ("%.1f MB" % (r.get("mb") or 0)) if r.get("mb") is not None else "—"),
                tag("存在" if r.get("exists") else "缺失", "t-ok" if r.get("exists") else "t-bad")))
    st_table = ("<table><tr><th>位置</th><th>是什么</th><th>文件数</th><th>体积</th><th>状态</th></tr>%s</table>"
                % "".join(st_rows))

    sd_rows = "".join(
        "<tr><td class='mono'>quant_backtest/data/%s</td><td>%s</td><td>%s</td></tr>"
        % (esc(x["dir"]), esc("{:,}".format(x["files"])), esc("%.1f GB" % (x["mb"] / 1024) if x["mb"] >= 1024 else "%.1f MB" % x["mb"]))
        for x in (st.get("subdirs") or []))
    sd_table = ("<table><tr><th>主仓二级目录</th><th>文件数</th><th>体积</th></tr>%s</table>" % sd_rows) if sd_rows else ""

    db_rows = "".join(
        "<tr><td>%s</td><td class='mono'>%d</td><td>%s</td><td>%s</td></tr>"
        % (esc(x["name"]), x["port"], esc(x["note"]),
           tag("端口连通" if x["ok"] else "不通", "t-ok" if x["ok"] else "t-bad"))
        for x in (st.get("dbs") or []))
    db_table = ("<table><tr><th>库</th><th>端口</th><th>容器</th><th>连通</th></tr>%s</table>" % db_rows)

    sq_rows = "".join(
        "<tr><td class='mono'>%s</td><td>%s</td></tr>"
        % (esc(x["rel"]), esc("%.1f MB" % x["mb"] if x["mb"] < 1024 else "%.2f GB" % (x["mb"] / 1024)))
        for x in (st.get("sqlites") or []))
    sq_table = ("<table><tr><th>SQLite 库</th><th>体积</th></tr>%s</table>" % sq_rows) if sq_rows else ""

    # 六组全量（数据根 / 语料层 / 备份 / 模型 / 产物 / 代码工具）
    gp_html = []
    for g in (st.get("groups") or []):
        rows = "".join(
            "<tr><td class='mono'>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                esc(x["path"]), esc(x["desc"]),
                esc("{:,}".format(x["files"]) if x.get("files") is not None else "—"),
                esc("%.1f GB" % (x["mb"] / 1024) if (x.get("mb") or 0) >= 1024
                    else ("%.1f MB" % x["mb"]) if x.get("mb") is not None else "—"),
                tag("存在", "t-ok") if x.get("exists") else tag("缺失", "t-bad"))
            for x in g["rows"])
        gp_html.append(
            "<h3>%s　合计 %s</h3>"
            "<table><tr><th>位置</th><th>说明</th><th>文件数</th><th>体积</th><th>状态</th></tr>%s</table>" % (
                esc(g["label"]),
                esc("%.1f GB" % (g["total_mb"] / 1024) if g["total_mb"] >= 1024 else "%.1f MB" % g["total_mb"]),
                rows))
    groups_html = "".join(gp_html)

    storage_html = (
        "<div class='note'><b>这一节修过三次，前两版都不全：</b><br>"
        "· 第一版只盘了 <code>data_hub_landing</code>（53 文件 / 0.5 MB）—— 覆盖率不到千分之一；<br>"
        "· 第二版补到 5 个根（64 GB），漏了 <code>zerobound-kg/data</code> 13.3 GB；<br>"
        "· 第三版补到 7 个根（77.2 GB），但仍只覆盖全仓 &gt;100 MB 目录里的 16/37；<br>"
        "· <b>本版（第四版）列全六组</b>：全仓 &gt;100 MB 的目录一个不落，"
        "合计 <b>%s</b>。<br>"
        "其中仓内 <code>zerobound-kg</code> 是 Junction（→ <code>C:\\项目\\zerobound-kg</code>），"
        "体积<b>不重复计入</b>；<code>backups</code> 是每日全量备份，占了大头。</div>"
        "%s%s%s%s%s" % (
            esc("%.1f GB" % (st.get("all_mb", 0) / 1024)),
            st_table, sd_table, groups_html, db_table, sq_table))

    out = (HTML
           .replace("__GEN__", esc(d["generated_at"]))
           .replace("__KPI__", kpi_html)
           .replace("__STORAGE__", storage_html)
           .replace("__FLOW__", flow_html)
           .replace("__SRC_TABLE__", src_table)
           .replace("__ADP_TABLE__", adp_table)
           .replace("__LAND_TABLE__", land_table)
           .replace("__TASK_TABLE__", task_table)
           .replace("__CHANNEL_CHIPS__", chips)
           .replace("__CHANNEL_TABLE__", ch_table)
           .replace("__STALE_N__", str(len(gov["stale"])))
           .replace("__STALE_TABLE__", stale_table)
           .replace("__GAP_BLOCKS__", gap_html))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="只打印采集结果")
    a = ap.parse_args()
    d = collect()
    if a.json:
        print(json.dumps(d, ensure_ascii=False, indent=1)[:6000])
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(d), encoding="utf-8")
    print("written:", OUT)
    print("bytes  :", OUT.stat().st_size)
    print("数据   : 源 %d / 适配器 %d / 落盘 %d / 任务 %d / 欠账 %d / 未登记 %d"
          % (len(d["sources"]), len(d["adapters"]), len(d["landing"]),
             len(d["tasks"]), len(d["govern"]["stale"]), len(d["govern"]["unregistered"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
