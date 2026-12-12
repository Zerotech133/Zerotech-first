# =====================================================================
# backup_daily.ps1 - AI workstation daily backup (hardened)
# 1 postgres dump + 4 archives, gzip verify, AES-256-CBC+HMAC-SHA256
# encryption of sensitive dumps, mirror to C:\backups_mirror, keep-4
# retention (OPS-1008, count-based; see section 5).
# OPS-0930d: added quant_data.tar.gz (quant knowledge state assets) and
# neo4j_kg.tar.gz (neo4j-kg graph volume). Raw vendor dirs stay excluded.
# OPS-1001: added quant_code.tar.gz (workspace code tree, whitelist).
# OPS-1001d F2: Get-AesKey guard - abort + alert if key file missing while
# historical .enc exist (never silently rotate, that would orphan all .enc).
# Deploy/run: scheduled task reads this source from registry key
# HKLM:\SOFTWARE\AIStation\BackupDeploy (part1+part2, utf8 base64) and
# dot-sources it via ScriptBlock - no on-disk execution needed.
# Manual restore of .enc: dot-source then Unprotect-File <src> <dst>
# AUTHORITY (v9 rule, K269): the registry key is the source of truth.
# This on-disk copy is a runtime mirror (rewritten daily by the task);
# git is the audit record. To change this script: edit disk -> push
# registry -> commit git. All three, every time - pushing registry
# without committing git caused the git drift found on 2026-10-08.
# VERSION: v13 2026-10-25
# v13 (2026-10-25 EXEC-R18, user-approved): appended section 6 "_vault automation" -
# tools\backup_bundles.ps1 -> tools\prepare_offsite.ps1 -> [switch, DEFAULT OFF]
# tools\offsite_push_vault.ps1. The upload switch stays OFF for unattended runs;
# failures are recorded as their own VAULT_FAILED_<stamp>.flag / OFFSITE_VAULT_FAILED
# flags and never change the tar/mirror/offsite exit codes above (existing flow
# untouched). Switches: -VaultUpload / -VaultDryRun / -SkipVaultAuto, or env
# BACKUP_VAULT_UPLOAD=1 / BACKUP_VAULT_DRYRUN=1.
# v12 (2026-10-25 P1-01, EXEC-R1): quant_data archive-count gate now uses the
# same +/-8 live-tree drift tolerance as quant_code (exact equality produced 5
# false BACKUP_FAILED alerts in the 7 days 10-19..10-25: "files=224 expect=225");
# a local failure no longer skips the offsite upload - a backup_diff_<stamp>.txt
# manifest travels with the set naming what to distrust; the BACKUP_FAILED flag
# now lists the failed items as failed_item= lines (existing consumers ignore
# unknown keys). On THIS machine the on-disk file is the source of truth (see
# DEVIATION NOTE below), so editing disk is the whole deploy step.
# v11 (machine swap): new machine has a single C: drive (no D:/E:), user is
# "t" (old: Administrator on E:). Changes:
#   - base dir auto-locate: C:\aios junction (new) instead of E:\ scan
#   - mirror root: C:\backups_mirror (root-isolated, outside project tree)
#   - dropped 4 items whose sources no longer exist on this machine:
#     quant_db (newquantsystem_v2-postgres-1), webui_data (dev-assistant),
#     quant_src (D: quant source tree), qd_db (quantdinger-db).
#     Kept core-5: zhice_db, jev_eval, quant_data, neo4j_kg, quant_code.
#   - EncryptTargets narrowed to zhice_db.sql.gz.
# DEVIATION NOTE (K269 v9 authority rule): new machine has no
# HKLM:\SOFTWARE\AIStation\BackupDeploy registry key and no git - this
# on-disk file is now the source of truth until registry push is rebuilt.
# v10 original preserved at C:\Temp\jev-eval_archive_20261030\backup_daily.ps1.v10.bak; swap recorded in
# .workbuddy/memory/MEMORY.md. AES key regenerated for this machine
# (old-machine .enc are not readable here and are not carried over).
# v10 (OPS-1009): quant_db "empty" incident root-caused - quant_system db is
# an unpopulated shell (all tables 0 rows, only lineage_edge 29 rows), so its
# full pg_dump gzips to ~25KB. The pipeline was never broken. Quality gate
# added: Backup-Db minimum dump size 15KB separates an anomalous empty dump
# (~20-byte gzip of empty stream) from a legit shell-schema dump; dump size
# now logged in the OK line for eyeball audit.
# =====================================================================

# 2026-10-25 EXEC-R18: _vault automation switches (see section 6 at the end).
# Upload defaults to OFF: an unattended 03:00 run must never push to the
# production offsite host unless a human explicitly turned it on.
[CmdletBinding()]
param(
    [switch]$VaultUpload,
    [switch]$VaultDryRun,
    [switch]$SkipVaultAuto
)

$ErrorActionPreference = "Continue"

# base dir: parent of script folder, or auto-located when run in-memory
if ($PSScriptRoot) { $BaseDir = Split-Path -Parent $PSScriptRoot }
else { $BaseDir = Split-Path -Parent (Split-Path -Parent 'C:\项目\老田的AI助手\jev-eval\backup_daily.ps1') }
$BackupRoot  = Join-Path $BaseDir "backups"
# v12 (2026-12-01): 本机镜像已关闭。C:\backups_mirror 与源备份同盘同机，
# 不提供任何容灾价值（见本文件 offsite 段注释：same-disk copy = false comfort）；
# 异地已有 m5 (/backup/datahub) 与 zeroq (10.205.0.118) 两份。
# 置空即跳过镜像拷贝、镜像侧保留与 diff 回写；需要恢复时把路径填回即可。
$MirrorRoot  = $null
$KeepCount   = 7   # 2026-11-29 老田决定：4 -> 7。原因见 tools/datawarehouse/gap_register.json retention_policy，
                   # 4 天窗口只要 VPN 断一次拖过窗口，本地源会被 PRUNE 永久删除（11-25/26 实证）
$AesKeyFile  = Join-Path $env:USERPROFILE ".backup_aes_key"
# v11: only zhice_db dump remains sensitive (qd/quant/webui sources dropped)
$EncryptTargets = @("zhice_db.sql.gz")
# OPS-1007: dify stack decommissioned (containers removed) - drop dify_db
# from encryption targets along with the 3 dify backup items below.

$stamp   = Get-Date -Format "yyyy-MM-dd_HHmm"
$DayDir  = Join-Path $BackupRoot $stamp
$LogFile = Join-Path $DayDir "backup.log"
$script:Failed = 0
# P1-01: keep the human-readable failure list, not just the count - the alert
# and the offsite diff manifest must be able to say WHICH item failed.
$script:Failures = New-Object System.Collections.ArrayList

function Log([string]$msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $msg
    Write-Output $line
    # 2026-10-16 审计修复：ASCII 把中文日志写成 ??（高位丢字）；每日新文件无混编码风险
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
}
function LogOk([string]$what)   { Log ("OK   " + $what) }
function LogFail([string]$what) { $script:Failed++; [void]$script:Failures.Add($what); Log ("FAIL " + $what) }

