# -*- coding: utf-8 -*-
"""形态词典截图：展开 details，验证 9 条定义与统计对齐。"""
import subprocess

SRC = r"C:\项目\老田的AI助手\quant_backtest\h5_daily\ledger_calendar.html"
TMP = r"C:\Users\t\AppData\Local\Temp\lc_dict.html"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOT = r"C:\Users\t\AppData\Local\Temp\lc_dict.png"

h = open(SRC, encoding="utf-8").read()
assert h.count("</body>") == 1
inj = ("<script>setTimeout(function(){try{"
       "document.querySelectorAll('.dict').forEach(function(d){d.open=true;});"
       "var d=document.querySelector('.dict');if(d)d.scrollIntoView();"
       "}catch(e){document.title='ERR:'+e.message;}},1000);</script>")
open(TMP, "w", encoding="utf-8").write(h.replace("</body>", inj + "</body>", 1))

subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-sandbox",
                "--hide-scrollbars", "--window-size=1500,1400",
                "--virtual-time-budget=8000", "--screenshot=" + SHOT,
                "file:///" + TMP.replace("\\", "/")],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
print("截图 →", SHOT)
