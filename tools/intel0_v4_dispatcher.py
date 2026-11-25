# -*- coding: utf-8 -*-
"""intel0_v4_dispatcher — v4 任务调度器（自运转最后一环，2026-11-25 施工）。

职责：定时扫 task_card 的 CREATED/RETRYING 任务 → 按 registry 声明推进状态机 →
      产物落 product_artifact → 全事件写 event_log（会签稿 §7.1 骨干事件）。

状态机（会签稿 §5.2 八态子集，本轮实现自动流转部分）：
  CREATED → DISPATCHED（按 registry seat_bindings 写 target_seat）
          → RUNNING（依赖检查：depends_on 全 DONE 才 RUN）
          → DONE（三段链终点：report 段完成即写 artifact + 契约 done）
  失败：parse/执行异常 → FAILED；retries<2 时人工重试转 RETRYING 由下次扫描接走。

设计纪律：
  1. 领域无关：席位来自 config agent_skills.seat_bindings（shared:*/domain:*），
     本文件零领域字面量。
  2. 执行语义（最小可通版）：DISPATCHED/RUNNING/DONE 由调度器按编排顺序自动推进——
     模拟"席位执行完成"的占位实现。真实席位执行器接入点留两类钩子：
     a) execute_hook(task, config) -> dict|None（注入真实执行；None=用内置占位推进）
     b) 席位真人签收位不代签：artifact.status 默认 offered（满宠四态分账），
     accepted 须人工。
  3. 幂等：单写者锁 + 状态只进不退（CREATED<DISPATCHED<RUNNING<DONE 编号序）。
  4. 产物内容 = 契约 payload 摘要 + 任务链证据行（如实标注"调度器占位产物"，
     不冒充席位真实产出）。

挂载：学 JevRemoteTrain 模式（wscript 隐藏窗口 + python 直跑 + run_once）。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

PHASE2 = Path(r"C:/Users/t/WorkBuddy/2026-11-05-02-38-30/work/phase2")
DB_PATH = PHASE2 / "intel0_v4.sqlite3"
_SHANGHAI = timezone(timedelta(hours=8))

# 状态推进序（只进不退）
_ORDER = {"CREATED": 0, "DISPATCHED": 1, "RUNNING": 2, "WAITING_DEP": 1, "DONE": 3,
          "FAILED": 3, "RETRYING": 1, "CANCELLED": 3}

# 执行钩子：真实席位执行器注入点（None = 内置占位推进）
execute_hook: Optional[Callable[[dict, dict], Optional[dict]]] = None

_LOCK = None


def _lock():
    global _LOCK
    if _LOCK is None:
        import threading
        _LOCK = threading.Lock()
    return _LOCK


def _now() -> str:
    return datetime.now(_SHANGHAI).isoformat(timespec="milliseconds")


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript((PHASE2 / "ddl_v1.sql").read_text(encoding="utf-8"))
    return conn


def _rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _emit(conn, event: str, entity_id: str, props: dict) -> None:
    now = _now()
    conn.execute(
        "INSERT INTO event_log (event, entity_id, props_json, ts, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        [event, entity_id, json.dumps(props, ensure_ascii=False), now, now, now],
    )


def _registry() -> dict:
    """加载 registry（复用 api 模块的 loader 单例逻辑，独立副本避免循环 import）。"""
    try:
        if str(PHASE2) not in sys.path:
            sys.path.insert(0, str(PHASE2))
        from domain_registry_loader_v1 import DomainRegistry
        reg = DomainRegistry(domains_dir=str(PHASE2))
        reg.reload()
        return reg
    except Exception:
        return None


def _seat_for(config: dict) -> str:
    """从 config agent_skills.seat_bindings 取第一个席位（派发目标）。"""
    bindings = (config.get("agent_skills") or {}).get("seat_bindings") or []
    return bindings[0] if bindings else ""


def _orchestration(config: dict) -> list:
    """编排序（config default_orchestration）。"""
    return (config.get("agent_skills") or {}).get("default_orchestration") or []


def _type_for_stage(stage: str) -> str:
    """中文编排段 → task_type 映射（api_intel0_v4 三段链的 type）。"""
    return {"解析": "normalize", "归因": "analyze", "情绪标注": "report",
            "normalize": "normalize", "analyze": "analyze", "report": "report"}.get(stage, stage)


def run_once(limit: int = 50) -> dict:
    """扫描一轮。返回统计（供 run_forever 与定时任务日志用）。"""
    reg = _registry()
    stats = {"scanned": 0, "dispatched": 0, "started": 0, "done": 0, "failed": 0, "skipped": 0}
    with _lock():
        with _db() as conn:
            tasks = _rows(
                conn,
                "SELECT t.*, c.domain_id, c.payload_json, c.deadline FROM task_card t "
                "LEFT JOIN input_contract c ON t.contract_id=c.contract_id "
                "WHERE t.status IN ('CREATED','RETRYING','WAITING_DEP') AND t.deleted_at IS NULL "
                "ORDER BY t.id LIMIT ?", [limit],
            )
            stats["scanned"] = len(tasks)
            for t in tasks:
                did = t.get("domain_id") or ""
                cfg = reg.get(did) if reg else None
                if cfg is None:
                    # 领域未注册：不猜，标 FAILED 留痕（FF06 精神：不静默）
                    _fail(conn, t, f"domain {did} 未通过 registry 校验或未注册")
                    stats["failed"] += 1
                    continue

                now = _now()
                # 1) CREATED → DISPATCHED（写 target_seat）
                if t["status"] == "CREATED":
                    seat = _seat_for(cfg)
                    conn.execute(
                        "UPDATE task_card SET status='DISPATCHED', target_seat=?, updated_at=? WHERE task_id=? AND status='CREATED'",
                        [seat, now, t["task_id"]],
                    )
                    _emit(conn, "task_status_change", t["task_id"],
                          {"from": "CREATED", "to": "DISPATCHED", "seat": seat, "domain_id": did})
                    stats["dispatched"] += 1
                    t["status"] = "DISPATCHED"
                    t["target_seat"] = seat

                # 2) DISPATCHED → RUNNING（依赖全 DONE）
                if t["status"] in ("DISPATCHED", "RETRYING", "WAITING_DEP"):
                    deps = json.loads(t.get("depends_on_json") or "[]")
                    dep_ok = all(
                        _rows(conn, "SELECT status FROM task_card WHERE task_id=?", [d])[0]["status"] == "DONE"
                        if _rows(conn, "SELECT status FROM task_card WHERE task_id=?", [d]) else False
                        for d in deps
                    ) if deps else True
                    if not dep_ok:
                        if t["status"] != "WAITING_DEP":
                            conn.execute(
                                "UPDATE task_card SET status='WAITING_DEP', updated_at=? WHERE task_id=?",
                                [now, t["task_id"]],
                            )
                            _emit(conn, "task_status_change", t["task_id"],
                                  {"from": t["status"], "to": "WAITING_DEP", "waiting": deps})
                        stats["skipped"] += 1
                        continue
                    conn.execute(
                        "UPDATE task_card SET status='RUNNING', updated_at=? WHERE task_id=?",
                        [now, t["task_id"]],
                    )
                    _emit(conn, "task_status_change", t["task_id"],
                          {"from": t["status"], "to": "RUNNING", "domain_id": did})
                    stats["started"] += 1
                    t["status"] = "RUNNING"

                # 3) RUNNING → DONE（占位执行或真实钩子）+ 产物
                if t["status"] == "RUNNING":
                    result = None
                    if execute_hook is not None:
                        try:
                            result = execute_hook(t, cfg)
                        except Exception as exc:
                            _fail(conn, t, f"execute_hook 异常: {exc}")
                            stats["failed"] += 1
                            continue
                    if result is None:
                        # 占位执行：如实标注（不冒充席位真实产出）
                        payload = {}
                        try:
                            payload = (json.loads(t.get("payload_json") or "{}")).get("payload", {})
                        except Exception:
                            pass
                        result = {
                            "placeholder": True,
                            "summary": f"[调度器占位产物] {t['task_type']} · {payload.get('title', '')[:40]}",
                            "stage": t["task_type"],
                        }
                    # DONE
                    now2 = _now()
                    conn.execute(
                        "UPDATE task_card SET status='DONE', callback_json=?, updated_at=? WHERE task_id=?",
                        [json.dumps(result, ensure_ascii=False), now2, t["task_id"]],
                    )
                    _emit(conn, "task_status_change", t["task_id"],
                          {"from": "RUNNING", "to": "DONE", "domain_id": did})
                    # 产物：report 段（链终点）落 product_artifact
                    if t["task_type"] == "report":
                        art_result = result
                        # A1 跨段接力：analyze 段真实执行结果优先于本段占位
                        _prior = _rows(conn,
                            "SELECT callback_json FROM task_card WHERE contract_id=? "
                            "AND task_type='analyze' AND status='DONE' ORDER BY id DESC LIMIT 1",
                            [t["contract_id"]])
                        if _prior and _prior[0].get("callback_json"):
                            try:
                                _pj = json.loads(_prior[0]["callback_json"])
                                if _pj.get("executor") and not (art_result or {}).get("executor"):
                                    art_result = _pj
                            except Exception:
                                pass  # 坏 JSON 不吞主流程，回落本段 result
                        art_id = "art-" + t["task_id"][-16:]
                        seq_row = _rows(conn, "SELECT COALESCE(MAX(artifact_seq),0)+1 n FROM product_artifact WHERE task_id=?", [t["task_id"]])
                        conn.execute(
                            """INSERT INTO product_artifact (artifact_id, task_id, artifact_seq, domain_id, type, uri, callback_target_json, created_at, updated_at)
                               VALUES (?,?,?,?,?,?,?,?,?)""",
                            [art_id, t["task_id"], seq_row[0]["n"], did, "report_draft", None,
                             json.dumps(art_result, ensure_ascii=False), now2, now2],
                        )
                        # 契约收口 done
                        conn.execute(
                            "UPDATE input_contract SET status='done', updated_at=? WHERE contract_id=?",
                            [now2, t["contract_id"]],
                        )
                        # session 聚合卡
                        sid = "sess-" + t["contract_id"][-12:]
                        if not _rows(conn, "SELECT 1 FROM session_card WHERE session_id=?", [sid]):
                            conn.execute(
                                "INSERT INTO session_card (session_id, domain_id, tab, contract_id, artifact_ids_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                                [sid, did, "m1", t["contract_id"], json.dumps([art_id]), now2, now2],
                            )
                        else:
                            existing = json.loads(_rows(conn, "SELECT artifact_ids_json FROM session_card WHERE session_id=?", [sid])[0]["artifact_ids_json"])
                            if art_id not in existing:
                                existing.append(art_id)
                            conn.execute(
                                "UPDATE session_card SET artifact_ids_json=?, updated_at=? WHERE session_id=?",
                                [json.dumps(existing), now2, sid],
                            )
                    stats["done"] += 1
        # with _db() 退出即 commit
    return stats


def _fail(conn, task: dict, reason: str) -> None:
    now = _now()
    conn.execute(
        "UPDATE task_card SET status='FAILED', updated_at=? WHERE task_id=?",
        [now, task["task_id"]],
    )
    _emit(conn, "task_status_change", task["task_id"],
          {"from": task["status"], "to": "FAILED", "reason": reason[:200]})


def run_forever(interval_sec: int = 30) -> None:
    """常驻模式（可选；定时任务用 run_once 即可）。"""
    while True:
        try:
            stats = run_once()
            if stats["scanned"]:
                print(f"[dispatcher] {datetime.now(_SHANGHAI).strftime('%H:%M:%S')} {stats}", flush=True)
        except Exception as exc:
            print(f"[dispatcher] ERROR {exc}", flush=True)
        time.sleep(interval_sec)


def main() -> int:
    # A1 装配真实席位执行器（seat_executors 注册表；未注册组合回落占位）
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import intel0_v4_seat_executors as _seats
        global execute_hook
        execute_hook = _seats.build_hook()
    except Exception as _exc:  # 装配失败回落占位，不中断调度
        print("[dispatcher] seat_executors 装配失败，回落占位: %s" % _exc, flush=True)
    if "--forever" in sys.argv:
        run_forever()
        return 0
    stats = run_once()
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
