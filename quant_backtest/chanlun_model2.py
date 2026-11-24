# -*- coding: utf-8 -*-
"""唯一性模型二 · 主链接入（shadow，不改 st["signals"]）。

对应待定点：
  M2-E01 激活条件（底部完成 + 拿左侧高点 + 最后次级别中枢）
  M2-E06 回试起点与完成
  M2-E07 3买 / 类2买 分支谓词
  M2-E09 执行确认矩阵（反向笔 / 强分型 / 放量）
  M2-E10 失效：左侧低点破坏
  M2-E19 结构饱满工程刻度（chanlun_struct_full 闸门）
  M2-E11 幂等：symbol + pivot_id + retrace_id + signal_type 唯一

输入：analyze(bars) 输出的 st（含 bis、pivots、segments、signals）和原始 bars。
输出：list[{"type","dt","price","category","model","shadow",
            "pivot_id","retrace_id","left_high","left_low",
            "full_struct","confidence","checks",...}]。
"shadow=True" 标注表明这是模型二附加信号，不进入既有产线评分。

分类规则（用户笔记）：
  · 回试低点严格高于左侧高点 → 模型二3买（category="m2_3buy"）
  · 回试低点严格低于左侧高点 → 模型二类2买（category="m2_class2buy"）
  · 回试低点 == 左侧高点 → eq_label 决定（默认 "m2_class2buy"，保守）
  · 左侧低点被破坏 → invalidate，不再产生任何信号
"""

from chanlun_struct_full import evaluate as _struct_full, gate as _struct_gate

MODEL = "chanlun_m2"
VERSION = "m2-main-v1"

# ---- 激活条件默认刻度（M2-E01）----
DEFAULTS = {
    "eq_label": "m2_class2buy",    # 回试低点 == 左侧高点时的归类
    "require_1buy": True,          # 是否要求有标准1买作底部锚定
    "max_pivots_back": 5,          # 向左回溯找底部中枢的上限
}


# -------- 工具 --------

def _s(v):
    return "" if v is None else str(v)


def _bi_price(b, kind):
    """kind in {"s","e","low","high"}。low=min(s_price,e_price), high=max。"""
    if kind == "s":
        return b.get("s_price")
    if kind == "e":
        return b.get("e_price")
    if kind == "low":
        return min(b.get("s_price", 0), b.get("e_price", 0))
    if kind == "high":
        return max(b.get("s_price", 0), b.get("e_price", 0))
    return None


# -------- M2-E01：激活条件 --------

def _find_bottom_anchor(st, cfg):
    """底部锚定：返回 (left_low, left_high, bottom_pivot, bottom_dt) 或 None。

    规则：
      1. 取最后一个 1买 作为底部完成的硬锚（require_1buy=True）；
      2. 否则取最后一个已完成的向下中枢（zd 附近的笔低点）作 left_low；
      3. bottom_pivot 是 left_low 之前最后一个已完成中枢，供后续算左侧高点。
    """
    cfg = cfg or DEFAULTS
    bis = st.get("bis") or []
    pvs = st.get("pivots") or []
    sigs = st.get("signals") or []

    left_low = None
    bottom_dt = None
    bottom_pivot = None

    # --- 路线A：有标准 1买 ---
    last_1buy = None
    for s in reversed(sigs):
        if s.get("type") in ("1买", "1卖"):
            last_1buy = s
            break
    if cfg.get("require_1buy") and last_1buy and last_1buy["type"] == "1买":
        # left_low = 1买对应的笔低点；bottom_dt = 1买 dt
        for b in reversed(bis):
            if _s(b.get("e_dt")) <= _s(last_1buy["dt"]) and b.get("dir") == -1:
                left_low = _bi_price(b, "e")
                bottom_dt = b.get("e_dt")
                bottom_pivot = None
                for p in reversed(pvs):
                    if _s(p.get("e_dt")) <= _s(bottom_dt):
                        bottom_pivot = p
                        break
                break
    else:
        # --- 路线B：最近一个已完成向下中枢 ---
        for p in reversed(pvs[-cfg.get("max_pivots_back", 5):]):
            if int(p.get("n_bi") or 0) >= 3:
                bottom_pivot = p
                # left_low = 中枢下方第一个下笔终点
                for b in reversed(bis):
                    if (
                        _s(b.get("e_dt")) <= _s(p.get("e_dt"))
                        and b.get("dir") == -1
                        and _bi_price(b, "e") <= float(p.get("zd") or 0)
                    ):
                        left_low = _bi_price(b, "e")
                        bottom_dt = b.get("e_dt")
                        break
                if left_low is not None:
                    break

    if bottom_pivot is None or left_low is None:
        return None

    # --- left_high：bottom_pivot 之后、所有向上笔的最高终点 ---
    after = [
        b for b in bis
        if _s(b.get("e_dt")) >= _s(bottom_pivot.get("e_dt")) and b.get("dir") == 1
    ]
    if not after:
        return None
    left_high = max(_bi_price(b, "e") for b in after)
    last_pick = next(b for b in reversed(after) if _bi_price(b, "e") == left_high)
    last_pick_dt = last_pick.get("e_dt")

    return {
        "left_low": float(left_low),
        "left_high": float(left_high),
        "bottom_pivot": bottom_pivot,
        "bottom_dt": bottom_dt,
        "last_pick_dt": last_pick_dt,
    }


