# -*- coding: utf-8 -*-
"""
deliverables 双写核对 + pre-commit 闸门（技术强制）。

裁决依据（DOCS_INDEX §七 / 双写文档裁决建议_2026-10-22 §〇）：
  A = C:\\项目\\deliverables            唯一索引根 / 主文档位（主本）
  B = 老田的AI助手\\deliverables       git 归档副本

三条口径（每条都踩过）：
  1 比较必须**先去 CR**再比 —— 否则 CRLF 会被算成内容分歧（实测 230 篇「不同」里 202 篇仅换行）。
  2 遍历**必须递归** —— 只比顶层会漏子目录（实测漏了 9 篇仅换行，全在 训练数据表_20261103/ 下）。
  3 **必须排除二进制** —— `.pyc` 含 CRLF 字节巧合，会让 DIFF 虚高（实测 31 → 剔除 3 篇 pyc 后 28）。

用法：
  python check_deliverables_dual.py                只读核对（递归口径）
  python check_deliverables_dual.py --report <p>   同上 + 写 JSON
  python check_deliverables_dual.py --cmp <a> <b>  两文件三态判定（自测用）
  python check_deliverables_dual.py --staged       pre-commit 用：暂存 deliverables/*
                                                   与根主本去 CR 后不同 -> rc=1
"""
import hashlib, json, os, subprocess, sys, datetime
from pathlib import Path

ROOT_A = r"C:\项目\deliverables"
REPO = r"C:\项目\老田的AI助手"
ROOT_B = os.path.join(REPO, "deliverables")

SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".venv", "venv",
             ".pytest_cache", ".ruff_cache", ".mypy_cache"}
SKIP_EXTS = {".pyc", ".pyo", ".pyd", ".so", ".dll", ".exe",
             ".db", ".sqlite", ".sqlite3", ".parquet", ".feather", ".pkl",
             ".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".bundle",
             ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".bmp",
             ".pdf", ".docx", ".xlsx", ".pptx", ".woff", ".woff2", ".ttf",
             ".mp3", ".mp4", ".wav"}


def digest(p, normalize_cr=True):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            if normalize_cr:
                c = c.replace(b"\r\n", b"\n")
            h.update(c)
    return h.hexdigest()


def is_binary(rel, path):
    if Path(rel).suffix.lower() in SKIP_EXTS:
        return True
    try:
        return b"\x00" in open(path, "rb").read(8192)
    except OSError:
        return True


# 运行快照：内容随每次执行变化，双侧天然不同，不属于"双写分歧"
# 实测：preopen_run_latest.json 根 11-15 / 仓 11-12 的运行输出被判成 61 行 vs 7 行的"真分歧"
RUNTIME_PATTERNS = ("_latest.json", "preopen_run_", "_run_latest", "_status_now.json")


def is_runtime_snapshot(rel):
    low = rel.lower().replace("\\", "/")
    return any(p in low for p in RUNTIME_PATTERNS)


def walk(root):
    out = {}
    for p in Path(root).rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]):
            continue
        out[rel.as_posix()] = p
    return out


def _ts(p):
    return datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M")


def classify():
    la, lb = walk(ROOT_A), walk(ROOT_B)
    same, crlf_only, real, binary, runtime = [], [], [], [], []
    for rel in sorted(set(la) & set(lb)):
        pa, pb = str(la[rel]), str(lb[rel])
        if is_runtime_snapshot(rel):
            runtime.append(rel)
            continue
        if is_binary(rel, pa) or is_binary(rel, pb):
            binary.append(rel)
            continue
        sa, sb = os.path.getsize(pa), os.path.getsize(pb)
        if open(pa, "rb").read() == open(pb, "rb").read():
            same.append(rel)
        elif digest(pa) == digest(pb):
            crlf_only.append(rel)
        else:
            real.append({"path": rel, "a_kb": round(sa / 1024, 1), "b_kb": round(sb / 1024, 1),
                         "a_mtime": _ts(pa), "b_mtime": _ts(pb),
                         "bigger": "A(根)" if sa > sb else "B(仓)"})
    return {"a_count": len(la), "b_count": len(lb),
            "same_bytes": same, "crlf_only": crlf_only, "real_diff": real,
            "binary": binary, "runtime": runtime,
            "only_a": sorted(set(la) - set(lb)), "only_b": sorted(set(lb) - set(la))}


