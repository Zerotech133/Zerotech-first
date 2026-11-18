"""打包 projects 三仓，供 backup_daily.ps1 调用。

用法：
    tar_projects.py <src_dir> <out_tar_gz> [exclude1,exclude2] [include1,include2]

第 4 参数 include 非空时，只打包这些顶层项（白名单优先于 exclude）。
中文路径用白名单更可靠——exclude 靠模式匹配，中文经命令行传递易出错。
"""
from __future__ import annotations

import sys
import tarfile
import time
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: tar_projects.py <src> <out> [exclude,...] [include,...]", file=sys.stderr)
        return 2
    src = Path(sys.argv[1])
    out = Path(sys.argv[2])

    def _split(v):
        """逗号分隔转 tuple；'-' 是调用方用来占位的空标记，必须当空串处理。

        2026-11-18 修复（审计 t47 发现 P0 回归）：
          backup_daily.ps1 为避免 PowerShell 吃掉空参数，传 '-' 作占位。
          但本脚本原来只按逗号切分，'-' 会变成 includes=('-',) 非空，
          于是走 INCLUDE 分支去找 src/'-'（不存在）→ 打出 98 字节空包、
          0 成员、rc=0 假成功。三个仓（deliverables/intel-kg/t-engine）
          全都是 Exclude=@() + 默认 include='-'，因此三个仓都会变空包，
          而唯一的兜底判据 size>1024 报出的 FAIL 与已知的假 FAIL 形态相同，
          极容易被当误报忽略。
        """
        if not v:
            return tuple()
        return tuple(x for x in v.split(",") if x and x != "-")

    excludes = _split(sys.argv[3] if len(sys.argv) > 3 else "")
    includes = _split(sys.argv[4] if len(sys.argv) > 4 else "")

    if not src.is_dir():
        print(f"[fail] 源不存在: {src}", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)

    mode = "INCLUDE" if includes else "EXCLUDE"
    print(f"[mode] {mode}  include={list(includes)}  exclude={list(excludes)}")

    t0 = time.time()
    n = 0

    def flt(ti):
        nonlocal n
        name = ti.name.lstrip("./")
        top = name.split("/")[0] if name else ""
        if includes:
            # 白名单：只保留 include 里的顶层项（及其子项）
            if top not in includes:
                return None
        else:
            for p in excludes:
                if name.startswith(p) or top == p:
                    return None
        if ti.isfile():
            n += 1
        return ti

    try:
        if includes:
            # 白名单模式：逐个 add，避免递归遍历整个源树
            with tarfile.open(out, "w:gz", compresslevel=1) as tf:
                for inc in includes:
                    p = src / inc
                    if not p.exists():
                        print(f"[warn] 不存在，跳过: {inc}")
                        continue
                    tf.add(str(p), arcname=inc, filter=flt, recursive=True)
        else:
            with tarfile.open(out, "w:gz", compresslevel=1) as tf:
                tf.add(str(src), arcname=".", filter=flt, recursive=True)
    except Exception as e:
        print(f"[fail] {type(e).__name__}: {e}", file=sys.stderr)
        return 1

    mb = out.stat().st_size / 1024 / 1024
    print(f"[ok] {out.name} {mb:.1f}MB files={n} {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
