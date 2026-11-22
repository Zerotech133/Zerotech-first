# 每日推送主仓到 aios 镜像（selfgit）
# 2026-11-18 建立。起因：主仓曾领先 aios 33 个提交，且没有任何自动推送机制
# （aios-offsite-catchup 推的是 tar/vault，不是 git）。
#
# 行为：
#   1. 推 master
#   2. 快进 main（hook 提醒过：只推 master 会让用 main 的工位看不到新提交）
#   3. 记录结果到日志
#   4. 失败不阻塞（备份任务不该因同步失败而红）

$ErrorActionPreference = 'Continue'
$Repo   = 'C:\项目\老田的AI助手'
$LogDir = 'C:\aios\logs'
$Log    = Join-Path $LogDir ('selfgit_push_{0}.log' -f (Get-Date -Format 'yyyyMMdd'))
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

function Log($msg) {
    $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Add-Content -Path $Log -Value $line -Encoding UTF8
    Write-Output $line
}

Log '=== AiosSelfGitPush start ==='

if (-not (Test-Path (Join-Path $Repo '.git'))) {
    Log "FAIL: $Repo 不是 git 仓"
    exit 1
}

Push-Location $Repo
try {
    # 先看落后多少
    git fetch selfgit --quiet 2>&1 | Out-Null
    $ahead = (git rev-list --count 'selfgit/master..HEAD' 2>$null)
    Log "master ahead of selfgit/master: $ahead"

    if ($ahead -eq '0') {
        Log 'master 已同步，跳过推送'
    } else {
        $out = git push selfgit master 2>&1
        $rc = $LASTEXITCODE
        Log "push master rc=$rc"
        $out | Where-Object { $_ -notmatch 'WARNING|post-quantum|store now' } |
            ForEach-Object { Log "  $_" }
    }

    # main 快进
    $mainAhead = (git rev-list --count 'selfgit/main..HEAD' 2>$null)
    Log "HEAD ahead of selfgit/main: $mainAhead"
    if ($mainAhead -ne '0') {
        $out2 = git push selfgit HEAD:main 2>&1
        $rc2 = $LASTEXITCODE
        Log "push main rc=$rc2"
        $out2 | Where-Object { $_ -notmatch 'WARNING|post-quantum|store now' } |
            ForEach-Object { Log "  $_" }
    } else {
        Log 'main 已同步，跳过'
    }

    # 复验
    git fetch selfgit --quiet 2>&1 | Out-Null
    $after = (git rev-list --count 'selfgit/master..HEAD' 2>$null)
    Log "after push, master ahead: $after"
    if ($after -eq '0') { Log 'OK: 已同步' } else { Log "WARN: 仍有 $after 个未推送" }
}
catch {
    Log "EXCEPTION: $_"
}
finally {
    Pop-Location
}

Log '=== AiosSelfGitPush end ==='
exit 0
