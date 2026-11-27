# fut daily quant task —— cn_fut_backtest（F3b 国内期货，tushare 数据源）
# 原 4 步（fut_scan/fut_backtest/fut_walkforward 依赖 TradingView + cn_fut）中前三步已退役。
# ============================================================================
# 【退役决策记录 2026-11-27 · 鲁肃 / D1 投研部 · 派单 t_c298fa61 · 军师 AI1】
# 三选一处置（TradingView 长期不可用前提下的能力去留），选定：B 退役。
#
# 现场证据（tools/out/ 落盘 json，连续 3 周 11-05/1110/1120/1125/1127 逐日核）：
#   · fut_scan        F1+F2 国际期货核心池快照   contracts=0   core_pool 有价 0/14（exit=0，假绿）
#   · fut_backtest    F3   国际期货 9 策略矩阵      真实结果 0/14 符号（exit=2，唯一诚实报失败）
#   · fut_walkforward F3 严格 117 跑 walk-forward  ok=0/117 rank=0（exit=0，假绿）
#   ↑ 以上三步全部依赖同一份外部行情源（TradingView 公开接口 + yahoo 连续合约报价），
#     该网络自 2026-11-05 起长期不可达（"Both direct and proxy connections failed"）。
#     3 周每天零真实决策输入 —— 继续跑只产出空白 JSON + 假绿，决策价值为 0。
#   · cn_fut_backtest F3b 国内期货 10 核心品种 × ema_cross/rsi（tushare pro 数据源）
#     每天 ok=20/20、robustness 全实 —— 唯一仍在工作、仍产真实决策输入的期货能力。
#     * 精确口径：tushare 与 TradingView/yahoo 是**两家不同的外部数据商**，tushare 当前可达
#       （故 cn_fut 活、另三步死）；cn_fut **并非纯本地**，也依赖外部行情接口，偶有瞬时失败
#       （2026-11-27 复测：首次 rc=1 / 重试 rc=0）。因此本脚本保留 cn_fut exit≠0 → 红灯告警（不吞）。
#
# 每步服务的决策 & 缺数据后还能不能做：
#   · fut_scan        -> 国际市场温度快照（14 个外盘核心池 涨跌 + 52 周位置）：无数据，无法做。
#   · fut_backtest    -> 国际期货「策略×品种」矩阵 + 冠军策略（F3 矩阵）：无数据，无法做。
#   · fut_walkforward -> 国际期货「策略稳健性」排名（哪些策略不过拟合）：无数据，无法做。
#   · cn_fut_backtest -> 国内期货「策略稳健性」判断（本地数据）：照常可做（20/20 实）。
#
# 为何选 B 而非 A（降级保留）：
#   · A 的前提是「三步产出在没有 F3 矩阵时还有用」——实证为否（全 0 数据），
#     按派单选项 A 自己的判据「若没用 → 应该整个退役而不是降级」，A 塌缩为 B。
#   · 只摘 fut_backtest、保留 fut_scan/fut_walkforward，等于每天白跑两个假绿空壳，更具误导。
#   · 退役后期货决策由 cn_fut_backtest（tushare，与 TradingView 独立的数据商）覆盖 —— 满足派单 B 前提确认。
#
# 执行边界（最小、可逆、不碰策略）：
#   · 仅改写本运行器：摘除 fut_scan / fut_backtest / fut_walkforward 三行调用，保留 cn_fut_backtest。
#   · 不删除 fut_scan.py / fut_backtest.py / fut_walkforward.py（原地保留）；
#     待外部期货数据源（TradingView 或替代源）恢复后，把三行 Invoke-PyStep 加回即复跑。
#   · 不改计划任务 FutQuant 的定义（仍每日 09:30、仍调用本脚本），只改脚本行为，影响面最小。
#   · cn_fut_backtest exit≠0 仍告警并 exit 1 —— 不吞真实失败（派单「不要做」§2：删判据=吞失败）。
#   · 不在此任务改任何交易策略逻辑（能力去留，不是策略优化）。
#
# 已知降级 / TradingView（可机检判据④的落点）：
#   · 已退役三步的依赖 = TradingView 公开接口 + yahoo 期货连续合约报价；长期离线期间
#     记为「已知降级 / 已知外部依赖离线」——不是新 bug，不再计入失败统计。
#   · 与 agent_platform/registry/task_exit_semantics.json 中
#     FutQuant = 外部依赖(external_dep)（2026-11-24 已判）一致。
#   · 解除条件：外部期货数据源恢复可达 → 恢复三行调用（见上「执行边界」），退役状态自动失效。
#
# 运行环境：cn_fut_backtest 用 Python311（tushare 在那里，不在 uv tool env）
# K-mig (10-16)：cn_fut 需 TUSHARE_TOKEN（XT_DATA_KEY 兼作 tushare pro token，见 index_daily.py _token P0-4）
# ASCII only - SYSTEM-safe path via C:\aios junction（同 start_portal_api.ps1）
# ============================================================================
$log = 'C:\Temp\fut_daily_task.log'
$pyP311 = 'C:\Program Files\Python311\python.exe'
try {
    # K-mig (10-16): cn_fut needs TUSHARE_TOKEN for bare ts.pro_api();
    # XT_DATA_KEY doubles as the tushare pro token (see index_daily.py _token P0-4)
    $envFile = 'C:\aios\quant_backtest\.env.local'
    if (Test-Path $envFile) {
        Get-Content $envFile -Encoding UTF8 | ForEach-Object {
            if ($_ -match '^XT_DATA_KEY=') { $env:TUSHARE_TOKEN = ($_ -split '=', 2)[1].Trim() }
        }
    }
    ('starting ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if (-not (Test-Path $pyP311)) {
        ('ERR Python311 missing: ' + $pyP311) | Out-File $log -Append -Encoding utf8
        exit 1
    }
    # 2026-11-24 DSH-Lead：四处 `& py ... 1> out 2> err` 之后 $LASTEXITCODE 全为空，
    # 而 L31 的 `if ($rc1 -ne 0 -or ...)` 对空值恒真 -> 每天都 exit 1（假红）。
    # 实证：futquant_notify_task.log 里 `starting` 与 `exit=` 同一秒，4 个 python 全被
    # 重定向害死（与 DbDumpDaily 完全同型）。改 Start-Process -Wait -PassThru 逐个取 ExitCode。
    function Invoke-PyStep([string]$exe, [string]$script, [string]$outLog, [string]$errLog) {
        $p = Start-Process -FilePath $exe -ArgumentList @('-X','utf8',$script) `
            -NoNewWindow -Wait -PassThru `
            -RedirectStandardOutput $outLog -RedirectStandardError $errLog
        return $p.ExitCode
    }
    # 2026-11-27 退役：TradingView 依赖的三步（fut_scan/fut_backtest/fut_walkforward）连续 3 周
    # 零真实数据（见文件头决策记录），从每日任务摘除 —— 不再产出空白 JSON + 假绿。
    # 仅保留唯一仍在产真实决策输入的 cn_fut_backtest（tushare，独立于 TradingView/yahoo 链路）。
    $rcFut = Invoke-PyStep $pyP311 'C:\aios\tools\cn_fut_backtest.py' 'C:\Temp\cn_fut_out.log' 'C:\Temp\cn_fut_err.log'
    ('cn_fut exit=' + $rcFut + ' ' + (Get-Date -Format s) + '  [retired: fut_scan/fut_backtest/fut_walkforward = TradingView 外部依赖长期离线，零真实数据 / known-degraded external dep]') |
        Out-File $log -Append -Encoding utf8
    if ($rcFut -ne 0) {
        # 只吞「已知外部依赖降级」，不吞真实失败：cn_fut（唯一活步骤）坏掉仍要红灯告警。
        & $pyP311 -X utf8 C:\aios\news_collector\alert_fail_wrap.py fut_daily $rcFut C:\Temp\cn_fut_err.log 1>$null 2>$null
        exit 1
    }
    exit 0
} catch {
    ('ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    exit 1
}
