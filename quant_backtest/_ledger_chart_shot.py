# -*- coding: utf-8 -*-
"""结构图纯净截图：把弹层内容单独搬到页面顶部，只截结构图与形态区。"""
import subprocess

SRC = r"C:\项目\老田的AI助手\quant_backtest\h5_daily\ledger_calendar.html"
TMP = r"C:\Users\t\AppData\Local\Temp\lc_chart2.html"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOT = r"C:\Users\t\AppData\Local\Temp\lc_chart2.png"

h = open(SRC, encoding="utf-8").read()
assert h.count("</body>") == 1
inj = ("<script>setTimeout(function(){try{"
       "renderDays('202611');"
       "show({stopPropagation:function(){}},'20261104',0);"
       "var m=document.getElementById('modal');"
       "document.body.innerHTML='';document.body.appendChild(m);"
       "m.classList.add('on');m.style.position='static';m.style.background='#0c1117';"
       "var c=m.querySelector('.card');c.style.maxHeight='none';c.style.width='980px';"
       "}catch(e){document.title='ERR:'+e.message;}},1500);</script>")
open(TMP, "w", encoding="utf-8").write(h.replace("</body>", inj + "</body>", 1))

subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-sandbox",
                "--hide-scrollbars", "--window-size=1040,2100",
                "--virtual-time-budget=9000",
                "--screenshot=" + SHOT,
                "file:///" + TMP.replace("\\", "/")],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
print("截图 →", SHOT)
