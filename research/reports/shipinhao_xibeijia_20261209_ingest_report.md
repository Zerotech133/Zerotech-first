# 视频号学习入库实测报告 · 西贝贾1908 20261209_0000《怎么看情绪周期》

> 生成：2026-12-09｜项目：`视频号学习_西贝贾1908_20261209`｜源件：用户贴文（`2026-12-09_单视频_西贝贾1908_情绪周期.raw.md`）
> 全部数字来自本批实跑输出，命令与断言可复现；未实测项一律标注「未实测」。

---

## 〇、一句话结论

单条视频已走通**源件入库 → 清洗 → 知识单元 → 分型 → 候选卡 → 统一预审 → 合并抽审清单**全链路，
本项目门禁四阶段全绿；**最终可交付 4 张知识卡**（情绪修复期 / 资金虹吸效应 / 一致加速期 / 高位分歧），
另 6 张规则版碎片驳回。事实核对 **10/10 完成，零数字漂移、零专名臆测**。

规则再次把这条纯方法论视频判 T（6 段全 T），已按既定纪律用**显式覆盖表**个案处置为 M，
未动规则基线；若不处置，6 段会在 3 天后被过期调度误杀。

---

## 一、批次事实

| 项 | 值 |
|---|---|
| 账号 | 西贝贾1908（1 个） |
| 视频 | `20261209_0000`《怎么看情绪周期》 |
| 声明字数 / 实跑字数 | 1645 / 1645（规范化前后一致） |
| 互动数据 | 赞 51 / 评 6 / 转 461 / 藏 131 |
| 内容实质 | 情绪周期七阶段（修复 / 普涨启动 / 分化 / 一致加速 / 高位分歧 / 炸板潮见顶 / 冰点）及各阶段操作判据 |

---

## 二、规范化（贴文 → canonical 源件）

### 2.1 本批专属可审字典（全局字典未改）

现有字典是上批（任子行那条）定制，dry-run 命中 **0 处**——本批噪声词完全不同。
按纪律不动全局 `CORRECTION_RULES`（主工作区有 444 个并行改动），
写 `research/reports/_inbox/normalize_xibeijia_20261209.py` 在**本进程内**追加 12 条规则，
每条带理由与置信度，复用原有三条硬断言。

**8 条 high 已替换**（全部实跑计数）：

| 噪声 | 规范 | 次数 | 依据 |
|---|---|---|---|
| 妖骨 | 妖股 | 1 | 「诞生一批又一批的龙头和妖股」 |
| 首版 | 首板 | 2 | 「低位首板变多」「都是首板出现」 |
| 联板 | 连板 | 2 | 同段另有正确「连板」可证 |
| 谱掌 | 普涨 | 1 | 同段先出现「迎来普涨启动期」 |
| 游泽 | 游资 | 1 | 「游资赵老哥」公开称谓 |
| 买在分期时 | 买在分歧时 | 1 | 「买在分歧卖在一致」，整句匹配防误伤「分化期」 |
| 快速回风 | 快速回封 | 1 | 打板术语，后接「可以打板进」 |
| 弥办 | 弥漫 | 1 | 「亏钱效应弥漫整个市场」 |

**4 条 low 只标记不替换**：`分歧转移`、`反筹`、`头马`、`打二把`。
其中「头马」LLM 照录原文未臆改，处置时已标注待人工确认。

### 2.2 安全断言（三条全部通过）

| 断言 | 结果 |
|---|---|
| 噪声残留 | `none` |
| 数字 token 保真 | **8 个 token 逐一相等** |
| 长度漂移 | **0.0%** |

源文数字集合（规范化不得改动任何一个）：`10、11、27、30%、50%、6、90%`。

> 本轮踩到 Python 默认参数陷阱：`apply_corrections(rules=CORRECTION_RULES)` 的默认值在函数定义时
> 已绑定旧 tuple，改模块变量不生效；断言函数却运行时查全局 → 报「噪声残留」。
> 修法：显式传 `rules=N.CORRECTION_RULES`。

