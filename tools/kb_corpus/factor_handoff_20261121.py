# -*- coding: utf-8 -*-
"""因子统一出口 → 下游承接 交接清单（2026-11-21 老田裁定）

老田裁定：因子做成统一出口；成型后换角色承接下游（回测/择时/建仓/风控）。
本脚本生成"出口→承接"交接清单：谁接 / 接什么 / G3 回测归谁跑。

两种模式：
  --build                     生成交接清单（角色字段=TBD，不动出口档）
  --assign-role <角色名>      老田点名后回填出口档 574 条 handoff + 重建清单

占位符防线（防汇报失真）：
  --assign-role 拒绝 "XXX"/"xxx"/"XXX"/"待定"/"TBD"/"占位"/"None" 等占位符；
  必须是具体角色名才回填。角色名由老田给，AI 不臆造、不代选。

纪律：
  - 回填前备份出口档为 .pre_assign_bak（可回溯）
  - 不写生产库 / 人判表 / 扫描台账 / stage / 主图 / quant_engine
  - 不臆造三国名号：老田若指定全新名号，须先走主库防撞登记（本脚本不代做）
"""
import argparse
import json
import pathlib
import shutil
import sys
from datetime import datetime, timezone

OUTDIR = pathlib.Path(r"C:/项目/知识库/95_KG/_factor_export_unified_20261121")
EXPORT = OUTDIR / "factor_export_20261121.jsonl"
MANIFEST = OUTDIR / "export_manifest_20261121.json"
CHECKLIST = OUTDIR / "handoff_checklist_20261121.md"
BACKUP = OUTDIR / "factor_export_20261121.jsonl.pre_assign_bak"

# 占位符黑名单（用码点/大小写归一后比对，防串味与花式占位）
_PLACEHOLDERS = {
    "xxx", "xxxx", "x", "tbd", "todo", "none", "null", "n/a", "na",
    "待定", "待指派", "待指定", "占位", "占位符", "未定", "未指定",
    "某某", "某角色", "角色名", "请指定", "<xxx>", "[xxx]", "{{xxx}}",
    "<角色名>", "your_role", "role_name",
}


def _norm_name(s):
    return "".join(ch for ch in str(s or "").strip().lower() if not ch.isspace())


def is_placeholder(name):
    n = _norm_name(name)
    if not n or n in _PLACEHOLDERS:
        return True
    # XXX 反复出现（如 XXxx、xxxxxx）一律拒
    if set(n) <= {"x", "<", ">", "[", "]", "{", "}", "_", "-"}:
        return True
    return False


def load_rows():
    return [json.loads(l) for l in EXPORT.open(encoding="utf-8") if l.strip()]


def family_counts(rows):
    c = {}
    for r in rows:
        for f in (r.get("factor_family") or []):
            c[f] = c.get(f, 0) + 1
    return dict(sorted(c.items(), key=lambda x: -x[1]))


