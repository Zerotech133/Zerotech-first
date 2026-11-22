# -*- coding: utf-8 -*-
"""连接件（C阶段）：多源聚合 + 证据链双源强制。补 confidence.py 上游缺口。

为什么需要（阶段0 P1 实证）
  confidence.py::compute_hop_confidence 只接受一个 dual_source_agree 三值，
  它信任调用方传入的判定，自身不校验这个"双源"到底是不是真的。
  阶段0 首版就是拿"全库两源都有数据"当成"证据链两源互证"喂了 True，
  给了不该给的 ×1.15 增益（conf 虚高）。本连接件把判定权从"调用方口径"
  收回到"证据链真值"，并内置按源配额聚合，杜绝单源霸榜。

定位与红线
  - 纯函数、标准库 only、无 IO；只读取生产 confidence.py 的增益口径参数，
    绝不修改生产模块、不写库、不碰四批人判表/台账/主图/stage/因子出口。
  - 不改人判字段；双源判定是"证据结构事实"，不是 verdict，不构成裁决。

两个核心函数
  aggregate_by_source(items, ...)     按源配额取证据链，保证多源代表
  verify_dual_source(chain, ...)      从证据链本身判 agree ∈ {True,False,None}
  fused_confidence(...)               把 verify 结果喂给生产引擎，产出最终 conf

权威契约（勿改）::
  aggregate_by_source(items, top_n, per_source_cap) -> (selected, meta)
  verify_dual_source(chain, sent_by_src, min_sources) -> verdict dict
  fused_confidence(source_conf, freshness_hours, category, chain,
                   sent_by_src, incident_penalty) -> dict
"""
from __future__ import annotations

import importlib.util

# 生产置信引擎：按绝对路径只读加载，复用其增益参数与传播函数（不改一行生产代码）
_PROD_CONF_PATH = r"C:/项目/老田的AI助手/quant_backtest/strategy_layer/confidence.py"


