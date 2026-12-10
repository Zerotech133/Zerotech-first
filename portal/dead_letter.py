# -*- coding: utf-8 -*-
"""K-ORG-201 W38：送达死信账（dead_letters.jsonl）。

投递失败（hub 闸内直发失败 / 决策执行 attempt 失败）落一行死信，待补达；
补达时 mark_redelivered 追加**独立补达行**（redelivery_of 引用原 dead_id），
不改原行——补达成功不冒充原发送成功（送达证据诚实分级）。list 时把同
dead_id 的补达行挂到原行 redeliveries 数组联动展示。

落盘判例承 push_flow.py：O_APPEND + 单次 os.write 整行 + threading.Lock
（只保护同进程；fail-safe 吞异常不抛，死信丢失可容忍、主链路不可断）。
"""

import json
import os
import threading
import uuid
from datetime import datetime
import logging

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
DEAD_PATH = os.path.join(WORK, "dead_letters.jsonl")
# N7（2026-12-10 饿死审计裁决）：归档账与主账轮转阈值。
# 归档账只进不出（查询走文件本身）；主账超阈值由调用方触发压缩/轮转。
ARCHIVE_PATH = os.path.join(WORK, "dead_letters.archive.jsonl")
MAIN_ROTATE_LINES = 5000
# N7 裁决③：轮转触发后主账保留的最新原始行数（切点取原始行边界）。
ROTATE_KEEP_ORIGINALS = 1000
# RLock：压缩流程需在持锁状态下扫描+归档+重写，内部会再次进入 _append 类
# 加锁段——Lock 会自死锁，RLock 可重入。同进程保护纪律不变。
_lock = threading.RLock()


def _append(row):
    data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    os.makedirs(WORK, exist_ok=True)
    with _lock:
        fd = os.open(DEAD_PATH, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)


def register(
    kind, channel, target, why, decision_id=None, evidence="dead_letter", payload=None
):
    """登记一条死信 → dead_id（失败 None，不抛）。evidence 缺省
    dead_letter；传入非法级别也醒目归 dead_letter（死信行不冒充其他证据）。"""
    try:
        row = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "dead_id": str(uuid.uuid4()),
            "kind": str(kind or "?")[:80],
            "channel": str(channel or "?")[:40],
            "target": str(target or "")[:120],
            "why": str(why or "")[:300],
            "decision_id": decision_id,
            "evidence": evidence
            if evidence in ("api_accepted", "receiver_verified", "dead_letter")
            else "dead_letter",
            "redelivered_at": None,
            "redelivery_message_id": None,
            "payload": (str(payload)[:2000] if payload else None),
        }
        _append(row)
        return row["dead_id"]
    except Exception:
        return None


def mark_redelivered(dead_id, ok, message_id=None, why=""):
    """补达回执：追加独立补达行（不改动原行），redelivery_of 引用原 dead_id。
    → True/False。"""
    try:
        row = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "redelivery_of": dead_id,
            "action": "redelivery",
            "ok": bool(ok),
            "message_id": str(message_id)[:128] if message_id else None,
            "why": str(why or "")[:300],
        }
        _append(row)
        return True
    except Exception:
        return False


