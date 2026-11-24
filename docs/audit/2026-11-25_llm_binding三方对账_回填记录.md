# llm_binding 三方对账 · 回填记录（2026-11-25）

> 用途：**给人查**。将来有人问「BEACON1 的 binding 谁改的、什么时候改的、落在哪个提交」，
> 这张表能查到。由 t31 / t32 的并发事故（我的 8 席被别人的提交带走）倒逼出来的追溯台账。
>
> 口径：三个源 —— ① `agent_platform/registry/org.json` 的 `agent_profiles[].llm_binding`
> ② `agent_platform/registry/five_roles_onboard.json` 的 `roles[].llm_binding`（只有五角色）
> ③ `~/.hermes/profiles/<seat>/config.yaml` 的 `model.default`（载体实际）。
> 比对规则：登记值取**最后一个 `/` 之后**当模型名（`provider` 是中转商，不据此推厂商）。

## 一、这批回填一共动了 33 席（t32 之前 31 席，t32 再补 2 席）

### t28（2026-11-25 04:32 · commit `eca0eaf5a`）
| 席位 | 变化 | 落点 |
|---|---|---|
| GUANYU | 台账 `deepseek/deepseek-flash` → `glm/glm-5.3`（org 侧本就 glm/glm-5.3，未变） | 台账 + team_chief + skills/guanyu |
| HUANGZHONG | 台账/org `glm/glm-5.3` → `deepseek/deepseek-v4-pro` | 台账 + org + team_chief + hr + skills |

### t30 批1（04:45 · `01389a4a4`）
ACAD1、LEG1、MKT1、R3、SEC2 —— 全部对齐各自 `config.yaml` 实测值（含 llm_tier / binding_source）

### t30 批2（04:47 · `e7850e981`）
DEV5、OPS1、PROD1、STRAT1、STRAT2

### t30 批3（04:48 · `7046546cc`）
A0A、ANALYST1、DATA3、DEV4、PM1

### t30 批4（04:50 · `9760c9aac`）—— **本提交里混进了 t31 的 8 席**
t30 自己的 6 席：**AI1、ARCH1、D1、DEV1、QA1、ST1**
> ⚠️ **追溯性要点**：`9760c9aac` 修改了 14 个文件；其中 `agent_platform/registry/org.json`
> 同时带入了 **t31（eng-fix）在 04:47 写入工作区、尚未提交的 8 席**：
> **BEACON1、COWBRIDGE、HERMES_UI、JEV_QD、LARK_CARDS、QS1、TDX1、XQ1**
> 判据：这 8 席新增的行是 `"llm_tier": "fast"` + `"binding_source": "载体 config.yaml 实测 2026-11-25"`
> （t31 的统一写法），而 t30 批4 自己的 6 席是逐席按载体实测写的 strong/fast 值。
> 该提交消息只写「批4 6 席含 AI1」，**没有提这 8 席**；不改写 git 历史，以此表补追溯。
> 同提交还改了台账 AI1 一行（`openai/gpt-6.0` → `deepseek/deepseek-v4-pro`，见第五节未解项）。

### t31（应落在自己的提交，实际被 `9760c9aac` 带走）
BEACON1、COWBRIDGE、HERMES_UI、JEV_QD、LARK_CARDS、QS1（E1）、TDX1、XQ1
统一登记：`llm_binding=deepseek/deepseek-v4-flash`、`llm_tier=fast`、`binding_source=载体 config.yaml 实测 2026-11-25`
DENGZHI1 当时**持有未登记**（org.grade 为空，补了会多报 grade_unknown）。

### t32（本提交）
| 席位 | 变化 | 依据 |
|---|---|---|
| ZHAOYUN | org `deepseek/deepseek-chat`（孤儿值，不在 model_tiers.models）→ `deepseek/deepseek-v4-pro` + `llm_tier=strong` + `binding_source`；载体 `glm-5.3-flash` → `deepseek-v4-pro` | 老田批「路1」：E3 只许 strong；台账 11-04 起就是 v4-pro |
| DENGZHI1 | org `grade: ""` → `E2`；`llm_binding: "none"` → `deepseek/deepseek-v4-flash` + `llm_tier=fast` + `binding_source`（含 hr 依据） | `hr/DENGZHI1/resume.yaml`：kind=runtime、born 2026-10-21、信驿司通讯中枢、grade E2；E2 允许 strong+fast |

## 二、载体改动（仓外，不进 git）

`C:\Users\t\.hermes\profiles\zhaoyun\config.yaml`：
- `model.default`：`glm-5.3-flash` → **`deepseek-v4-pro`**（`provider` 仍 `custom` 天枢中转）
- `agent.reasoning_effort` **未动**（`high`）；改前探针验证：`deepseek-v4-pro + reasoning_effort=high`
  → HTTP 200 / finish=stop（`glm-5.3-flash + high` 作对照亦 200），**不存在档位冲突**
- 备份：同目录 `config.yaml.bak-t32-20261125-050020`

**是否需要重启**：不需要。证据（`C:\Users\t\.hermes\hermes-agent`）：
`gateway/session_local.py` 的 `load_profile_config()` 注释写明「for a NEW session's policy」，
其内部 `gateway/run.py::_load_gateway_config()` **无任何缓存**（无 lru_cache），在
`session:create` 路径上每次新建会话都重新读 `config.yaml`。
→ **新会话立即用新模型**；已建立的旧会话保留其启动时的策略快照（不追改）。

## 三、三方对账最终读数（t32 完成后）