### 2.3 入库

`learning_intake ingest --project 视频号学习_西贝贾1908_20261209 --write`
→ PII 策略 `pii-policy.v1.1` 生效（1801 → 1800 字，扫 1 文件改 1 文件），`registered=true`。

> 踩坑：源件必须放 `C:/项目/知识库/05_学习源件/_inbox`，`learning_intake.scan()` 只扫这里；
> 首次误放 `research/reports/_inbox` 导致 15 个 items 全是别的文件的 skip_duplicate，项目目录未建。

---

## 三、切分（units_v2）

| 项 | 值 | 断言 |
|---|---|---|
| 段数 | 6 | — |
| 段长 | 均值 274.2 / 中位 287.5 / max 300 / min 218 | 超 300 字段 **0**（PASS） |
| 字符完整性 | 原文 1645 = 段总 1645 + 丢弃 0 | 差值 **0**（OK） |
| 硬切次数 | **0** | 零硬切、零丢弃 |
| unit_id 方案 | 内容寻址 `sha1(pid|video_key|sha1(claim)[:10])[:10]` | 与切分顺序无关，重跑恒定 |

---

## 四、分型与覆盖表

### 4.1 规则实测失效

| 口径 | 判定 | 说明 |
|---|---|---|
| 视频级 v1 | **T** | 6 段全 T |
| 视频级 v2 | **T** | 6 段全 T |
| 单元级（`unit_classify`）规则原判 | **U** | 6 段全 U |

根因与上批同构：口语方法论句式不构成 METH 正则命中，TIME 词在长文本天然占优。
全库此类仅 0.2%（3/1378），不构成系统性词表失效 → **不动规则基线**。

### 4.2 覆盖表个案处置

`agent_platform/registry/unit_class_overrides.json` 追加 1 条 `scope=video` → **M**，
带完整 `reason` / `reviewed_by` / `evidence`（实测 v1/v2 判定、切分完整性、5 条 sample_markers）。

未加单元级 U 覆盖：6 段无独立 CTA 段（CTA 嵌在段 4 开头、段 6 结尾，但主体都是知识）。

### 4.3 分层结果

| 层 | 分型 | 覆盖 | expire_at |
|---|---|---|---|
| 视频级 draft | 规则 T×6 | `applied=1 changed=1`（T→M） | 全 null |
| 单元级 classified | 规则 U×6 | `applied=6 changed=6`（U→M），拒载 0 | `expire_generated=0` |

PIT 6/6 通过。若不覆盖，6 段会在 3 天后被 `learning_status_flow` 全部置 `expired`。

---

## 五、候选卡与预审

### 5.1 规则抽取（card_reextract）

6 张候选，`skip_no_concept=0`。概念仍是短语碎片：
「恐惧风险释放完毕之后」「月6号东方系集体涨停」（日期被截残）「换手率异常变多」…
预审 pass 2 / reject 4。

### 5.2 LLM 重抽（card_llm_extract，本地模型）

必须先跑规则版预审生成 proposals 才能跑 LLM（`card_llm_extract` 同时需要 candidates + proposals）。
单跑一次，**4/4 成功**，概念质量完全改变：

| 概念 | 机器判定 | 人工处置 |
|---|---|---|
| 情绪修复期 | reject | ✅ 放行 |
| 资金虹吸效应 | pass | ✅ 放行 |
| 一致加速期 | reject | ✅ 放行 |
| 高位分歧 | reject | ✅ 放行 |

预审 pass 1 / reject 3 —— 四张真卡里 3 张又被 `concept_no_domain_term` / `concept_answer_mismatch` 误杀，
与上批同因（泛交易词表缺本域术语 + 连续子串判定）。**本次未改任何预审规则**。

### 5.3 LLM 重抽纪律

