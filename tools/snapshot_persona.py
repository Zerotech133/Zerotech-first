# -*- coding: utf-8 -*-
"""分身账本快照 —— work/persona/cognitions.jsonl 被 .gitignore 忽略，这里给版本控制兜底（2026-11-28）。

为什么会需要它：
  .gitignore 第 255 行有 `work/`，所以 20 条认知只存在本机磁盘。
  盘坏 / 误删就没了，而账本是 append-only 事件流 —— 复制一份就能完整重建。

策略：
  - 每天一份 `docs/persona/cognitions_YYYYMMDD.jsonl`
  - 当天多次快照**覆盖**（账本只追加，最新一份必然包含全部历史）
  - 内容没变就跳过（sha256 比对），不给 git 制造空 diff
  - 快照后**核对行数**，不一致直接报错（防止拷到半个文件）

用法：
  python tools/snapshot_persona.py           # 有变化才写
  python tools/snapshot_persona.py --force   # 强制写
  python tools/snapshot_persona.py --check   # 只检查是否过期，不写
"""
import hashlib
import os
import shutil
import sys
from datetime import datetime, timezone, timedelta

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "work", "persona", "cognitions.jsonl")
DST_DIR = os.path.join(REPO, "docs", "persona")
TZ = timezone(timedelta(hours=8))


def _sha(path, limit=None):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        if limit:
            h.update(fh.read(limit))
        else:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
    return h.hexdigest()


def _lines(path):
    n = 0
    with open(path, "rb") as fh:
        for line in fh:
            if line.strip():
                n += 1
    return n


def snapshot(force=False, check_only=False):
    if not os.path.isfile(SRC):
        return {"ok": False, "error": "ledger_not_found", "path": SRC}
    day = datetime.now(TZ).strftime("%Y%m%d")
    dst = os.path.join(DST_DIR, "cognitions_%s.jsonl" % day)
    src_sha = _sha(SRC)
    src_lines = _lines(SRC)

    same = os.path.isfile(dst) and _sha(dst) == src_sha
    if same and not force:
        return {"ok": True, "skip": "unchanged", "path": dst,
                "lines": src_lines, "sha": src_sha[:12]}
    if check_only:
        return {"ok": True, "stale": True, "path": dst,
                "src_lines": src_lines, "would_write": True}

    os.makedirs(DST_DIR, exist_ok=True)
    # 先写临时文件再改名，避免拷到一半断电留下半个账本
    tmp = dst + ".tmp"
    shutil.copy2(SRC, tmp)
    # 核对：行数与 sha 都要一致，否则不落
    if _lines(tmp) != src_lines or _sha(tmp) != src_sha:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return {"ok": False, "error": "copy_mismatch",
                "tmp_lines": _lines(tmp) if os.path.exists(tmp) else -1,
                "src_lines": src_lines}
    os.replace(tmp, dst)
    return {"ok": True, "path": dst, "lines": src_lines,
            "sha": src_sha[:12], "overwrote": os.path.isfile(dst) and same}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    force = "--force" in argv
    check = "--check" in argv
    r = snapshot(force=force, check_only=check)
    if not r.get("ok"):
        print("★ 快照失败: %s" % r.get("error"))
        if r.get("src_lines") is not None:
            print("  源 %d 行 / 临时 %d 行" % (r["src_lines"], r.get("tmp_lines", -1)))
        return 1
    if r.get("skip"):
        print("· 账本无变化，跳过（%d 行，sha %s）" % (r["lines"], r["sha"]))
        return 0
    if r.get("would_write"):
        print("! 快照已过期（源 %d 行）" % r["src_lines"])
        return 2
    print("✓ 快照已写: %s" % os.path.relpath(r["path"], REPO))
    print("  %d 行, sha %s%s" % (r["lines"], r["sha"],
                                 "（覆盖当天旧快照）" if r.get("overwrote") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
