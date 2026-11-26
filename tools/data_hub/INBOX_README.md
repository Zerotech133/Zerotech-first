# 数据仓收件箱（_inbox）

这里是**外部治理产物进仓的唯一入口**。你治理完的数据放这里，跑一条命令就进仓了。

> 数据仓主目录：`C:\项目\老田的AI助手\quant_backtest\data\`
> 入库后落 `_curated/<你的 team>/<dataset>/`，与采集数据物理隔离。

---

## 三步交数据

### 1. 建目录

```
data/_inbox/<team>/<dataset>/
```

- `<team>` = 你的席位代号，**小写**，如 `maliang`、`zhangyi`
- `<dataset>` = 数据集名，**小写**，如 `kg_entities`、`news_labeled`

### 2. 放两个文件

```
data/_inbox/maliang/kg_entities/
  manifest.json      ← 契约，见下
  data.parquet       ← 数据（也接受 .csv）
```

**一次只交一个数据文件。** 要交多份就建多个 `<dataset>`。

### 3. 一条命令

```powershell
cd C:\项目\老田的AI助手\tools
& 'C:\Program Files\Python311\python.exe' -X utf8 -m data_hub ingest --from maliang/kg_entities
```

先看会不会过（不落盘）：

```powershell
& 'C:\Program Files\Python311\python.exe' -X utf8 -m data_hub ingest --scan
```

---

## manifest.json 模板

```json
{
  "dataset": "kg_entities",
  "team": "maliang",
  "domain": "alt",
  "freq": "D",
  "date_col": "trade_date",
  "key_cols": ["entity_id", "trade_date"],
  "producer": "开源情报-马良",
  "upstream": "新闻抓取 + 人工核对",
  "description": "实体识别结果，每实体每日一行"
}
```

### 九个字段都是必填

| 字段 | 说明 |
|---|---|
| `dataset` | 必须与目录名一致 |
| `team` | 必须与目录名一致 |
| `domain` | 见下表，10 选 1 |
| `freq` | `RT` `D` `W` `M` `Q` `A` `EVENT` 选 1 |
| `date_col` | 时间列列名，用来判新鲜度 |
| `key_cols` | 主键列（列表），用来判重复 |
| `producer` | **谁治理的**（席位 + 花名），用于定责 |
| `upstream` | **数据从哪来**（源 + 加工方式），用于定责 |
| `description` | 一句话说清这张表是什么 |

> `producer` 和 `upstream` 不接受空白。没有它们，数据入库后说不清是谁治理的、从哪来的，出问题无法追责。

### domain 可选值

`quote` 行情 · `finance` 财务 · `disclosure` 披露 · `flow` 资金流 · `macro` 宏观
`derivatives` 衍生品 · `overseas` 海外 · `crypto` 加密 · `alt` 另类数据 · `community` 社区

---

## 会被退回的六种情况

| 情况 | 闸 |
|---|---|
| 没有 `manifest.json` | ① 契约 |
| 九个字段缺任何一个，或 `producer`/`upstream` 是空白 | ① 契约 |
| `dataset`/`team` 与目录名不一致 | ① 契约 |
| `domain`/`freq` 不在枚举里 | ① 契约 |
| 空表（0 行）、解析失败、交了多个文件 | ② 数据可读 |
| `date_col` 有空值 / `key_cols` 缺列或有空 / 整行全空 | ③ 质量 |
| 同名数据集已存在（默认不覆盖） | ④ 幂等 |

退回的目录会移到 `_inbox/_rejected/<时间>_<team>_<dataset>/`，里面有一份 `_reason.json` 说明原因。

---

## 入库后会发生什么

```
data/_curated/maliang/kg_entities/
  part_0000.parquet      ← 你的数据
  _provenance.json       ← 血缘：manifest 快照 + 准入时间 + 校验结果 + sha256

data/_inbox/_accepted/<时间>_maliang_kg_entities/
  manifest.json          ← 你交上来的原件（留档，不删）
  data.parquet