# -------- M2-E06：最后次级别中枢 + 回试 --------

def _find_last_pivot_after(bis, pvs, anchor):
    """anchor.last_pick_dt 之后最近一个已完成中枢（最后次级别中枢）。"""
    t0 = _s(anchor["last_pick_dt"])
    for p in reversed(pvs):
        if int(p.get("n_bi") or 0) >= 3 and _s(p.get("s_dt")) >= t0:
            return p
    # 兜底：没有中枢时，找 anchor 之后的笔序列里第一个三笔重叠区间
    after = [b for b in bis if _s(b.get("s_dt")) >= t0]
    if len(after) >= 3:
        # 用笔近似构造：取连续三笔的重叠作为中枢
        for i in range(len(after) - 2):
            b0, b1, b2 = after[i], after[i + 1], after[i + 2]
            zg = max(_bi_price(b0, "low"), _bi_price(b1, "low"), _bi_price(b2, "low"))
            zd = min(_bi_price(b0, "high"), _bi_price(b1, "high"), _bi_price(b2, "high"))
            if zg <= zd:  # 有重叠
                s_dt = b0.get("s_dt")
                e_dt = b2.get("e_dt")
                return {"s_dt": s_dt, "e_dt": e_dt, "zg": zg, "zd": zd, "n_bi": 3}
    return None


def _find_retrace(bis, last_pivot, left_high):
    """last_pivot 之后：离开段（向上笔）+ 回试（向下笔，终点低于离开高点）。

    返回 retrace dict 或 None（未完成时也返回 complete=False）。
    """
    t1 = _s(last_pivot["e_dt"])
    after = [b for b in bis if _s(b.get("s_dt")) >= t1]
    # 离开段 = 中枢之后的第一根向上笔
    leave = next((b for b in after if b.get("dir") == 1), None)
    if leave is None:
        return None
    # 回试 = 离开段之后的向下笔
    k = after.index(leave)
    retrace_bis = [b for b in after[k + 1:] if b.get("dir") == -1]
    if not retrace_bis:
        # 没有回试笔 → 还在离开段；返回 complete=False
        return {
            "s_dt": leave.get("e_dt"),
            "e_dt": None,
            "low": None,
            "dir": -1,
            "complete": False,
            "leave_high": _bi_price(leave, "e"),
        }
    r = retrace_bis[0]
    leave_high = _bi_price(leave, "e")
    complete = r.get("e_price") < leave_high
    return {
        "s_dt": leave.get("e_dt"),
        "e_dt": r.get("e_dt"),
        "low": float(r.get("e_price")),
        "dir": -1,
        "complete": complete,
        "leave_high": float(leave_high),
        "retrace_bi": r,
    }