def _load_prod_confidence():
    spec = importlib.util.spec_from_file_location("confidence_prod_ro", _PROD_CONF_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 缺口① 多源聚合：按源配额轮询取证据，防单源霸榜
# ---------------------------------------------------------------------------
def aggregate_by_source(items, top_n=5, per_source_cap=2, min_sources=2):
    """从已按 S 降序的 items 里按源配额取 top_n 条，保证多源代表。

    算法：轮询各源，每轮每源最多取 per_source_cap 条，直到取满 top_n
    或所有源耗尽。相比"直接取 Top-N"，可防某源互动量大而霸榜。

    Args:
        items: list[dict]，需含 'src' 键，建议已按分数降序（函数不重排）。
        top_n: 证据链目标条数。
        per_source_cap: 单一源最多入选条数。
        min_sources: 期望最少源数（仅用于 meta 提示，不强制伪造来源）。

    Returns:
        (selected, meta)
          selected: 入选条目 list（保持原始相对顺序的轮询结果）
          meta: {top_n, per_source_cap, source_counts, n_sources,
                 quota_satisfied, note}
    """
    top_n = max(0, int(top_n))
    cap = max(1, int(per_source_cap))
    buckets = {}
    order = []  # 源首次出现顺序，保证确定性
    for it in items:
        s = str(it.get("src", "") or "未知源")
        if s not in buckets:
            buckets[s] = []
            order.append(s)
        buckets[s].append(it)

    selected = []
    # 多轮轮询：每轮每源取 1 条，直到满 top_n / 所有桶空
    # 每源累计不超过 cap；cap 通过每源已取计数控制
    taken = {s: 0 for s in order}
    round_idx = 0
    while len(selected) < top_n:
        progressed = False
        for s in order:
            if len(selected) >= top_n:
                break
            if taken[s] >= cap:
                continue
            b = buckets[s]
            pos = taken[s]  # 该源本轮要取的序号（每轮取该源的第 taken 条）
            if pos < len(b):
                selected.append(b[pos])
                taken[s] += 1
                progressed = True
        if not progressed:
            break
        round_idx += 1

    source_counts = {s: taken[s] for s in order if taken[s] > 0}
    n_sources = len(source_counts)
    meta = {
        "top_n": top_n,
        "per_source_cap": cap,
        "source_counts": source_counts,
        "n_sources": n_sources,
        "quota_satisfied": n_sources >= min_sources,
        "note": ("多源达标" if n_sources >= min_sources
                 else "实际源数不足%d，不伪造来源，按真实结构判单源" % min_sources),
    }
    return selected, meta


# ---------------------------------------------------------------------------
# 缺口② 证据链双源强制：判定只认证据链真值，不认"全库覆盖"
# ---------------------------------------------------------------------------
def verify_dual_source(chain, sent_by_src=None, min_sources=2):
    """从证据链 chain 本身判定双源互证结论（三值）。

    核心修正：判定依据是"入选证据链里到底有几个独立源"，而不是
    "全库是否有两源数据"——后者是阶段0 P1 失真的根源。

    Args:
        chain: list[dict]，每项含 'src'；应来自 aggregate_by_source 的 selected。
        sent_by_src: dict{src: int/float}，各源情绪方向合计（正=看多/负=看空）；
            None 时只判"源数"、方向视为未知（ agree 不因方向给增益）。
        min_sources: 认定"双源"所需的最少独立源数。

    Returns:
        verdict dict:
          agree: True 双源且方向一致 / False 双源但方向冲突 / None 单源或方向未知
          sources: 证据链实际源列表
          n_sources: 实际源数
          dual: 是否满足最少的源数
          reason: 人话理由
          gain_eligible: 是否允许 ×1.15 增益（仅 agree=True）
    """
    sources = []
    for it in chain or []:
        s = str(it.get("src", "") or "未知源")
        if s not in sources:
            sources.append(s)
    n = len(sources)
    dual = n >= max(2, int(min_sources))
    if not dual:
        return {
            "agree": None, "sources": sources, "n_sources": n, "dual": False,
            "reason": "证据链仅%d个源(<2)，不给互证增益，按单源中性" % n,
            "gain_eligible": False,
        }
    # 双源成立 → 再看方向
    if not sent_by_src:
        return {
            "agree": None, "sources": sources, "n_sources": n, "dual": True,
            "reason": "证据链含%d源但无方向数据，不给增益（不臆断一致）" % n,
            "gain_eligible": False,
        }
    signs = []
    for s in sources:
        v = float(sent_by_src.get(s, 0) or 0)
        if v > 0:
            signs.append(1)
        elif v < 0:
            signs.append(-1)
        else:
            signs.append(0)
    nz = [x for x in signs if x != 0]
    if len(nz) >= 2 and len(set(nz)) == 1:
        agree = True
        reason = "证据链%d源方向一致(%+d)，允许×1.15增益" % (n, nz[0])
    elif len(nz) >= 2 and len(set(nz)) > 1:
        agree = False
        reason = "证据链%d源方向冲突(%s)，触发×0.7惩罚" % (n, sorted(set(nz)))
    else:
        agree = None
        reason = "证据链%d源但有效方向不足2个，不给增益" % n
    return {
        "agree": agree, "sources": sources, "n_sources": n, "dual": True,
        "reason": reason, "gain_eligible": agree is True,
    }


# ---------------------------------------------------------------------------
# 组合：把校验结果喂给生产引擎
# ---------------------------------------------------------------------------
def fused_confidence(source_conf, freshness_hours, category, chain,
                     sent_by_src=None, incident_penalty=0.0, min_sources=2):
    """多源校验 + 生产置信传播的组合入口。

    Returns:
        dict: {confidence, verdict, prod_params, note}
    """
    prod = _load_prod_confidence()
    verdict = verify_dual_source(chain, sent_by_src, min_sources)
    conf = prod.compute_hop_confidence(
        source_conf=source_conf,
        freshness_hours=freshness_hours,
        category=category,
        dual_source_agree=verdict["agree"],
        incident_penalty=incident_penalty,
    )
    return {
        "confidence": round(conf, 3),
        "verdict": verdict,
        "prod_params": {
            "DUAL_AGREE_BOOST": prod.DUAL_AGREE_BOOST,
            "DUAL_CONFLICT_PENALTY": prod.DUAL_CONFLICT_PENALTY,
            "CONF_FLOOR": prod.CONF_FLOOR,
        },
        "note": "增益判定来自证据链真值(verify_dual_source)，生产引擎只读复用未改",
    }


# ---------------------------------------------------------------------------
# 自测（python evidence_fusion_connector.py 直接跑）
# ---------------------------------------------------------------------------
def _selftest():
    checks = []

    def ck(name, cond):
        checks.append((name, bool(cond)))

    # 缺口①：单源霸榜 → 配额聚合后多源
    many_xq = [{"src": "雪球", "S": 5 - i * 0.1} for i in range(10)]
    few_tgb = [{"src": "淘股吧", "S": 4.5 - i * 0.1} for i in range(3)]
    raw_top5 = (many_xq + few_tgb)[:5]           # 旧口径：直接Top5
    sel, meta = aggregate_by_source(many_xq + few_tgb, top_n=5, per_source_cap=2)
    ck("旧口径单源霸榜", set(x["src"] for x in raw_top5) == {"雪球"})
    ck("聚合后多源", meta["n_sources"] == 2)
    ck("配额上限生效", all(v <= 2 for v in meta["source_counts"].values()))
    ck("达标标记", meta["quota_satisfied"] is True)

    # 缺口②：只认证据链真值
    chain_dual = [{"src": "雪球"}, {"src": "淘股吧"}]
    chain_single = [{"src": "雪球"}, {"src": "雪球"}]
    v1 = verify_dual_source(chain_dual, {"雪球": 3, "淘股吧": 2})
    v2 = verify_dual_source(chain_dual, {"雪球": 3, "淘股吧": -1})
    v3 = verify_dual_source(chain_single, {"雪球": 3})  # 全库或许有两源，但证据链单源
    v4 = verify_dual_source(chain_dual, None)
    ck("双源一致→agree=True", v1["agree"] is True and v1["gain_eligible"])
    ck("双源冲突→agree=False", v2["agree"] is False and not v2["gain_eligible"])
    ck("证据链单源→agree=None", v3["agree"] is None and v3["dual"] is False)
    ck("无方向数据→不给增益", v4["agree"] is None and v4["dual"] is True)

    # 组合：增益只在真双源一致时发生
    f1 = fused_confidence(0.6, 0, "news", chain_dual, {"雪球": 3, "淘股吧": 2})
    f3 = fused_confidence(0.6, 0, "news", chain_single, {"雪球": 3})
    f2 = fused_confidence(0.6, 0, "news", chain_dual, {"雪球": 3, "淘股吧": -1})
    ck("真双源一致 conf=0.69", abs(f1["confidence"] - 0.69) < 1e-9)
    ck("单源中性 conf=0.6", abs(f3["confidence"] - 0.6) < 1e-9)
    ck("冲突惩罚 conf=0.42", abs(f2["confidence"] - 0.42) < 1e-9)

    print("== connector selftest ==")
    for n, p in checks:
        print(("PASS " if p else "FAIL ") + n)
    allpass = all(p for _, p in checks)
    print("== %s (%d/%d) ==" % ("ALL_PASS" if allpass else "HAS_FAIL",
                                sum(1 for _, p in checks if p), len(checks)))
    return allpass


if __name__ == "__main__":
    raise SystemExit(0 if _selftest() else 1)
