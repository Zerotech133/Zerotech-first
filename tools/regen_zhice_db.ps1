#requires -Version 5.1
<#
.SYNOPSIS
    单独补跑 zhice_db 的 pg_dump（+ AES 加密），写进指定的备份代目录。

.DESCRIPTION
    为什么需要它：backup_daily.ps1 的 param 只有 -VaultUpload / -VaultDryRun /
    -SkipVaultAuto，没有「只跑单项」的开关；而它的顶层有 132 条语句，
    dot-source 会把整个备份流程再跑一遍。

    本脚本只复刻三段（与 backup_daily.ps1 行为一致）：
      1) Save-DockerStream：dump 进容器 /tmp，再 docker cp 出来
         （不用管道直连，OPS-1008 0037 记录过 docker.exe 挂死把管道卡死）
      2) 最小体积闸门：< 15360 字节视为异常空 dump（OPS-1009 v10）
      3) Protect-File：AES-256-CBC + HMAC-SHA256，流式
         输出格式 IV(16) + ciphertext(PKCS7) + HMAC-SHA256(32)，与旧版完全一致

    2026-11-29 背景：zhice_os_v2 已涨到 32 GB（aw_decision 11 GB 最大），
    原 900 秒超时不够（实测 902 秒撞线），backup_daily.ps1 已改成 1800 秒。
    但今天两代都已经跑完且都缺 zhice_db，本脚本用于把今天的洞补上。

.PARAMETER DayDir
    目标备份代目录，例如 C:\aios\backups\2026-11-29_0745

.PARAMETER SkipEncrypt
    只 dump 不加密。

.EXAMPLE
    powershell -NoProfile -File tools\regen_zhice_db.ps1 -DayDir C:\aios\backups\2026-11-29_0745
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$DayDir,
    [switch]$SkipEncrypt
)

$ErrorActionPreference = 'Continue'

if (-not (Test-Path -LiteralPath $DayDir)) { throw "DayDir 不存在: $DayDir" }
$DayDir = (Resolve-Path -LiteralPath $DayDir).Path
$LogFile = Join-Path $DayDir "backup.log"

function Log([string]$msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $msg
    Write-Host $line
    if (Test-Path -LiteralPath $DayDir) { Add-Content -Path $LogFile -Value $line -Encoding UTF8 }
}

Log "=== regen_zhice_db START dir=$DayDir ==="

$container = "zhice-db"
$user = "zhice"
$db = "zhice_os_v2"
$name = "zhice_db.sql.gz"
$dest = Join-Path $DayDir $name
$stamp = Get-Date -Format "yyyy-MM-dd_HHmmss"
$AesKeyFile = Join-Path $env:USERPROFILE ".backup_aes_key"

# ---------------------------------------------------------------- 1) dump
function Save-DockerStream([string]$ct, [string]$shCmd, [string]$out) {
    if (Test-Path -LiteralPath $out) { Remove-Item -LiteralPath $out -Force }
    $tmp = "/tmp/bk_regen_" + $stamp + "_" + [IO.Path]::GetFileName($out)
    $errF = Join-Path $env:TEMP "regen_bk_stderr.txt"

    $t0 = Get-Date
    $p = Start-Process -FilePath "docker" `
        -ArgumentList @("exec", $ct, "sh", "-c", ('"' + $shCmd + " > " + $tmp + ' 2> /tmp/bk_err.txt"')) `
        -NoNewWindow -PassThru -RedirectStandardError $errF
    if (-not $p.WaitForExit(1800000)) {
        Log "TIMEOUT dump >1800s, killing"
        try { $p.Kill() } catch {}
        try { & docker exec $ct rm -f $tmp 2>$null } catch {}
        return $false
    }
    Log ("dump done in {0}s" -f [int]((New-TimeSpan -Start $t0 -End (Get-Date)).TotalSeconds))

    $t1 = Get-Date
    $p2 = Start-Process -FilePath "docker" -ArgumentList @("cp", ($ct + ":" + $tmp), $out) -NoNewWindow -PassThru
    $cpOk = $p2.WaitForExit(900000)
    if (-not $cpOk) { Log "TIMEOUT docker cp >900s"; try { $p2.Kill() } catch {} }
    try { & docker exec $ct rm -f $tmp 2>$null } catch {}
    if (-not $cpOk) { Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue; return $false }
    if (-not (Test-Path -LiteralPath $out)) { return $false }
    if ((Get-Item -LiteralPath $out).Length -eq 0) {
        Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue
        return $false
    }
    Log ("cp done in {0}s" -f [int]((New-TimeSpan -Start $t1 -End (Get-Date)).TotalSeconds))
    return $true
}

