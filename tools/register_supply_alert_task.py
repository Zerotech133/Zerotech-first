# -*- coding: utf-8 -*-
"""注册 \ZeroBound\KanbanSupplyAlert —— R4 供给断流告警，每日 10:00。

默认 **dry-run**（只写 XML 到临时目录并打印将执行的命令）；`-Apply` 才真正注册。
沿用本机 \ZeroBound\ 既有任务的约定（见 DataWarehouseSnapshot 的 XML）：
  · Principal = 当前用户 SID + InteractiveToken
  · ExecutionTimeLimit = PT20M
  · StartBoundary 带 +08:00

为什么用 XML 而不是 `schtasks /SC DAILY`：只有 XML 能设 WorkingDirectory，
且能与同文件夹其他任务的设置保持一致。
"""
import datetime as dt
import os
import subprocess
import sys
import tempfile

TASK_NAME = r'\ZeroBound\KanbanSupplyAlert'
# 用 pythonw：计划任务在 InteractiveToken 下用 python.exe 会**每天 10:00 闪一个控制台窗口**，
# 那自带「请关掉我」的暗示 —— 与 R4「不让人盯着」的目的相反。
# pythonw 没有控制台，脚本里的 _ensure_streams() 会把 stdout/stderr 接到 supply_alert.log，
# 所以 NOTIFY message_id / ERROR notify 仍然留痕（2026-12-12 实测：pythonw 下 rc=10 正常收尾）。
PY = r'C:\Program Files\Python311\pythonw.exe'
SCRIPT = r'C:\项目\老田的AI助手\tools\supply_alert.py'
WORKDIR = r'C:\项目\老田的AI助手'
USER_SID = 'S-1-5-21-1304855347-670822282-137719513-1001'
HOUR = 10

XML = f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>零界·kanban 工作供给断流告警（R4；2026-12-12 老田批「按计划实施」）。每条求值：ready=0 ∧ created_24h=0 ∧ (blocked+todo)≥1 → 发飞书私聊；latched 去重，状态解除自动复位。退出码 10 = 已发告警（告警语义，非失败）。</Description>
    <URI>{TASK_NAME}</URI>
  </RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <UserId>{USER_SID}</UserId>
      <LogonType>InteractiveToken</LogonType>
    </Principal>
  </Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT20M</ExecutionTimeLimit>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <StartWhenAvailable>true</StartWhenAvailable>
    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>
  </Settings>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{dt.date.today() + dt.timedelta(days=1)}T{HOUR:02d}:00:00+08:00</StartBoundary>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Actions Context="Author">
    <Exec>
      <Command>{PY}</Command>
      <Arguments>-X utf8 "{SCRIPT}" --notify</Arguments>
      <WorkingDirectory>{WORKDIR}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
'''

apply = any(a.lower() in ('-apply', '--apply') for a in sys.argv[1:])
tmp = os.path.join(tempfile.gettempdir(), 'KanbanSupplyAlert.xml')
with open(tmp, 'w', encoding='utf-16') as f:      # schtasks 要 UTF-16 LE + BOM
    f.write(XML)

print(f"XML -> {tmp}  ({os.path.getsize(tmp)} B, utf-16)")
print(f"任务名: {TASK_NAME}")
print(f"命令  : {PY}")
print(f"参数  : -X utf8 \"{SCRIPT}\" --notify")
print(f"工作目录: {WORKDIR}")
print(f"触发  : 每日 {HOUR:02d}:00（首次 {dt.date.today() + dt.timedelta(days=1)}）")
print()

if not apply:
    print("=== dry-run：未注册 ===")
    print(f'将执行: schtasks /Create /TN "{TASK_NAME}" /XML "{tmp}" /F')
    print("\n--- XML 前 12 行 ---")
    for line in XML.splitlines()[:12]:
        print("  " + line)
    sys.exit(0)

print("=== 注册 ===")
p = subprocess.run(['schtasks', '/Create', '/TN', TASK_NAME, '/XML', tmp, '/F'],
                   capture_output=True, text=True, encoding='utf-8', errors='replace',
                   stdin=subprocess.DEVNULL)
print(f"rc={p.returncode}")
print((p.stdout or '').strip()[:400])
if (p.stderr or '').strip():
    print("stderr:", p.stderr.strip()[:400])
sys.exit(0 if p.returncode == 0 else 1)
