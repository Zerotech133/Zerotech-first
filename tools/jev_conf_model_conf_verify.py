"""#467 conf → model_conf 双读兼容验收器。

判据
----
V1 analysis/intraday_watch.py 存在 _jev_conf() 统一读取器
V2 读侧双读语义正确：model_conf 优先、缺失回落 conf
V3 两处消费点已改用 _jev_conf()（不再直读 jev.get("conf")）
V4 坏值处理：非有限值 / 非数值 / None 一律 None（不得变成信号）
V5 news_collector/news_ai.py 写侧双写（model_conf + conf 镜像）仍在
V6 回填工具存在且 --drop-conf 显式拒绝（#467 裁定：暂不硬删）
V7 回填工具 dry-run 分类自洽（both/conf_only/neither 互斥且完备）
V8 存量现状统计与工具输出一致

用法：
  python jev_conf_model_conf_verify.py
"""
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path("C:/aios")
IW = ROOT / "analysis" / "intraday_watch.py"
NAI = ROOT / "news_collector" / "news_ai.py"
BF = ROOT / "tools" / "jev_conf_model_conf_backfill.py"
DB = "C:/aios/news_collector/news.db"
PY = "C:/Program Files/Python311/python.exe"

results = []


def ck(vid, name, ok, detail=""):
    results.append((vid, name, bool(ok), detail))
    return bool(ok)