按上批教训，LLM **只跑一次**，跑完逐条回原文核对，绝不复跑。
本次 4 条答案**零数字漂移、零专名臆测**：

- `11月6号`、`50%→30%`、`四五个板`、`90%` 全部与原文逐字一致。
- 「头马」（low 只标记词）LLM 照录原文，未擅自改成「筹码」——正确。

---

## 六、人工逐条核对

10 条全部核对，写入 `registry/card_answer_facts.json`（总量 18 → 28）。
**事实核对与处置正交**：事实无误 ≠ 该发。

| 结论 | 张数 | 说明 |
|---|---|---|
| ✅ 放行 | 4 | 全部 LLM 版，概念为可复用知识、事实无误 |
| ❌ 驳回 | 6 | 全部规则版碎片，事实是原文截取（无误）但概念不可用 |

驳回理由分类：`concept_fragment` ×5 + `concept_fragment`（日期残缺 `月6号`） ×1。
驳回的 6 张碎片其知识已由 4 张 LLM 卡覆盖，无知识损失。

---

## 七、交付物

| 文件 | 说明 |
|---|---|
| `C:\项目\deliverables\2026-12-09_视频号学习_西贝贾1908_20261209_视频号学习卡抽审清单.md` | **主交付物**：10 张卡逐条（机器判定 + 事实核对 + 处置 + 勾选位） |
| `research/reports/card_review_merged_视频号学习_西贝贾1908_20261209_20261209.{md,json}` | 同上（含结构化数据） |
| `research/reports/shipinhao_xibeijia_20261209_ingest_report.md` | 本报告 |
| `research/reports/normalize_xibeijia_20261209_report.json` | 规范化可审统计 |
| `research/reports/_inbox/normalize_xibeijia_20261209.py` | 本批专属可审字典 wrapper（全局字典未改） |
| `research/reports/_inbox/append_facts_xibeijia.py` | 事实核对追加脚本 |
| `research/reports/card_candidates_…_{v2,llm}_20261209.json` | 两路候选（6 + 4） |
| `research/reports/card_proposals_…_{routine,llm}_20261209.json` | 两路预审判定 |
| `research/reports/learning_gate_20261209.{json,md}` | 门禁报告 |

**知识库侧**：

| 文件 | 说明 |
|---|---|
| `05_学习源件/视频号学习_西贝贾1908_20261209/source/20261209_0000.md` | canonical 源件（per-video） |
| `05_学习源件/视频号学习_西贝贾1908_20261209/manifest.json` | 入库清单（1 个文件） |
| `20_清洗/视频号学习_西贝贾1908_20261209/text/20261209_0000.md` | PII 清洗后文本 |
| `30_知识单元/…_units_draft.jsonl` | 6 段，覆盖后视频级 M |
| `30_知识单元/…_units_effective.jsonl` | 治理层（6 → 6，排除 0） |
| `30_知识单元/…_units_effective_classified.jsonl` | 单元级分型（M×6，expire 0） |

---

## 八、门禁

`learning_gate.py check --stage all --write`：

- **本项目**：intake ✅ / units ✅ / candidates ✅ / publish ✅，**fail=0**。
- 全库：11 项目 / 41 检查 / **1 失败** —— 失败项是 `20261102_老木创业笔记_交易老木29条视频文案汇编`
  缺 units draft，**属并行会话既存状态，与本项目无关**，未擅自修补。

---

## 九、复现命令

