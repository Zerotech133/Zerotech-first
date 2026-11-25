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
import hashlib

MODEL = "chanlun_m2"
VERSION = "m2-main-v1"

# ---- 激活条件默认刻度（M2-E01）----
DEFAULTS = {
    "eq_label": "m2_class2buy",    # 回试低点 == 左侧高点时的归类
    "require_1buy": True,          # 是否要求有标准1买作底部锚定
    "max_pivots_back": 5,          # 向左回溯找底部中枢的上限
    "shift_eps": 1e-9,             # 中枢下移判定容差，对齐 t-engine:139 _EPS
    "classify_eps": 1e-9,          # M2-E07/E10 分类与失效容差，对齐 t-engine _EPS
}


# -------- 工具 --------

def _s(v):
    return "" if v is None else str(v)


# -------- M2-E11/E15：幂等主键 / 锚点版本 / 映射式状态机 --------

def _anchor_version(left_high, left_low, pivot_id):
    """内容寻址版本：md5(left_high|left_low|pivot_id)[:8]。

    同一锚点（左右侧锚点 + 锚点中枢区间）得到同一版本；锚点被后续结构合法更新
    时自动换版。无跨扫描状态，天然满足 G07「历史信号不被回改」与 G11 重复扫描幂等。
    """
    raw = "%s|%s|%s" % (_s(left_high), _s(left_low), _s(pivot_id))
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:8]


def _state_of(flags):
    """由当前判定结果映射状态与路径（不改判定逻辑，纯可观测性增强）。

    规格 §五 8 态：IDLE/BOTTOM_READY/PIVOT_CONFIRMED/EXPANSION_ACTIVE/
    RETRACE_ACTIVE/RETRACE_COMPLETE/CLASSIFIED/CONFIRMED；失效 -> INVALIDATED。
    """
    path = ["IDLE"]
    if flags.get("invalidated"):
        return "INVALIDATED", path + ["INVALIDATED"]
    ordered = ("bottom_ready", "pivot_confirmed", "expansion_active",
               "retrace_active", "retrace_complete", "classified", "confirmed")
    for key in ordered:
        if flags.get(key):
            path.append(key.upper())
    return path[-1], path


def _idempotency_key(entry):
    """symbol + model + pivot_id@version + retrace_id + category。"""
    parts = (_s(entry.get("symbol")), _s(entry.get("model")),
             _s(entry.get("pivot_id")) + "@" + _s(entry.get("anchor_version")),
             _s(entry.get("retrace_id")), _s(entry.get("category")))
    return "|".join(parts)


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

_EPS = 1e-9  # 与 t-engine/rule/buy_sell_points.py:139 同值；仅浮点稳定性，非价格容差


def _pivot_center(p):
    """中枢中心 zn=(zg+zd)/2，与 t-engine pivot_roll.py:138 同源。"""
    return (float(p.get("zg") or 0) + float(p.get("zd") or 0)) / 2.0


def _find_shifted_pair(pvs, eps=_EPS):
    """最近一对「中心下移」的中枢 (prev, bottom)，对齐 t-engine:610-616。

    从最近往前找第一对 bottom.zn < prev.zn - eps；无则返回 None。
    v0.5 M2-E05 v2 规定的底部锁定口径；本轮作为激活硬前置加入研究侧。"""
    for prev_p, bottom_p in reversed(list(zip(pvs, pvs[1:]))):
        if _pivot_center(bottom_p) < _pivot_center(prev_p) - eps:
            return prev_p, bottom_p
    return None