def _scan_rows():
    """读主账全文件 → (原始死信列表[文件序·最老在前], {dead_id: [补达行...]})。
    损坏行/非 dict 行跳过；文件缺失返回空（合法空态）。只读，不加锁——
    单次 os.write 整行保证读到最多差一行的一致快照，与旧 list 行为一致。"""
    try:
        with open(DEAD_PATH, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return [], {}
    originals, redeliveries = [], {}
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("action") == "redelivery":
            redeliveries.setdefault(r.get("redelivery_of"), []).append(r)
        else:
            originals.append(r)
    return originals, redeliveries


def _is_resolved(row, redeliveries):
    """该原始死信是否已解决：任一补达行 ok=True（补达成功不冒充原发送成功，
    但对「待补达队列」而言即为出队），或旧字段 redelivered_at 已置（历史行）。"""
    if row.get("redelivered_at"):
        return True
    return any(x.get("ok") for x in (redeliveries.get(row.get("dead_id")) or []))


def count_main_rows():
    """主账总行数（含补达行与损坏行）。用于压缩/轮转触发判断；
    读取异常返回 -1（观测面显示 unknown，不猜数、不假绿）。"""
    try:
        with open(DEAD_PATH, "rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return -1


def list_dead_letters(limit=50, only_pending=False, newest_first=True):
    """死信列表；同 dead_id 补达行挂原行 redeliveries 数组（原行自身字段不动）。

    N7（2026-12-10 饿死审计裁决）新增两个可选参，默认值不变、旧调用零影响：
    - only_pending=True：先剔除**已解决**的原始行（_is_resolved：任一补达行
      ok=True 或 redelivered_at 已置）再取窗——供补投 FIFO 扫描用，保证
      「窗口外不藏可补达项」（饿死审计判据：全文件 ready>0 而窗口 ready=0
      才是饿死；本参数让该判据结构性不可能成立，除非 pending 行数 > limit）。
    - newest_first=False：按文件序返回（最老在前）——FIFO 公平扫描语义；
      默认 True 维持展示面「最新在前」不变。
    文件缺失/损坏行跳过，返回空表不抛。"""
    originals, redeliveries = _scan_rows()
    if only_pending:
        originals = [r for r in originals if not _is_resolved(r, redeliveries)]
    for row in originals:
        linked = redeliveries.get(row.get("dead_id"))
        if linked:
            row["redeliveries"] = linked
    if newest_first:
        originals.reverse()
    return originals[: max(0, int(limit))]


def append_archive(rows):
    """把若干行追加进归档账（ARCHIVE_PATH）。二进制 append 模式单次 write
    整行（Windows 下 open('ab') 单次 write 为原子追加；且本机实测 os.write
    字节层被环境翻译成 CRLF——2026-12-10 od 实证，生产账主账即为 CRLF——
    二进制 open 写保持 LF，字节纪律以此为准）。失败不抛（归档失败不得
    反噬主链）。返回成功追加条数。"""
    n = 0
    os.makedirs(WORK, exist_ok=True)
    for row in rows:
        try:
            data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
            with _lock:
                with open(ARCHIVE_PATH, "ab") as fh:
                    fh.write(data)
            n += 1
        except OSError as exc:
            logging.getLogger(__name__).warning(
                "silent-except %s: %s", "dead_letter.append_archive", exc
            )
            continue
    return n


def rewrite_main(rows):
    """原子重写主账为给定行序（写 tmp → os.replace）。字节级写入 + LF 行尾，
    绕开 Windows 文本模式的 CRLF 转换（write_text 铁律）。持 RLock 调用方
    （压缩流程）可保证「扫描→归档→重写」在同一锁窗口内，进程内无丢行窗口；
    跨进程并发写仍不在保护范围（与既有单进程纪律一致，文档明示）。
    失败返回 False（不抛，不破坏主账）。"""
    try:
        payload = b"".join(
            (json.dumps(r, ensure_ascii=False) + "\n").encode("utf-8") for r in rows
        )
        os.makedirs(WORK, exist_ok=True)
        tmp = DEAD_PATH + ".tmp_compact"
        with _lock:
            with open(tmp, "wb") as fh:
                fh.write(payload)
            os.replace(tmp, DEAD_PATH)
        return True
    except OSError as exc:
        logging.getLogger(__name__).warning(
            "silent-except %s: %s", "dead_letter.rewrite_main", exc
        )
        return False


def compact_main(drop_ids):
    """N7 裁决②行级手术（2026-12-10）：按 dead_id 集合把原始行与其全部补达行
    整体搬入归档账（保持文件原序与**原字节**——证据不加工），其余行原子重写
    回主账（tmp + os.replace）。归档追加与主账替换在同一锁窗口内，进程内
    无丢行窗口；跨进程并发写仍不在保护范围（与既有单进程纪律一致）。
    损坏行保守保留在主账（不吞证据）。返回 (归档行数, 保留行数)；
    读取/写入失败返回 (None, None)，不抛、不动主账。"""
    try:
        with open(DEAD_PATH, "rb") as fh:
            lines = fh.readlines()
    except OSError:
        return None, None
    drop = {str(x) for x in (drop_ids or ())}
    if not drop:
        return 0, len(lines)
    keep, gone = [], []
    for ln in lines:
        try:
            r = json.loads(ln.decode("utf-8", errors="replace"))
        except ValueError:
            keep.append(ln)
            continue
        did = str(r.get("dead_id") or "")
        rid = str(r.get("redelivery_of") or "")
        if (did and did in drop) or (rid and rid in drop):
            gone.append(ln)
        else:
            keep.append(ln)
    try:
        os.makedirs(WORK, exist_ok=True)
        with _lock:
            if gone:
                with open(ARCHIVE_PATH, "ab") as fh:
                    fh.writelines(gone)
            tmp = DEAD_PATH + ".tmp_compact"
            with open(tmp, "wb") as fh:
                fh.writelines(keep)
            os.replace(tmp, DEAD_PATH)
    except OSError as exc:
        logging.getLogger(__name__).warning(
            "silent-except %s: %s", "dead_letter.compact_main", exc
        )
        return None, None
    return len(gone), len(keep)


def rotate_main(min_keep_originals=None):
    """N7 裁决③（2026-12-10）：主账行数超 MAIN_ROTATE_LINES 时轮转——
    最老的行搬入归档账，主账保留最新 min_keep_originals（缺省
    ROTATE_KEEP_ORIGINALS）条**原始行**起之后的全部行。切点取原始行边界：
    补达行在追加序上恒位于其原始行之后，故补达行与原始行必然同侧，关联不断。
    返回轮转出行数（0=未达阈值/原始行不足；None=失败，不动主账）。"""
    keep_n = int(min_keep_originals or ROTATE_KEEP_ORIGINALS)
    try:
        with open(DEAD_PATH, "rb") as fh:
            lines = fh.readlines()
    except OSError:
        return None
    total = len(lines)
    if total <= MAIN_ROTATE_LINES:
        return 0
    cut, seen = 0, 0
    for i in range(total - 1, -1, -1):
        try:
            r = json.loads(lines[i].decode("utf-8", errors="replace"))
        except ValueError:
            r = {}
        if r.get("action") != "redelivery":
            seen += 1
            if seen >= keep_n:
                cut = i
                break
    else:
        return 0  # 原始行不足 keep_n，不轮转（保守不动）
    gone, kept = lines[:cut], lines[cut:]
    # 二次归类：切点后残留的补达行若引用已归档原始行 → 跟随入归档
    # （补达行落盘位置在文件尾，可能晚于其原始行很多——切点只能保证原始行
    # 边界，孤儿补达行需按 redelivery_of 归位，避免主账留孤儿、归档拆证据）
    gone_ids = set()
    for ln in gone:
        try:
            r = json.loads(ln.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        did = str(r.get("dead_id") or "")
        if did:
            gone_ids.add(did)
    if gone_ids:
        still = []
        for ln in kept:
            try:
                r = json.loads(ln.decode("utf-8", errors="replace"))
            except ValueError:
                still.append(ln)
                continue
            rid = str(r.get("redelivery_of") or "")
            if rid and rid in gone_ids:
                gone.append(ln)
            else:
                still.append(ln)
        kept = still
    try:
        os.makedirs(WORK, exist_ok=True)
        with _lock:
            if gone:
                with open(ARCHIVE_PATH, "ab") as fh:
                    fh.writelines(gone)
            tmp = DEAD_PATH + ".tmp_compact"
            with open(tmp, "wb") as fh:
                fh.writelines(kept)
            os.replace(tmp, DEAD_PATH)
    except OSError as exc:
        logging.getLogger(__name__).warning(
            "silent-except %s: %s", "dead_letter.rotate_main", exc
        )
        return None
    return len(gone)


# ── N6（派工单 2026-10-19 / P0-4）：死信 24h 计数（只读，供观测面） ──
_COUNT_CACHE = {"ts": 0.0, "n": -1, "hours": 0}


def count_since(hours=24):
    """近 N 小时死信条数（60s 缓存防大文件频读）。

    按 ts 字段解析（缺 ts/损坏行跳过不计）；文件缺失=0（合法空态）；
    读取异常=-1（观测面显示 unknown，不猜数、不假绿）。"""
    import time as _t

    now = _t.time()
    if now - _COUNT_CACHE["ts"] < 60.0 and _COUNT_CACHE["hours"] == hours:
        return _COUNT_CACHE["n"]
    n = -1
    try:
        if not os.path.exists(DEAD_PATH):
            n = 0
        else:
            cutoff = datetime.fromtimestamp(now - hours * 3600)
            cnt = 0
            with open(DEAD_PATH, encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                        # 只计原始死信：补达行（action=redelivery / 无 dead_id）不是死信
                        if str(row.get("action") or "") == "redelivery" or not row.get(
                            "dead_id"
                        ):
                            continue
                        ts = datetime.fromisoformat(str(row.get("ts") or "")[:19])
                        if ts >= cutoff:
                            cnt += 1
                    except (ValueError, TypeError):
                        continue
            n = cnt  # 完整读完才落计数——读中断/异常保持 -1，不假绿
    except OSError as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "portal/dead_letter.py", exc)
    _COUNT_CACHE.update({"ts": now, "n": n, "hours": hours})
    return n