# ---------------- archive-count judgement (2026-10-25 P1-01) ----------------
# The workspace is a LIVE tree: sessions keep writing files while tar walks it,
# so the archived entry count can legitimately differ from the filesystem count
# taken moments earlier. A small delta is live-tree drift, not data loss; the
# thing this gate must catch is bsdtar silently skipping whole ACL-denied
# directories (dozens to thousands of files at once).
# quant_data and quant_code MUST use the same tolerance - for 7 days the
# inconsistent pair (data exact / code +/-8) raised 5 false alerts and each one
# also suppressed the offsite upload of an otherwise complete backup set.
$LiveTreeDrift = 8
# 2026-12-02 (D10): 见 Test-ArchiveCount 头注释。活树抖动上限。
$ArchiveDriftCap = 50

function Test-ArchiveCount([string]$label, [int]$got, [int]$expect, [int]$drift) {
    $delta = $got - $expect
    if (($got -gt 0) -and ([math]::Abs($delta) -le $drift)) {
        $note = if ($delta -eq 0) { "" } else { " (live-tree drift " + $delta + ")" }
        LogOk ($label + " files=" + $got + $note)
        return $true
    }
    # 2026-12-02 (D10): 单档 8 在活树下会误报。2026-12-02 07:45 quant_code
    # 实测 delta=12（29635 文件里 0.04%），报 FAIL 并阻断本代，但它既不是
    # bsdtar 跳整目录（那是几十到几千），也不是数据损坏——纯粹是「算 expect」
    # 与「tar 走目录」之间有人在写文件。
    # 改两档：drift 以内照旧 OK；drift 与 cap 之间 OK 但显式记超容差读数
    # （日志可 grep "above tol" 复核）；超过 cap 仍 FAIL。cap 取 50 是活树实测
    # 抖动量级（12）与 bsdtar 故障量级（>=上百）之间的分界，不是拍脑袋放宽。
    # cap 不能一个常数用到底：小目录（expect 个位数）容差必须更小，
    # 空目录（expect=0）任何产出都要拦 —— 那是"本该没有"变成"有了"。
    # 动态 cap = min(50, max(10, expect*1%))：29k 文件给 50，100 文件给 10，
    # 5 文件给 10 但 delta 已远超比例，空目录直接落到 FAIL。
    if ($expect -le 0) {
        LogFail ($label + " files=" + $got + " expect=0（源目录为空却有产出）")
        return $false
    }
    $cap = [math]::Min($ArchiveDriftCap, [math]::Max(10, [int]($expect * 0.01)))
    if (($got -gt 0) -and ([math]::Abs($delta) -le $cap)) {
        Log ("OK   " + $label + " files=" + $got + " (live-tree drift " + $delta + " above tol " + $drift + ", within cap " + $cap + ")")
        return $true
    }
    LogFail ($label + " files=" + $got + " expect=" + $expect + " delta=" + $delta)
    return $false
}

# P1-01: local failures must not cancel the offsite upload of the archives that
# ARE complete. Write the failure list next to the set so it travels with the
# copy and a reviewer knows exactly what to distrust (and can restore the rest).
function Write-OffsiteDiffManifest([string]$dir, [string]$stamp) {
    $diffFile = Join-Path $dir ("backup_diff_" + $stamp + ".txt")
    $lines = @(
        "type=ai_workstation_backup_diff",
        ("stamp=" + $stamp),
        ("local_failed=" + $script:Failed),
        ("generated_at=" + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
    )
    foreach ($f in $script:Failures) { $lines += ("failed_item=" + $f) }
    Set-Content -LiteralPath $diffFile -Value $lines -Encoding UTF8
    return $diffFile
}

# ---------------- _vault bundle automation (2026-10-25 EXEC-R18) ----------------
# User-approved: hook the orphaned _vault pipeline into the existing BackupDaily
# task (no new task, no task change - editing this on-disk script is the deploy).
# Order: backup_bundles.ps1 -> <workspace>\_vault\<yyyy-MM-dd>\
#        prepare_offsite.ps1 -> <workspace>\_offsite\<date>-offsite.txt etc.
#        [explicit switch, DEFAULT OFF] offsite_push_vault.ps1 -> 10.205.0.118
# Failure semantics: this section only writes its own VAULT_FAILED /
# OFFSITE_VAULT_FAILED flags; it never changes $script:Failed, BACKUP_FAILED or
# the tar/mirror/offsite exit codes computed above.
$script:VaultLastRc = -1
$script:VaultAutoFailed = 0
$script:VaultAutoStages = @()

function Invoke-VaultStep([string]$Label, [string]$ScriptPath, [string[]]$ExtraArgs = @()) {
    if (-not (Test-Path -LiteralPath $ScriptPath)) {
        Log ("VAULT FAIL " + $Label + " missing script: " + $ScriptPath)
        $script:VaultLastRc = 127
        return
    }
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $ScriptPath) + $ExtraArgs
    Log ("VAULT start " + $Label + " " + $ScriptPath + " " + ($ExtraArgs -join " "))
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $out = & powershell.exe @argList 2>&1
        $rc = [int]$LASTEXITCODE
    } catch {
        $rc = 99
        $out = @("VAULT exception: " + $_.Exception.Message)
    }
    $sw.Stop()
    foreach ($line in @($out | Select-Object -Last 6)) {
        Log ("VAULT " + $Label + " | " + ([string]$line).Trim())
    }
    Log ("VAULT end " + $Label + " rc=" + $rc + " elapsed=" + [math]::Round($sw.Elapsed.TotalSeconds, 1) + "s")
    $script:VaultLastRc = $rc
}

