"""prompt 明示条款一致性检测器（#463 / #466 的第四方判据）。

为什么需要它
------------
甲类 78 条与 pending 79 条的「双方链条都自洽但方向相反」/「主源 neutral、
远端给方向」两类分歧，仅凭链条自洽性无法裁决（自洽 ≠ 正确）。
第四方证据必须是**独立于任何模型输出**的硬约束 —— prompt 唯一真源
（news_ai.jev_prompt）里已明示的条款。模型违反自己那份口径，是客观事实。

条款清单（可自动检测的部分）
----------------------------
P3 【股本供给方向】定增/再融资/新股发行/可转债转股等扩大股本供给，
   对现有股东摊薄 → 对该股股价偏空 bear。违反：reason 含股本供给扩大词
   而 bias ≠ bear。
P4 3.reason 必须写原文具体事实和传导渠道，与 bias 一致；
   不得只写「利好/利空/提振/情绪」。违反：去掉方向词与标点后实质内容
   过短（< 6 字）却给了方向。
P5 E0必须 neutral+low。违反：reason 自认「常规披露/无新增事实/未见新增」
   却给了 bull/bear。
P6 【判定优先级 a】companies 非空、且事件属经营类并达到 E1 及以上时，
   必须输出 bull 或 bear，禁止输出 neutral。违反：bias=neutral 而
   （companies 或 stocks 非空）且 reason 含经营类事实词。
P6b 同条 (c)：companies 非空但事件与该标的经营无关时置空 companies 判 neutral；
   反向违反 = 给了方向但无任何标的。

独立性
------
本模块只读 prompt 语义、reason 文本与标的集合，不读任何模型的投票结果。
"""
import re

# 股本供给扩大词（prompt【股本供给方向】条款）
EQUITY_SUPPLY_WORDS = [
    "定增", "再融资", "配股", "新股发行", "发行新股", "可转债转股", "转股",
    "购股期权", "股票期权", "股权激励", "员工持股", "股份支付",
    "发行股份购买", "换股", "增发",
]

# 方向词（用于 P4 剥离）
DIRECTION_WORDS = [
    "利好", "利空", "提振", "情绪", "偏强", "偏弱", "偏多", "偏空",
    "上涨", "下跌", "走高", "走弱", "支撑", "承压", "反弹", "回落",
    "上行", "下行", "受益", "拖累", "压制", "利多", "利空",
    "bull", "bear",
]

# 自认 E0 的措辞（prompt 证据门：E0 必须 neutral+low）
E0_SELF_WORDS = [
    "常规披露", "无新增事实", "未见新增", "无新增可验证事实",
    "属常规", "常规信息披露", "仅为常规", "无量化",
]

# 经营类事实词（prompt【范围界定】：订单/业绩/价格/供需/项目/技术等经营类）
# ★只收「必然构成经营事实」的词。程序性/披露性词（签署、合同、协议、招标…）
#   不算 —— 「签署补充协议」属常规披露，判 neutral 正确，收进来会误报 P6。
OPERATING_WORDS = [
    "订单", "中标", "业绩", "营收", "净利", "毛利", "产能", "投产", "扩产",
    "涨价", "降价", "提价", "减产", "复产", "并购", "重组", "收购",
    "专利", "量产", "交付", "销量", "开工率", "分红", "回购",
    "供货", "出货", "份额", "库存",
]

_PUNCT = re.compile(r"[\s，。、；：！？（）()「」“”\"',.;:!?\[\]【】\-—…·|/\\]+")


def _strip_direction(text):
    t = text or ""
    for w in DIRECTION_WORDS:
        t = t.replace(w, "")
    t = _PUNCT.sub("", t)
    return t


def check_clauses(reason, bias, stocks=None, companies=None):
    """返回违反的 prompt 条款列表：[(条款号, 说明), ...]"""
    r = (reason or "").strip()
    b = (bias or "").lower()
    v = []
    if not r:
        return v

    # P3 股本供给扩大 → 必须 bear
    hit = [w for w in EQUITY_SUPPLY_WORDS if w in r]
    if hit and b != "bear":
        v.append(("P3", "股本供给扩大（%s）须判 bear，实判 %s" % ("、".join(hit[:2]), b)))

    # P4 reason 不得只写方向词
    if b in ("bull", "bear"):
        core = _strip_direction(r)
        if len(core) < 6:
            v.append(("P4", "reason 只剩方向词、无实质依据（剩余 %d 字）" % len(core)))

    # P5 自认 E0 却给方向
    if b in ("bull", "bear"):
        hit = [w for w in E0_SELF_WORDS if w in r]
        if hit:
            v.append(("P5", "reason 自认 E0（%s）却给了方向" % "、".join(hit[:2])))

    # P6 有标的 + 经营类事实 → 不得 neutral
    #   守卫：reason 自认 E0 时不适用（E0 门要求 neutral+low，本就正确）
    has_target = bool(companies) or bool(stocks)
    if b == "neutral" and has_target and not any(w in r for w in E0_SELF_WORDS):
        hit = [w for w in OPERATING_WORDS if w in r]
        if hit:
            v.append(("P6", "有标的且属经营类事实（%s）却判 neutral" % "、".join(hit[:2])))

    # P6b 已撤销（2026-12-10）：原判据「给了方向却无任何标的」过严 ——
    #   prompt【传导门】明确允许 commodity/宏观类事件在无 A 股标的时给方向
    #   （scope=commodity 无 companies 是正常形态）。实测甲类 78 条里
    #   该判据触发 73 次（93%），已沦为常数项并主导了裁决方向 → 撤除。
    #   （同类风险仍由 P4「reason 不得只写方向词」与传导门覆盖。）

    return v


