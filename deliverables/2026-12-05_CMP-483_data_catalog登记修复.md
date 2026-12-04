# CMP-483 数据仓 · register_dataset_catalog 修复（data_catalog.yaml 不再被写坏）

- 席位：张松（DATA1）
- 日期：2026-12-05
- 提交：b210dca65
- 关联：CMP-480（临时停写封堵）；本单为正式修复

## 一、根因（已复现）

1. **导出格式破坏**：旧实现 `yaml.safe_dump(...)` 整体重写整份 `agent_platform/catalogs/data_catalog.yaml`：
   - 丢掉文件开头 53 行治理变更注释头；
   - 顶层序列压成 0 缩进（`\n  - id: ` → `\n- id: `），破坏 `router.load_seed` 契约与
     `tools/datawarehouse/tests/test_data_catalog.py::test_09`。
2. **键错配**：匹配/写入用 `item.get("id")`，但 datasets 段 317/317 全部是 `dataset_id`；
   每次投递走 else 分支追加一条 `id: <team>/<dataset>` 非法条目，schema 与 datasets 段不一致。

## 二、修复实现

- **读**：`ruamel.yaml` round-trip（`YAML()` + `preserve_quotes`），保留注释。
- **写**：不做整文件 re-dump（对真实文件实测，整文件重排会产生 +46/-53 行、46 个 hunk 的无关 diff），
  改为 datasets 段内**外科式拼接**：
  - 新增：仅在 datasets 段末追加一段用 ruamel 序列化的条目（`  - dataset_id:` + 4 空格字段）；
  - 更新：仅替换该条目自身块；
  - 其余字节原样保留 → 注释头与 `  - id: ` 缩进天然不变。
- **dataset_id 口径**：匹配/写入统一走 `dataset_id`（裸名，如 `ts_adj_factor`）。
  **不用** catalog.json 的 `team__dataset`：两层登记 join key 不同，datasets 段被
  dataset_registry / `_by_id` / data_source_health / kpi_report 按裸 dataset_id 查表，混用会全部落空。
- **跨 team 去重**：去重键 = dataset_id；同 dataset_id 同 path → 更新；同 dataset_id 不同 path →
  跨 team 同名冲突 → 不覆盖、返回 False 并告警（登记缺失交由 DATA1 人工合并）。
- **schema**：追加/更新条目至少含 `dataset_id/domain/label/kind/path/owner/registered/exposed/access` 9 字段，
  与 datasets 段一致。
- **owner 兜底**：manifest 无 owner 字段时取 team 大写（席位代号，如 vid1→VID1），再兜底 DATA1，绝不写空壳。
- **domain**：manifest 英文域（registry.DOMAINS）按表落到 datasets 段的 4 个中文资产域
  （quote/finance/...→接口数据；community→开源情报）。
- **幂等**：重投字段未变则不写盘；ruamel 不可用安全跳过（返回 False），**绝不回退 safe_dump**。
- **应急**：保留 `REGISTER_DATASET_CATALOG_ENABLED` kill-switch（默认 True）。

## 三、验证证据

1. 验收测试（工作区，含 CMP-362）：
   `python -m pytest tools/tests/test_data_hub_ingest_gate.py tools/datawarehouse/tests/test_data_catalog.py -q`
   → **53 passed**。
2. 提交版（HEAD，仅 CMP-483、不含 CMP-362）同两文件 → **53 passed**（验证提交内容自洽）。
3. 真实 `data_catalog.yaml` 副本模拟 `vid1/daily_clean` 登记：
   - diff 仅 **+9 行 / -0 行**（新条目）：
     ```
       - dataset_id: daily_clean
         domain: 接口数据
         label: 军情司（VID1）.daily_clean
         kind: dir
         path: quant_backtest\data\_curated\vid1\daily_clean
         owner: VID1
         registered: true
         exposed: false
         access: read_only
     ```
   - `  - id: ` 计数 32→32 不变；无 `\n- id: ` 0 缩进；dataset_id 317→318；注释头保留；
     生产文件 sha256 未变。
   - 第二次登记（幂等）字节完全不变。

## 四、回归用例（`tools/tests/test_data_hub_ingest_gate.py` 新增 7 条）

- `test_register_appends_entry_without_reformatting`：真实格式文件跑 ingest，原字节为前缀、仅追加 1 条；
- `test_register_entry_schema_matches_datasets`：9 字段齐全、owner=T1、domain=接口数据、无 id 键；
- `test_register_idempotent_no_rewrite`：二次登记字节不变；
- `test_ingest_twice_idempotent_for_catalog`：ingest --replace 重投不重复追加；
- `test_register_cross_team_collision_skips`：同名不同 path 不覆盖；
- `test_register_kill_switch_skips`：kill-switch 关时不写；
- `test_register_skips_when_ruamel_missing`：ruamel 缺失安全跳过、不回退 safe_dump。

## 五、次日核对点

- 09:00 `DataHub-SyncRemote02` 跑完后：`git diff agent_platform/catalogs/data_catalog.yaml`
  应仅新增预期条目，不出现整文件重排 / 注释头丢失。
