# -*- coding: utf-8 -*-
"""月视图截图：验证月卡的形态/可看/回避语言。"""
import subprocess

SRC = r"C:\项目\老田的AI助手\quant_backtest\h5_daily\ledger_calendar.html"
TMP = r"C:\Users\t\AppData\Local\Temp\lc_months.html"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOT = r"C:\Users\t\AppData\Local\Temp\lc_months.png"

h = open(SRC, encoding="utf-8").read()
assert h.count("</body>") == 1
inj = ("<script>setTimeout(function(){try{nav('m','2026');}"
       "catch(e){document.title='ERR:'+e.message;}},1200);</script>")
open(TMP, "w", encoding="utf-8").write(h.replace("</body>", inj + "</body>", 1))

subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-sandbox",
                "--hide-scrollbars", "--window-size=1500,1200",
                "--virtual-time-budget=8000", "--screenshot=" + SHOT,
                "file:///" + TMP.replace("\\", "/")],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
print("截图 →", SHOT)