def score(reason, bias, stocks=None, companies=None):
    """违反条款数（0 = 无违反）"""
    return len(check_clauses(reason, bias, stocks, companies))


def _is_high_risk(main_reason, mb, rb, ma, ra, title_dir):
    """是否属于「双方链条各自自洽、但方向相反」的高危子集。

    ★为什么需要这个闸（2026-12-10 老田清单第 2 项）
    --------------------------------------------------
    实测：#466 pending 79 条上，机器裁决 flip_to_remote 的 8 条里，
    经第三方异族盲读 + 逐条读原文，**4 条被证伪** ⇒ 该子集错误率约 50%。

    根因：链条自洽性（C 判据）只检验「reason 内部因果链是否自洽」，
    检验不出两类错误：
      ① 前提读反：链条内部自洽，但引用的前提与原文相反
         （例：「非农超预期缓解加息担忧」被读成「超预期=利空」）
      ② 视角混淆：方向词对，但主语/视角错位
         （例：「成本上升」被当成「商品涨价」）
    这两类下双方链条都自洽 ⇒ 质量分必然分出胜负，但胜负本身是掷硬币。

    判定条件（三者同时满足才算高危）：
      1. 方向互为 bull/bear
      2. 双方链条自洽性均为 L3（任一方不自洽 → 机器判断仍有信息量）
      3. 标题事实判据（T）未定方向（T 是一手文本，最硬，能定就不算高危）
    """
    try:
        from jev_high_risk_subset import detect
    except Exception:
        return False
    try:
        r = detect(main_reason, mb, None, rb,
                    main_level=ma.get("level"), remote_level=ra.get("level"),
                    title_dir=title_dir)
        return bool(r.get("high_risk"))
    except Exception:
        return False


