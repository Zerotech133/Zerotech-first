@echo off
REM 机会性备份同步到 5 号机（10.8.0.5）
REM 接上交换机时双击本文件即可；没接时会在检测阶段秒退，不会尝试传输。
REM
REM 可选参数：
REM   --dry-run      只看要传什么，不传
REM   --prune 7      同步后远端只保留最近 7 份
REM   --force        跳过链路检测（隧道下极慢，仅调试用）

setlocal
set PY=C:\项目\py312\python.exe
set SCRIPT=%~dp0sync_backup_to_m5.py

if not exist "%PY%" (
    echo [错误] 找不到 Python: %PY%
    pause
    exit /b 2
)

"%PY%" -X utf8 "%SCRIPT%" %*

set RC=%ERRORLEVEL%
echo.
if %RC%==0 echo [完成] 已同步或无需同步
if %RC%==1 echo [跳过] 未接交换机（这是正常行为）
if %RC%==2 echo [失败] 配置缺失或连接失败
if %RC%==3 echo [部分失败] 有文件传输失败，详见 %TEMP%\m5_sync.log
echo.
echo 日志: %TEMP%\m5_sync.log
pause
exit /b %RC%
