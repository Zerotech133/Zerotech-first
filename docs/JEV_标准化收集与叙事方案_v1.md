# JEV 标准化收集与叙事方案 v1（SNP：Standardized collection & Narrative Protocol）

> **状态**：方案稿（A0 令「我需要的是一个标准化收集和叙事的方案，未来都按此做」）。
> **学理依据**：`docs/JEV_情报学方法论深度研究.md`（Steele 链/Kent 四型/ICD 203/JDL/Admiralty）+ `docs/JEV_S0S1_情报成品输出口径规格_v1.md`（S0/S1 字段契约）+ 本仓 11-19~20 归因引擎实战（600337 十五维全案）。
> **定位**：把「600337 式即兴深挖」升级为**制度化流水线**——每次都是标准动作，不靠灵感。
> **日期**：2026-11-20

---

## 〇、一句话方案

**收集按 Admiralty 分级入库，叙事按 PIR 成品出库，中间由十五维引擎自动组装，缺口回流 A0/马良。**

```
PIR（问题） → 标准收集（分级入库） → 十五维证据组装 → 叙事成品（S0 三栏） → 受众
   ↑                                                                        ↓
   └────────────── 缺口回流（JDL L4：研判空缺反向驱动采集）──────────────────┘
```

## 一、标准收集层（COLLECT：五级信源纪律）

> **⚠️ 2026-11-20 口径统一（与既有基建对齐）**：本方案的 C1–C5 是**信源类型分层轴**（哪类源），
> 既有 NATO Admiralty A–F×1–6（马良 R13–R15 已落：rumor_verification.admiralty_code 字段/
> PIR_register/source_track_record/评级基线表）是**可信度双维轴**（源多可靠×信息多可信）。
> 两轴正交、并行使用：`C层`（本方案）标注源类型，`A-F×1-6`（既有）标注可信度。
> 示例：同花顺报道 = C4 层源 + Admiralty C2~C3 可信度。落表时两列并存：
> `source_layer`（C1–C5）+ `admiralty_code`（A–F×1–6）。马良 R13–R15 的 admiralty_code
> 字段继续有效，本方案不另造可信度码表。


每条入库信息挂 **Admiralty 双维码**（来源可靠性 A–F × 内容可信度 1–6，独立评定禁止互推）：

| 级 | 信源类型 | 本仓对应 | Admiralty 基线 |
|---|---|---|---|
| C1 | 交易所/法院/官方公告 | TDX stock_notice、重整裁定公告 | A（官方原始） |
| C2 | 付费结构化数据 | xtcloud 181 表（ts_daily/top_inst/pledge…） | B（商业可靠） |
| C3 | 判读产物 | news.db jev（16.8 万条，conf 字段） | C + conf 加权 |
| C4 | 媒体报道 | 同花顺/新浪正文 | C–D（需交叉） |
| C5 | 图谱推断 | KG 关联（SIMILAR_K/游资交集） | D（推断层，必须标注） |

**收集纪律**（从 600337 实战提炼）：
1. **三源起步**：任一归因对象，公告线（C1）+结构化线（C2）+舆情线（C3/C4）缺一不开工；
2. **断更显式**：数据止于何日必须在成品里标注（两融止于 04-30 的处理为判例）；
3. **缺口即登记**：发现缺口当场入 `data_gaps`，推 A0 飞书（URL 投喂秒闭环为判例 §57）；
4. **反爬分流**：直抓失败→WebFetch 兜底（§58 判例）；
5. **手工增强当轮固化**：临时分析代码必须当轮进主程序（§56 判例）。

## 二、叙事成品层（NARRATE：S0 三栏契约）

每个成品必须带 **S0 三字段**（学理：DoD OSINT 定义 + Kent 四型 + ICD 203）：

```json
{
  "requirement_id": "PIR-20261120-01",
  "question": "600337 本轮上涨的驱动是什么",
  "product_kind": "current_evaluative",
  "fact_vs_judgement": {
    "facts":      ["窗口+1.14%", "龙虎榜26次", "豁免5.54亿", ...],
    "judgements": [{"text": "重整预期为主燃料", "likelihood": "probable(≈75%)",
                    "confidence": "moderate", "basis": "四线交叉"}]
  },
  "admiralty_summary": {"C1": 8, "C2": 6, "C3": 11, "C4": 2, "C5": 3}
}
```

**三型产品三套验收**（Kent）：