data/catalog.json        ← 新条目 maliang__kg_entities
                           带 producer / upstream / curated=true
```

---

## 别人怎么读你的数据

登记后 `catalog.json` 里就有了，任何人按表名查即可：

```python
import json, pathlib
cat = json.loads(pathlib.Path(r'C:\项目\老田的AI助手\quant_backtest\data\catalog.json')
                 .read_text(encoding='utf-8'))["tables"]
e = cat["maliang__kg_entities"]
print(e["rows"], e["producer"], e["path"])
# 直接读 parquet
import pandas as pd
df = pd.read_parquet(pathlib.Path(e["path"]) / "part_0000.parquet")
```

**命名约定**：外部治理数据在 catalog 里的 key 一律是 `<team>__<dataset>`（双下划线），与采集表名不会撞。

---

## 更新数据（换新版）

**默认不覆盖**。要换内容二选一：

```powershell
# 方案 A（推荐）：换 dataset 名，保留旧版可回滚
#   manifest 里 dataset 改为 kg_entities_v2，目录也改名

# 方案 B：显式覆盖
& '...\python.exe' -X utf8 -m data_hub ingest --from maliang/kg_entities --replace
```

`--replace` 会先写新分片成功、再删旧分片，不会出现半截状态。

---

# 附：第一份真实投递的完整范例（2026-11-26）

这是已经跑通的实例，照抄结构即可。

## 目录

```
data/_inbox/osint1/kg_atoms/
  manifest.json          436 B
  atoms.v0.jsonl      11.5 MB      ← 5,705 行，一行一个 JSON 对象
```

## manifest.json 实际内容

```json
{
  "dataset": "kg_atoms",
  "team": "osint1",
  "domain": "alt",
  "freq": "D",
  "date_col": "valid_from",
  "key_cols": ["atom_id"],
  "producer": "马良·军情司（OSINT1）",
  "upstream": "intel-kg/data/atoms/atoms.v0.jsonl（视频/公众号内容抽取的原子事实）",
  "description": "知识原子：每条一个 fact/insight，含证据原文、置信度、溯源与生效日期",
  "rows": 5705
}
```

> `rows` 是可选字段。写了就核对，不写就跳过——**建议写**，能挡住「文件被截断但没人发现」。

## 这条命令跑出来的结果

```powershell
cd tools
& 'C:\Program Files\Python311\python.exe' -X utf8 -m data_hub ingest --from osint1/kg_atoms
```

```
{
 "team": "osint1",
 "dataset": "kg_atoms",
 "rows": 5705,
 "columns": [...18 列...],
 "mode": "new",
 "dest": "quant_backtest/data/_curated/osint1/kg_atoms",
 "checks": {"ok": true, "issues": []},
 "status": "accepted",
 "part": "quant_backtest/data/_curated/osint1/kg_atoms/part_0000.parquet",
 "receipt": "quant_backtest/data/_inbox/_accepted/20261126_115755_osint1_kg_atoms.json",
 "dataset_catalog": true
}
```

耗时 **1.7 秒**。11.5 MB jsonl 压成 **1.9 MB parquet**（5.8 倍）。

## 落点长这样

```
data/_curated/osint1/kg_atoms/
  part_0000.parquet     1,994,653 B
  _provenance.json          1,137 B
```

`_provenance.json` 关键字段：

```
accepted_at    2026-11-26T11:57:54
mode           new
rows           5705
source_file    atoms.v0.jsonl
sha256         4e623045f932e14406b1061a4f9de267914477212be52bc045e1c9558b9b92f7
producer       马良·军情司（OSINT1）
upstream       intel-kg/data/atoms/atoms.v0.jsonl（...）
manifest 快照  10 个字段（全量，不裁剪）
```

## 别人怎么读

```python
import json, pathlib, pandas as pd

cat = json.loads(pathlib.Path(r'...\quant_backtest\data\catalog.json')
                 .read_text(encoding='utf-8'))['tables']
e = cat['osint1__kg_atoms']
print(e['rows'], e['producer'])          # 5705 马良·军情司（OSINT1）

