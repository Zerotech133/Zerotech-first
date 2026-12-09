# -*- coding: utf-8 -*-
"""JEV 积压并发清理执行器（甲批件）。

不新造判定逻辑、不新造写库合同：
- 判定：直接调生产 `news_ai.jev_judge_one_local()`（跳过已死的云通道；S1 闸门、
  自一致性重采样、schema 校验全部保持现状）。
- 写库：与 `jev_backfill.py` 的 UPDATE 语句逐字一致（含
  `WHERE id=? AND (jev IS NULL OR jev='')` 幂等守卫与 attempt/last_error 记账）。
- 差别：把 backfill 的「8 条一组串行」换成 ThreadPool(conc) 并发——判定端点
  指向 5 号机 :11435（4 slot），串行只用 1/4 算力（实测 3.2s/条 vs 1.2s/条）。

安全设计：预检 1 条 + 连续 2 组全空即熔断，避免远端瞬时故障把整批标成失败。

用法：
  python tools/_jev_backfill_parallel.py --conc 4 --deadline 3600 [--limit N] [--dry-run] [--no-lock]
环境变量：JEV_OLLAMA_URL / OLLAMA_MODEL / JEV_MODEL_TAG（与 news_ai 共用）
"""
import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.parse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

# 2026-12-09 判例（与 xtcloud 判例 #26 同族，务必先读）：
# 本机 shell 带 http_proxy/https_proxy=http://127.0.0.1:62596，requests 默认
# trust_env=True 会把 **内网** 请求也塞进代理。实测同一端点、同一模型：
#   继承代理 → 403 Forbidden / ConnectionReset(10054)（0.01s 秒失）
#   no_proxy 直连 → OK（0.22~1.24s）
# 上一轮积压清理「探活 5/5 全失败、独立进程同 5 条却全成功」，根因就是这个：
# 执行器由后台启动继承了代理变量，凭据/模型/条目全都对。内网直连必须先绕代理。
_ENDPOINT = (os.environ.get("JEV_OLLAMA_URL") or "").strip().rstrip("/")
# 2026-12-09 判例：同名变量不同义 —— jev-gate.env.ps1 里填「基址」，本工具与
# news_ai 要完整 URL。填错就是 404 全失败。此处统一补全后回写 env，让 news_ai
# 读到同一份归一值（单一真源，避免两处各自解释）。
if _ENDPOINT and not _ENDPOINT.endswith("/api/chat"):
    _ENDPOINT += "/api/chat"
    print("WARN JEV_OLLAMA_URL 未含 /api/chat，已按基址补全为 %s" % _ENDPOINT, flush=True)
_ENDPOINT = _ENDPOINT or "http://127.0.0.1:11434/api/chat"
os.environ["JEV_OLLAMA_URL"] = _ENDPOINT
_EP_HOST = (urllib.parse.urlparse(_ENDPOINT).hostname or "").strip()
for _k in ("no_proxy", "NO_PROXY"):
    _parts = [p for p in (os.environ.get(_k) or "").split(",") if p.strip()]
    for _h in (_EP_HOST, "127.0.0.1", "localhost"):
        if _h and _h not in _parts:
            _parts.append(_h)
    os.environ[_k] = ",".join(_parts)

def iter_bounded(rows, fn, conc, deadline, state=None):
    """有界并发映射：在飞任务不超过 conc*2，到 deadline 停止提交。

    2026-12-09 修复（本文件 --deadline 曾经是假闸）：不能用 ThreadPoolExecutor.map
    ——它把 rows 一次性全部提交，消费方 break/return 退出 with 时
    shutdown(wait=True) 会等**整批**跑完，deadline 只能决定「要不要再来一轮」，
    不能中止本轮。本实现在飞窗口固定，deadline 后不再提交，最多多跑 window 条。

    产出顺序不保证与 rows 一致（先完成先产出）。调用方不得依赖顺序——
    写库按 id 幂等，顺序无意义。
    """
    state = state if state is not None else {}
    state["deadline_hit"] = False
    src = iter(rows)
    exhausted = False
    window = max(1, int(conc)) * 2
    with ThreadPoolExecutor(max_workers=max(1, int(conc))) as ex:
        inflight = set()
        while True:
            while not exhausted and not state["deadline_hit"] and len(inflight) < window:
                try:
                    row = next(src)
                except StopIteration:
                    exhausted = True
                    break
                inflight.add(ex.submit(fn, row))
            if not inflight:
                break
            done_set, _ = wait(inflight, return_when=FIRST_COMPLETED)
            for fut in done_set:
                inflight.discard(fut)
                yield fut.result()
            if not exhausted and time.time() >= deadline:
                state["deadline_hit"] = True
        # 退出时只等 ≤window 条在飞任务，不再整批等待


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NEWS = os.path.join(ROOT, "news_collector")
sys.path.insert(0, NEWS)
sys.path.insert(0, ROOT)

