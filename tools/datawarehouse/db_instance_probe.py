# -*- coding: utf-8 -*-
"""数据库实例只读探活：TCP 端口（不连库、不用凭据）。

用法：python tools/datawarehouse/db_instance_probe.py --json
退出码：0=全部在听 / 1=存在离线（按 expected 判定）
"""
from __future__ import annotations

import argparse
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

INSTANCES = [
    (5442, "quant-pg (quant_meta/quant_system)"), (5446, "zhice-db (zhice_os_v2)"),
    (5455, "docker-mysql-1 (rag_flow)"),
    (3306, "openmetadata_mysql"), (3307, "quant-cainiao-mysql"),
    (6379, "docker-redis-1"),
    (7474, "neo4j-kg HTTP"), (7687, "neo4j-kg Bolt"),
    # 2026-11-18：原 (17687, "zerobound-neo4j-independent") 已移除。
    # 观测依据（2026-11-18 07:04，本次任务）：本机 17687 无监听
    # （Get-NetTCPConnection -State Listen 为空），且无任何容器（含已停止）映射
    # （docker ps -a 仅见 neo4j-kg：127.0.0.1:7474->7474、127.0.0.1:7687->7687）。
    # 该条目是陈旧配置，与 agent_platform/config/data_pipeline_targets.json 里
    # KGMAP1 的 17687 同源；KGMAP1 已于同日改为 7687。此处不再单列 7687 条目
    # （上方已有），避免同一端口重复探测。
    (11434, "Ollama"), (8091, "portal-api"), (8734, "人类入口"),
]


def probe(port: int, timeout: float = 1.2) -> dict:
    t0 = time.time()
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return {"port": port, "up": True, "ms": round((time.time() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001
        return {"port": port, "up": False, "err": type(e).__name__}


def collect() -> dict:
    rows = []
    for port, name in INSTANCES:
        r = probe(port)
        r["name"] = name
        rows.append(r)
    down = [r for r in rows if not r["up"]]
    return {"tool": "db_instance_probe", "code": common.EXIT_WARN if down else common.EXIT_OK,
            "checked": len(rows), "down": [(r["port"], r["name"]) for r in down], "instances": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="数据库实例探活（只读）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    return common.emit(collect(), as_json=a.json, title="db_instance_probe")


if __name__ == "__main__":
    raise SystemExit(main())