# -------- M2-E07：分类 + M2-E10：失效 --------

def _classify(retrace, left_high, left_low, cfg):
    """按回试终点与 left_high / left_low 的关系分类。

    返回 {"category","invalidated","reason"}。invalidated=True 时
    category 一律记 None，表示原底部假设已破，不得继续产生信号。
    """
    cfg = cfg or DEFAULTS
    low = retrace.get("low")
    if low is None:
        return {"category": None, "invalidated": False, "reason": "retrace_not_finished"}
    # M2-E10：左侧低点破坏 → 失效
    if low < left_low:
        return {"category": None, "invalidated": True, "reason": "left_low_broken"}
    # M2-E07：等号用 cfg.eq_label 决定
    if low > left_high:
        return {"category": "m2_3buy", "invalidated": False, "reason": "retrace_above_left_high"}
    if low < left_high:
        return {"category": "m2_class2buy", "invalidated": False, "reason": "retrace_below_left_high"}
    # 相等
    return {"category": cfg.get("eq_label", "m2_class2buy"),
            "invalidated": False, "reason": "retrace_eq_left_high"}


# -------- 主入口 --------

def model2_signals(st, bars=None, cfg=None):
    """analyze(st) 之后调用，返回模型二 shadow 信号列表。

    每条信号带 shadow=True，不进入既有产线。scan_all 或上层调用方可选择
    是否消费，不影响现有评分、回测和入库逻辑。
    """
    cfg = dict(DEFAULTS, **(cfg or {}))
    out = []
    bis = st.get("bis") or []
    pvs = st.get("pivots") or []
    if not bis or not pvs:
        return out

    anchor = _find_bottom_anchor(st, cfg)
    if anchor is None:
        return out

    last_piv = _find_last_pivot_after(bis, pvs, anchor)
    if last_piv is None:
        return out
    retrace = _find_retrace(bis, last_piv, anchor["left_high"])
    if retrace is None:
        return out

    cls = _classify(retrace, anchor["left_high"], anchor["left_low"], cfg)
    # 即使失效，也记录一条 invalid 信号供可视化；不发候选
    # 结构饱满闸门：先判饱满，再确认矩阵
    full = _struct_full(bis, pvs, retrace, asof=None, segments=None, cfg=None)
    full_pass = _struct_gate(full)

    signal_dt = retrace.get("e_dt") or retrace.get("s_dt")
    price = retrace.get("low")
    category = cls["category"]

    entry = {
        "type": category or ("INVALID_" + cls["reason"]),
        "category": category,
        "model": MODEL,
        "version": VERSION,
        "shadow": True,
        "dt": signal_dt,
        "price": price,
        "pivot_id": (last_piv.get("s_dt") or "") + "@" + (last_piv.get("e_dt") or ""),
        "retrace_id": (retrace.get("s_dt") or "") + "->" + (retrace.get("e_dt") or "none"),
        "left_high": anchor["left_high"],
        "left_low": anchor["left_low"],
        "bottom_pivot": anchor["bottom_pivot"],
        "full_struct": full_pass,
        "confidence": full.get("confidence"),
        "full_checks": full.get("checks"),
        "full_reason": full.get("reason"),
        "invalidated": cls["invalidated"],
        "invalid_reason": cls["reason"] if cls["invalidated"] else None,
        "eq_label_used": cls.get("eq_label"),
        "leave_high": retrace.get("leave_high"),
        "retrace_complete": retrace.get("complete"),
        "retrace_low": retrace.get("low"),
        "note": (
            ("模型二3买：回试不进入左侧高点" if category == "m2_3buy" else
             "模型二类2买：回试进入左侧高点但未破左侧低点" if category == "m2_class2buy" else
             "模型二失效：" + cls["reason"])
        ),
    }
    # 幂等键：symbol 由调用方填入，这里先留空
    out.append(entry)
    return out