def adjudicate(main_reason, main_bias, remote_reason, remote_bias,
               main_stocks=None, remote_stocks=None,
               main_companies=None, remote_companies=None,
               main_title=None, remote_title=None):
    """四路裁决：标题原文事实 > 链条自洽性 > prompt 条款一致性（均独立于投票）。

    优先级
    ------
    T  标题原文事实判据（tools/jev_title_fact）：一手文本，最硬。
       标题可定方向且与某一方一致 → 该方胜。
    C  链条自洽性（reason 内部因果链）：自洽方胜。
    P  prompt 条款违反数：违反少者胜。

    返回 dict：verdict / reason / main_an / remote_an / main_viol / remote_viol
    verdict ∈ keep_main | flip_to_remote | manual | neutral_gap
    """
    from jev_chain_consistency import analyze

    ma = analyze(main_reason or "", (main_bias or "").lower())
    ra = analyze(remote_reason or "", (remote_bias or "").lower())
    mv = check_clauses(main_reason, main_bias, main_stocks, main_companies)
    rv = check_clauses(remote_reason, remote_bias, remote_stocks, remote_companies)

    mb = (main_bias or "").lower()
    rb = (remote_bias or "").lower()

    # ── T：标题原文事实判据 ──
    td, tb = (None, "")
    if main_title:
        try:
            from jev_title_fact import title_direction
            # ★传 stocks：事件叙述类词表（触雷/爆炸/增发…）必须绑定标的才适用。
            #   无标的的宏观/海外新闻，其供需方向与任何 A 股标的没有因果关系
            #   （实测朴素扩充会造成与主源方向反向 8 / 同向仅 9 的系统性误判）。
            td, tb = title_direction(main_title, main_stocks)
        except Exception:
            td, tb = None, ""
    if td:
        if td == mb and td != rb:
            return {"verdict": "keep_main",
                    "reason": "标题原文事实判据：%s → 与主源方向一致（%s），"
                              "与远端方向相反 → 保留主源"
                              % (tb, td),
                    "main_an": ma, "remote_an": ra,
                    "main_viol": mv, "remote_viol": rv, "title_dir": td}
        if td == rb and td != mb:
            return {"verdict": "flip_to_remote",
                    "reason": "标题原文事实判据：%s → 与远端方向一致（%s），"
                              "与主源方向相反 → 采信远端"
                              % (tb, td),
                    "main_an": ma, "remote_an": ra,
                    "main_viol": mv, "remote_viol": rv, "title_dir": td}

    def _tier(an, vs):
        """自洽性 + 条款违反 → 质量分（越大越可信）"""
        score = 0
        if an["level"] == "L3":
            score += 2
        elif an["level"] in ("L0", "L1"):
            score -= 2
        score -= len(vs)
        return score

    ms = _tier(ma, mv)
    rs = _tier(ra, rv)

    if rb == "neutral" and mb != "neutral":
        # 口径分歧（保守 vs 给方向）：远端质量不优于主源 → 保留主源方向
        return {"verdict": "neutral_gap",
                "reason": "远端给 neutral、主源给方向：属「保守 vs 给方向」口径分歧，"
                          "非因果链分歧；实测远端链条倒置率不低于主源，"
                          "不能以远端保守为由改写主源方向 → 保留主源方向并登记分歧",
                "main_an": ma, "remote_an": ra,
                "main_viol": mv, "remote_viol": rv, "title_dir": td}

    if ms > rs:
        # ★高危子集拦截（2026-12-10 老田清单第 2 项）：
        #   「双方链条各自自洽(L3/L3)但方向相反」时，机器裁决错误率约 50%
        #   （实测 8 条 flip_to_remote 中 4 条被第三方盲读证伪）。
        #   根因：链条自洽性检验不出「前提读反」与「视角混淆」两类错误，
        #   这两类下双方链条都自洽 ⇒ 质量分必然分出胜负，但胜负是掷硬币。
        #   处理：不落机器裁决，直接走 manual（保留主源方向 + 登记待人工）。
        if _is_high_risk(main_reason, mb, remote_reason, rb, ma, ra, td):
            return {"verdict": "manual",
                    "reason": "★高危子集（双方链条各自自洽 L3/L3 但方向相反）："
                              "链条自洽检验不出「前提读反」与「视角混淆」，"
                              "实测该子集机器裁决错误率约 50%% → 不落机器裁决，"
                              "直接进人工队列",
                    "main_an": ma, "remote_an": ra,
                    "main_viol": mv, "remote_viol": rv, "title_dir": td,
                    "high_risk": True}
        return {"verdict": "keep_main",
                "reason": "主源质量分 %d > 远端 %d（链条自洽性 + prompt 条款违反数）→ 保留主源"
                          % (ms, rs),
                "main_an": ma, "remote_an": ra,
                "main_viol": mv, "remote_viol": rv, "title_dir": td}
    if rs > ms:
        if _is_high_risk(main_reason, mb, remote_reason, rb, ma, ra, td):
            return {"verdict": "manual",
                    "reason": "★高危子集（双方链条各自自洽 L3/L3 但方向相反）："
                              "链条自洽检验不出「前提读反」与「视角混淆」，"
                              "实测该子集机器裁决错误率约 50%% → 不落机器裁决，"
                              "直接进人工队列",
                    "main_an": ma, "remote_an": ra,
                    "main_viol": mv, "remote_viol": rv, "title_dir": td,
                    "high_risk": True}
        return {"verdict": "flip_to_remote",
                "reason": "远端质量分 %d > 主源 %d（链条自洽性 + prompt 条款违反数）→ 改采远端方向"
                          % (rs, ms),
                "main_an": ma, "remote_an": ra,
                "main_viol": mv, "remote_viol": rv, "title_dir": td}
    return {"verdict": "manual",
            "reason": "双方质量分持平 %d（主源违反 %d 条 / 远端违反 %d 条），"
                      "标题事实判据亦不适用 → 仍需人工定案"
                      % (ms, len(mv), len(rv)),
            "main_an": ma, "remote_an": ra,
            "main_viol": mv, "remote_viol": rv, "title_dir": td}


if __name__ == "__main__":
    cases = [
        ("谷歌获授购买N类股权期权属股本供给增加，对现有股价构成摊薄压力", "bear",
         ["600519"], None, []),
        ("谷歌获巨额购股期权将提振市场情绪并增加科技股权重", "bull",
         ["600519"], None, ["P3"]),
        ("重大资产重组报告书发布属并购进展，标的明确且与经营直接相关", "bull",
         ["600519"], None, []),
        ("公司披露重大资产重组注册稿，显示业务转型或资本运作取得关键进展", "neutral",
         ["600519"], None, ["P6"]),
        ("签署补充协议属常规披露，无新增经营或量化事实", "neutral",
         ["600519"], None, []),
        ("利好", "bull", ["600519"], None, ["P4"]),
        ("属常规披露但利好", "bull", ["600519"], None, ["P5"]),
    ]
    bad = 0
    for reason, bias, stocks, _u, want in cases:
        got = [c[0] for c in check_clauses(reason, bias, stocks)]
        ok = set(got) == set(want)
        bad += 0 if ok else 1
        print("%-6s %-8s want=%-14s got=%-14s | %s"
              % ("OK" if ok else "FAIL", bias, want, got, reason[:30]))
    print("自检失败 %d 条" % bad)
