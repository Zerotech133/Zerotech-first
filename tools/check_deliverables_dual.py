# -*- coding: utf-8 -*-
"""
deliverables 双写核对 + pre-commit 闸门（技术强制）。

裁决依据（DOCS_INDEX §七 / 双写文档裁决建议_2026-10-22 §〇）：
  A = C:\\项目\\deliverables            唯一索引根 / 主文档位（主本）
  B = 老田的AI助手\\deliverables       git 归档副本

重要口径（2026-11-23 实测）：同名文件 427 篇里 202 篇只是 CRLF 差异，
内容等价；真实内容分歧只有 28 篇。所以比较必须**先去 CR 再比**，否则闸门会天天误伤。

用法：
  python check_deliverables_dual.py                只读核对（打印分类）
  python check_deliverables_dual.py --report <p>   同上 + 写 JSON
  python check_deliverables_dual.py --staged       pre-commit 用：暂存的 deliverables/* 
                                                   与根主本去 CR 后不同 -> rc=1
"""
import hashlib, json, os, subprocess, sys, datetime

ROOT_A = r"C:\项目\deliverables"
REPO = r"C:\项目\老田的AI助手"
ROOT_B = os.path.join(REPO, "deliverables")


def digest(p, normalize_cr=True):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            if normalize_cr:
                c = c.replace(b"\r\n", b"\n")
            h.update(c)
    return h.hexdigest()


def _ts(p):
    return datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M")


def classify():
    a = {f for f in os.listdir(ROOT_A) if os.path.isfile(os.path.join(ROOT_A, f))}
    b = {f for f in os.listdir(ROOT_B) if os.path.isfile(os.path.join(ROOT_B, f))}
    both = sorted(a & b)
    same, crlf_only, real = [], [], []
    for n in both:
        pa, pb = os.path.join(ROOT_A, n), os.path.join(ROOT_B, n)
        if digest(pa) == digest(pb):
            # 去 CR 相同；再看是否字节相同
            if open(pa, "rb").read() == open(pb, "rb").read():
                same.append(n)
            else:
                crlf_only.append(n)
        else:
            real.append({
                "name": n,
                "a_kb": round(os.path.getsize(pa) / 1024, 1),
                "b_kb": round(os.path.getsize(pb) / 1024, 1),
                "a_mtime": _ts(pa), "b_mtime": _ts(pb),
                "bigger": "A(根)" if os.path.getsize(pa) > os.path.getsize(pb) else "B(仓)",
            })
    return {"a_count": len(a), "b_count": len(b), "both": len(both),
            "same_bytes": same, "crlf_only": crlf_only, "real_diff": real,
            "only_a": sorted(a - b), "only_b": sorted(b - a)}


def staged_mode():
    p = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
                       cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace")
    files = [x for x in p.stdout.splitlines() if x.startswith("deliverables/")]
    if not files:
        return 0
    bad = []
    for rel in files:
        name = os.path.basename(rel)
        pa = os.path.join(ROOT_A, name)
        pb = os.path.join(REPO, rel.replace("/", os.sep))
        if not (os.path.isfile(pa) and os.path.isfile(pb)):
            continue
        if digest(pa) != digest(pb):          # 去 CR 后仍不同 -> 真分歧
            bad.append((rel, os.path.getsize(pa), os.path.getsize(pb)))
    if not bad:
        return 0
    print("")
    print("=" * 66)
    print("[双写闸门] 提交被拒：仓内副本与根主本内容真的不一致（已排除换行符差异）")
    print("=" * 66)
    for rel, sa, sb in bad:
        print("  %s\n    根主本 %d B  vs  仓内 %d B" % (rel, sa, sb))
    print("")
    print("裁决：C:\\项目\\deliverables 是唯一主本，仓内 deliverables/ 是归档副本。")
    print("正确做法：改根目录主本 → 复制过来一起提交。")
    print("临时绕过：git commit --no-verify（留痕，需事后说明理由）")
    print("=" * 66)
    return 1


def compare_pair(pa, pb):
    """三态判定：SAME / CRLF_ONLY / DIFF。供 --cmp 自测与文档化使用。"""
    ba = open(pa, "rb").read()
    bb = open(pb, "rb").read()
    if ba == bb:
        return "SAME", 0
    if hashlib.md5(ba.replace(b"\r\n", b"\n")).hexdigest() == \
       hashlib.md5(bb.replace(b"\r\n", b"\n")).hexdigest():
        return "CRLF_ONLY", 0
    return "DIFF", 1


def main():
    if "--cmp" in sys.argv:
        i = sys.argv.index("--cmp")
        pa, pb = sys.argv[i + 1], sys.argv[i + 2]
        verdict, rc = compare_pair(pa, pb)
        print("%s  (%d B vs %d B)" % (verdict, os.path.getsize(pa), os.path.getsize(pb)))
        return rc
    if "--staged" in sys.argv:
        return staged_mode()

    r = classify()
    print("== deliverables 双写核对（口径：去 CR 后比较）==")
    print("  A 根主本 %-6d 个顶层文件   C:\\项目\\deliverables" % r["a_count"])
    print("  B 仓副本 %-6d 个顶层文件   老田的AI助手\\deliverables" % r["b_count"])
    print("  同名 %d：字节相同 %d / 仅换行符不同 %d / 真实内容分歧 %d"
          % (r["both"], len(r["same_bytes"]), len(r["crlf_only"]), len(r["real_diff"])))
    print("  只在 A %d / 只在 B %d" % (len(r["only_a"]), len(r["only_b"])))
    if r["real_diff"]:
        print("\n  -- 真实内容分歧 %d 篇（需人工裁定主本）--" % len(r["real_diff"]))
        for d in r["real_diff"]:
            print("    %-56s %7.1fKB(A) / %7.1fKB(B)  较大=%s" % (d["name"][:56], d["a_kb"], d["b_kb"], d["bigger"]))

    rp = None
    for i, a in enumerate(sys.argv):
        if a == "--report" and i + 1 < len(sys.argv):
            rp = sys.argv[i + 1]
    if rp:
        with open(rp, "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False, indent=1)
        print("\n清单已写: %s" % rp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
