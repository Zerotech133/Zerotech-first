# -*- coding: utf-8 -*-
"""结构图渲染验证：注入 show() 打开详情弹层，检查 SVG 是否真的画出来并截图。"""
import re
import subprocess

SRC = r"C:\项目\老田的AI助手\quant_backtest\h5_daily\ledger_calendar.html"
TMP = r"C:\Users\t\AppData\Local\Temp\lc_chart.html"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
DOM = r"C:\Users\t\AppData\Local\Temp\dom_chart.html"
SHOT = r"C:\Users\t\AppData\Local\Temp\lc_chart.png"

h = open(SRC, encoding="utf-8").read()
assert h.count("</body>") == 1, "body 锚点 %d" % h.count("</body>")
# 打开 2026-11-04 那天第一只票的详情（结构图在弹层里）
inj = ("<script>setTimeout(function(){try{"
       "renderDays('202611');"
       "show({stopPropagation:function(){}},'20261104',0);"
       "}catch(e){document.title='ERR:'+e.message;}},1500);</script>")
open(TMP, "w", encoding="utf-8").write(h.replace("</body>", inj + "</body>", 1))

common = ["--headless=new", "--disable-gpu", "--no-sandbox",
          "--virtual-time-budget=9000", "file:///" + TMP.replace("\\", "/")]
subprocess.run([EDGE] + common + ["--dump-dom"],
               stdout=open(DOM, "w", encoding="utf-8", errors="replace"),
               stderr=subprocess.DEVNULL, timeout=180)
subprocess.run([EDGE] + common + ["--hide-scrollbars", "--window-size=1400,1700",
               "--screenshot=" + SHOT],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)

dom = open(DOM, encoding="utf-8", errors="replace").read()
body = re.sub(r"<script[\s\S]*?</script>", "", dom)
print("去脚本 DOM", len(body))
print("svg 数", body.count("<svg"))
print("polyline 数", body.count("<polyline"))
print("circle 数（笔端点）", body.count("<circle"))
print("text 数（端点价）", body.count("<text"))
i = body.find("<title>")
print("title:", body[i:i + 80] if i >= 0 else "—")
m = re.search(r"结构图[^<]{0,40}", body)
print("区块标题:", m.group(0) if m else "未找到")
print("图表图例:", "笔（端点价为黄数字）" in body)