def _find_bottom_anchor(st, cfg):
    """底部锚定：返回 (left_low, left_high, bottom_pivot, bottom_dt) 或 None。

    规则：
      0. 【硬前置·v0.5 M2-E05 v2】必须有最近一对中枢中心下移（zn），
         否则返回 None（对齐 t-engine:610-616；此前研究侧缺此条件）。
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
    bottom_bi = None          # 底部那根向下笔（M2-E05 v2：left_high 取自其起点）

    # --- 硬前置（M2-E05 v2 / t-engine:610-616）：最近中枢对中心下移 ---
    shifted = _find_shifted_pair(pvs, float(cfg.get('shift_eps', _EPS)))
    if shifted is None:
        return None  # 底部未成立：两侧同一结构均不激活
    shift_prev, shift_bottom = shifted

    # --- 路线A：有标准 1买 ---
    last_1buy = None
    for s in reversed(sigs):
        if s.get("type") in ("1买", "1卖"):
            last_1buy = s
            break
    if cfg.get("require_1buy") and last_1buy and last_1buy["type"] == "1买":
        # left_low = 1买对应的笔低点；bottom_dt = 1买 dt
        # F6 修复：限定底部笔落在 shift 对区间内（规格 §10.2 第 2 步、对齐生产侧
        # buy_sell_points.py:652-661）。修复前只要求 e_dt <= 1买 dt，可取到区间外的
        # 下笔，导致同一结构两侧 left_low/left_high 分叉、分类结果不同。
        for b in reversed(bis):
            if (
                _s(b.get("e_dt")) <= _s(last_1buy["dt"])
                and b.get("dir") == -1
                and _s(shift_prev.get("s_dt")) <= _s(b.get("s_dt"))
                and _s(b.get("e_dt")) <= _s(shift_bottom.get("e_dt"))
            ):
                left_low = _bi_price(b, "e")
                bottom_dt = b.get("e_dt")
                bottom_bi = b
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
                        bottom_bi = b
                        break
                if left_low is not None:
                    break

    if bottom_pivot is None or left_low is None or bottom_bi is None:
        return None

    # --- left_high：底部那根向下笔的起点价（v0.5 §10.2 / M2-E05 v2）---
    # 起点价 = max(s_price, e_price)；向下笔 s_price 为高点，即 _bi_price(..., "high")。
    # 修复前取「bottom_pivot 之后所有向上笔的最高终点」，致回试低点必然低于
    # left_high、m2_3buy 在本模块恒不可达（与 t-engine:620 分叉）。
    left_high = _bi_price(bottom_bi, "high")
    # 离开笔：底部笔之后第一根 high > left_high 的向上笔（拿下左侧高点）。
    depart = next(
        (b for b in bis
         if _s(b.get("s_dt")) >= _s(bottom_dt)
         and b.get("dir") == 1
         and _bi_price(b, "high") > left_high),
        None,
    )
    if depart is None:
        return None  # 尚未拿下左侧高点，仍在观察（对齐 t-engine:634-644）
    last_pick_dt = depart.get("e_dt")

    return {
        "left_low": float(left_low),
        "left_high": float(left_high),
        "bottom_pivot": bottom_pivot,
        "bottom_dt": bottom_dt,
        "last_pick_dt": last_pick_dt,
        "activation_basis": "pivot_shift_down",
        "pivot_shift": {
            "prev_zn": round(_pivot_center(shift_prev), 6),
            "bottom_zn": round(_pivot_center(shift_bottom), 6),
        },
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
    eps = float(cfg.get("classify_eps", _EPS))
    low = retrace.get("low")
    if low is None:
        return {"category": None, "invalidated": False, "reason": "retrace_not_finished"}
    # M2-E10：左侧低点破坏（带 eps 容差）→ 失效；对齐 t-engine:681 left_low - EPS
    if low < left_low - eps:
        return {"category": None, "invalidated": True, "reason": "left_low_broken"}
    # M2-E07：近等号区间 |low-left_high|<=eps 用 cfg.eq_label 决定（保守），
    # 对齐 t-engine:687-693 left_high + EPS 与 abs()<=EPS 的 equal 分支。
    if low > left_high + eps:
        return {"category": "m2_3buy", "invalidated": False, "reason": "retrace_above_left_high"}
    if low < left_high - eps:
        return {"category": "m2_class2buy", "invalidated": False, "reason": "retrace_below_left_high"}
    # 相等（含 eps 近等号带）
    return {"category": cfg.get("eq_label", "m2_class2buy"),
            "invalidated": False, "reason": "retrace_eq_left_high"}


# -------- 主入口 --------

def model2_signals(st, bars=None, cfg=None, symbol=""):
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
    # 结构饱满闸门（M2-E19）：v0.5 §八「只有 structure_full=True 才放行分类」。
    # 修复前 full_pass 仅写入审计字段，末尾仍无条件 append 带 category 的条目，
    # 违反 CL-14「结构没走完不成立」；此处改为真闸门：非 True 时 category=None。
    full = _struct_full(bis, pvs, retrace, asof=None, segments=None, cfg=None)
    full_pass = _struct_gate(full)

    signal_dt = retrace.get("e_dt") or retrace.get("s_dt")
    price = retrace.get("low")
    # 失效优先于未饱满：left_low 破坏记 INVALID；否则结构未饱满记 OBSERVE。
    if cls["invalidated"]:
        category = None
    else:
        category = cls["category"] if full_pass else None

    entry = {
        "type": (
            ("INVALID_" + cls["reason"]) if cls["invalidated"]
            else category if category is not None
            else "OBSERVE_struct_not_full"
        ),
        "category": category,
        "model": MODEL,
        "version": VERSION,
        "shadow": True,
        "dt": signal_dt,
        "price": price,
        # M2-E12/E17 时点三元组：signal_dt=结构低点（回试终点，回标）；
        # detect_dt=首次可见时刻；available_dt=可交易时刻。
        # 本函数内无次级别 K 线，三者同源取 signal_dt；逐 bar 重放见 replay_model2。
        "signal_dt": signal_dt,
        "detect_dt": signal_dt,
        "available_dt": signal_dt,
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
            ("结构未饱满：保持观察，不进入模型二分类"
             if (category is None and not cls["invalidated"]) else
             "模型二3买：回试不进入左侧高点" if category == "m2_3buy" else
             "模型二类2买：回试进入左侧高点但未破左侧低点" if category == "m2_class2buy" else
             "模型二失效：" + cls["reason"])
        ),
    }
    # M2-E11/E15：内容寻址版本 + 映射式状态 + 幂等主键（映射不改判定）。
    entry["symbol"] = _s(symbol)
    entry["anchor_version"] = _anchor_version(
        anchor["left_high"], anchor["left_low"], entry["pivot_id"])
    # F3 修复：v0.5 §五第 67 行要求 structure_full=false 时停留在 BOTTOM_READY 之前，
    # 不得进入 RETRACE_COMPLETE 之后的分类。修复前 flags 不引用 full_pass，导致
    # category=None（结果对）但 state=RETRACE_COMPLETE（状态越级，下游按状态消费仍出事）。
    # 未饱满时把所有后续阶段 flags 清零，只保留 bottom_ready/pivot_confirmed 之前的观测。
    # 停靠态取 BOTTOM_READY：与既有测试 test_m2_state_mapping_three_states 的断言
    # （未饱满停在 BOTTOM_READY）一致，且不引入规格外新态；满足「不得进入
    # RETRACE_COMPLETE 之后的分类」这一核心约束。失效仍优先走 INVALIDATED。
    if full_pass:
        state_flags = {
            "bottom_ready": True,
            "pivot_confirmed": True,
            "expansion_active": bool(retrace),
            "retrace_active": bool(retrace),
            "retrace_complete": bool(retrace.get("complete")),
            "classified": category is not None,
            "confirmed": False,   # 本入口未做逐 bar 可见性确认；replay_model2 才置 CONFIRMED
            "invalidated": cls["invalidated"],
        }
    else:
        state_flags = {
            "bottom_ready": True,
            "pivot_confirmed": False,
            "expansion_active": False,
            "retrace_active": False,
            "retrace_complete": False,
            "classified": False,
            "confirmed": False,
            "invalidated": cls["invalidated"],
        }
    state, state_path = _state_of(state_flags)
    entry["state"] = state
    entry["state_path"] = state_path
    entry["idempotency_key"] = _idempotency_key(entry)
    out.append(entry)
    return out


# -------- M2-E17：逐 bar 截断重放 --------

def replay_model2(bars, cfg=None, step=1, symbol=""):
    """逐 bar 截断重放 model2_signals，给出每条信号**首次可见**时刻。

    与 t-engine rule.buy_sell_points.scan 对齐：每个 as_of 只用 ``bars[:i]``
    （不含未来数据）；同一 (type, signal_dt) 只保留首次出现，其
    detect_dt/available_dt 取首次可见那根 bar 的 dt。
    """
    from chanlun_signal import analyze

    cfg = dict(DEFAULTS, **(cfg or {}))
    seen = set()
    out = []
    for i in range(step, len(bars) + 1, step):
        cut = bars[:i]
        st = analyze(cut)
        # F2 修复：把外层 symbol 透传给 model2_signals，否则重放出的幂等键首段
        # 恒空、与直接调用同事件的键不一致，E17「全量与增量一致」必然失败。
        for e in model2_signals(st, cut, cfg, symbol=symbol):
            key = e.get("idempotency_key") or (e.get("type"), e.get("signal_dt"))
            if key in seen:
                continue
            seen.add(key)
            e = dict(e)
            visible_dt = cut[-1].get("dt") if cut else None
            e["detect_dt"] = visible_dt
            e["available_dt"] = visible_dt
            e["found_at"] = visible_dt
            if e.get("state") == "CLASSIFIED":
                e["state"] = "CONFIRMED"
                e["state_path"] = list(e.get("state_path") or []) + ["CONFIRMED"]
            out.append(e)
    out.sort(key=lambda e: (e.get("signal_dt") or "", e.get("type") or ""))
    return out