```
python -X utf8 tools/check_llm_binding_three_way.py --strict
→ rc = 0
ok=True  seats=81  bad=0
consistent=73（三源 4：AI1 / GUANYU / HUANGZHONG / ZHAOYUN；两源 69）
ledger_drift=0  org_drift=0  two_sided_stale=0  three_way_split=0
by_design=8（A0 / DATA1 / FACTOR_CROSSCHECK / FACTOR_SCREENER / FACTOR_VALIDATOR /
             HOUFENG_PREOPEN / LUSU1 / STOCK1 —— 无 profile 目录）
unbound_configured=0
```

档位校验 `agent_platform/tools/model_binding_check.py`：
`checked=81 / violations=3 / unknown=3 / warnings=0 / unbound=0`；ZHAOYUN 与 DENGZHI1 均 `status=ok`
（violations 3 条为存量、与本批无关：DEV7 `tier_not_allowed`、HOUFENG_PREOPEN `tier_not_allowed`、
ACAD1 `fallback_same_as_binding`）。

## 四、复跑命令

```bash
# 三方对账（0=干净，1=有异常，2=注册表不可读）
python -X utf8 tools/check_llm_binding_three_way.py --strict

# 只看五角色
python -X utf8 tools/check_llm_binding_three_way.py --seats A0,AI1,ZHAOYUN,GUANYU,HUANGZHONG

# 档位合规
python -X utf8 agent_platform/tools/model_binding_check.py --root . --json

# 台账 ↔ org 两方校验（旧口径，看不到「两侧同旧」）
python -X utf8 tools/validate_five_roles.py --json

# 相关单测
python -X utf8 -m pytest agent_platform/tests/test_command_hq_roles.py \
    agent_platform/tests/test_model_binding_check.py tools/tests/test_validate_five_roles.py -q
```

## 五、AI1 的 declared / effective 拆分（2026-11-25 t33 已结）

**问题**：t30 批4（`9760c9aac` 04:50）把 AI1 的 `llm_binding` 从 `openai/gpt-6.0` 改成
`deepseek/deepseek-v4-pro`，与 AI1 `binding_note`「declared target 保留，恢复后自动回切」矛盾 ——
把「声明目标」和「载体实际」合并成一个字段。副作用：`command_hq` 里 ZHUGE 的 `seat_id` 就是 AI1，
其 `declared` 直接取 AI1 档案，于是 `test_command_hq_roles::test_router_effective_binding` 转红。

**结论（老田批 A 后的口径）**：`llm_binding` 表示 **declared target**；载体实际另有字段。
同一个字段名在全仓有两种语义，正是这次事故的根因，故拆成两个字段并在**三处**认这条规则。

**t33 的改动**：
| 文件 | 改动 |
|---|---|
| `agent_platform/registry/org.json`（AI1 条目） | `llm_binding` 回滚 `openai/gpt-6.0`（declared）；新增 `llm_effective=deepseek/deepseek-v4-pro`、`llm_effective_source=载体 ai1/config.yaml 实测 2026-11-25`、`llm_effective_tier=strong`；`llm_tier=strong` 保留；`binding_source` 由「载体实测」改为 `declared_target：老田 2026-10-29 拍板 A…`；`binding_note` 追加一句校正（`effective=deepseek/deepseek-chat` 是 10-29 快照，现为 v4-pro） |
| `tools/check_llm_binding_three_way.py` | 有 `llm_effective` 的席位：**用 effective 与载体比**，`llm_binding` 只作 declared 展示；无该字段的席位行为不变；输出增 declared/effective 两列 + `declared_effective_split` 计数 |
| `tools/validate_five_roles.py`（两方校验器） | 台账记的是载体实际，故比 `llm_effective or llm_binding`；否则 AI1 永远报 binding 不一致 |
| `tools/tests/test_check_llm_binding_three_way.py` | 新增 2 例：有 llm_effective → 比 effective 且 declared 可见；无 llm_effective → 仍按 llm_binding 比（org_drift） |

**读数（t33 完成后）**：
- `check_llm_binding_three_way.py --strict` → rc=0；seats=81 **bad=0**；consistent=73（三源 4 / 两源 69）；
  `declared_effective_split=1`；AI1 = `consistent_triple`（declared=`openai/gpt-6.0`、
  effective=`deepseek/deepseek-v4-pro`、config=`deepseek-v4-pro`）
- `validate_five_roles.py --json` → `ok=true / errors=[]`
- `model_binding_check`：checked=81 / violations=3（存量）/ unknown=3 / **warnings=1**（AI1：
  `openai/gpt-6.0` 的 `enabled=false`「绑定当前不可调用」——这正是 declared target 的语义，属实）
- `pytest`（7 个相关文件）→ **96 passed**，含此前转红的 `test_router_effective_binding` 与本批新增 2 例

## 六、相关提交索引

| 提交 | 时间 | 内容 |
|---|---|---|
| `eca0eaf5a` | 04:32 | t28：GUANYU/HUANGZHONG 对齐（7 处登记点） |
| `01389a4a4` | 04:45 | t30 批1：ACAD1/LEG1/MKT1/R3/SEC2 |
| `e7850e981` | 04:47 | t30 批2：DEV5/OPS1/PROD1/STRAT1/STRAT2 |
| `7046546cc` | 04:48 | t30 批3：A0A/ANALYST1/DATA3/DEV4/PM1 |
| `9760c9aac` | 04:50 | t30 批4：AI1/ARCH1/D1/DEV1/QA1/ST1 **＋ t31 的 8 席（并发带入）**；台账 AI1 |
| `ac6168662` | 05:0x | t32：ZHAOYUN（路1）+ DENGZHI1（grade 回填）+ 本台账 |
| 本提交 | 05:2x | t33：AI1 拆 declared/effective（org）+ 三方工具与两方校验器认 llm_effective + 本台账第五节结案 |