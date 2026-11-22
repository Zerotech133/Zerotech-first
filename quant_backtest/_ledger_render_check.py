# -*- coding: utf-8 -*-
"""账本页面渲染验证：注入月视图调用，dump DOM 检查形态语言是否真的出现在页面上。"""
import subprocess
import sys

SRC = r"C:\项目\老田的AI助手\quant_backtest\h5_daily\ledger_calendar.html"
TMP = r"C:\Users\t\AppData\Local\Temp\lc_test2.html"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
DOM = r"C:\Users\t\AppData\Local\Temp\dom2.html"

h = open(SRC, encoding="utf-8").read()
# 同时设 openDay 并渲染 2026-11 月视图 → 强制走 dayCardHTML（形态列所在）
assert h.count("let openDay=null;") == 1, "openDay 锚点异常"
h = h.replace("let openDay=null;", "let openDay='20261104';", 1)
inj = ("<script>setTimeout(function(){try{renderDays('202611');"
       "}catch(e){document.title='ERR:'+e.message;}},1200);</script>")
assert h.count("</body>") == 1, "body 锚点 %d" % h.count("</body>")
open(TMP, "w", encoding="utf-8").write(h.replace("</body>", inj + "</body>", 1))

subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-sandbox",
                "--dump-dom", "--virtual-time-budget=8000",
                "file:///" + TMP.replace("\\", "/")],
               stdout=open(DOM, "w", encoding="utf-8", errors="replace"),
               stderr=subprocess.DEVNULL, timeout=120)

dom = open(DOM, encoding="utf-8", errors="replace").read()
# 剔除 <script> 源码，只统计真实渲染出来的 DOM 文本
import re as _re
body = _re.sub(r"<script[\s\S]*?</script>", "", dom)
print("DOM 长度", len(dom), "| 去脚本", len(body))
print("含『中枢』次数", body.count("中枢"))
for key in ("破位下行", "箱内回落", "箱底失守", "回踩贴沿", "高位悬空",
            "今日无可执行", "形态复核", "可看", "回避", "跌破箱底就清"):
    print("  含 %-8s %d" % (key, body.count(key)))