df = pd.read_parquet(pathlib.Path(e['path']) / 'part_0000.parquet')
print(df.shape)                          # (5705, 18)
print(df['atom_type'].value_counts())    # fact 1581 / method 1111 / ...
print(df['valid_from'].min(), df['valid_from'].max())   # 2021-12-17 2026-11-26
```

## 这条实例踩出来的两个坑（已在代码里修掉）

1. **`manifest.json` 不能当成数据文件**。第一版把 `.json` 也当数据格式后，
   收件箱里的 `manifest.json` 与 `atoms.v0.jsonl` 一起被算成「2 个数据文件」→ 报闸②。
   现在明确排除 `manifest.json`。
2. **嵌套 JSON 需要压平**。`atoms.v0.jsonl` 有 7 个嵌套字段（`concepts`/`confidence`/
   `intel`/`provenance`/`source`/`statement`/`version`）。ingest 把 list/dict
   转成 JSON 字符串保留原值，需要时 `json.loads` 还原；`_provenance.json` 里
   存 manifest 全量快照，原始 jsonl 也完整留档，所以没有信息丢失。


---

# 附二：没有日期列怎么办（2026-11-26 第二份真实投递）

`zerobound-kg/osint_sync_20261121/judge_set.jsonl` 是 10 个字段全扁平的判据集，
**但没有一个字段是时间**：

```
id / tag / verdict / note / account / text / concept / claim / card_type / evidence
```

日期藏在 `id` 里：

```
douyin:douyin:Constant量化:20260318_0815:量化本质
                          ↑ 第 4 段（0-based index 3）= YYYYMMDD_HHMM
```

## 处理方式：先用预处理脚本补一列

```powershell
python tools/data_hub/prep_derive_date.py `
    C:\项目\zerobound-kg\osint_sync_20261121\judge_set.jsonl `
    data/_inbox/osint1/judge_set/judge_set.jsonl `
    --from id --sep : --index 3 --pattern "^(\d{8})" --min 19900101 --out-col trade_date
```

结果：

```
保留:   375 行
丢弃:   2 行（无效日期）
缺键:   0 行
坏格式: 0 行

被丢弃的行（前 20，供复查）:
  L246   wechat:shipinhao:chan_sample:19700101_0000:围猎游戏   日期 19700101 超出 [19900101, 20991231]
  L247   wechat:shipinhao:chan_sample:19700101_0000:庄家神话   日期 19700101 超出 [19900101, 20991231]
```

> **`19700101` 是 Unix epoch 占位，不是真日期。** 留着会让闸③ 判「日期列有空」整批被拒；
> 强行填会让下游当真数据算。所以默认丢行，并把行号与 id 全打出来可复查。

然后 manifest 的 `date_col` 就填新增的 `trade_date`，`rows` 填 **375**（不是 377）。

## 投递结果

```
status=accepted  rows=375  columns=11  1.74 秒
dest=_curated/osint1/judge_set
sha256=b2e4107d2147e67b...
原始件 1.7 MB 留档 _accepted/20261126_121154_osint1_judge_set/
catalog osint1__judge_set（总表数 262 → 263）
```

## ⚠️ 已知隐患：同一仓库里并存两种日期格式

```
osint1__kg_atoms   valid_from   2026-11-03   ← 带横线
osint1__judge_set  trade_date   20260318     ← 无横线
```

闸门只判「有值 / 无空 / 主键不重复」，**不判格式**。这是当时的取舍：
格式统一属于治理方的责任，仓这边只管能不能安全存下来。

**但下游按日期比较时必须自己知道该按哪种解析。** 建议：

```python
# 读的时候按数据集的 _provenance.json 或已知约定处理
def norm_date(s):
    s = str(s).strip()
    return s.replace("-", "").replace("/", "")[:8]

df["d"] = df["trade_date"].map(norm_date)   # 统一成 YYYYMMDD 再比
```

若第三份数据的格式再变，就该在 ingest 里加一层格式归一，
并在 `_provenance.json` 里写 `date_format` 记下原始样子。
