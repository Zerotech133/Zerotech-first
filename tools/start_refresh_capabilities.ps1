# Hermes 赵云能力卡定时刷新（48h 阈值；L2 注册任务 HermesCapsRefresh）
# 1) tools/refresh_hermes_capabilities.py --apply（保守刷新：只动 status/generated_at/计数）
# 2) agent_platform/tools/build_skills.py（派生 registry.json + 16 个 SKILL.md）
# 3) tools/regen_zhaoyun_seat_card.py --apply（只重生成赵云一张 SEAT_CARD）
# 2026-11-21 串接：能力卡一变，派生件必须同源跟随，否则每日产生 registry / C9 漂移。
# 日志 C:\Temp\hermes_caps_refresh.log
$ErrorActionPreference = "Continue"
$repo = "C:\aios"
$log = "C:\Temp\hermes_caps_refresh.log"
$py = "C:\Program Files\Python311\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Push-Location -LiteralPath $repo
try {
    $out = (& $py -X utf8 tools\refresh_hermes_capabilities.py --apply 2>&1 | Out-String)
    $rc = $LASTEXITCODE
    ($out.TrimEnd()) | Out-File -LiteralPath $log -Append -Encoding utf8
    ("[{0}] refresh_hermes_capabilities rc={1}" -f $stamp, $rc) | Out-File -LiteralPath $log -Append -Encoding utf8

    # 派生件同源跟随（2026-11-21）：能力卡的状态/时间戳一变，registry 与赵云 SEAT_CARD 必须一起刷新；
    # 能力卡刷新失败（rc!=0）时不动派生件，避免把半成品状态写进索引。
    if ($rc -eq 0) {
        $out2 = (& $py -X utf8 agent_platform\tools\build_skills.py 2>&1 | Out-String)
        $rc2 = $LASTEXITCODE
        ($out2.TrimEnd()) | Out-File -LiteralPath $log -Append -Encoding utf8
        ("[{0}] build_skills rc={1}" -f $stamp, $rc2) | Out-File -LiteralPath $log -Append -Encoding utf8

        $out3 = (& $py -X utf8 tools\regen_zhaoyun_seat_card.py --apply 2>&1 | Out-String)
        $rc3 = $LASTEXITCODE
        ($out3.TrimEnd()) | Out-File -LiteralPath $log -Append -Encoding utf8
        ("[{0}] regen_zhaoyun_seat_card rc={1}" -f $stamp, $rc3) | Out-File -LiteralPath $log -Append -Encoding utf8

        if ($rc2 -ne 0) { $rc = $rc2 } elseif ($rc3 -ne 0) { $rc = $rc3 }
    }
    exit $rc
}
finally {
    Pop-Location
}