# ---------------------------------------------------------------- 2) AES（复刻 Protect-File）
function Get-AesKey {
    if (Test-Path -LiteralPath $AesKeyFile) {
        return ,([Convert]::FromBase64String((Get-Content $AesKeyFile -Raw).Trim()))
    }
    throw "ABORT: AES key file missing at $AesKeyFile（不自动生成，否则会孤立所有历史 .enc）"
}

function Protect-File([string]$src, [string]$dst) {
    $key = Get-AesKey
    $aes = New-Object Security.Cryptography.AESCryptoServiceProvider
    $aes.KeySize = 256
    $aes.Key = $key
    $aes.Mode = [Security.Cryptography.CipherMode]::CBC
    $aes.Padding = [Security.Cryptography.PaddingMode]::PKCS7
    $aes.GenerateIV()

    $tmp = $dst + '.tmp'
    $CHUNK = 1048576

    $inS = $null; $outS = $null; $cs = $null; $enc = $null
    try {
        $inS = [IO.File]::OpenRead($src)
        $outS = [IO.File]::Create($tmp)
        $outS.Write($aes.IV, 0, 16)
        $enc = $aes.CreateEncryptor()
        $cs = New-Object Security.Cryptography.CryptoStream($outS, $enc, [Security.Cryptography.CryptoStreamMode]::Write)
        $buf = New-Object byte[] $CHUNK
        while (($n = $inS.Read($buf, 0, $CHUNK)) -gt 0) { $cs.Write($buf, 0, $n) }
        $cs.FlushFinalBlock()
    } finally {
        if ($cs) { $cs.Dispose() }
        if ($enc) { $enc.Dispose() }
        if ($outS) { $outS.Close() }
        if ($inS) { $inS.Close() }
    }

    $h = New-Object Security.Cryptography.HMACSHA256
    $h.Key = $key
    $fs = $null
    $mac = $null
    try {
        $fs = [IO.File]::OpenRead($tmp)
        $buf2 = New-Object byte[] $CHUNK
        while (($n = $fs.Read($buf2, 0, $CHUNK)) -gt 0) {
            [void]$h.TransformBlock($buf2, 0, $n, $buf2, 0)
        }
        [void]$h.TransformFinalBlock($buf2, 0, 0)
        $mac = $h.Hash
    } finally {
        if ($fs) { $fs.Close() }
        $h.Dispose()
    }

    $ap = $null
    try {
        $ap = [IO.File]::Open($tmp, [IO.FileMode]::Append)
        $ap.Write($mac, 0, 32)
    } finally {
        if ($ap) { $ap.Close() }
    }
    if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Force }
    Move-Item -LiteralPath $tmp -Destination $dst -Force
    $aes.Dispose()
}

# ---------------------------------------------------------------- 3) main
Log "dump start: $container pg_dump -U $user $db | gzip -c"
if (-not (Save-DockerStream $container "pg_dump -U $user $db | gzip -c" $dest)) {
    Log "FAIL $name"
    exit 1
}

$sz = (Get-Item -LiteralPath $dest).Length
if ($sz -lt 15360) {
    Remove-Item -LiteralPath $dest -Force -ErrorAction SilentlyContinue
    Log ("FAIL {0} dump too small: {1} bytes (min 15360)" -f $name, $sz)
    exit 1
}
Log ("OK   {0} ({1} MB)" -f $name, [Math]::Round($sz / 1MB, 1))

if (-not $SkipEncrypt) {
    $enc = $dest + ".enc"
    Log "encrypt -> $enc"
    try {
        Protect-File -src $dest -dst $enc
        if ((Test-Path -LiteralPath $enc) -and (Get-Item -LiteralPath $enc).Length -gt 0) {
            Log ("OK   ENC {0} ({1} MB)" -f [IO.Path]::GetFileName($enc), [Math]::Round((Get-Item -LiteralPath $enc).Length / 1MB, 1))
            Log "plaintext kept: $dest（与 backup_daily.ps1 一致：加密后不删明文）"
        } else {
            Log "FAIL ENC (empty result)"
        }
    } catch {
        Log ("FAIL ENC: " + $_.Exception.Message.Substring(0, [Math]::Min(160, $_.Exception.Message.Length)))
    }
}

Log "=== regen_zhice_db DONE ==="
Log "注意：本脚本只补本地文件，不更新 offsite_remote_receipt.txt，也不推异地。"
Log "      异地补传用 tools\offsite_catchup.ps1，或等 aios-offsite-catchup 的下一个 6 小时窗口。"
exit 0
