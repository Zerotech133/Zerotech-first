"""用 D2 十条的真实标注集验证 jev_chain_consistency 检测器。

D2 十条是本轮已定案的真实缺陷（云端 deepseek-v4-flash 逐条独立复核 + INTEL0 判读一致）：
  - 修正前 reason：已知存在硬冲突(5)或因果倒置(5) ⇒ 期望被判为 L0 或 L1
  - 修正后 reason：已知自洽 ⇒ 期望被判为 L3

这构成一个**独立于检测器作者**的标注集，可检出过拟合与漏判。
"""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(r"C:\aios\tools")))
sys.stdout.reconfigure(encoding="utf-8")

from jev_chain_consistency import analyze  # noqa: E402
from jev_backup_paths import BAK_D2  # noqa: E402

DB = r"C:\aios\news_collector\news.db"

# D2 十条：id → (kind, 期望修正后 reason)
FIXED = {
    "sina:5116103": ("reason",
        "储气库关闭将收紧天然气供应弹性，冬季补库需求下气价偏强，利好商品市场。"),
    "sina:5120687": ("reason",
        "定增扩大股本供给，对现有股东摊薄，短期对股价偏空。"),
    "sina:5132969": ("bias",
        "伊朗剩余原油库存增加提升全球供应预期，供给宽松压制油价，短期对油价偏空。"),
    "sina:5136604": ("bias",
        "出口限制放宽属政策类，供应增加方向对价格偏空，但无明确A股标的与可观察渠道，按传导门判中性。"),
    "world:cnbc:e3e17cab66f92a5c": ("bias",
        "俄罗斯柴油供应增加将提升市场供给预期，供给宽松压制油价，对油价构成利空压力。"),
    "wsc:3171019": ("bias",
        "管道重启使原油供应恢复，供给增加压制油价，对原油价格偏空。"),
    "wsc:3173465": ("bias",
        "释放战略柴油储备增加市场供给，方向对油价偏空，但属政策类无明确A股标的，按传导门判中性。"),
    "wsc:3174829": ("reason",
        "新股发行扩大股本供给，对现有股东摊薄，短期对股价偏空。"),
    "wsc:3175023": ("bias",
        "供给增加压制大宗商品价格，方向对整体偏空，但无明确A股标的与可观察渠道，按传导门判中性。"),
    "wsc:3175847": ("bias",
        "剥离 Costa 业务优化资产负债表、释放现金流并聚焦主业，对可口可乐股价偏正面。"),
}


def main():
    bak = sqlite3.connect("file:%s?mode=ro" % BAK_D2, uri=True)
    cur = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)

    print("=" * 78)
    print("验证集：D2 十条修正前 reason（期望 L0/L1）")
    print("=" * 78)
    miss_before = []
    for nid, (kind, new_reason) in sorted(FIXED.items()):
        r = bak.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()
        oj = json.loads(r[0]) if r and r[0] else {}
        old_reason = oj.get("reason")
        old_bias = oj.get("bias")
        res = analyze(old_reason, old_bias)
        bad = res["level"] in ("L0", "L1")
        if not bad:
            miss_before.append((nid, old_bias, res))
        print("%-6s %-28s bias=%-8s -> %-4s %s"
              % ("OK" if bad else "MISS", nid, old_bias, res["level"], res["detail"][:60]))
        print("       old reason: %s" % (old_reason or "")[:70])

    print()
    print("=" * 78)
    print("验证集：D2 十条修正后 reason（期望 L3）")
    print("=" * 78)
    false_pos = []
    for nid, (kind, new_reason) in sorted(FIXED.items()):
        r = cur.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()
        oj = json.loads(r[0]) if r and r[0] else {}
        cur_reason = oj.get("reason")
        cur_bias = oj.get("bias")
        res = analyze(cur_reason, cur_bias)
        ok = res["level"] == "L3"
        if not ok:
            false_pos.append((nid, cur_bias, res))
        print("%-6s %-28s bias=%-8s -> %-4s %s"
              % ("OK" if ok else "FP", nid, cur_bias, res["level"], res["detail"][:60]))
        print("       new reason: %s" % (cur_reason or "")[:70])

    print()
    print("=" * 78)
    print("结论：修正前漏判 %d 条 / 修正后误报 %d 条" % (len(miss_before), len(false_pos)))
    for nid, b, res in miss_before:
        print("  MISS %s bias=%s %s | %s" % (nid, b, res["level"], res["detail"]))
    for nid, b, res in false_pos:
        print("  FP   %s bias=%s %s | %s" % (nid, b, res["level"], res["detail"]))
    return 0 if not miss_before and not false_pos else 1


if __name__ == "__main__":
    sys.exit(main())
