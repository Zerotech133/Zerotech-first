# -*- coding: utf-8 -*-
"""军机流转台账幂等写入器（先查后写），替代席位 agent 直接 record-batch-create。

背景（2026-11-22 溯源）：guanyu / ai1 / tianfeng / zhaoyun 四个席位的 cron 会话各自
在 terminal 里临时生成 _tmp_flowcreate.json 再调
`lark-cli base +record-batch-create ... --json @file`，**没有先查流水号**；
CLI 静默失败后 agent 会重试，每次重试都重新 create → 同一流水号被写 2–3 行。

用法：
  python -X utf8 flow_upsert.py --records payload.json                 # dry-run，只报要写几条
  python -X utf8 flow_upsert.py --records payload.json --apply         # 真写（只写库里没有的流水号）
payload.json: {"records": [{"流水号": "...", "摘要": "...", ...}, ...]}  或直接是数组
"""
import argparse, json, os, subprocess, sys, tempfile

LARK = r"C:\Users\t\.local\bin\lark-bin\lark-cli.exe"
# 坑（2026-11-22 实测）：lark-cli 解析 --output 时会跟随 symlink/junction；
# 落在 junction 目录（如 C:\aios 镜像）下的临时路径会报
# "unsafe output path: cannot resolve symlinks"。临时文件一律写系统 TEMP。
WORKDIR = os.environ.get("FLOW_UPSERT_TMP") or tempfile.gettempdir()
DEFAULT_BASE = "BXQ9bOOwWap2HasoaRVcVk3Xnsf"
DEFAULT_TABLE = "tblsstEvKrNwyDwA"
KEY = "流水号"


def cli(args):
    p = subprocess.run([LARK] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise SystemExit("CLI failed rc=%s: %s" % (p.returncode, (p.stderr or p.stdout)[:300]))
    return p.stdout


def cell(v):
    if isinstance(v, list):
        return "|".join([(x.get("text") or x.get("name") or x.get("id") or "") if isinstance(x, dict) else str(x) for x in v])
    if isinstance(v, dict):
        return v.get("text") or ""
    return v


def existing_keys(base, table, identity):
    import time
    nd = os.path.join(WORKDIR, "upsert_existing_%s.ndjson" % time.strftime("%H%M%S"))
    cli(["base", "+record-list", "--base-token", base, "--table-id", table,
         "--as", identity, "--format", "ndjson", "--output", nd, "--limit", "2000"])
    rows = [json.loads(l) for l in open(nd, encoding="utf-8") if l.strip()]
    return {cell(r.get(KEY)) for r in rows}, len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", required=True, help="待写记录 JSON（数组或 {records:[...]}）")
    ap.add_argument("--base-token", default=DEFAULT_BASE)
    ap.add_argument("--table-id", default=DEFAULT_TABLE)
    ap.add_argument("--as", dest="identity", default="user", choices=["user", "bot"])
    ap.add_argument("--apply", action="store_true", help="真写；默认 dry-run")
    a = ap.parse_args()

    payload = json.load(open(a.records, encoding="utf-8"))
    recs = payload if isinstance(payload, list) else payload.get("records", [])
    have, total = existing_keys(a.base_token, a.table_id, a.identity)
    print("库内现有: %d 行 / %d 个唯一%s" % (total, len(have), KEY))

    seen, to_write, skipped = set(), [], 0
    for r in recs:
        k = cell(r.get(KEY))
        if not k:
            print("  SKIP 无%s: %s" % (KEY, json.dumps(r, ensure_ascii=False)[:80]))
            skipped += 1
            continue
        if k in have or k in seen:
            skipped += 1
            continue
        seen.add(k)
        to_write.append(r)

    print("待写 %d 条，跳过 %d 条（库里已存在或批内重复）" % (len(to_write), skipped))
    if not a.apply:
        print("dry-run only; pass --apply to write")
        return 0
    if not to_write:
        print("无需写入")
        return 0

    import time
    out = os.path.join(WORKDIR, "upsert_payload_%s.json" % time.strftime("%H%M%S"))
    # 2026-11-29 实测：lark-cli(1.0.94+) 的 +record-batch-create --json 要求
    # JSON **对象**（create_records 数组），裸数组被拒 "must be a JSON object"。
    json.dump({"create_records": to_write}, open(out, "w", encoding="utf-8"),
              ensure_ascii=False)
    cli(["base", "+record-batch-create", "--base-token", a.base_token, "--table-id", a.table_id,
         "--as", a.identity, "--json", "@" + out])
    after, total2 = existing_keys(a.base_token, a.table_id, a.identity)
    print("写入后: %d 行 / %d 唯一%s（新增 %d）" % (total2, len(after), KEY, total2 - total))
    return 0 if total2 - total == len(to_write) else 1


if __name__ == "__main__":
    raise SystemExit(main())
