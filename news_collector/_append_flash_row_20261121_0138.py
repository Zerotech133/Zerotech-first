# -*- coding: utf-8 -*-
"""追加 flash 采集台账行（第 54 轮, 2026-11-21 01:38）。仅 append，不改既有行。"""
p = r"C:\aios\news_collector\.workbuddy\memory\automations\f66b7ec8-157c-4b1a-bdb9-a13715dcf105\memory.md"

row = (
    "| 2026-11-21 01:38 | 0 | 行=36 新增=16（基线 20→36），content 36/36 唯一，"
    "ts 35/36（唯一重复项 `00:33:48` 为上一轮既有同秒双推「费城半导体指数跌幅扩大至8%」139/149 字两版，非本轮新增），"
    "`bad`=0，字段集稳定 {content,title,ts}，新增段 ts 00:46:03→01:39:40（16 条逐条唯一）；"
    "日志打印 `行=20 新增=16 最新=2026-11-21 01:39:40` 与 python 复核（36−20=16）一致 "
    "| 第 54 轮，连续成功 54 轮，无 `_blocked.json`；触发时点 01:38 属窗口外（23:00-06:30）空转轮，源仍推送获增量，"
    "非故障不告警。空 `title` 23/36（63.9%，上轮 50.0%），本轮新增 13/16 空（81.3%），回升至前两夜 72-75% 高位以上，"
    "符合窗口外夜间字段退化形态，不改口径。附注：源 `ts` 存在约 +2 分钟时钟前偏（本轮 ts_max 01:39:40 晚于触发时点；"
    "上轮 23:32→23:34:40 同形态），非采集器写入异常 |\n"
)

with open(p, "rb") as f:
    raw = f.read()

if b"2026-11-21 01:38" in raw:
    print("SKIP: row already exists")
    raise SystemExit(0)

if not raw.endswith(b"\n"):
    row = "\n" + row

before = raw.decode("utf-8").count("\n")
with open(p, "ab") as f:
    f.write(row.encode("utf-8"))

raw2 = open(p, "rb").read()
after = raw2.decode("utf-8").count("\n")
print("lines_before=", before, "lines_after=", after, "delta=", after - before)
