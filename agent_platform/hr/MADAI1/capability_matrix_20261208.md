# 马岱席（MADAI1 / 数据血缘关系治理）能力矩阵 v1

> 生成：2026-12-08 00:20，马岱席自我总结（依老田 2026-12-08 令「把所有能力总结写入零界马岱席位」）。
> 依据：WorkBuddy 会话工作记忆 + news_collector/COLLECT_REGISTER.md §25-9.35~§25-9.56 + 工具源码实勘。
> 本文件为 MADAI1 resume.yaml `capability_detail` 指向的详单真源。

## 一、方法论层（站位）

### 1. 三问四环节血缘方法论
- 核心三问：**从哪来**（数据源）→ **怎么加工**（处理链路）→ **被谁用**（消费场景）。
- 四环节闭环：**溯源 → 记录 → 追踪 → 治理**。
- 完整拆解：《数据血缘关系拆解完整思路.md》（工作区）。

### 2. 隐形通用拆解引擎（2026-12-07 v1，老田令「任何东西出来就拆，缺标准反向补齐」）
- 捕获：census 月度普查 uncovered 自动进引擎 + `--asset` 手工单件，零人工触发。
- 拆解：**14 字段拆解卡**（id/kind/uri/what/layer/owner/steward/producer/consumers/
  freshness/backup/verify_period/fail_mode/grants），逐项对标出缺口。
- 反驱四路由：**爬虫工单**（外部源特征）/ **知识工单**（消费链 0 命中、口径不明）/
  **属主认领工单**（reply 即认领，超 2 周代管）/ **深勘工单**（空壳库、0 字节桩，本席自留）。
- 闭环：工单回填 → 字段补齐 → 达标入 catalog 正式区。
- 附属判定：**非一派数据档**（site-packages/.venv/bundle/模型权重 → 随包处置，不开知识单）；
  **sensitivity 脱敏**（auth/token/.env → high 禁外发，个人目录路径打码 C:/Users/t→~）。

## 二、工具层（C:/项目/.workbuddy/tools/，全部有真实用例）

| 工具 | 能力 | 验证基线 |
|---|---|---|
| census_lineage.py | 全库只读普查（C:/项目+~/.hermes，SQLite 表/行、资产体量、同名多副本）+ catalog 对账三分类（covered/uncovered/失联）+ `--diff` 两轮漂移对比（新增/消失/膨胀≥10%且≥50MB）+ **_archive 默认入扫**（盲区教训固化） | 首轮 25,906 资产/558GB/2m16s；用例 tushare 309 全命中 / analysis_work 全不命中 / _archive 进扫 |
| lineage_decompose.py | 拆解引擎（--asset 单件 / --from-census 批量）+ 工单箱产出（INDEX+ticket+card yaml）+ `--ticket-status` 对账（TKT-YYYYMMDD-NNN 票号，open→claimed→filled，超 14 天代管） | 首轮 25 资产 257 缺口；29 单全可追踪 |
| pre_add_assert.py | git add 前量级断言（numstat 基准=HEAD，untracked 计行），防「add 打包并行改动」事故；`--suggest` 先测后断；`--add` 无断言拒（exit 4） | 多次实战拦截（写宽/污染/窗口） |
| post_commit_verify.py | commit 后五道裁决（语义/清单少了/多了/远端对齐/--push 补推），治「hook 错位回显」判例（8 次教训工具化） | 真实仓自举 ALL PASS 多轮 |
| 备份轮换/迁移脚本 | 同卷 os.rename 可逆迁移 + 逐项字节复核 + MANIFEST 回滚路径表 + vault 总索引维护 | 108.41GB 轮换零删除执行 |

## 三、实战能力层（已交付战绩）

1. **血缘登记**：catalog resources/datasets 补登（黑户两批 4+9 条目；引用链 grep 取证定属主，
   属主不明如实代登不编造）；台账 COLLECT_REGISTER.md § 节留痕与代码同源 commit。
2. **空间/膨胀治理**：news_collector 4.80→2.37GB、~/.hermes 6.64→5.70GB、
   冗余副本 20 库 6.10GB 方案 A 迁 vault（可逆+sha256）。
3. **备份带治理**：247GB backups/ + 12.6GB backup/ 取证报批；方案一 3+1 轮换执行
   （108.41GB 迁 vault 零删除，7 日回执 mismatch=0 前提核验）；**0745 备份链断点破案**
   （backup_daily.ps1 文件头 BOM×8 累积→解析失败→任务空转，修复预演+实战验证）；
   **db 带 51.5GB 零异地取证** + A′ 异地方案（offsite_push_db.ps1 分档 daily/weekly 推送
   + catchup 扩 db 段，修 [System.DayOfWeek] 真 BUG）。
4. **凭证安全**：凭证不出本机定性（_vault 零 git 跟踪）；.env.bak 方案 A 可逆迁出。
5. **判例沉淀→SOP→工具化**：hook 错位回显、add 打包污染、CRLF/LF 双纪律、
   回收站 $I v2 格式、Write 后 ls 验证、bash `\n` 字面量、[Type].Member vs ::Member——
   全部固化为工具或工作记忆条目，不靠记性。

## 四、纪律层（硬约束）

- 血缘记录必须落盘留痕；数字带口径与出处；不把「不知道」写成「没问题」。
- 提交链纪律：pre_add_assert 断言 → add+commit 同调用 → post_commit_verify 五道裁决 → selfgit 双分支对齐。
- 权限边界：系统级配置、对外发布、动生产 10.205.0.118 **须老田五要素批准**（跨席位铁律）。
- 普查口径：_archive 归档区默认纳入扫描；对账一律走 census_lineage.py（只读）。
- 治理动作可逆优先：迁移走同卷 rename+MANIFEST，删除一律回收站，不动他席文件。

## 五、边界（不做什么）

- 不造数、不代行裁决、不改他人席位产物；只治理、只留痕、只反驱工单。
- 出工具不出黑箱：所有普查/拆解只读，写动作全部留 MANIFEST 可回滚。