def compare_pair(pa, pb):
    ba, bb = open(pa, "rb").read(), open(pb, "rb").read()
    if ba == bb:
        return "SAME", 0
    if ba.replace(b"\r\n", b"\n") == bb.replace(b"\r\n", b"\n"):
        return "CRLF_ONLY", 0
    return "DIFF", 1


def staged_mode():
    p = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
                       cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace")
    files = [x for x in p.stdout.splitlines() if x.startswith("deliverables/")]
    if not files:
        return 0
    bad = []
    for rel in files:
        name = os.path.basename(rel)
        # 2026-11-24 修：原写法 os.path.join(ROOT_A, rel) 会拼成
        # C:\项目\deliverables\deliverables\w0_cleanup\...（多一层），永远不存在，
        # 然后退化成「同名文件」（ROOT_A/README.md），跨目录误配 → 假阳性拒绝提交。
        # 正确做法：剥掉仓内 deliverables/ 前缀再拼。
        rel_in_root = os.path.relpath(rel, "deliverables") if rel.startswith("deliverables/") else rel
        pa = os.path.join(ROOT_A, rel_in_root.replace("/", os.sep))
        if not os.path.isfile(pa):
            continue   # 根主本没有这个文件（仓内新目录/新文件）：不是双写分歧，直接放行
        pb = os.path.join(REPO, rel.replace("/", os.sep))
        if not (os.path.isfile(pa) and os.path.isfile(pb)):
            continue
        if is_runtime_snapshot(rel) or is_binary(rel, pb):
            continue
        if digest(pa) != digest(pb):
            bad.append((rel, os.path.getsize(pa), os.path.getsize(pb)))
    if not bad:
        return 0
    print("")
    print("=" * 66)
    print("[双写闸门] 提交被拒：仓内副本与根主本内容真的不一致（已排除换行符与二进制）")
    print("=" * 66)
    for rel, sa, sb in bad:
        print("  %s\n    根主本 %d B  vs  仓内 %d B" % (rel, sa, sb))
    print("")
    print("裁决：C:\\项目\\deliverables 是唯一主本，仓内 deliverables/ 是归档副本。")
    print("正确做法：改根目录主本 → 复制过来一起提交。")
    print("临时绕过：git commit --no-verify（留痕，需事后说明理由）")
    print("=" * 66)
    return 1


def main():
    if "--cmp" in sys.argv:
        i = sys.argv.index("--cmp")
        verdict, rc = compare_pair(sys.argv[i + 1], sys.argv[i + 2])
        print("%s  (%d B vs %d B)" % (verdict, os.path.getsize(sys.argv[i + 1]),
                                      os.path.getsize(sys.argv[i + 2])))
        return rc
    if "--staged" in sys.argv:
        return staged_mode()

    r = classify()
    total_same_names = len(r["same_bytes"]) + len(r["crlf_only"]) + len(r["real_diff"]) \
        + len(r["binary"]) + len(r["runtime"])
    print("== deliverables 双写核对（递归口径，去 CR 后比较，排除二进制与运行快照）==")
    print("  A 根主本 %-6d 个文件   C:\\项目\\deliverables" % r["a_count"])
    print("  B 仓副本 %-6d 个文件   老田的AI助手\\deliverables" % r["b_count"])
    print("  同名 %d：字节相同 %d / 仅换行符不同 %d / 真实分歧 %d / 二进制 %d / 运行快照 %d"
          % (total_same_names, len(r["same_bytes"]), len(r["crlf_only"]),
             len(r["real_diff"]), len(r["binary"]), len(r["runtime"])))
    print("  只在 A %d / 只在 B %d" % (len(r["only_a"]), len(r["only_b"])))
    if r["runtime"]:
        print("\n  -- 运行快照（已排除，不计入分歧）%d 篇 --" % len(r["runtime"]))
        for n in r["runtime"]:
            print("    %s" % n)
    if r["crlf_only"]:
        print("\n  -- 仅换行符不同 %d 篇（可安全对齐）--" % len(r["crlf_only"]))
        for n in r["crlf_only"]:
            print("    %s" % n)
    if r["real_diff"]:
        print("\n  -- 真实内容分歧 %d 篇（需人工裁定主本）--" % len(r["real_diff"]))
        for d in r["real_diff"]:
            print("    %-56s %7.1fKB(A) / %7.1fKB(B)  较大=%s" % (d["path"][:56], d["a_kb"], d["b_kb"], d["bigger"]))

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