```bash
cd "C:/项目/老田的AI助手"

# 1 本批专属规范化（可审字典 + 三条安全断言）
python research/reports/_inbox/normalize_xibeijia_20261209.py

# 2 入库（PII 清洗）
python tools/kb_corpus/learning_intake.py ingest --project 视频号学习_西贝贾1908_20261209 --write

# 3 切分 + 视频级分型（覆盖表生效）
python tools/kb_corpus/units_v2.py \
  --input "C:/项目/知识库/05_学习源件/视频号学习_西贝贾1908_20261209/source" \
  --project 视频号学习_西贝贾1908_20261209 --limit 300 --rule-version v1 \
  --out "C:/项目/知识库/30_知识单元/视频号学习_西贝贾1908_20261209_units_draft.jsonl" --write

# 4 治理层 + 单元级分型
python tools/kb_corpus/learning_curation.py --pid 视频号学习_西贝贾1908_20261209 --apply
python tools/kb_corpus/unit_classify.py \
  --input "C:/项目/知识库/30_知识单元/视频号学习_西贝贾1908_20261209_units_effective.jsonl" \
  --out "C:/项目/知识库/30_知识单元/视频号学习_西贝贾1908_20261209_units_effective_classified.jsonl" --write

# 5 候选卡（两路；LLM 需先有 rules proposals）
python tools/kb_corpus/card_reextract.py --pid 视频号学习_西贝贾1908_20261209 --write
python tools/kb_corpus/card_precheck_generic.py \
  --candidates "research/reports/card_candidates_视频号学习_西贝贾1908_20261209_v2_20261209.json" \
  --pid 视频号学习_西贝贾1908_20261209 --prefix 视频号学习_西贝贾1908_20261209_routine --top 50
python tools/kb_corpus/card_llm_extract.py --pid 视频号学习_西贝贾1908_20261209 \
  --candidates "research/reports/card_candidates_视频号学习_西贝贾1908_20261209_v2_20261209.json" \
  --proposals "research/reports/card_proposals_视频号学习_西贝贾1908_20261209_routine_20261209.json" --write
python tools/kb_corpus/card_precheck_generic.py \
  --candidates "research/reports/card_candidates_视频号学习_西贝贾1908_20261209_llm_20261209.json" \
  --pid 视频号学习_西贝贾1908_20261209 --prefix 视频号学习_西贝贾1908_20261209_llm --top 50

# 6 事实核对（追加脚本）+ 合并抽审清单
python research/reports/_inbox/append_facts_xibeijia.py
python tools/kb_corpus/card_review_merge.py --pid 视频号学习_西贝贾1908_20261209 --write

# 7 门禁
python tools/kb_corpus/learning_gate.py check --stage all --write
```

---

## 十、待办（未实测 / 未做）

1. **预审领域词表缺口**（上批已量化，本批复现）：4 张 LLM 真卡里 3 张死在
   `concept_no_domain_term` / `concept_answer_mismatch`。未改（影响全局例行判定）。
2. **`unit_classify` 单元级锚点门**：本批规则原判全 U（6/6），靠视频级覆盖下传救回。
   与上批同族问题，未改规则。
3. **low 标记词待人工确认**：`分歧转移`、`反筹`、`头马`、`打二把`。
   其中「头马」已随一致加速期卡放行并标注，其余 3 词不进候选卡，暂不影响交付。
4. **候选卡尚未发布**：4 张放行卡未走 `learning_release.py`（发布门）合并进
   `portal/static/kb_learning_cards.json` —— 按流程需人工勾选后才放行。
5. **归档**：项目状态仍是 `intake_pending`，未归档。
6. **全库门禁 1 失败**（老木创业笔记缺 draft）属并行会话状态，未擅自修补。

---

## 十一、纪律声明

- 规则基线（`units_v2` v1/v2、`unit_classify` v1/v2.1）**判定逻辑一字未改**；
  全局同音字字典亦未改，本批用进程内可审字典 wrapper。
- 预审规则（`card_precheck_laomu`）**一行未改** —— 误杀如实记录，未放宽标准。
- 数字保真：规范化阶段 8 个数字 token 逐一相等；LLM 候选 4 条逐条回原文核对，
  本次**零数字漂移**（上批曾发现 13.9万→10万手并丢弃该版本）。
- LLM 重抽**单次运行**，未复跑。
- 未实测的能力不写进本报告；`learning_release` 发布门未跑（等人工勾选）。
- 视频号内容为学习资料，不构成投资建议。