def main():
    # ── V1 _jev_conf 存在 ──
    src = IW.read_text(encoding="utf-8")
    ck("V1", "intraday_watch.py 存在 _jev_conf() 读取器",
       "def _jev_conf(" in src)

    # ── V2 双读语义（实跑） ──
    sys.path.insert(0, str(ROOT))
    try:
        from analysis import intraday_watch as IW_MOD
    except Exception as e:
        ck("V2", "导入 intraday_watch", False, str(e))
        IW_MOD = None
    if IW_MOD:
        cases = [
            ({"model_conf": 0.85, "conf": 0.60}, 0.85, "model_conf 优先"),
            ({"conf": 0.60}, 0.60, "存量回落 conf"),
            ({"model_conf": 0.0, "conf": 0.9}, 0.0, "model_conf=0 不回落"),
            ({"model_conf": None, "conf": 0.5}, 0.5, "model_conf=None 回落"),
            ({"model_conf": "0.75"}, 0.75, "字符串转 float"),
        ]
        bad = []
        for jev, want, desc in cases:
            got = IW_MOD._jev_conf(jev)
            ok = (got is not None and want is not None
                  and abs(got - want) < 1e-9)
            if not ok:
                bad.append("%s: want=%s got=%s" % (desc, want, got))
        ck("V2", "双读语义正确（model_conf 优先 / 回落 conf）", not bad, str(bad))

        # ── V4 坏值处理 ──
        badcases = [({}, None), (None, None), ({"conf": "bad"}, None),
                    ({"model_conf": float("nan")}, None),
                    ({"model_conf": float("inf")}, None)]
        bad4 = []
        for jev, want in badcases:
            got = IW_MOD._jev_conf(jev)
            if got is not None:
                bad4.append("%s -> %s" % (jev, got))
        ck("V4", "坏值/缺字段一律 None（不得变成信号）", not bad4, str(bad4))

    # ── V3 两处消费点已改用 _jev_conf ──
    #   注意：_jev_conf 函数体内部本就有一处 jev.get("conf")（回落逻辑，
    #   那是正确实现），故判据必须排除函数定义体，只查函数外的消费点。
    n_jev_conf = len(re.findall(r"_jev_conf\(jev\)", src))
    body_start = src.find("def _jev_conf(")
    body_end = src.find("\ndef ", body_start + 1) if body_start >= 0 else -1
    outside = src[:body_start] + (src[body_end:] if body_end > 0 else "")
    n_direct = len(re.findall(r'jev\.get\("conf"\)', outside))
    ck("V3", "消费点已改用 _jev_conf（使用 %d 处 / 函数外直读 conf %d 处）"
       % (n_jev_conf, n_direct),
       n_jev_conf >= 2 and n_direct == 0,
       "函数外直读 conf 残留 %d 处" % n_direct)

    # ── V5 写侧双写仍在 ──
    nai = NAI.read_text(encoding="utf-8")
    ck("V5", "news_ai.py 写侧双写（model_conf + conf 镜像）仍在",
       'd.get("model_conf", d.get("conf"))' in nai
       and 'd["conf"] = conf' in nai)

    # ── V6 回填工具存在且拒绝硬删 ──
    ck("V6", "回填工具 jev_conf_model_conf_backfill.py 存在", BF.exists())
    if BF.exists():
        bfsrc = BF.read_text(encoding="utf-8")
        ck("V6b", "工具含 --drop-conf 显式拒绝逻辑",
           "--drop-conf" in bfsrc and "REFUSE" in bfsrc)
        p = subprocess.run([PY, str(BF), "--drop-conf"], capture_output=True,
                           text=True, timeout=120, encoding="utf-8",
                           errors="replace")
        ck("V6c", "--drop-conf 实跑返回拒绝（rc=2）",
           p.returncode == 2 and "REFUSE" in (p.stdout or ""),
           "rc=%s out=%s" % (p.returncode, (p.stdout or "")[:120]))

    # ── V7/V8 dry-run 分类自洽 + 与存量一致 ──
    if BF.exists():
        p = subprocess.run([PY, str(BF), "--limit", "3000"],
                           capture_output=True, text=True, timeout=300,
                           encoding="utf-8", errors="replace")
        out = p.stdout or ""
        vals = {}
        for line in out.splitlines():
            m = re.match(r"\s{2}(\w+)\s+(\d+)\s*$", line)
            if m:
                vals[m.group(1)] = int(m.group(2))
        if vals:
            ck("V7", "dry-run 分类互斥完备（both+conf_only+neither == parse_ok）",
               vals.get("both", 0) + vals.get("conf_only", 0)
               + vals.get("neither", 0) == vals.get("parse_ok", -1),
               "both=%s conf_only=%s neither=%s parse_ok=%s"
               % (vals.get("both"), vals.get("conf_only"),
                  vals.get("neither"), vals.get("parse_ok")))
            ck("V7b", "dry-run 无解析失败", vals.get("parse_bad", 1) == 0,
               "parse_bad=%s" % vals.get("parse_bad"))
            ck("V7c", "dry-run model_conf 值与 conf 一致（无镜像分歧）",
               vals.get("value_mismatch", 1) == 0,
               "value_mismatch=%s" % vals.get("value_mismatch"))
        else:
            ck("V7", "dry-run 输出可解析", False, out[:200])

    # ── V8 独立复算存量现状（不信工具自报） ──
    con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
    try:
        tot = conf = mc = both = neither = 0
        for (j,) in con.execute("SELECT jev FROM news WHERE jev IS NOT NULL AND jev!=''"):
            tot += 1
            try:
                d = json.loads(j)
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            c = "conf" in d
            m = "model_conf" in d
            conf += 1 if c else 0
            mc += 1 if m else 0
            if c and m:
                both += 1
            elif not c and not m:
                neither += 1
        ck("V8", "独立复算存量：total=%d conf=%d model_conf=%d both=%d neither=%d"
           % (tot, conf, mc, both, neither),
           tot > 0 and conf == tot and both == mc and neither == 0,
           "tot=%d conf=%d mc=%d both=%d neither=%d" % (tot, conf, mc, both, neither))
        ck("V8b", "存量 100% 有 conf（兼容镜像完整）、model_conf 为新判小批量",
           conf == tot and 0 < mc < tot,
           "conf=%d/%d mc=%d" % (conf, tot, mc))
    finally:
        con.close()

    npass = sum(1 for r in results if r[2])
    print("=" * 78)
    print("#467 conf → model_conf 双读兼容验收")
    print("=" * 78)
    for vid, name, ok, detail in results:
        print("  %-6s %-4s %s" % (vid, "PASS" if ok else "FAIL", name))
        if detail and not ok:
            print("         %s" % detail)
    print()
    print("通过 %d / %d" % (npass, len(results)))
    return 0 if npass == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
