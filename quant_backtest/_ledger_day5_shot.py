# -*- coding: utf-8 -*-
"""当日全景卡截图：展开 5 票日的 dayCardHTML，验证一排结构图。"""
import subprocess

SRC = r"C:\项目\老田的AI助手\quant_backtest\h5_daily\ledger_calendar.html"
TMP = r"C:\Users\t\AppData\Local\Temp\lc_day5.html"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOT = r"C:\Users\t\AppData\Local\Temp\lc_day5.png"
DAY = "20260518"   # 全 5 票的一天

h = open(SRC, encoding="utf-8").read()
assert h.count("</body>") == 1
inj = ("<script>setTimeout(function(){try{"
       "renderDays('202605');"
       "var el=document.getElementById('dayanchor');"
       "var t=document.createElement('div');t.id='probe';"
       "document.body.innerHTML='';document.body.appendChild(t);"
       "t.innerHTML=dayCardHTML(IDX['" + DAY + "']);"
       "t.style.padding='12px';t.style.background='#0c1117';"
       "}catch(e){document.title='ERR:'+e.message;}},1200);</script>")
open(TMP, "w", encoding="utf-8").write(h.replace("</body>", inj + "</body>", 1))

subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-sandbox",
                "--hide-scrollbars", "--window-size=1200,1500",
                "--virtual-time-budget=9000", "--screenshot=" + SHOT,
                "file:///" + TMP.replace("\\", "/")],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
print("截图 →", SHOT)
