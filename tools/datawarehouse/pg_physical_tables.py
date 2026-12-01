# -*- coding: utf-8 -*-
"""PG zhice_os_v2 · public schema 物理表数（口径真源，只读）。

definition: PG zhice_os_v2 · public schema · BASE TABLE only
scope_excludes: _bak_*（备份表）、alembic_version（迁移版本表）、视图/分区父表与子表

用法：
    C:/项目/py312/python.exe tools/datawarehouse/pg_physical_tables.py --json
    C:/项目/py312/python.exe tools/datawarehouse/pg_physical_tables.py   # 人类可读

输出（--json）：
    {
      "tool": "pg_physical_tables",
      "total_tables": 108,          # 符合 definition 的物理表数
      "measured_at": "2026-12-02 HH:MM:SS",
      "detail": {"base_total": 110, "excluded_bak": 1, "excluded_alembic": 1,
                 "view_total": 2, "connector": "docker exec zhice-db psql"}
    }

复算命令（等价）：
    docker exec zhice-db psql -U zhice -d zhice_os_v2 -t -A -c "select ..."

连接失败时退出码 1，不吐假数（fail-visible）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime

CONTAINER = "zhice-db"
DB_USER = "zhice"
DB_NAME = "zhice_os_v2"

# 一次查询取全部分母：BASE TABLE 总数、_bak_*、alembic_version、VIEW 总数
# 注：psql 的 LIKE 转义下划线用 \\_；Python 字符串里写 \\_ 传给 psql 即 \_。
_SQL = (
    "select "
    "count(*) filter (where t.table_type='BASE TABLE') as base_total, "
    "count(*) filter (where t.table_type='BASE TABLE' and t.table_name like '\\_bak\\_%') as bak, "
    "count(*) filter (where t.table_type='BASE TABLE' and t.table_name = 'alembic_version') as alembic, "
    "count(*) filter (where t.table_type='VIEW') as view_total "
    "from information_schema.tables t "
    "where t.table_schema='public';"
)


def _measured_at() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def collect() -> dict:
    """跑 docker exec psql，返回口径字典；失败抛 RuntimeError。"""
    cmd = [
        "docker", "exec", CONTAINER, "psql",
        "-U", DB_USER, "-d", DB_NAME, "-t", "-A", "-c", _SQL,
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60,
        )
    except FileNotFoundError as exc:  # docker 不在 PATH
        raise RuntimeError("docker_missing: 找不到 docker 可执行文件") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("docker_exec_timeout: psql 查询超时") from exc
    if proc.returncode != 0:
        raise RuntimeError(
            "psql_failed rc=%s: %s" % (proc.returncode, (proc.stderr or proc.stdout).strip()[:200])
        )
    line = (proc.stdout or "").strip().splitlines()
    if not line:
        raise RuntimeError("psql_empty: 查询无输出")
    parts = [p.strip() for p in line[0].split("|")]
    if len(parts) != 4:
        raise RuntimeError("psql_unexpected: 输出列数不是 4：%r" % line[0])
    try:
        base_total, bak, alembic, view_total = (int(p) for p in parts)
    except ValueError as exc:
        raise RuntimeError("psql_parse: 输出非整数：%r" % line[0]) from exc
    total = base_total - bak - alembic
    return {
        "tool": "pg_physical_tables",
        "total_tables": total,
        "measured_at": _measured_at(),
        "detail": {
            "base_total": base_total,
            "excluded_bak": bak,
            "excluded_alembic": alembic,
            "view_total": view_total,
            "connector": "docker exec %s psql -U %s -d %s" % (CONTAINER, DB_USER, DB_NAME),
        },
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PG zhice_os_v2 public BASE TABLE 物理表数（只读）")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    a = ap.parse_args(argv)
    try:
        data = collect()
    except RuntimeError as exc:
        print("pg_physical_tables ERROR: %s" % exc, file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
    else:
        d = data["detail"]
        print("public BASE TABLE 总数      = %d" % d["base_total"])
        print("排除 _bak_*                 = %d" % d["excluded_bak"])
        print("排除 alembic_version        = %d" % d["excluded_alembic"])
        print("──────────────────────────────────")
        print("符合 definition 的物理表     = %d" % data["total_tables"])
        print("另有 VIEW                   = %d" % d["view_total"])
        print("measured_at                 = %s" % data["measured_at"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