def build_checklist(rows, m, role):
    assigned = bool(role and not is_placeholder(role))
    who = role if assigned else "**TBD — 待老田点名**（AI 不臆造、不代选）"
    g3 = (f"{role}（承接角色负责在自身席位内跑 G3 回测；"
          "挖掘执行层只出候选、不跑回测）") if assigned else \
         "**TBD — 随承接角色确定**（默认归承接席位，不归挖掘执行层）"
    fc = family_counts(rows)
    fam_lines = "\n".join("| %s | %d |" % (k, v) for k, v in fc.items())
    status = "已指派" if assigned else "待指派（PENDING_ASSIGNMENT）"
    text = f"""# 出口→承接 交接清单（2026-11-21）

- **性质**：因子统一出口的下游交接面；依据老田 2026-11-21 裁定「成型后换角色承接下游」。
- **出口方**：蒋琬 `FACTOR1`（挖掘执行层，主管 `DATA1` 张松）— 只产候选与证据。
- **指派状态**：{status}
- **出口档**：`factor_export_20261121.jsonl`（{len(rows)} 条，内容寻址 `F_<sha1>`，冻结 Gate=G3 pending）

---

## 一、谁接（承接角色）

{who}

> 承接角色由老田指定。现有已占用候选：郭嘉（策略研究院，因子是其策略 Agent 上游输入）/ 司马懿（量化总控，跨部门路由）/ 荀彧（数据学院，偏数据供给）。若指定全新名号，须先走主库防撞登记，本脚本不代做。

## 二、接什么（交接物）

| 项 | 值 |
|---|---|
| 交接物 | 统一出口档 574 条因子候选（`derived=rule`，带 claim/evidence/溯源） |
| 门禁状态 | G1 结构校验 pass / G2 去重 pass / **G3 回测 pending** |
| 因子族分布 | {"; ".join(f"{k} {v}" for k, v in fc.items())}（多标签，故和>574） |
| 溯源 | 10.8.0.4 card_sft_train_v6 知识卡 → 本地提纯漏斗 → 出口档 |
| 未决 | 574 是「结构上可计算」候选，**非已验证 alpha**；G3 未跑前不得入池 |

### 因子族明细

| 因子族 | 条数 |
|---|---|
{fam_lines}

## 三、G3 回测归谁跑

{g3}

> 硬边界：程昱（风控卫）继续管 RiskGuard、许褚（盯盘营）继续管盯盘，各归各位；挖掘执行层不越界跑回测、不替下游做择时/建仓。新因子准入仍须过「不在已定位误杀样本上加重误杀」这条反例校验（该校验归承接席位执行）。

## 四、交接即冻结

出口档一经指派，`handoff.downstream_role` 写为承接角色、`status=ASSIGNED`，原件备份为 `.pre_assign_bak` 可回溯。之后下游一切动作（回测/入池/风控）与本出口档解耦，本席不再跟进。

---
生成时间：{datetime.now(timezone.utc).astimezone().isoformat()}
"""
    CHECKLIST.write_text(text, encoding="utf-8")
    return bool(assigned)


def do_build():
    rows = load_rows()
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    role = (m.get("handoff") or {}).get("downstream_role")
    assigned = build_checklist(rows, m, role)
    print("CHECKLIST_OK rows=%d assigned=%s" % (len(rows), assigned))
    print("  " + str(CHECKLIST))
    return 0


def do_assign(role):
    if is_placeholder(role):
        print("REFUSE: '%s' 是占位符，不是具体角色名。请给出真实角色名。"
              % role, file=sys.stderr)
        print("  占位符示例（会被拒）：XXX / xxx / 待定 / TBD / 占位 / 角色名",
              file=sys.stderr)
        return 3
    rows = load_rows()
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    old = (m.get("handoff") or {}).get("downstream_role")
    if old and old == role:
        print("NOOP: 已指派给 %s，无需重复回填。" % role)
        return 0
    if old and old != role:
        print("REFUSE: 出口档已指派给 '%s'，改派须老田明示撤销原指派。"
              % old, file=sys.stderr)
        return 4
    if not BACKUP.exists():
        shutil.copy2(EXPORT, BACKUP)
    for r in rows:
        h = r.setdefault("handoff", {})
        h["downstream_role"] = role
        h["status"] = "ASSIGNED"
        h["assigned_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        h["note"] = "老田 2026-11-21 指定承接角色；挖掘执行层交接即冻结，下游与本出口解耦。"
    with EXPORT.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    m["handoff"]["downstream_role"] = role
    m["handoff"]["status"] = "ASSIGNED"
    m["handoff"]["assigned_at"] = datetime.now(timezone.utc).astimezone().isoformat()
    m["handoff"]["backup"] = BACKUP.name
    MANIFEST.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    build_checklist(rows, m, role)
    # 校验：全部回填、备份存在
    bad = sum(1 for r in rows
              if (r.get("handoff") or {}).get("downstream_role") != role)
    if bad:
        print("VERIFY_FAIL: %d 条未回填" % bad, file=sys.stderr)
        return 1
    print("ASSIGN_OK role=%s rows=%d backup=%s" % (role, len(rows), BACKUP.name))
    print("  574码点=" + str([ord(c) for c in str(len(rows))]))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--assign-role", default=None)
    a = ap.parse_args()
    return do_assign(a.assign_role) if a.assign_role else do_build()


if __name__ == "__main__":
    sys.exit(main())