| product_kind | 用途 | 验收标准 |
|---|---|---|
| basic_descriptive | 事实底稿 | 结构同构、可复核、来源可溯（十五维证据包即此型） |
| current_evaluative | **归因报告（主力型）** | 事实/判断物理分栏；概率词（Kent 词表）与置信度分开； Admiralty 汇总表 |
| estimative | 前瞻推演 | 竞争假设矩阵（H1–H4）+ 证伪条件 + 回流触发线 |

**叙事五段式**（报告样式 v1.0 的定型骨架）：
1. 结论摘要（五行表：定性/行情/资金/结构/风险）
2. 证据分维（十五维详述，Admiralty 码随行）
3. 竞争假设（主燃料/放大器/背景音/缺位四栏——S1 排除口径：与所有假设一致的证据诊断价值为零）
4. 风险与缺口（如实栏：未确认项/断更项/待外采项）
5. 血缘与回执（step10 戳 + 受众确认位）

## 三、回流层（JDL L4：Process Refinement）

研判侧的空缺反向驱动采集（老田 11-08 判例的学理名）：
- **缺口 → 工单**：akshare 股东三源（§50 已发马良）模式——归因发现的每类缺口自动生成采集工单；
- **证伪线 → 监控**：estimative 成品必带证伪条件（如"若 12-31 前未清偿→借壳叙事降级"），到线自动复查；
- **A0 供源通道**：关键缺口推飞书→A0 贴 URL→当轮闭环（§57 判例制度化）。

## 四、席位分工（与三段归口咬合）

| 环节 | 席位 | 动作 |
|---|---|---|
| 收集 C1–C4 | 马良 OSINT1 | 五级信源按 Admiralty 入库（COLLECT_REGISTER 扩列 admiralty_code） |
| 收集 C2 | 张松 DATA1 | xtcloud 付费面直供（不重采） |
| 证据组装 | 马超 INTEL0 | 十五维引擎运行+判读（jev_attribute 标准跑） |
| 叙事执笔 | **马谡 ANALYST1** | S0 三栏成品执笔（红线：单源不立论/概率置信分写/as_of） |
| 缺口回流 | A0 + 马良 | 飞书推送→工单→闭环 |

## 五、落地清单（首批）

| # | 事项 | 状态 |
|---|---|---|
| 1 | jev_attribute 加 `--report` 参数（叙事五段式自动出） | 待做（半小时） |
| 2 | 证据包挂 S0 三字段（requirement_id/product_kind/fact_vs_judgement） | 待做 |
| 3 | COLLECT_REGISTER 扩 admiralty_code 列 | 待做 |
| 4 | 缺口回流飞书推送（data_gaps → zb_notify） | 待做 |
| 5 | 600337 全案按新规格重排（首份标准成品） | 待做（验证件） |

## 六、边界

- 本方案是**规格不是代码**——五项落地须 A0 批后实施；
- estimative 型产品**不做投资建议**（马谡红线：出策不执行）；
- Admiralty C/D 级信息不得单独支撑结论（单源不立论的分级表述）。

---

## 七、附录：OSINT 五源家族对本仓的适配复盘（2026-11-20 补研）

> 复研来源：secra/hackblue/theragex/zone.ci OSINT 方法论（2026 口径）+《AI 赋能 OSINT 实操指南》（证据分级 A/B/C）。
> 与 §一 五级信源（C1–C5，按 Admiralty 定级）的关系：五源家族是**源类型轴**，C1–C5 是**可信度轴**，两轴正交。

### 7.1 OSINT 五源家族 × 本仓覆盖

| OSINT 家族 | 本仓对应 | 覆盖 | 差距与动作 |
|---|---|---|---|
| 传统媒体/官方公告 | TDX notice + news.db 20 万条 | ✅ 强 | — |
| 政府与企业记录 | ann_history 1.9GB + xtcloud 股东/质押/两融 | ✅ 强 | 工商穿透（小磁类壳公司）缺→akshare/天眼查外采 |
| 社交媒体（SOCMINT） | 雪球/股吧采集线（xq_status 3.4 万） | ✅ 中 | 微博/抖音财经面未采（可选扩展） |
| 学术/技术文献 | stock_report 14.9 万研报 | ✅ 中 | 专利/论文库未接（估低优先） |
| **地理/技术数据源**（卫星/AIS/WHOIS） | — | ❌ 无 | 金融归因场景需求低，不补（判例：讲义「空间关系不适用」§六.3） |

