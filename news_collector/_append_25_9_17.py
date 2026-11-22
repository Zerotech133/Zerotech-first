# -*- coding: utf-8 -*-
"""Append section 25-9.17 to COLLECT_REGISTER.md (CRLF), with pre/post assertions.

判据：写前断言 25-9.16 存在且 25-9.17 不存在；写后断言 CRLF 单一化、编号存在、
关键数字与 news.db / 日志重算值一致。
"""
import sqlite3
import os
import glob
import io

P = "COLLECT_REGISTER.md"

SEC = """### §25-9.17 三段首跑核验（03:20 提前触发·仅 JevNight 在跑）(2026-11-19 03:22-03:35)

- 【触发时刻异常】本核验任务配准 once 2026-11-19T06:55，实际触发 03:20:28，提前 3h35m；
  与 §25-9.16「新注册自动化短时内触发一次实跑」同族。故 06:00/06:45/06:10/07:05 四个时点
  均未到点，本段只记 03:22 快照：不代跑、不重试、不改采集器/阈值/自动化参数。
- 【06:00 aknews 日扫】未到点，11-19 无新 DONE 行。最近 DONE（日志 mtime 11-18 16:51）：
  `DONE ok=973 fail=1 新增=227 耗时=1489s`（974 票整轮）。
- 【06:45 research 日扫】未到点，11-19 无新 DONE 行。最近 DONE（日志 mtime 11-18 07:02）：
  `DONE ok=779 fail=3 新增=16372 耗时=2057s`，783/974 处触发 `连续失败 3 → 熔断停段`，
  失败源 reportapi.eastmoney.com HTTPS 重试耗尽。判据：今晨若同源同错，将在同一票附近再熔断。
- 【06:10 jev_feed_ak 入库】未到点。runs 表 kind=jev_feed_ak 累计 5 行，最新 ts=2026-11-18 16:27
  （aknews +10 / research +0，dryrun=False，wm.aknews=2026-11-18 15:39:45）。11-19 无记录。
- 【JevNight 实消化（02:35 起，部分窗口）】C:\\Temp\\jev_night.log（非 jev_night_task.log，
  该文件名不存在）：02:35:20 START 待判 JEV=36524；ROUND1 02:35:21-02:50:13（892s）
  judged=264/264 left=36269 alerted=1；ROUND2 02:50:14-03:05:53（939s）净减 250 left=36019，
  单条 FAIL id=wsc:3201888 judge returned None（隔离跳过）；ROUND3 03:05:54 起
  （子进程 jev_backfill.py pid=54388，deadline=1500s）。日志口径实消化 514 行/30.5min
  ≈ 1011 rows/h，线性外推至 07:00 约 4400-4500 行，低于 02:35 预估 ~5700 行约 21-23%；
  此为外推，不作结论。
- 【news.db 口径（含 jev_gate 实时判读，非夜班独占）】judged_at ∈ [2026-11-19 02:35:50,
  2026-11-19 03:20:53] 共 748 行；小时分布 02 时 432、03 时 316；model 分布 qwen3.5:9b 747 行
  + model NULL 1 行。NULL 行 id=wsc:3201888，attempt=2，last_error="judge returned None"
  ⇒ judged_at 已打戳但无判定结果，属「已判读零结果」脏行（只记不改）。稳定吞吐 16 行/分。
- 【待判基数】news 表 judged_at 空 151937 行（全源口径）；jev_night 侧 JEV 待判 36524→36019。
  两口径不同源，勿混用。
- 【07:05 远端判读】未到点。data/jev_judge/_daily.log 最后真实行仍为 11-18 16:26:42
  `stage1 export ok rows=35700`；02:36-02:39 的四段 export/judge 记录全为 pytest 产物
  （in/out 指向 %TEMP%\\pytest-of-t\\...，rows=2），非实跑。
- 【锁】_daily.lock 内容 pid=42792，mtime 11-18 16:26:42，该 pid 不在进程表 ⇒ 死锁；
  acquire_lock 已含 OpenProcess 存活检查，07:05 应判 stale 夺锁，待实跑复核。
- 【测试污染生产目录（只记不修）】data/jev_judge/ 下 8 个 239B 空壳 export 由 pytest 写入
  生产路径（仅 20261118_140048=173914B、20261118_162642=6612124B 两件为真实产物）；
  _daily.log 内 pytest 记录 16 行。建议后续给链测试加 tmp 隔离，不在本任务授权内。
- 【在册与补齐】8a3861c7(06:00)/1be1460a(06:45)/78e9afff(06:10)/0c9d6aed(07:05) 均 ACTIVE；
  本任务 eca5d3b1 once 2026-11-19T06:55 在册。06:55 是否再触发一次待观察——若触发可补齐
  前三段；07:05 启动态晚于 06:55，无论补齐与否均需 07:10 后单独观察。
"""


def crlf(text):
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


def main():
    raw = open(P, "rb").read()
    assert raw.endswith(b"\r\n"), "file must end with CRLF"
    txt = raw.decode("utf-8")
    assert "25-9.16" in txt, "anchor 25-9.16 missing"
    assert "25-9.17" not in txt, "25-9.17 already present, refuse to double-append"

    add = crlf("\r\n" + SEC.strip("\n")) + "\r\n"
    new = raw + add.encode("utf-8")
    open(P, "wb").write(new)

    chk = open(P, "rb").read()
    assert chk.count(b"\n") == chk.count(b"\r\n"), "bare LF introduced"
    t2 = chk.decode("utf-8")
    assert t2.count("25-9.17") == 1, "section id count != 1"
    assert len(chk) == len(raw) + len(add.encode("utf-8")), "size mismatch"

    # recompute from DB / logs and assert numbers present
    c = sqlite3.connect("file:news.db?mode=ro", uri=True)
    cur = c.cursor()
    n, lo, hi = cur.execute(
        "select count(*), min(judged_at), max(judged_at) from news "
        "where judged_at>='2026-11-19 02:35:00' and judged_at<='2026-11-19 07:00:00'"
    ).fetchone()
    back = cur.execute("select count(*) from news where judged_at is null or judged_at=''").fetchone()[0]
    nullm = cur.execute(
        "select count(*) from news where judged_at>='2026-11-19 00:00:00' "
        "and (model is null or model='')"
    ).fetchone()[0]
    assert f"{n} 行" in t2, ("judged count mismatch", n)
    assert lo in t2 and hi in t2, ("judged window literal mismatch", lo, hi)
    assert f"{back} 行" in t2, ("backlog mismatch", back)
    assert f"model NULL {nullm} 行" in t2, ("null-model mismatch", nullm)

    logs = io.open("C:/Temp/jev_night.log", encoding="utf-8", errors="replace").read()
    for token in ("待判 JEV=36524", "judged=264/264 left=36269", "left=36019"):
        assert token in logs, ("night log anchor missing", token)
        assert token in t2, ("night token not written", token)

    small = sum(1 for f in glob.glob("data/jev_judge/export_*.jsonl") if os.path.getsize(f) == 239)
    assert f"{small} 个 239B" in t2, ("artifact count mismatch", small)

    print("PASS size=%d judged=%s window=[%s,%s] backlog=%d nullmodel=%d artifacts=%d"
          % (len(chk), n, lo, hi, back, nullm, small))


if __name__ == "__main__":
    main()
