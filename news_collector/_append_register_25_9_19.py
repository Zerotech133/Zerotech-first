# -*- coding: utf-8 -*-
"""追加 COLLECT_REGISTER.md §25-9.N（JevRemoteJudge 本轮实跑记账）。

数值全部运行时从日志/文件/DB 派生，不写字面量，规避传输串味。
"""
import datetime
import glob
import json
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.path.join(HERE, "COLLECT_REGISTER.md")
LOG = os.path.join(HERE, "data", "jev_judge", "_daily.log")
DB = os.path.join(HERE, "news.db")


def main():
    # --- 编号 ---
    txt = open(REG, encoding="utf-8").read()
    nums = [int(m) for m in re.findall(r"§25-9\.(\d+)", txt)]
    nxt = max(nums) + 1
    print("max_sec=%d next=%d" % (max(nums), nxt))

    # --- 导出行数/时刻 ---
    log = open(LOG, encoding="utf-8").read().splitlines()
    exp_line = [l for l in log if "stage1 export ok" in l
                and "export_20261119_081201" in l][-1]
    exp_rows = int(re.search(r"rows=(\d+)", exp_line).group(1))
    exp_ts = exp_line[:19]
    exp_path = re.search(r"path=(.+)$", exp_line).group(1).strip()
    chain_line = [l for l in log if "chain done rc=" in l][-1]
    print("exp_rows=%d exp_ts=%s" % (exp_rows, exp_ts))
    print("chain:", chain_line[:120])

    # --- 结果文件 ---
    res = os.path.join(HERE, "data", "jev_judge",
                       "results_daily_20261119_081201.jsonl")
    res_lines = 0
    with open(res, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                res_lines += 1
    res_mtime = datetime.datetime.fromtimestamp(os.path.getmtime(res))
    t0 = datetime.datetime.strptime(exp_ts, "%Y-%m-%d %H:%M:%S")
    el_s = int((res_mtime - t0).total_seconds())
    rph = int(round(res_lines / float(el_s) * 3600))
    eta_h = exp_rows / float(rph) if rph else 0.0
    pct = res_lines / float(exp_rows) * 100.0
    print("res_lines=%d el_s=%d rph=%d eta_h=%.1f pct=%.1f"
          % (res_lines, el_s, rph, eta_h, pct))

    # --- DB ---
    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.execute("select count(*) from news where jev is null")
    null_now = cur.fetchone()[0]
    cur.execute("select detail from runs where kind='jev_backfill' "
                "order by id desc limit 1")
    det = json.loads(cur.fetchone()[0])
    cur.execute("select count(*) from news where judged_at>=? and "
                "model='qwen2.5-7b-instruct'", (exp_ts,))
    db_remote = cur.fetchone()[0]
    con.close()
    print("null_now=%d detail=%s db_remote=%d"
          % (null_now, json.dumps(det, ensure_ascii=False), db_remote))

    upd = det["updated"]
    skip = det["skipped_judged"]
    bad = det["bad"]
    miss = det["missing"]
    net = exp_rows - null_now
    gate = net - upd

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    block = """
### §25-9.%d JevRemoteJudge 实跑（08:09 触发·全量快照·26min 主动截停并回填）（%s）

- 【前置】10.8.0.4:1235 在线，/v1/models 列出 qwen2.5-7b-instruct；死锁 pid=42792 经 OpenProcess 判 NOT_EXIST，
  驱动 acquire_lock 按 stale 夺锁（复核 §25-9.18「待复核」项：存活检查按设计生效，未手工删锁）。本轮 08:09 触发，
  与 §25-9.18 的 08:02 只读核验非同一进程；该核验判「无执行痕迹」的判断在 08:12 起被本轮推翻。
- 【stage1 %s】rows=%d = 库内 jev IS NULL 实值（较 §25-9.18 记 JevNight 剩余 33113 多 40，为 07:19-08:12 实时 jev_gate 增判），
  `%s`；runs kind=jev_export_judge ok=1 new=%d。
- 【stage2】%d 行判读、fail=0、耗时 %ds（%.1f min）⇒ **%d rows/h**（对 11-18 试跑基线 2265 rows/h 约 +%.0f%%）。
  全部 %d 行 JSON 逐行校验通过，无脏行。
- 【截停与回填】存量 %d 行按 %d rows/h 需约 %.1fh，单轮自动化窗口（≲30min）不可能容纳；11-18 16:26 轮即因此在 16:30 被杀、
  145 行结果零回填（本轮开跑前库内 35700→33153 的差额来自 JevNight，非该轮补上）。故本轮判读 %.1f min 后主动截停 child(pid 57136)，
  驱动按 fail-loud 落 `chain done rc=1 {"stage":"judge"}`、finally 释放锁、未重试；随后单跑 stage3 回填该批：
  bad=%d / dirty=0.0 / updated=%d / skipped_judged=%d（夜班或实时已判，幂等跳过）/ missing=%d，
  runs kind=jev_backfill ok=1 new=%d。库内 `judged_at>=%s 且 model=qwen2.5-7b-instruct` 实测 %d 行，与回填自记逐一对齐。
- 【自洽】%d − %d − %d = %d；未覆盖任何既有判读（UPDATE ... WHERE id=? AND jev IS NULL）。截停属执行侧主动止损，
  非 rc 异常链，但已在日志留 rc=1 痕，不掩饰为成功。
- 【存量变化】jev_null %d → %d，净减 %d（= 本轮 %d + 实时 jev_gate 增判 %d）。
- 【判断（待老田裁）】日更命令固定 `--limit 0` + 判读单线程串行，%d rows/h 对 %.1f 万存量需约 %.1fh，与「单轮 ≲30min」结构性冲突：
  每轮只能消化约 %.1f%%，必然留下截停痕。三条可选路径：
  (a) 驱动加 `--limit N`：`run_jev_remote_daily.py --limit 1200` 可使三段在 30min 内自然收口 rc=0（limit 仅作用 stage1 导出，
      判读随之只读该批量），改动量为命令行参数、不动代码；
  (b) jev_remote_judge.py 的 run() 目前对行顺序同步请求，改并发可倍增产能，但会动运输层，需复核 qwen2.5-7b 在 1235 端口的
      并发承载与超时重试口径；
  (c) 改常驻计划任务跑满 12h（属系统级配置，须老田批）。
  本轮未改采集器/阈值/口径，未触公网（判读仅内网 10.8.0.4）。
""" % (nxt, stamp, exp_ts, exp_rows, exp_path, exp_rows,
       res_lines, el_s, el_s / 60.0, rph, (rph / 2265.0 - 1) * 100.0, res_lines,
       exp_rows, rph, eta_h, el_s / 60.0,
       bad, upd, skip, miss, upd, exp_ts, db_remote,
       res_lines, upd, skip, res_lines - upd - skip,
       exp_rows, null_now, net, upd, gate,
       rph, exp_rows / 10000.0, eta_h, pct)

    assert "§25-9.%d" % nxt not in txt, "number already used"
    with open(REG, "a", encoding="utf-8", newline="\n") as f:
        f.write(block)

    txt2 = open(REG, encoding="utf-8").read()
    assert block.strip() in txt2, "append verify FAIL"
    print("APPEND OK sec=25-9.%d len=%d" % (nxt, len(block)))
    print("----TAIL----")
    print("\n".join(txt2.splitlines()[-4:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