### 7.2 OSINT 六阶段周期 × SNP 六环对照

| OSINT 周期 | SNP 环 | 本仓现状 |
|---|---|---|
| 1 Requirements | PIR（requirement_id） | 【缺】S0 字段待落地 |
| 2 Collection | Admiralty 五级入库 | ✅ 数据面齐 |
| 3 Processing | 十五维引擎组装 | ✅ v1.3 |
| 4 Analysis | S1 竞争假设排除 | 【部分】四栏已定型，ACH 矩阵待机械化 |
| 5 Dissemination | 叙事五段式+马谡执笔 | ✅ 样式 v1.0 |
| 6 Feedback | 缺口回流（JDL L4） | 【部分】飞书推送待接 |

### 7.3 三个可立即吸收的 OSINT 实操件（本轮新增）

1. **finding 登记行格式**（hackblue）：`finding_id | question | finding | source_url | captured_at | archive_link | confidence`——归因引擎每条证据加 captured_at+archive_link 两字段（页面会消失，600337 同花顺/亿欧两页即例）。
2. **证据分级 A/B/C**（AI-OSINT 指南）：A=可复核一手材料 / B=厂商自述媒体转述 / C=社区经验单点案例——与 Admiralty 互补：Admiralty 定**源**，A/B/C 定**断言**。
3. **人机分工矩阵**（74 项研究共识）：AI 自主度四档——可执行/建议采纳/仅作线索/禁止（信源终判·事实认定·结论措辞·目标锁定禁止档）——马谡执笔位即「禁止档留人」的制度化。


### 7.5 开源社区工具生态对照（第二轮全网研究：GitHub awesome-osint 生态）

> 来源：awesome-osint（Opfour/sampsonc 镜像）、opentoolshub Maltego 替代榜（2026-11 口径）。
> 定位：**不是要引入这些工具**（本仓场景是金融 OSINT 非网络安全 recon），而是对照它们的**架构模式**有没有值得吸收的设计。

| 开源工具（star） | 架构模式 | 对本仓 SNP 的启示 |
|---|---|---|
| **SpiderFoot**（24.4k★，MIT） | 200+ 模块化采集，transform 管道，自动关联可视化 | 模块化 transform ≈ 本仓十五维函数——**已同构**；其「模块输出即图节点」设计值得 step 维度间交叉引用借鉴 |
| **Maigret**（39.9k★，MIT） | 单用户名→6000 站点 dossier，HTML/PDF/XMind 报告 | 「一输入多源并查出档案」≈ jev_attribute 单票十五维——**已同构**；其报告多格式输出可作 --report 参数参考 |
| **sn0int**（半自动框架） | **包管理器式情报模块**（模块可安装/发布/复用） | 启发：十五维函数可拆成可插拔「情报包」——step9/12 这类图谱维度与 step1/7 行情维度分包装，席位按需加载 |
| **Hunchly**（商业，采集留证） | 浏览即自动存证（URL+截图+时间戳） | **正是 finding 登记行的自动化版**——马良采集线可加「采集即存档」层（Wayback 提交） |
| **Flowsint**（10.1k★，Apache2） | 图谱化调查 UI，自托管，可扩展 transform | KG 查询面（step9）未来若要给马谡可视化，Flowsint 的调查画布模式可参考 |
| **IntellyWeave**（AI-OSINT） | GLiNER 实体抽取+30 国档案库多 agent 研究 | 多 agent 档案研究 ≈ 军团席位制——**组织形态已同构**；GLiNER 专用 NER 印证人机矩阵「实体抽取用专用模型」档 |

**三条吸收结论**：
1. 本仓 SNP 与开源社区最成熟工具（SpiderFoot/Maigret）在**架构形态上已同构**（模块化多源→关联→报告），无需引入外部框架；
2. 值得偷的三件：①采集即存档（Hunchly 模式→马良线加 Wayback 提交）②模块包化（sn0int 模式→十五维拆包按席加载）③调查画布（Flowsint 模式→马谡 KG 可视化远期）；
3. 网安 recon 向工具（theHarvester/Shodan 系）与金融 OSINT 场景不重合，**不引入**——判例同地理空间家族（§7.1）。

### 7.4 边界重申

- OSINT 的「actionable」不等于投资建议（马谡红线不变）；
- 社媒采集守 GDPR 级纪律（最小化/可问责），马甲只观察不套取；
- 地理空间家族不采（§六.3 判例维持）。
