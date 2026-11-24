# -*- coding: utf-8 -*-
"""唯一性模型二 · M2-E19「结构饱满」工程刻度（v1，只读判定，不拦截交易）。

对应待定点：M2-E19。本模块只回答一个问题——截至某个可见时点，次级别
结构是否已经「充分展开并形成完成结构」，输出唯一 structure_full 与证据
清单，供模型二进入 3买/类2买 分类之前做闸门。它不生成买卖点、不改变
评分、不写库。

工程刻度（v1 默认，均可通过 cfg 覆盖；这是工程口径，不是新的理论定义）：
· min_bis=5：一个完成的次级别走势类型至少包含「中枢三笔 + 离开笔 +
  回试笔」。笔级近似时这是最低可判形态；不足即视为未展开。
· min_pivots=1：至少一个已完成次级别中枢，且该中枢必须在回试开始前
  已经终结（中枢未定型就谈不上围绕它回试）。
· 回试必须已完成，且完成时点可见；未完成一律不得进入分类。
· 回试必须由一笔确认（存在一笔终点等于回试终点）。
· 强分型与量能是辅助证据：默认只记录、不否决；只有显式打开
  require_strong_fractal / require_volume 才成为硬条件。强分型的具体
  算法属于另一待定点（D-04），本模块只接收调用方结论，不自行发明。
· allow_bi_approx=True 时允许用笔级结构近似「走势类型」，结论标记
  confidence="bi_approx"；关闭且未提供段级结构时记 None（不可判）。

三态语义（沿用工作台铁律）：
· True  = 结构饱满，允许进入模型二分类；
· False = 数据可见且显示结构尚未展开/回试未完成/关系不成立；
· None  = 数据不可判（完全没有笔、缺少回试、或关闭笔级近似且无段级
  数据），绝不计 False，也绝不当作通过。

evaluate(bis, pivots, retrace, asof=None, aux=None, segments=None, cfg=None)
  bis      [{s_dt,e_dt,s_price,e_price,dir}]       dir 1=上笔 -1=下笔
  pivots   [{s_dt,e_dt,zg,zd,n_bi}]                与 chanlun_bi 同口径
  retrace  {s_dt,e_dt,low,high,complete,dir?}      回试（dir 缺省按买类=-1）
  asof     可见截止时点（ISO 字符串，含当日）；None=调用方已自行截断
  aux      {strong_fractal: bool|None, volume_ratio: float|None}
  segments 段级结构列表（提供即视为 strict 置信度；可不传）
  cfg      覆盖 DEFAULTS 的刻度字典

返回：
  {"version","structure_full","blocks_classification","confidence",
   "checks":[{"id","name","passed","detail"}],"evidence":{...},"reason"}
"""

STRUCT_FULL_VERSION = "m2-struct-full-v1"

DEFAULTS = {
    "min_bis": 5,
    "min_pivots": 1,
    "require_retrace_complete": True,
    "require_reverse_bi": True,
    "allow_bi_approx": True,
    "require_strong_fractal": False,
    "require_volume": False,
    "volume_min_ratio": None,
}

REASONS = {
    "data_unavailable": "完全没有可判的次级别笔",
    "no_segment_data": "未提供段级结构且不允许笔级近似",
    "insufficient_bis": "次级别笔数不足，结构尚未展开",
    "no_pivot": "缺少已完成的次级别中枢",
    "pivot_after_retrace": "中枢尚未在回试开始前终结",
    "retrace_missing": "缺少回试结构，无法判定",
    "retrace_incomplete": "回试尚未完成",
    "retrace_end_unconfirmed": "回试终点没有被一笔确认",
    "no_reverse_bi": "回试窗口内没有反向笔",
    "strong_fractal_required": "要求强分型但未满足",
    "volume_required": "要求量能条件但未满足",
}


def _s(v):
    return "" if v is None else str(v)


def _visible(dt, asof):
    """dt 不晚于 asof 即可见；任一端缺失视为不可见。"""
    if dt is None or asof is None:
        return asof is None
    return _s(dt) <= _s(asof)


def _chk(cid, name, passed, detail=None):
    return {"id": cid, "name": name, "passed": bool(passed), "detail": detail}


def _result(structure_full, confidence, checks, evidence, reason=None):
    return {
        "version": STRUCT_FULL_VERSION,
        "structure_full": structure_full,
        "blocks_classification": structure_full is not True,
        "confidence": confidence,
        "checks": checks,
        "evidence": evidence,
        "reason": reason,
    }


