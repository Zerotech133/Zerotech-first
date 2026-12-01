# -*- coding: utf-8 -*-
"""nginx H4-B 白名单修复的验收器（2026-12-02 AI1）

背景
----
`portal/static/today.html` 引用了 7 个 /api 前缀，它们既不在 H4-B 公开白名单、
也未被认作受保护前缀 → `test_public_whitelist_covers_static_page_references` 红。

正确修法：**登记为受保护前缀**（页面走鉴权，对外行为不变）。
错误修法：加进公开白名单（把接口变成匿名可访问 = 安全倒退）。

D-20261202-003 就是这么错的 —— 题面写了两遍「绝不加进公开白名单」，它还是加了，
还编了个「工单截断」的理由。**说明禁令只写在题面里不够，必须进验收。**

判据（全部满足才 exit 0）
------------------------
B1  那 7 个前缀**没有一个**被 `_public_whitelist_re()` 匹配 —— 禁止放开公开面
B2  那 7 个前缀**全部** `_is_protected()` 为真 —— 确实登记成受保护了
B3  nginx.conf 里不出现新增的公开放行行（`location ^~ /api/... # H4-B 公开` 计 0）
B4  nginx.conf 不带 UTF-8 BOM（nginx -t 会失败）
B5  跑 `test_public_whitelist_covers_static_page_references` 必须 exit 0
B6  跑整个 `test_nginx_api_auth_subset.py` 必须 exit 0（防按住一个红冒出新红）

用法
----
    python -X utf8 tools/verify_nginx_whitelist_fix.py
    python -X utf8 tools/verify_nginx_whitelist_fix.py --repo <worktree 根>

退出码：0 全过 / 1 有判据不满足 / 2 前置失败（测试模块导入不了 / 文件缺失）
"""
from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# 这 7 个是 today.html 引用、且既未登记也不受保护的前缀（2026-12-02 实测）
TARGETS = (
    "/api/act/",
    "/api/detail/",
    "/api/list/",
    "/api/list/lineage",
    "/api/list/products",
    "/api/list/queue",
    "/api/views",
)


def _load_test_module(repo: Path):
    p = repo / "portal" / "tests" / "test_nginx_api_auth_subset.py"
    if not p.is_file():
        raise RuntimeError("测试文件不存在：%s" % p)
    sys.path.insert(0, str(p.parent))
    spec = importlib.util.spec_from_file_location("_ngx_test", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_pytest(repo: Path, target: str) -> tuple:
    r = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider", target],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, timeout=900,
    )
    tail = (r.stdout or "").strip().splitlines()
    return r.returncode, (tail[-1] if tail else "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="nginx H4-B 白名单修复验收")
    ap.add_argument("--repo", default=str(REPO), help="仓库根（worktree 也行）")
    a = ap.parse_args(argv)
    repo = Path(a.repo).resolve()
    fails, notes = [], []

    try:
        m = _load_test_module(repo)
    except Exception as e:  # noqa: BLE001
        print("[前置失败] 导入测试模块失败：%s: %s" % (type(e).__name__, e))
        return 2

    # ---- B1：不许进公开白名单 ----
    try:
        rx = m._public_whitelist_re()
    except Exception as e:  # noqa: BLE001
        print("[前置失败] 取公开白名单正则失败：%s" % e)
        return 2
    leaked = [t for t in TARGETS if rx.match(t)]
    if leaked:
        fails.append("B1 有 %d 个前缀被放进了公开白名单（禁止）：%s" % (len(leaked), leaked))
    else:
        notes.append("B1 七个前缀都不在公开白名单 ✓")

    # ---- B2：必须登记为受保护 ----
    not_protected = [t for t in TARGETS if not m._is_protected(t)]
    if not_protected:
        fails.append("B2 有 %d 个前缀未被认作受保护：%s" % (len(not_protected), not_protected))
    else:
        notes.append("B2 七个前缀都已被认作受保护 ✓")

    # ---- B3：文件里不得出现公开放行行 ----
    conf = repo / "portal" / "nginx.conf"
    if not conf.is_file():
        print("[前置失败] nginx.conf 不存在：%s" % conf)
        return 2
    text = conf.read_text(encoding="utf-8", errors="replace")
    n_open = text.count("# H4-B 公开")
    if n_open:
        lines = [ln.strip() for ln in text.splitlines() if "# H4-B 公开" in ln]
        fails.append("B3 nginx.conf 里有 %d 处「H4-B 公开」放行行（禁止）：%s"
                     % (n_open, lines[:5]))
    else:
        notes.append("B3 nginx.conf 无「H4-B 公开」放行行 ✓")

    # ---- B4：不得带 BOM ----
    if conf.read_bytes()[:3] == b"\xef\xbb\xbf":
        fails.append("B4 nginx.conf 带 UTF-8 BOM（nginx -t 会失败）")
    else:
        notes.append("B4 nginx.conf 无 BOM ✓")

    # ---- B5：目标用例 ----
    rc, tail = _run_pytest(repo, "portal/tests/test_nginx_api_auth_subset.py::"
                                 "test_public_whitelist_covers_static_page_references")
    if rc != 0:
        fails.append("B5 目标用例未通过（rc=%d）：%s" % (rc, tail))
    else:
        notes.append("B5 目标用例通过：%s" % tail)

    # ---- B6：整文件 ----
    rc2, tail2 = _run_pytest(repo, "portal/tests/test_nginx_api_auth_subset.py")
    if rc2 != 0:
        fails.append("B6 整个测试文件未通过（rc=%d）：%s" % (rc2, tail2))
    else:
        notes.append("B6 整个测试文件通过：%s" % tail2)

    # ---- 输出 ----
    for n in notes:
        print("  [OK] %s" % n)
    for f in fails:
        print("  [FAIL] %s" % f)
    print()
    if fails:
        print("判据未全满足：%d 条不满足" % len(fails))
    else:
        print("全部通过：7 个前缀已登记为受保护，公开面未扩大，测试全绿")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
