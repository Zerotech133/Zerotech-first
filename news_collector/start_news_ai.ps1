# news ai brief launcher (ASCII only, junction path)
$log = 'C:\Temp\news_task.log'
# 2026-12-09 ruling D: local ollama manifest index broken (0 models since 16:10),
# judge goes to node-5 :11435 qwen3.5:9b. Same prompt, different build => tag it.
# Reversible: outer env wins; clear these two vars to fall back to 127.0.0.1:11434.
if (-not $env:JEV_OLLAMA_URL) { $env:JEV_OLLAMA_URL = 'http://10.8.0.5:11435/api/chat' }
if (-not $env:JEV_MODEL_TAG)  { $env:JEV_MODEL_TAG  = 'qwen3.5:9b@100805' }
# intranet endpoints must bypass http_proxy (403/ConnectionReset otherwise)
# merge, do NOT overwrite: an outer NO_PROXY (corporate proxy bypass list) must survive
$np = ((@($env:NO_PROXY, $env:no_proxy) -join ',') -split ',' |
    ForEach-Object { $_.Trim() } | Where-Object { $_ } | Select-Object -Unique)
foreach ($h in @('10.8.0.5', '127.0.0.1', 'localhost')) {
    if ($np -notcontains $h) { $np = @($np) + $h }
}
$env:NO_PROXY = ($np -join ',')
$env:no_proxy = $env:NO_PROXY
try {
    $p = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' `
        -ArgumentList 'C:\aios\news_collector\news_ai.py' `
        -RedirectStandardOutput 'C:\Temp\news_ai_out.log' `
        -RedirectStandardError 'C:\Temp\news_ai_err.log' `
        -PassThru -WindowStyle Hidden
    $null = $p.Handle  # OPS-1004: 句柄缓存，防非交互环境 ExitCode=null（假绿家族）
    $p.WaitForExit()
    $rc = $p.ExitCode
    if ($null -eq $rc) { $rc = 1 }  # null 兜底：宁可误告警不可假绿
    ('ai exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py news_ai $rc C:\Temp\news_ai_err.log 1>$null 2>$null
    }
    exit $rc
} catch {
    ('ai ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    exit 1
}