def evaluate(bis, pivots, retrace, asof=None, aux=None, segments=None, cfg=None):
    conf = dict(DEFAULTS)
    if cfg:
        conf.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    aux = aux or {}

    # ---- 可见性截断：只用 asof 及之前已终结的笔与中枢 ----
    vis_bis = [b for b in (bis or []) if _visible(b.get("e_dt"), asof)]
    vis_piv = [p for p in (pivots or []) if _visible(p.get("e_dt"), asof)]
    confidence = "strict" if segments else "bi_approx"
    evidence = {
        "asof": asof,
        "n_bis": len(vis_bis),
        "n_pivots": len(vis_piv),
        "dropped_bis": len(bis or []) - len(vis_bis),
        "dropped_pivots": len(pivots or []) - len(vis_piv),
        "last_pivot": None,
        "retrace": None,
        "aux": dict(aux),
    }
    checks = [
        _chk(
            "M2-E19-C1",
            "只用当时可见数据",
            True,
            {"asof": asof, "dropped_bis": evidence["dropped_bis"],
             "dropped_pivots": evidence["dropped_pivots"]},
        )
    ]

    # ---- 数据可判性：没有笔 = None，不记 False ----
    if not vis_bis:
        return _result(None, confidence, checks, evidence, "data_unavailable")
    if confidence == "bi_approx" and not conf["allow_bi_approx"]:
        return _result(None, confidence, checks, evidence, "no_segment_data")

    # ---- C2 笔数：次级别走势的最低展开量 ----
    enough_bis = len(vis_bis) >= conf["min_bis"]
    checks.append(
        _chk("M2-E19-C2", "次级别展开笔数", enough_bis,
             {"need": conf["min_bis"], "got": len(vis_bis)})
    )
    if not enough_bis:
        return _result(False, confidence, checks, evidence, "insufficient_bis")

    # ---- C3 中枢：必须已完成且数量达标 ----
    done_piv = [p for p in vis_piv if int(p.get("n_bi") or 0) >= 3]
    enough_piv = len(done_piv) >= conf["min_pivots"]
    checks.append(
        _chk("M2-E19-C3", "已完成次级别中枢", enough_piv,
             {"need": conf["min_pivots"], "got": len(done_piv)})
    )
    if not enough_piv:
        return _result(False, confidence, checks, evidence, "no_pivot")
    last_piv = done_piv[-1]
    evidence["last_pivot"] = {
        "s_dt": last_piv.get("s_dt"),
        "e_dt": last_piv.get("e_dt"),
        "zg": last_piv.get("zg"),
        "zd": last_piv.get("zd"),
        "n_bi": last_piv.get("n_bi"),
    }

    # ---- C4 回试存在且已完成 ----
    if not retrace or retrace.get("s_dt") is None or retrace.get("e_dt") is None:
        checks.append(_chk("M2-E19-C4", "回试存在", False, None))
        return _result(None, confidence, checks, evidence, "retrace_missing")
    r_dir = retrace.get("dir", -1)
    evidence["retrace"] = {
        "s_dt": retrace.get("s_dt"),
        "e_dt": retrace.get("e_dt"),
        "low": retrace.get("low"),
        "high": retrace.get("high"),
        "dir": r_dir,
        "complete": retrace.get("complete"),
    }
    complete = retrace.get("complete") is True and _visible(retrace.get("e_dt"), asof)
    checks.append(
        _chk("M2-E19-C4", "回试已完成且可见", complete,
             {"complete": retrace.get("complete"), "e_dt": retrace.get("e_dt")})
    )
    if conf["require_retrace_complete"] and not complete:
        return _result(False, confidence, checks, evidence, "retrace_incomplete")

    # ---- C5 中枢必须在回试开始前终结 ----
    pivot_ready = _s(last_piv.get("e_dt")) <= _s(retrace.get("s_dt"))
    checks.append(
        _chk("M2-E19-C5", "中枢先于回试定型", pivot_ready,
             {"pivot_e_dt": last_piv.get("e_dt"), "retrace_s_dt": retrace.get("s_dt")})
    )
    if not pivot_ready:
        return _result(False, confidence, checks, evidence, "pivot_after_retrace")

    # ---- C6 回试由一笔确认，且窗口内存在反向笔 ----
    in_win = [
        b for b in vis_bis
        if _s(b.get("s_dt")) >= _s(retrace.get("s_dt"))
        and _s(b.get("e_dt")) <= _s(retrace.get("e_dt"))
    ]
    confirming = [b for b in in_win if _s(b.get("e_dt")) == _s(retrace.get("e_dt"))]
    reverse = [b for b in in_win if b.get("dir") == r_dir]
    c6 = bool(confirming) and (bool(reverse) or not conf["require_reverse_bi"])
    checks.append(
        _chk("M2-E19-C6", "回试由反向笔确认", c6,
             {"window_bis": len(in_win), "confirming": len(confirming),
              "reverse": len(reverse), "dir": r_dir})
    )
    if not c6:
        return _result(False, confidence, checks, evidence, "retrace_end_unconfirmed")

    # ---- C7/C8 辅助证据：默认只记录，不否决 ----
    sf = aux.get("strong_fractal")
    vr = aux.get("volume_ratio")
    c7 = True if not conf["require_strong_fractal"] else sf is True
    checks.append(
        _chk("M2-E19-C7", "强分型（辅助）", c7,
             {"value": sf, "required": conf["require_strong_fractal"]})
    )
    if not c7:
        return _result(False, confidence, checks, evidence, "strong_fractal_required")

    need_vol = conf["require_volume"] and conf["volume_min_ratio"] is not None
    c8 = True if not need_vol else (vr is not None and vr >= conf["volume_min_ratio"])
    checks.append(
        _chk("M2-E19-C8", "量能（辅助）", c8,
             {"value": vr, "min": conf["volume_min_ratio"], "required": need_vol})
    )
    if not c8:
        return _result(False, confidence, checks, evidence, "volume_required")

    return _result(True, confidence, checks, evidence, None)


def gate(result):
    """模型二分类闸门：只有 structure_full is True 才放行。"""
    return bool(result) and result.get("structure_full") is True