import news_ai  # noqa: E402

import ollama_lock  # noqa: E402


def write_batch(db, batch):
    """写一批，返回 (写入数, 跳过数)。

    2026-12-09 修复两点：
    1) 跳过≠失败：判定成功但 rowcount=0 表示该行已被别的进程判过（幂等守卫
       生效），旧实现算进 failed，并发对跑时「失败」数虚高且与 bad 列表不自洽。
    2) 加锁重试：生产 collector 同时写 news.db，瞬时 database is locked
       会打断整轮（旧实现无保护，一条异常整批收工）。
    """
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    stmts = []  # (是否计入写入, sql, params)
    for nid, j, reason in batch:
        if j:
            model = str((j.get("meter") or {}).get("model") or "")
            stmts.append((
                True,
                "UPDATE news SET jev=?, model=?, judged_at=?, "
                "attempt=COALESCE(attempt,0)+1, last_error=NULL "
                "WHERE id=? AND (jev IS NULL OR jev='')",
                (json.dumps(j, ensure_ascii=False), model, stamp, nid),
            ))
        else:
            stmts.append((
                False,  # 记账语句不是"判定写入"，不能计进 w
                "UPDATE news SET attempt=COALESCE(attempt,0)+1, last_error=? "
                "WHERE id=? AND (jev IS NULL OR jev='')",
                (str(reason)[:300], nid),
            ))
    for attempt in range(3):
        w = skipped = 0
        try:
            for is_write, sql, params in stmts:
                cur = db.execute(sql, params)
                if not is_write:
                    continue
                if cur.rowcount:
                    w += 1
                else:
                    skipped += 1
            db.commit()
            return w, skipped
        except sqlite3.OperationalError:
            w = skipped = 0
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            if attempt == 2:
                raise
            time.sleep(0.5 * (attempt + 1))
    return 0, 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--conc", type=int, default=4)
    ap.add_argument("--deadline", type=int, default=3600)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--db", default=os.path.join(NEWS, "news.db"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-lock", action="store_true", help="不抢 ollama 锁（演练用）")
    args = ap.parse_args()

    print("ENDPOINT=%s MODEL=%s TAG=%s conc=%d db=%s" % (
        news_ai.OLLAMA, os.environ.get("OLLAMA_MODEL"), os.environ.get("JEV_MODEL_TAG"),
        args.conc, args.db), flush=True)
    print("NO_PROXY=%s（内网必须直连，见文件头判例）" % os.environ.get("no_proxy"), flush=True)

    db = sqlite3.connect(args.db, timeout=30)
    q = "select id, title, stocks from news where (jev is null or jev='') order by ts desc"
    if args.limit:
        q += " limit %d" % args.limit
    items = db.execute(q).fetchall()
    print("待判 %d 条" % len(items), flush=True)
    if not items:
        return 0
    if args.dry_run:
        print("dry-run：只取批不判定")
        return 0

    if not args.no_lock:
        if not ollama_lock.acquire("jev_backfill_parallel", wait_s=60):
            print("SKIP: ollama 锁被占用（M3 或在跑轮次），本轮让位")
            return 2

    def work(row):
        nid, title, stocks = row
        try:
            st = json.loads(stocks) if stocks else []
            if not isinstance(st, list):
                st = [st]
        except Exception:
            st = []
        try:
            # 直连本地判定：云端 typesafe 自 12-05 起 451 地区封锁（CLOUD_hit=0），
            # 走 jev_judge_one 每 5 分钟要空烧一次 120s 超时；积压清理阶段直接用
            # 与生产同一份 jev_judge_one_local（含 S1 闸门/重采样/schema 校验）。
            j = news_ai.jev_judge_one_local(title or "", st)
        except Exception as exc:  # noqa: BLE001
            return nid, None, "exception: %s" % str(exc)[:200]
        if not j:
            return nid, None, "judge returned None(tlen=%d ep=%s model=%s mod=%s)" % (
                len(title or ""), news_ai.OLLAMA, os.environ.get("OLLAMA_MODEL"),
                getattr(news_ai, "__file__", "?"))
        return nid, j, None

    t0 = time.time()
    deadline = t0 + args.deadline
    written = failed = skipped = done = 0
    aborted = False
    retry_rows = items

    def run_pass(rows, tag):
        """跑一轮，返回 (失败行, 可用性)。

        可用性三态：True=本轮有成功；False=本轮全失败（疑端点故障/换模型）；
        None=deadline 收工（不是端点故障，调用方不得据以熔断）。
        """
        nonlocal written, failed, skipped, done
        bad = []
        ok_in_pass = 0
        n_in_pass = 0
        batch = []

        def flush():
            nonlocal written, failed, skipped, ok_in_pass, batch
            w, sk = write_batch(db, batch)
            written += w
            skipped += sk
            failed += len(batch) - w - sk
            ok_in_pass += w
            for nid, j, reason in batch:
                if j is None:
                    bad.append((nid, reason))
            batch = []
            el = time.time() - t0
            print("  [%s] %d 写入=%d 跳过=%d 失败=%d %.2fs/条" % (
                tag, done, written, skipped, len(bad), el / max(1, done)), flush=True)

        st = {}
        for res in iter_bounded(rows, work, args.conc, deadline, st):
            batch.append(res)
            done += 1
            n_in_pass += 1
            if len(batch) >= 8:
                flush()
        if batch:  # deadline 提前收工时的残余尾巴，也要落库
            flush()
        if st.get("deadline_hit"):
            print("DEADLINE 到达，收工（本轮已判 %d 条）" % n_in_pass, flush=True)
            return bad, None
        return bad, ok_in_pass > 0

    def _dump_ailog(n=3):
        """把 news_ai 自己的失败原因打出来（parse FAIL / schema FAIL / HTTP 异常）。

        失败诊断绝不能只看「返回 None」——今天的根因就藏在 ai.log 的
        ConnectionReset(10054) 里，而外面只看到 None。"""
        try:
            path = getattr(news_ai, "LOG_PATH", "")
            if path and os.path.exists(path):
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()[-n:]
                for ln in lines:
                    print("    ai.log| %s" % ln.rstrip()[:200], flush=True)
        except Exception:  # noqa: BLE001
            pass

    def probe_ok():
        """用真实判定探活：试前 5 条不同条目，任一成功即算端点可用。

        不能反复试同一条——个别超长快讯会让 JSON 截断、稳定失败（毒丸），
        那不是端点故障。"""
        nonlocal written
        for row in items[:5]:
            nid, j, reason = work(row)
            if j is not None:
                w, _sk = write_batch(db, [(nid, j, None)])
                written += w  # 探活写入也是真写入，旧实现漏计（每轮少算 1 条）
                return True
        print("  探活失败（前 5 条均失败，末条：%s）" % reason, flush=True)
        _dump_ailog()
        return False

    try:
        for p in range(6):
            ok = False
            for k in range(4):
                if probe_ok():
                    ok = True
                    break
                print("  等 25s 后再探（疑 9B 被 8B 挤掉、正在重载）", flush=True)
                time.sleep(25)
            if not ok:
                print("ABORT: 远端连续探活失败，收工", flush=True)
                aborted = True
                break
            bad, usable = run_pass(retry_rows, "第%d轮" % (p + 1))
            if usable is None:  # deadline 收工，不是端点故障
                aborted = True
                break
            if not usable:
                print("  本轮全失败，等 30s 后重试（疑 9B/8B 换模型）", flush=True)
                time.sleep(30)
                continue
            if not bad:
                break
            ids = {nid for nid, _ in bad}
            retry_rows = [r for r in items if r[0] in ids]
            if not retry_rows or time.time() >= deadline:
                break
            print("  回扫：%d 条失败待重试" % len(retry_rows), flush=True)
    finally:
        db.close()
        if not args.no_lock:
            ollama_lock.release()

    el = time.time() - t0
    print("DONE 处理=%d 写入=%d 跳过=%d 失败=%d 中断=%s 耗时=%.0fs (%.2fs/条)" % (
        done, written, skipped, failed, aborted, el, el / max(1, done)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