function Invoke-VaultAuto([string]$RepoPhysical, [string]$AlertDir, [string]$Stamp, [bool]$Upload, [bool]$DryRun) {
    $script:VaultAutoFailed = 0
    $script:VaultAutoStages = @()
    $workspace  = Split-Path -Parent $RepoPhysical
    $vaultRoot  = Join-Path $workspace "_vault"
    $offsiteDir = Join-Path $workspace "_offsite"
    $vaultDate  = Get-Date -Format "yyyy-MM-dd"
    $vaultDay   = Join-Path $vaultRoot $vaultDate
    $toolsDir   = Join-Path $RepoPhysical "tools"
    $bundleScript = Join-Path $toolsDir "backup_bundles.ps1"
    $prepScript   = Join-Path $toolsDir "prepare_offsite.ps1"
    $pushScript   = Join-Path $toolsDir "offsite_push_vault.ps1"

    Log ("VAULT auto: workspace=" + $workspace + " date=" + $vaultDate + " upload=" + $Upload + " dryrun=" + $DryRun)
    if ($DryRun) {
        Log ("VAULT DRYRUN would run: powershell -NoProfile -ExecutionPolicy Bypass -File " + $bundleScript)
        Log ("VAULT DRYRUN would run: powershell -NoProfile -ExecutionPolicy Bypass -File " + $prepScript + " -Date " + $vaultDate)
        if ($Upload) {
            Log ("VAULT DRYRUN would run: powershell -NoProfile -ExecutionPolicy Bypass -File " + $pushScript + " -Date " + $vaultDate)
        } else {
            Log "VAULT DRYRUN upload switch is OFF (default): nothing would be pushed to 10.205.0.118"
        }
        Log ("VAULT DRYRUN expected day dir: " + $vaultDay + " (exists=" + (Test-Path -LiteralPath $vaultDay) + ")")
        Log ("VAULT DRYRUN expected controls: " + $offsiteDir + "\" + $vaultDate + "-offsite.txt")
        return
    }

    # 1) bundle set (real production step)
    Invoke-VaultStep "bundles" $bundleScript
    if ($script:VaultLastRc -ne 0) {
        $script:VaultAutoFailed++
        $script:VaultAutoStages += ("bundles(rc=" + $script:VaultLastRc + ")")
        Log "VAULT bundles failed; skipping prepare_offsite + upload (fail-closed; tar/offsite results above are untouched)"
    } else {
        # 2) offsite control files. No -Copy on purpose: upload directly from the
        # vault set and avoid duplicating ~690 MiB under _offsite every night.
        Invoke-VaultStep "prepare_offsite" $prepScript @("-Date", $vaultDate)
        if ($script:VaultLastRc -ne 0) {
            $script:VaultAutoFailed++
            $script:VaultAutoStages += ("prepare_offsite(rc=" + $script:VaultLastRc + ")")
        }
        # 3) optional upload - explicit switch or env, DEFAULT OFF
        if ($Upload) {
            Invoke-VaultStep "push_vault" $pushScript @("-Date", $vaultDate)
            if ($script:VaultLastRc -ne 0) {
                $script:VaultAutoFailed++
                $script:VaultAutoStages += ("push_vault(rc=" + $script:VaultLastRc + ")")
            }
        } else {
            Log "VAULT upload skipped (switch OFF; use -VaultUpload or BACKUP_VAULT_UPLOAD=1 to enable)"
        }
    }

    if ($script:VaultAutoFailed -gt 0) {
        $stageText = ($script:VaultAutoStages -join ",")
        $isPush = $stageText -match "push_vault"
        try {
            if (-not (Test-Path -LiteralPath $AlertDir)) { New-Item -ItemType Directory -Path $AlertDir -Force | Out-Null }
            $flagName = $(if ($isPush) { "OFFSITE_VAULT_FAILED_" } else { "VAULT_FAILED_" }) + $Stamp + ".flag"
            $flag = Join-Path $AlertDir $flagName
            $flagType = $(if ($isPush) { "ai_workstation_offsite_vault_failed" } else { "ai_workstation_vault_failed" })
            @(
                ("type=" + $flagType),
                ("stamp=" + $Stamp),
                ("stages=" + $stageText),
                ("vault_day=" + $vaultDay),
                ("backup_log=" + $LogFile)
            ) | Set-Content -LiteralPath $flag -Encoding UTF8
            Log ("VAULT alert flag written " + $flag)
        } catch { Log ("VAULT alert flag error: " + $_.Exception.Message) }
    } else {
        $upNote = " (upload off)"
        if ($Upload) { $upNote = " (upload on, rc=0)" }
        Log ("VAULT summary: OK bundles+prepare_offsite" + $upNote)
    }
}

New-Item -ItemType Directory -Path $DayDir -Force | Out-Null
Log ("Backup dir: " + $DayDir)

# ---------------- crypto helpers ----------------
function Get-AesKey {
    if (Test-Path $AesKeyFile) {
        return ,([Convert]::FromBase64String((Get-Content $AesKeyFile -Raw).Trim()))
    }
    # OPS-1001d F2: key missing while historical .enc exist -> ABORT + alert.
    # A silently generated fresh key would orphan every prior .enc backup.
    # 2026-12-01: 镜像已停用，历史 .enc 现在只在备份源目录里，因此改为扫 BackupRoot（含镜像，若启用）
    $encAny = $null
    foreach ($encRoot in @($BackupRoot) + @($MirrorRoot | Where-Object { $_ })) {
        if (-not (Test-Path -LiteralPath $encRoot)) { continue }
        $encAny = Get-ChildItem -LiteralPath $encRoot -Recurse -Filter "*.enc" -File -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($encAny) { break }
    }
    if ($encAny) {
        $aDir = Join-Path $BaseDir "jev-eval\alerts"
        if (-not (Test-Path $aDir)) { New-Item -ItemType Directory -Path $aDir -Force | Out-Null }
        $fMsg = "FATAL: AES key file missing but .enc archives exist. Do NOT let backup run with a new key - restore key from offline paper copy first. keyfile=" + $AesKeyFile + " sample_enc=" + $encAny.FullName
        Set-Content -LiteralPath (Join-Path $aDir ("BACKUP_KEY_LOST_" + $stamp + ".flag")) -Value $fMsg -Encoding UTF8
        throw "ABORT Get-AesKey: key file missing while .enc exist (flag raised)"
    }
    $k = New-Object byte[] 32
    $rng = [Security.Cryptography.RNGCryptoServiceProvider]::Create()
    $rng.GetBytes($k)
    [IO.File]::WriteAllText($AesKeyFile, [Convert]::ToBase64String($k))
    return ,$k
}

function Protect-File([string]$src, [string]$dst) {
    # 2026-11-18 fix: 原实现用 [IO.File]::ReadAllBytes，超过 2 GB 必抛
    # "该文件太长。此操作当前仅限于支持大小小于 2 GB 的文件。"
    # 导致 zhice_db.sql.gz（已涨到 2.67 GB）加密失败、明文留在备份目录并推到异地。
    # 改为流式：CryptoStream 分块加密 + IncrementalHash 分块算 HMAC。
    # 输出格式与旧版完全一致：IV(16) + ciphertext(PKCS7) + HMAC-SHA256(32)
    # 因此 Unprotect-File 无需改动。
    $key = Get-AesKey
    $aes = New-Object Security.Cryptography.AESCryptoServiceProvider
    $aes.KeySize = 256
    $aes.Key = $key
    $aes.Mode = [Security.Cryptography.CipherMode]::CBC
    $aes.Padding = [Security.Cryptography.PaddingMode]::PKCS7
    $aes.GenerateIV()

    $tmp = $dst + '.tmp'
    $CHUNK = 1048576   # 1 MB

    # --- 1) 流式加密：先写 IV，再 CryptoStream 分块 ---
    $inS = $null; $outS = $null; $cs = $null; $enc = $null
    try {
        $inS  = [IO.File]::OpenRead($src)
        $outS = [IO.File]::Create($tmp)
        $outS.Write($aes.IV, 0, 16)
        $enc = $aes.CreateEncryptor()
        $cs  = New-Object Security.Cryptography.CryptoStream($outS, $enc, [Security.Cryptography.CryptoStreamMode]::Write)
        $buf = New-Object byte[] $CHUNK
        while (($n = $inS.Read($buf, 0, $CHUNK)) -gt 0) { $cs.Write($buf, 0, $n) }
        $cs.FlushFinalBlock()
    } finally {
        if ($cs)   { $cs.Dispose() }
        if ($enc)  { $enc.Dispose() }
        if ($outS) { $outS.Close() }
        if ($inS)  { $inS.Close() }
    }

    # --- 2) 流式 HMAC：覆盖 IV + ciphertext ---
    $h = New-Object Security.Cryptography.HMACSHA256
    $h.Key = $key
    $fs = $null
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

    # --- 3) 追加 HMAC 并改名 ---
    $ap = $null
    try {
        $ap = [IO.File]::Open($tmp, [IO.FileMode]::Append)
        $ap.Write($mac, 0, 32)
    } finally {
        if ($ap) { $ap.Close() }
    }
    Move-Item -LiteralPath $tmp -Destination $dst -Force
    $aes.Dispose()
}

function Unprotect-File([string]$src, [string]$dst) {
    # 2026-11-18 fix: 原实现用 ReadAllBytes，>2 GB 的 .enc 无法解密（与 Protect-File 同源问题）。
    # 改为三段流式：先扫 HMAC 校验，再定位 IV，最后 CryptoStream 解密。
    $key = Get-AesKey
    $CHUNK = 1048576
    $len = (Get-Item -LiteralPath $src).Length
    if ($len -lt 49) { throw "file too short: $src" }
    $macOff = $len - 32

    # --- 1) 流式 HMAC 校验（覆盖 IV + ciphertext，不含末尾 32 字节 MAC）---
    $h = New-Object Security.Cryptography.HMACSHA256
    $h.Key = $key
    $fs = $null
    try {
        $fs = [IO.File]::OpenRead($src)
        $buf = New-Object byte[] $CHUNK
        $remain = [long]$macOff
        while ($remain -gt 0) {
            $want = [int][Math]::Min([long]$CHUNK, $remain)
            $n = $fs.Read($buf, 0, $want)
            if ($n -le 0) { throw "unexpected EOF while hashing: $src" }
            [void]$h.TransformBlock($buf, 0, $n, $buf, 0)
            $remain -= $n
        }
        [void]$h.TransformFinalBlock($buf, 0, 0)
        $macCalc = $h.Hash
    } finally {
        if ($fs) { $fs.Close() }
        $h.Dispose()
    }

    # --- 2) 读文件末尾 32 字节比对 ---
    $tail = New-Object byte[] 32
    $fs = $null
    try {
        $fs = [IO.File]::OpenRead($src)
        [void]$fs.Seek($macOff, [IO.SeekOrigin]::Begin)
        $got = 0
        while ($got -lt 32) {
            $n = $fs.Read($tail, $got, 32 - $got)
            if ($n -le 0) { throw "unexpected EOF while reading MAC: $src" }
            $got += $n
        }
    } finally {
        if ($fs) { $fs.Close() }
    }
    for ($i = 0; $i -lt 32; $i++) {
        if ($macCalc[$i] -ne $tail[$i]) { throw "HMAC mismatch: $src" }
    }

    # --- 3) 读 IV ---
    $iv = New-Object byte[] 16
    $fs = $null
    try {
        $fs = [IO.File]::OpenRead($src)
        [void]$fs.Read($iv, 0, 16)
    } finally {
        if ($fs) { $fs.Close() }
    }

    # --- 4) 流式解密：跳过 IV，读到 macOff 为止 ---
    $aes = New-Object Security.Cryptography.AESCryptoServiceProvider
    $aes.KeySize = 256
    $aes.Key = $key
    $aes.Mode = [Security.Cryptography.CipherMode]::CBC
    $aes.Padding = [Security.Cryptography.PaddingMode]::PKCS7
    $aes.IV = $iv

    $inS = $null; $outS = $null; $cs = $null; $dec = $null
    try {
        $inS  = [IO.File]::OpenRead($src)
        [void]$inS.Seek(16, [IO.SeekOrigin]::Begin)
        $outS = [IO.File]::Create($dst)
        $dec  = $aes.CreateDecryptor()
        $cs   = New-Object Security.Cryptography.CryptoStream($outS, $dec, [Security.Cryptography.CryptoStreamMode]::Write)
        $buf = New-Object byte[] $CHUNK
        $remain = [long]($macOff - 16)
        while ($remain -gt 0) {
            $want = [int][Math]::Min([long]$CHUNK, $remain)
            $n = $inS.Read($buf, 0, $want)
            if ($n -le 0) { throw "unexpected EOF while decrypting: $src" }
            $cs.Write($buf, 0, $n)
            $remain -= $n
        }
        $cs.FlushFinalBlock()
    } finally {
        if ($cs)   { $cs.Dispose() }
        if ($dec)  { $dec.Dispose() }
        if ($outS) { $outS.Close() }
        if ($inS)  { $inS.Close() }
        $aes.Dispose()
    }
}
# ---------------- integrity ----------------
function Test-Gzip([string]$path) {
    $fs = $null; $gz = $null
    try {
        # OPS-1011: 0-byte file passes empty GZipStream read -> false OK. Reject first.
        if ((Get-Item -LiteralPath $path -ErrorAction Stop).Length -eq 0) { return $false }
        $fs = [IO.File]::OpenRead($path)
        $gz = New-Object IO.Compression.GZipStream($fs, [IO.Compression.CompressionMode]::Decompress)
        $buf = New-Object byte[] 65536
        while ($gz.Read($buf, 0, 65536) -gt 0) { }
        return $true
    } catch {
        return $false
    } finally {
        if ($gz) { $gz.Dispose() }
        if ($fs) { $fs.Dispose() }
    }
}

# ---------------- docker stream -> file (binary safe) ----------------
function Save-DockerStream([string]$container, [string]$shCmd, [string]$dest) {
    # OPS-1010 root fix (v8): land dump INSIDE container, docker cp out.
    # Old host-side stream wedged dead when docker.exe hung (OPS-1008 0037).
    # playbook #3: docker exec exitcode unreliable - gate on dest file only.
    if (Test-Path $dest) { Remove-Item $dest -Force }
    $errF = Join-Path $env:TEMP "bk_stderr.txt"
    $tmpCont = "/tmp/bk_" + $stamp + "_" + [IO.Path]::GetFileName($dest)
    $p = Start-Process -FilePath "docker" -ArgumentList @("exec", $container, "sh", "-c", ('"' + $shCmd + " > " + $tmpCont + '"')) -RedirectStandardError $errF -WindowStyle Hidden -PassThru
    # 2026-11-29 AI1：zhice_os_v2 已涨到 32 GB（aw_decision 11 GB + v2_bar_minute 7.7 GB），
    # dump+gzip 实测 902 秒，正好撞 900 秒线（昨天 711 秒成功，今天慢 27% 就失败）。
    # 900000 -> 1800000（15 -> 30 分钟），留足余量。
    if (-not $p.WaitForExit(1800000)) {
        try { $p.Kill() } catch {}
        try { & docker exec $container rm -f $tmpCont 2>$null } catch {}
        return $false
    }
    $p2 = Start-Process -FilePath "docker" -ArgumentList @("cp", ($container + ":" + $tmpCont), $dest) -RedirectStandardError $errF -WindowStyle Hidden -PassThru
    # 2026-11-29 AI1：dump 出来后还要 docker cp 到宿主机（约 3 GB），600 秒偏紧。
    $cpOk = $p2.WaitForExit(900000)
    if (-not $cpOk) { try { $p2.Kill() } catch {} }
    try { & docker exec $container rm -f $tmpCont 2>$null } catch {}
    # OPS-1011: never leave a dest behind on failure (0-byte residue trap, OPS-1008 0048).
    if (-not $cpOk) { Remove-Item $dest -Force -ErrorAction SilentlyContinue; return $false }
    if (-not (Test-Path $dest)) { return $false }
    if ((Get-Item $dest).Length -eq 0) { Remove-Item $dest -Force -ErrorAction SilentlyContinue; return $false }
    return $true
}

function Backup-Db([string]$container, [string]$user, [string]$db, [string]$name) {
    $dest = Join-Path $DayDir $name
    if (Save-DockerStream $container "pg_dump -U $user $db | gzip -c" $dest) {
        # OPS-1009 (v10): minimum-size quality gate. An anomalous dump (auth
        # failure, wrong db, dead pipe) yields a ~20-byte gzip of an empty
        # stream and would pass the >0 gate in Save-DockerStream. A shell
        # schema dump (unpopulated db) is ~25KB gzipped. 15KB separates them.
        $sz = (Get-Item -LiteralPath $dest).Length
        if ($sz -lt 15360) {
            Remove-Item $dest -Force -ErrorAction SilentlyContinue
            LogFail ($name + " dump too small: " + $sz + " bytes (min 15360)")
        } else {
            LogOk ($name + " (" + [math]::Round($sz/1KB) + "KB)")
        }
    }
    else { LogFail $name }
}

function Backup-TarDir([string]$container, [string]$dir, [string]$name) {
    $dest = Join-Path $DayDir $name
    if (Save-DockerStream $container "tar czf - -C $dir ." $dest) { LogOk $name }
    else { LogFail $name }
}

# ---------------- 1. dumps and archives ----------------
# v11 machine swap: quant_db / webui_data / quant_src / qd_db dropped -
# their containers and the D: source tree do not exist on this machine.
# Last good old-machine copies remain in pre-swap backup sets.
Backup-Db "zhice-db" "zhice" "zhice_os_v2" "zhice_db.sql.gz"

$jev = Join-Path $DayDir "jev_eval.tar.gz"
& tar.exe czf $jev -C $BaseDir "jev-eval"
if ($LASTEXITCODE -ne 0) {
    $tmpJ = Join-Path $env:TEMP "jevsrc_$stamp"
    & robocopy.exe (Join-Path $BaseDir "jev-eval") $tmpJ /E /B /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
& tar.exe czf $jev -C $env:TEMP "jevsrc_$stamp"
if (Test-Path $tmpJ) { Remove-Item $tmpJ -Recurse -Force -ErrorAction SilentlyContinue }
}
if ($LASTEXITCODE -eq 0 -and (Test-Path $jev) -and ((Get-Item $jev).Length -gt 20000)) { LogOk "jev_eval.tar.gz" } else { LogFail "jev_eval.tar.gz" }

# ---------------- 1b. quant knowledge state assets (OPS-0930d) ----------------
# state assets only; raw vendor dirs (ashare/tdx/tushare/us ~10.7GB) are
# rebuildable via API pulls and excluded from the daily set.
$QDataDir    = Join-Path $BaseDir 'quant_backtest\data'
$QSubdirs = @('semantica','k266_docs','archive','graph_check','distill','nlmulti','nlquery','features','neo4j','crypto')
# 2026-12-12 t60: the four financial-statement tables below are MOVED OUT of the raw-vendor
# exclusion list into the daily set. The note above (L557-558) 'rebuildable via API pulls'
# does NOT hold for them: they are keyed by (ts_code,end_date,report_type,update_flag), the
# upstream returns several versions per key, and re-pull + merge folds them again - the older
# version can never be recovered (2026-12-12 t21 incident: -39,020 rows, unrecoverable).
# Measured: 1.31 GB / 22,393 files.
$QFinSubdirs = @('tushare\income','tushare\balancesheet','tushare\cashflow','tushare\fina_indicator')
$QNames   = @()
foreach ($sd in (@($QSubdirs) + @($QFinSubdirs))) { if (Test-Path (Join-Path $QDataDir $sd)) { $QNames += $sd } }
$QFiles = @()
if (Test-Path $QDataDir) {
    # skip transient sqlite shm; keep db + wal (crash-consistent pair)
    $QFiles = @(Get-ChildItem $QDataDir -File | Where-Object { $_.Name -notmatch '-shm$' })
    $QNames += $QFiles.Name
}
# expected file count: bsdtar silently skips unreadable files (ACL trap),
# so audit archived file entries against a fresh filesystem count.
$QExpect = $QFiles.Count
foreach ($sd in ((@($QSubdirs) + @($QFinSubdirs)) | Where-Object { Test-Path (Join-Path $QDataDir $sd) })) {
    $QExpect += @(Get-ChildItem (Join-Path $QDataDir $sd) -Recurse -File).Count
}
$qdata = Join-Path $DayDir 'quant_data.tar.gz'
# no -C switch: under the SYSTEM scheduled task tar argv parsing misbinds it
Push-Location $QDataDir; & tar.exe czf $qdata @QNames; Pop-Location
$QGot = 0
& tar.exe tzf $qdata | ForEach-Object { if (-not $_.EndsWith('/')) { $QGot++ } }
# 2026-10-25 P1-01: quant_data is a live tree too (sqlite db + wal are written
# during the tar), so exact equality is the wrong gate - it produced
# "files=224 expect=225" FAILs on 5 of 7 days and each FAIL also suppressed the
# offsite upload. Use the same live-tree drift rule as quant_code; got=0 or a
# large delta still fails.
Test-ArchiveCount "quant_data.tar.gz" $QGot $QExpect $LiveTreeDrift | Out-Null

# ---------------- 1c. neo4j graph volume (OPS-0930d) ----------------
# volume neo4j-kg-data (~3.1G). exec tar while running = file-level snapshot
# akin to power loss; neo4j recovers from tx logs on restore. Nightly window
# is write-idle (kg chain 06:20). docker stream exitcode unreliable
# (playbook #3) - quality gate is the Test-Gzip full decompress below.
$nk = Join-Path $DayDir 'neo4j_kg.tar.gz'
if (Save-DockerStream 'neo4j-kg' 'tar czf - -C /data .' $nk) { LogOk 'neo4j_kg.tar.gz' }
else { LogFail 'neo4j_kg.tar.gz' }

# ---------------- 1e. workspace code tree (OPS-1001) ----------------
# source + launchers of the whole workspace: quant_backtest (minus its
# data dir, covered by quant_data.tar.gz), news_collector, portal, ops,
# pylibs, quantdinger, prototypes, gzh, knowledge_docs, video, jev-eval,
# CJK docs dir and root-level files. Whitelisted out: backups (self),
# dify installs (dify_* archives cover the data), tools (ffmpeg
# redownloadable). tar --exclude path mirrors the expect-count split.
$kg = [string][char]0x77E5+[char]0x8BC6+[char]0x56FE+[char]0x8C31
$CDirs = @('quant_backtest','news_collector','portal','ops','pylibs','quantdinger','prototypes','gzh','knowledge_docs','video','jev-eval',$kg)
$CNames = @(Get-ChildItem $BaseDir -File).Name
$CExpect = @(Get-ChildItem $BaseDir -File).Count
foreach ($d in $CDirs) {
    $dp = Join-Path $BaseDir $d
    if (-not (Test-Path $dp)) { continue }
    $CNames += $d
    if ($d -ceq 'quant_backtest') {
        $CExpect += @(Get-ChildItem $dp -File).Count
        foreach ($cd in @(Get-ChildItem $dp -Directory | Where-Object { $_.Name -cne 'data' })) { $CExpect += @(Get-ChildItem $cd.FullName -Recurse -File).Count }
    } else {
        $CExpect += @(Get-ChildItem $dp -Recurse -File).Count
    }
}
$CodeArc = Join-Path $DayDir 'quant_code.tar.gz'
Push-Location $BaseDir; & tar.exe czf $CodeArc --exclude 'quant_backtest/data' @CNames; Pop-Location
$CGot = 0
& tar.exe tzf $CodeArc | ForEach-Object { if (-not $_.EndsWith('/')) { $CGot++ } }
# 2026-10-23：代码树是**活树**——多个会话在算 $CExpect 与 tar 之间仍在写文件，
# 差 1~2 个是必然的。原来要求精确相等，于是 2026-10-23 那次因
# "files=28196 expect=28195" 判 FAIL、写 BACKUP_FAILED 告警旗，
# 让真正的备份上云风险被一条假警淹掉（备份本身是成功的）。
# 判据改为：允许 $CCodeDrift 以内的漂移（活树正常抖动），
# 但丢失超过该值仍判 FAIL —— bsdtar 因 ACL 静默跳过文件时会一下子少很多，
# 那才是这个检查真正要抓的东西。
# 2026-10-25 P1-01: judgement extracted to Test-ArchiveCount so quant_data and
# quant_code provably share one rule ($LiveTreeDrift, defined at the top).
$CCodeDrift = $LiveTreeDrift
Test-ArchiveCount "quant_code.tar.gz" $CGot $CExpect $CCodeDrift | Out-Null


# ---------------- 1e-2. projects tier (2026-11-17 P0 backup-gap fix) ----------------
# Why: deliverables / t-engine / intel-kg had NO git remote AND were outside every
# existing tar/bundle set (devops t5 measured 21,616 MB uncovered by both mechanisms).
# This block wires them into the tar layer.
# Excluded: intel-kg/work/offline_kit (9.7 GB re-downloadable offline kit).
# Daily delta: deliverables 9,946 MB + intel-kg 1,674 MB + t-engine 301 MB ~= 11.6 GB.
# 2026-11-17: bsdtar 换成 Python tarfile。理由：deliverables 顶层 3,246+ 项，
# 作为命令行参数超过 Windows 32,767 上限（"filename or extension is too long"），
# 且大目录直接 0xC0000005 崩溃。tarfile 无长度限制，中文路径 UTF-8 安全。
$ProjTarPy = 'C:\aios\jev-eval\tar_projects.py'
$ProjPy    = 'C:\Program Files\Python311\python.exe'
$ProjRoot  = 'C:\项目'
$ProjSets = @(
    @{ Name = 'deliverables'; Exclude = @() },
    @{ Name = 'intel-kg';     Exclude = @('work/offline_kit') },
    # 2026-11-25 止血：t-engine/data 下 bars.db 是 14.46 GB 的活跃库，
    # 同目录还躺着 5 个 bars.db.bak*（合计 15.4 GB，其中 bak_import_20261125_0656
    # 是当天 tushare 导入前的回滚点 14.46 GB）。原 Exclude=@() 会把它们全打进包：
    # 11-24 解压后 15.38 GB，含 bak_import 后下次会变 ~30 GB。
    # 排除只针对备份副本与 WAL/SHM，**bars.db 本体仍在包内**（那是当前状态）。
    # 前缀匹配语义见 tar_projects.py L64：name.startswith(p)。
    @{ Name = 't-engine';     Exclude = @('data/bars.db.bak','data/bars.db-wal','data/bars.db-shm') },
    # 2026-11-18: knowledge base core-3. Only DB / KG / corpus.
    # Excluded: _attic_* (archived redundancy), raw zips, vectors, derived layers.
    # Source 1,789 MB -> compressed ~1 GB/day.
    @{ Name = '知识库'; Exclude = @(); Include = @('00_数据仓','95_KG','20_清洗') }
)
foreach ($pj in $ProjSets) {
    $pname = 'projects_' + $pj.Name + '.tar.gz'
    $psrc  = Join-Path $ProjRoot $pj.Name
    if (-not (Test-Path $psrc)) { LogFail ($pname + ' missing-src'); continue }
    $parc = Join-Path $DayDir $pname
    # 2026-11-18 fix: 空数组 -join ',' 得到空串，PowerShell 会吃掉该参数导致后续错位。
    # 必须用 '-' 占位（tar_projects.py 已支持识别 '-' 为空）。
    # 同时补传 incArg（白名单模式），否则 tar_projects.py 走 else 全量分支 —— 这是
    # 2026-11-18 知识库打进 5,947 MB 而预期 754 MB 的根因。
    $exArg = '-'; if ($pj.Exclude -and $pj.Exclude.Count -gt 0) { $exArg = ($pj.Exclude -join ',') }
    $incArg = '-'; if ($pj.Include -and $pj.Include.Count -gt 0) { $incArg = ($pj.Include -join ',') }
    if ((Test-Path $ProjPy) -and (Test-Path $ProjTarPy)) {
        # 2026-11-26 FIX: `& py ... 1>> A 2>> B` 在无控制台(wscript 隐藏)下丢输出且不设
        # $LASTEXITCODE（实测为空），导致四个 projects_* 包每天被误判 FAIL（文件其实完好）。
        # 改成 Start-Process -Wait：实测能拿到真实退出码且输出正确落盘。
        $tarProc = Start-Process -FilePath $ProjPy -ArgumentList @($ProjTarPy, $psrc, $parc, $exArg, $incArg) -NoNewWindow -Wait -PassThru -RedirectStandardOutput 'C:\Temp\projects_tar_out.log' -RedirectStandardError 'C:\Temp\projects_tar_err.log'
        $prc = $tarProc.ExitCode
    } else {
        LogFail ($pname + ' helper-missing'); continue
    }
    if ($prc -eq 0 -and (Test-Path $parc) -and ((Get-Item $parc).Length -gt 1024)) {
        LogOk ($pname + ' ' + [math]::Round((Get-Item $parc).Length/1MB,1) + 'MB')
    } else {
        LogFail $pname
    }
}

# ---------------- 1f. knowledge corpus derived layers (2026-10-30 Phase6) ----------------
# 只备份派生层 + 原始包 sha256 清单（不备份 2.7GB 原始 ZIP）；脚本内含保留 3 套与失败 flag。
$kbPy = 'C:\Program Files\Python311\python.exe'
$kbScript = 'C:\aios\jev-eval\backup_kb_corpus.py'
if ((Test-Path $kbPy) -and (Test-Path $kbScript)) {
    # 2026-11-26 FIX: 同 projects，重定向改用 Start-Process -Wait（原日志停在 11-14）
    $kbProc = Start-Process -FilePath $kbPy -ArgumentList @($kbScript) -NoNewWindow -Wait -PassThru -RedirectStandardOutput 'C:\Temp\kb_corpus_backup_out.log' -RedirectStandardError 'C:\Temp\kb_corpus_backup_err.log'
    if ($kbProc.ExitCode -ne 0) {
        ('KB_CORPUS_BACKUP_FAILED ' + (Get-Date -Format s)) | Out-File 'C:\Temp\KB_CORPUS_BACKUP_FAILED.flag' -Append -Encoding utf8
    }
}

# ---------------- 1g. Phase3 transcription network probe (2026-10-30) ----------------
# 每日探测 YouTube 可达性；可达则自动跑试点转写+蒸馏（p3_fetch_subs / p3_distill）。
$p3py = 'C:\Program Files\Python311\python.exe'
$p3script = 'C:\aios\tools\kb_corpus\p3_probe.py'
if ((Test-Path $p3py) -and (Test-Path $p3script)) {
    # 2026-11-26 FIX: 同 projects（原日志停在 11-14）
    $p3Proc = Start-Process -FilePath $p3py -ArgumentList @($p3script) -NoNewWindow -Wait -PassThru -RedirectStandardOutput 'C:\Temp\kb_p3_probe_out.log' -RedirectStandardError 'C:\Temp\kb_p3_probe_err.log'
}

# ---------------- 2. gzip integrity check on all archives ----------------
foreach ($f in @(Get-ChildItem $DayDir -Filter "*.gz")) {
    if (Test-Gzip $f.FullName) { LogOk ("GZIP " + $f.Name) } else { LogFail ("GZIP " + $f.Name) }
}

# ---------------- 3. encrypt sensitive dumps, remove plaintext ----------------
foreach ($name in $EncryptTargets) {
    $src = Join-Path $DayDir $name
    if (-not (Test-Path $src)) { LogFail ("ENC missing " + $name); continue }
    $dst = $src + ".enc"
    try {
        Protect-File $src $dst
        if ((Test-Path $dst) -and ((Get-Item $dst).Length -gt 48)) {
            Remove-Item $src -Force
            LogOk ("ENC " + $name + ".enc")
        } else {
            LogFail ("ENC " + $name)
        }
    } catch {
        LogFail ("ENC " + $name + " " + $_.Exception.Message)
    }
}

# ---------------- 3b. plaintext residue guard (OPS-1008b) ----------------
# Any *.sql.gz left unencrypted after the ENC pass means a whitelist gap or
# a failed ENC - count it as failure (alert fires, exit 1). Never auto-delete.
$PlainLeft = @(Get-ChildItem $DayDir -Filter "*.sql.gz" -File -ErrorAction SilentlyContinue)
foreach ($pf in $PlainLeft) { LogFail ("PLAINTEXT residue " + $pf.Name + " (not encrypted)") }

# ---------------- 4. mirror (2026-12-01 已停用) ----------------
if ($MirrorRoot) {
    try {
        New-Item -ItemType Directory -Path $MirrorRoot -Force | Out-Null
        $mdest = Join-Path $MirrorRoot $stamp
        if (Test-Path $mdest) { Remove-Item $mdest -Recurse -Force }
        Copy-Item -Path $DayDir -Destination $mdest -Recurse
        LogOk ("MIRROR " + $mdest)
    } catch {
        LogFail "MIRROR"
    }
} else {
    Log "MIRROR skipped (disabled, local mirror removed 2026-12-01)"
}

# ---------------- 5. retention: keep newest KeepCount backup sets ----------------
# OPS-1008: age-based 14d prune let backup sets pile up (~35GB) because
# burst manual runs create 3-4 same-day sets. Count-based cap bounds total
# size regardless of run frequency: sort by stamp desc, keep first N.
#
# 2026-11-29 (老田决定): 保留策略改为「跳过异地未完成的代」。
#   原逻辑按日期一刀切；4 天窗口内 VPN 断一次拖过窗口，本地源会被 PRUNE
#   永久删除（11-25/26 实证，登记见 tools/datawarehouse/gap_register.json）。
#   新判据：只有 offsite receipt 存在且 missing=0 mismatch=0 的代才允许删除。
#   无 receipt / 未完成 / 读不出 → 保留，记 KEEP-OFFSITE-PENDING。
#   若某 root 的待留代超过 KeepCount+PendingCap，记 fail 触发飞书告警，
#   但仍不删——宁可不删，不误删唯一的源。
$KeepCount2 = $KeepCount
$PendingCap = 5

function Test-OffsiteComplete([string]$setName) {
    # 用 BackupRoot（源侧）的 receipt 判定，mirror 是它的副本
    $rcFile = Join-Path (Join-Path $BackupRoot $setName) "offsite_remote_receipt.txt"
    if (-not (Test-Path -LiteralPath $rcFile)) { return "NO_RECEIPT" }
    try { $line = Get-Content -LiteralPath $rcFile -Raw -ErrorAction Stop } catch { return "UNREADABLE" }
    if ($line -match 'missing=0' -and $line -match 'mismatch=0') { return "COMPLETE" }
    return "INCOMPLETE"
}

# 先判定、后删除：receipt 在删除前必须读到，否则 mirror 那轮会误判 NO_RECEIPT
$PruneNow = @()
$KeepPending = @()
$allRoots = @($BackupRoot)
if ($MirrorRoot) { $allRoots += $MirrorRoot }
foreach ($root in $allRoots) {
    if (-not (Test-Path $root)) { continue }
    $sets = @(Get-ChildItem $root -Directory |
        Where-Object { $_.Name -match '^\d{4}-\d{2}-\d{2}_' } |
        Sort-Object Name -Descending)
    foreach ($d in ($sets | Select-Object -Skip $KeepCount2)) {
        $state = Test-OffsiteComplete $d.Name
        if ($state -eq "COMPLETE") {
            $PruneNow += $d
        } else {
            $KeepPending += [pscustomobject]@{ Dir = $d; State = $state; Root = $root }
        }
    }
}
foreach ($d in $PruneNow) {
    Remove-Item $d.FullName -Recurse -Force
    Log ("PRUNE " + $d.Parent.FullName + "\" + $d.Name)
}
foreach ($p in $KeepPending) {
    Log ("KEEP-OFFSITE-PENDING " + $p.Root + "\" + $p.Dir.Name + " (" + $p.State + ")")
}
foreach ($root in $allRoots) {
    if (-not (Test-Path $root)) { continue }
    $n = @($KeepPending | Where-Object { $_.Root -eq $root }).Count
    if ($n -gt $PendingCap) {
        LogFail ("RETENTION_BACKLOG root=" + $root + " offsite_pending=" + $n + " cap=" + $PendingCap)
    }
}

Log ("DONE failed=" + $script:Failed)

# failure alert: write flag file; forwarder task (AlertPush) sends it via Feishu
if ($script:Failed -gt 0) {
    try {
        $alertDir = Join-Path $BaseDir "jev-eval\alerts"
        if (-not (Test-Path $alertDir)) { New-Item -ItemType Directory -Path $alertDir -Force | Out-Null }
        $flag = Join-Path $alertDir ("BACKUP_FAILED_" + $stamp + ".flag")
        $flagLines = @(
            "type=ai_workstation_backup_failed",
            ("stamp=" + $stamp),
            ("failed_count=" + $script:Failed)
        )
        # P1-01: name the failed items (backup_alert.py ignores unknown keys).
        foreach ($f in $script:Failures) { $flagLines += ("failed_item=" + $f) }
        $flagLines += ("backup_log=" + $LogFile)
        $flagLines | Set-Content -LiteralPath $flag -Encoding UTF8
        Log ("ALERT flag written " + $flag)
    } catch { Log ("ALERT flag error: " + $_.Exception.Message) }
}

# ------------------------------------------------------------------ offsite
# 2026-10-24: push today's set to the offsite host (10.205.0.118, /home 1.9TB free).
# Rationale: until this date the project had ZERO offsite copies; C:\backups_mirror
# is a byte-identical copy on the SAME disk (sha256-verified) - a false comfort.
#
# Design notes:
#   * A LOCAL backup failure no longer aborts the offsite step (2026-10-25
#     P1-01): the typical failure is ONE archive's count/enc, while the other
#     five are complete - refusing the upload threw away six good copies for
#     seven days straight. Instead we upload and write backup_diff_<stamp>.txt
#     next to the set, so the offsite copy itself names what to distrust.
#   * A NETWORK failure must not be reported as "the backup failed" - it gets its
#     own OFFSITE_FAILED flag so the alert text names the real culprit.
#   * The push verifies sha256 on BOTH sides; size equality is not evidence here.
$OffsiteRc = -1
if ($script:Failed -gt 0) {
    try {
        $diffFile = Write-OffsiteDiffManifest $DayDir $stamp
        Log ("OFFSITE proceeding despite local failures; diff list: " + $diffFile)
        if ($MirrorRoot) {
            $mirrorSet = Join-Path $MirrorRoot $stamp
            if (Test-Path -LiteralPath $mirrorSet) {
                Copy-Item -LiteralPath $diffFile -Destination $mirrorSet -Force
                Log ("OFFSITE diff list mirrored to " + $mirrorSet)
            }
        }
    } catch { Log ("OFFSITE diff list error: " + $_.Exception.Message) }
}
$pushScript = Join-Path $BaseDir "tools\offsite_push_remote.ps1"
if (-not (Test-Path -LiteralPath $pushScript)) {
    Log ("OFFSITE skipped (missing " + $pushScript + ")")
} else {
    try {
        $pushOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $pushScript 2>&1
        $OffsiteRc = $LASTEXITCODE
        $tail = @($pushOut | Select-Object -Last 2) -join ' | '
        Log ("OFFSITE rc=" + $OffsiteRc + " " + $tail)
    } catch {
        $OffsiteRc = 99
        Log ("OFFSITE error: " + $_.Exception.Message)
    }
    if ($OffsiteRc -ne 0) {
        try {
            $alertDir = Join-Path $BaseDir "jev-eval\alerts"
            if (-not (Test-Path $alertDir)) { New-Item -ItemType Directory -Path $alertDir -Force | Out-Null }
            $flag = Join-Path $alertDir ("OFFSITE_FAILED_" + $stamp + ".flag")
            @(
                "type=ai_workstation_offsite_failed",
                ("stamp=" + $stamp),
                ("rc=" + $OffsiteRc),
                ("backup_log=" + $LogFile)
            ) | Set-Content -LiteralPath $flag -Encoding UTF8
            Log ("OFFSITE alert flag written " + $flag)
        } catch { Log ("OFFSITE alert flag error: " + $_.Exception.Message) }
    }
}

# ------------------------------------------------------------------ 6. _vault automation
# 2026-10-25 EXEC-R18（用户已批准 _vault 自动化）：不新增/不改计划任务，挂进本脚本末尾。
# 产物：<workspace>\_vault\<yyyy-MM-dd>（bundle+docs+data_manifest+MANIFEST）；
#       <workspace>\_offsite\<date>-offsite.txt 等控制文件（故意不带 -Copy：上传直接从
#       _vault 读，避免每晚在 _offsite 再复制 ~690 MiB）。
# 开关默认关：无人值守不推生产服务器；打开方式 -VaultUpload 或 BACKUP_VAULT_UPLOAD=1。
# 本段失败只写 VAULT_FAILED_*/OFFSITE_VAULT_FAILED_* flag，不改变上面已有流程的退出码。
$VaultUploadOn = $VaultUpload -or ($env:BACKUP_VAULT_UPLOAD -eq "1")
$VaultDryRunOn = $VaultDryRun -or ($env:BACKUP_VAULT_DRYRUN -eq "1")
if ($SkipVaultAuto) {
    Log "VAULT skipped (-SkipVaultAuto)"
} else {
    # 计划任务经 C:\aios junction 启动（$BaseDir=C:\aios）。backup_bundles.ps1 /
    # prepare_offsite.ps1 各自按 $PSScriptRoot 推导 workspace，必须传物理路径，
    # 否则 workspace 会算成 C:\、_vault 落到 C:\_vault（错）。
    $RepoPhysical = $BaseDir
    try {
        $bdItem = Get-Item -LiteralPath $BaseDir -Force
        if ($bdItem.LinkType -eq "Junction" -and $bdItem.Target) {
            $RepoPhysical = [string](@($bdItem.Target)[0])
        }
    } catch { }
    if (-not (Test-Path -LiteralPath (Join-Path $RepoPhysical "tools\backup_bundles.ps1"))) {
        Log ("VAULT WARN physical repo resolve failed (" + $RepoPhysical + "); falling back to BaseDir")
        $RepoPhysical = $BaseDir
    }
    Invoke-VaultAuto -RepoPhysical $RepoPhysical `
        -AlertDir (Join-Path $BaseDir "jev-eval\alerts") `
        -Stamp $stamp -Upload ([bool]$VaultUploadOn) -DryRun ([bool]$VaultDryRunOn)
}

# ===== section 7 (2026-10-29 DSH-Lead, 老田批准): extra DB dumps =====
# quant_meta(PG) + thunder_model(MySQL) 纳入每日备份；独立脚本+失败标记，不改变主流程退出码。
try {
    $extra = 'C:\Users\t\dw_ops\backup_extra_dbs.ps1'
    if (Test-Path $extra) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $extra 2>&1 | Out-Null }
} catch { }

if ($script:Failed -gt 0) { exit 1 } else { if ($OffsiteRc -eq 0 -or $OffsiteRc -eq -1) { exit 0 } else { exit 1 } }
