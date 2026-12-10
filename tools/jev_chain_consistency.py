"""JEV 因果链自洽检测器（客观判据，不投票）。

背景
----
2026-12-10 甲类 107 条送远端复核，主源 vs 远端仅 27.1% 一致，
三方裁决（主源/远端/云端）结果为 29/22/16，无压倒性共识。
多数决在此无效——三方并非独立多数，「谁票多」不等于「谁对」。

本模块提供**独立于任何模型投票**的客观判据：
    检验每一方自己的 reason 文本内部，因果链是否自洽。
    供给/需求方向 → 价格方向 → bias，三者必须一致。

判据分级
--------
L0 硬冲突：reason 明写的方向词与 bias 直接矛盾（reason 说承压/利空却标 bull）。
L1 因果倒置：reason 的供给/需求前提与其价格结论方向相反
             （供给增加→提振、供应恢复→利好、库存增加→推高）。
L2 链条断点：reason 提到供给/需求变化但未给出价格方向，无法与 bias 对照。
L3 自洽：链条完整且与 bias 一致。

裁决用法
--------
- 主源 L3 + 远端 L0/L1  → 保留主源，远端判错（远端自身倒置）
- 主源 L0/L1 + 远端 L3  → 改主源，采信远端方向（但仍需人工定 reason 文案）
- 双方都 L3 但方向相反  → 真分歧，需逐条人工判读（口径问题，非链条问题）
- 远端 neutral         → 不是方向分歧，是「保守 vs 给方向」的口径分歧，另案处理

设计约束
--------
1. 纯规则、可复现：同一输入必得同一输出，不依赖模型。
2. 只做**检测与标记**，不做自动改写——改写由人工逐条定案。
3. 词表显式列出，便于审计与扩充；每条命中都要给命中的关键词原文。
"""
import re

# ── 供需方向词表 ──
# 每个词带一个方向标签：'up' = 该方向使价格上行，'down' = 使价格下行。
# 供给侧：供给增加→价格下行；供给减少→价格上行。
# 需求侧：需求增加→价格上行；需求减少→价格下行。
SUPPLY_UP = [
    "供应增加", "供给增加", "产量提升", "增产", "库存增加", "库存累积", "产能恢复",
    "管道重启", "恢复生产", "出口限制放宽", "出口放宽", "限制放宽",
    "出口创新高", "供应宽松", "供给宽松", "新增产能", "产能扩张",
    "恢复供应", "供应恢复", "库存释放",
    "增加供应", "增加市场供应", "增加全球供应", "增加市场供给", "供应预期提升",
    "提升全球供应预期", "提升市场供给预期", "供应提升",
    # ★2026-12-10 补：语序变体（模型常写「增加供给」「增量增加」而非「供给增加」），
    #   漏收会把「供给增加→价格承压」误判成链条自洽。
    "增加供给", "增量增加", "供给量大增", "供给量增加", "产量增加", "产量增长",
    # ★2026-12-10 补：出口/产量侧的「创新高·创纪录」语族（实测把「霍尔木兹石油
    #   运输创纪录」「印度钢铁产量创纪录」判成自洽，实际是供给增加→承压）。
    "出口增加", "增加出口", "出口供给", "出口量增加", "出口量创新高",
    "出口创新高", "出口创纪录", "产量创新高", "产量创纪录", "产能创新高",
    "运量创纪录", "运输创纪录",
    # 「释放 + 储备/库存/供应」= 供给增加；「释放现金流」属公司财务，已在 MASK_PATTERNS 掩蔽
    "释放储备", "释放库存", "释放供应", "释放战略储备", "释放战略柴油储备",
    "释放天然气供应", "释放库存供应",
]
SUPPLY_DOWN = [
    "减产", "停产", "中断", "封锁", "制裁", "出口管制", "出口限制", "库存去化",
    "开工率下降", "关停", "关闭", "不可抗力", "罢工", "事故", "受损", "暂停运营",
    "撤离", "停运", "减量", "产能下降", "供应收紧", "供给收紧", "供应减少",
    "供给减少", "中断供应", "供应中断", "减量生产",
    # ★2026-12-10 补：出口侧的受阻/受限族（实测把「农产品无法出口的风险」漏判）
    "出口受阻", "无法出口", "出口中断", "出口受限", "出口下降", "出口减少",
    "出口锐减", "出口停摆",
]
# 风险溢价类：溢价上升 → 价格上行（避险需求推高价格），属 prem_up
RISK_PREMIUM_UP = [
    "风险溢价上升", "避险溢价上升", "溢价上升", "风险溢价抬升", "避险情绪升温",
    "溢价升高", "风险溢价升高", "避险溢价升高", "溢价抬升",
]
# 股本供给类：定增/再融资/新股/转股 → 扩大股本供给 → 对股价偏空（价格下行）
EQUITY_SUPPLY_DOWN = [
    "定增", "再融资", "新股发行", "发行新股", "可转债转股", "转股",
    "扩大股本", "股本供给", "股本扩张", "摊薄", "稀释",
]
DEMAND_UP = ["抢货", "需求增加", "订单增加", "补库需求", "需求增长", "需求扩张"]
DEMAND_DOWN = ["需求萎缩", "需求走弱", "需求下降", "订单减少", "需求下滑"]

# 供给/需求前提的方向标签：supply_up ⇒ 该前提使价格下行（'down'）
PREMISE_TERMS = (
    [(w, "down") for w in SUPPLY_UP] +      # 供给增加 → 价格承压
    [(w, "up") for w in SUPPLY_DOWN] +      # 供给减少 → 价格支撑
    [(w, "down") for w in EQUITY_SUPPLY_DOWN] +  # 股本供给扩大 → 股价承压
    [(w, "up") for w in DEMAND_UP] +        # 需求增加 → 价格支撑
    [(w, "down") for w in DEMAND_DOWN] +    # 需求减少 → 价格承压
    [(w, "up") for w in RISK_PREMIUM_UP]    # 风险溢价上升 → 价格上行
)

# ── 价格方向词 ──
PRICE_UP = [
    "偏多", "利多", "看多", "支撑价格", "支撑油价", "推高", "上涨", "偏强",
    "提振", "利好", "利好商品", "利好市场", "反弹", "走高", "上行", "紧平衡",
    "偏正面", "正面", "构成利好", "支撑", "偏强",
    # ★2026-12-10 补：模型常用的语序变体（实测「推升」漏收 → 倒置漏判）
    "推升", "挺升", "抬升", "涨至", "升至",
]
PRICE_DOWN = [
    "偏空", "利空", "看空", "压制", "承压", "下跌", "偏弱", "走弱", "回落",
    "下行", "利空压力", "构成利空", "偏负面",
    # ★2026-12-10 补：语序变体（实测「压降」漏收 → 「增加供给却标 bull」漏判）
    "压降", "压低", "拉低", "下压", "跌至", "降至", "压低价格",
]

# 因果连接词：用于定位「前提 → 结论」结构
CAUSAL = ["→", "=>", "导致", "使得", "令", "促使", "带动", "推动", "从而", "进而"]

# ── 硬冲突：方向词与 bias 直接矛盾（不含因果前提）──
# 扫描 reason 中「结论性」表述：即不含供给/需求前提词的直接方向断言
_SUBJECT_RE = re.compile(
    r"(?:对|使|令|将)?[^，。；、]{0,12}?"
    r"(?:价格|股价|油价|气价|金价|煤价|运价|指数|期货|市场|板块)"
)


# ── 掩蔽词 ──
# 这些短语表面含方向词但不属于「商品供需」范畴，须先掩蔽再匹配。
# 「释放现金流」是公司财务改善（利多），不是「释放储备增加供给」（利空）。
MASK_PATTERNS = [
    "释放现金流", "释放现金", "现金流改善", "改善现金流",
]


def _norm(t):
    t = (t or "").replace(" ", "")
    for m in MASK_PATTERNS:
        t = t.replace(m, "〓" * len(m))
    return t


def _assign_terms(text, terms):
    """统一词项分配：按长度降序贪心，避免子串/跨表冲突。

    terms: [(word, label)]
    返回 {word: label}，仅保留未被子串覆盖的命中词。
    跨表冲突（如「出口限制放宽」vs「出口限制」）由最长优先解决。
    """
    t = _norm(text)
    found = {}
    for w, lab in sorted(terms, key=lambda x: -len(x[0])):
        if w not in t:
            continue
        # 若已被更长的命中词覆盖，则跳过（避免「出口限制放宽」+「出口限制」双计）
        if any(w in fw and w != fw for fw in found):
            continue
        # 若该词包含已命中的更短词，删掉那个短的
        for fw in list(found):
            if fw in w and fw != w:
                del found[fw]
        found[w] = lab
    return found


def _split_clauses(text):
    """按因果连接词切分：返回 [(前提部分, 结论部分)]。"""
    t = _norm(text)
    out = []
    for c in re.split(r"[。；;\n]", t):
        if not c:
            continue
        parts = re.split(r"(?:→|=>|导致|使得|从而|进而|促使|带动|推动|令)", c)
        if len(parts) >= 2:
            for i in range(len(parts) - 1):
                a, b = parts[i], parts[i + 1]
                if a.strip() and b.strip():
                    out.append((a, b))
    return out


def analyze(reason, bias):
    """分析一条 reason + bias，返回判定字典。

    方向变量命名约定（杜绝标签互换）：
        prem_down : 该前提使价格**下行**（供给增加 / 需求减少）
        prem_up   : 该前提使价格**上行**（供给减少 / 需求增加）
        concl_up   : 结论断言价格上行
        concl_down : 结论断言价格下行

    返回字段：
        level   : 'L0' | 'L1' | 'L2' | 'L3' | 'L_unknown'
        kind    : 细分标签
        hits    : 命中的关键词证据
        detail  : 人类可读说明
    """
    r = _norm(reason)
    bias = (bias or "").lower()
    if not r:
        return {"level": "L_unknown", "kind": "empty_reason", "hits": [],
                "detail": "reason 为空，无法判读"}

    prem = _assign_terms(r, PREMISE_TERMS)
    concl_up = list(_assign_terms(r, [(w, "up") for w in PRICE_UP]).keys())
    concl_down = list(_assign_terms(r, [(w, "down") for w in PRICE_DOWN]).keys())

    prem_down = [w for w, l in prem.items() if l == "down"]
    prem_up = [w for w, l in prem.items() if l == "up"]

    # ── L1' 前提自相矛盾：同一片段内同时出现方向相反的供需前提 ──
    # 例：「储气库关闭或释放天然气供应」——关闭=供给收紧、释放=供给增加，
    # 二者方向相反，reason 把两者混为一谈，无论最终标 bull 还是 bear 都不成立。
    if prem_down and prem_up:
        # 排除「同词双计」造成的伪矛盾（如"供给增加"里"供给"与"增加"分属两表）
        only_down = [w for w in prem_down if w not in prem_up]
        only_up = [w for w in prem_up if w not in prem_down]
        if only_down and only_up:
            return {"level": "L1", "kind": "前提方向自相矛盾",
                    "hits": only_down[:2] + only_up[:2],
                    "detail": "前提同时含「%s」（使价格下行）与「%s」（使价格上行）"
                              "两个相反方向，因果链不成立"
                              % ("、".join(only_down[:2]), "、".join(only_up[:2]))}

    clauses = _split_clauses(r)

    # ── L0 硬冲突：结论位方向词与 bias 矛盾 ──
    premise_txt = "".join(a for a, _ in clauses)
    concl_txt = "".join(b for _, b in clauses)

    def in_concl(words):
        if not clauses:
            return list(words)
        out = []
        for w in words:
            if w in concl_txt:
                out.append(w)
            elif w not in premise_txt:
                out.append(w)
        return out

    cc_up = in_concl(concl_up)
    cc_down = in_concl(concl_down)

    if bias == "bull" and cc_down and not cc_up:
        return {"level": "L0", "kind": "结论位方向词与 bias 矛盾",
                "hits": cc_down,
                "detail": "reason 结论段写「%s」（价格下行）却标 bull" % "、".join(cc_down)}
    if bias == "bear" and cc_up and not cc_down:
        return {"level": "L0", "kind": "结论位方向词与 bias 矛盾",
                "hits": cc_up,
                "detail": "reason 结论段写「%s」（价格上行）却标 bear" % "、".join(cc_up)}

    # ── L1 因果倒置 ──
    # 前提方向与结论方向相反。优先用 clause 结构；无 clause 结构时用全局。
    def inversion(pd_, pu_, cd_, cu_):
        """pd_/pu_ : 使价格下行/上行的前提词
        cd_/cu_ : 断言价格下行/上行的结论词"""
        if pu_ and cd_ and not cu_:
            return {"level": "L1", "kind": "供给/需求减少→价格下行（倒置）",
                    "hits": pu_[:3] + cd_[:2],
                    "detail": "前提「%s」使价格应上行，结论却写「%s」（价格下行）"
                              % ("、".join(pu_[:2]), "、".join(cd_[:2]))}
        if pd_ and cu_ and not cd_:
            return {"level": "L1", "kind": "供给/需求增加→价格上行（倒置）",
                    "hits": pd_[:3] + cu_[:2],
                    "detail": "前提「%s」使价格应下行，结论却写「%s」（价格上行）"
                              % ("、".join(pd_[:2]), "、".join(cu_[:2]))}
        return None

    for a, b in clauses:
        ap = _assign_terms(a, PREMISE_TERMS)
        apd = [w for w, l in ap.items() if l == "down"]
        apu = [w for w, l in ap.items() if l == "up"]
        bcu = list(_assign_terms(b, [(x, "up") for x in PRICE_UP]).keys())
        bcd = list(_assign_terms(b, [(x, "down") for x in PRICE_DOWN]).keys())
        res = inversion(apd, apu, bcd, bcu)
        if res:
            return res
        # ★2026-12-10 修复：因果连接词切分后，**前提与结论可能落在同一段**。
        #   例「乌克兰农产品出口受阻导致供给减少，商品价格承压下行。」——
        #   切分点是「导致」，clause A =「乌克兰农产品出口受阻」无前提词，
        #   clause B =「供给减少，商品价格承压下行」**同时含前提与结论**。
        #   原实现只在 A 段找前提、B 段找结论，漏判「供给减少→价格承压」
        #   这类同段倒置（实测把「供给减少→价格承压下行」判成 L3 自洽）。
        bp = _assign_terms(b, PREMISE_TERMS)
        bpd = [w for w, l in bp.items() if l == "down"]
        bpu = [w for w, l in bp.items() if l == "up"]
        res = inversion(bpd, bpu, bcd, bcu)
        if res:
            return res

    if not clauses:
        # 同一词若既是前提又是结论，不构成倒置
        shared = set(prem_down + prem_up) & set(concl_up + concl_down)
        pd_ = [w for w in prem_down if w not in shared]
        pu_ = [w for w in prem_up if w not in shared]
        res = inversion(pd_, pu_, cc_down, cc_up)
        if res:
            return res

    # ── L2 链条断点：提到供需但无价格方向 ──
    if prem and not concl_up and not concl_down:
        return {"level": "L2", "kind": "有供需前提但无价格方向",
                "hits": list(prem.keys())[:4],
                "detail": "提到供需变化但未给出价格方向结论，无法与 bias 对照"}

    if bias == "neutral":
        return {"level": "L3", "kind": "中性且无方向冲突", "hits": [],
                "detail": "neutral，链条无冲突"}

    # ── L3：结论方向与 bias 一致 ──
    if bias == "bull" and cc_up and not cc_down:
        return {"level": "L3", "kind": "结论方向与 bias 一致",
                "hits": cc_up[:3],
                "detail": "结论「%s」（价格上行）与 bull 一致" % "、".join(cc_up[:2])}
    if bias == "bear" and cc_down and not cc_up:
        return {"level": "L3", "kind": "结论方向与 bias 一致",
                "hits": cc_down[:3],
                "detail": "结论「%s」（价格下行）与 bear 一致" % "、".join(cc_down[:2])}

    if not prem and not clauses:
        return {"level": "L2", "kind": "无供需前提也无因果结构",
                "hits": [],
                "detail": "reason 既无供需前提也无因果结构，无法用链条判读"}

    return {"level": "L3", "kind": "链条自洽", "hits": (concl_up + concl_down)[:3],
            "detail": "链条方向与 bias 一致"}


def judge_pair(main_reason, main_bias, remote_reason, remote_bias):
    """三方对比裁决（不使用票数，只用链条自洽性）。

    返回：
        verdict : 'keep_main' | 'flip_to_remote' | 'manual' | 'neutral_gap'
        reason  : 说明
        main_an : 主源判定
        remote_an: 远端判定
    """
    ma = analyze(main_reason, main_bias)
    ra = analyze(remote_reason, remote_bias)

    if remote_bias == "neutral" and main_bias != "neutral":
        return {"verdict": "neutral_gap", "reason":
                "远端给 neutral、主源给方向：属「保守 vs 给方向」的口径分歧，"
                "非因果链分歧，不能用链条判据裁决（远端：%s；主源：%s）"
                % (ra["detail"], ma["detail"]),
                "main_an": ma, "remote_an": ra}
    if main_bias == "neutral" and remote_bias != "neutral":
        return {"verdict": "manual", "reason":
                "主源给 neutral、远端给方向：需人工判读是否有可成链的传导渠道"
                "（主源：%s；远端：%s）" % (ma["detail"], ra["detail"]),
                "main_an": ma, "remote_an": ra}

    main_bad = ma["level"] in ("L0", "L1")
    remote_bad = ra["level"] in ("L0", "L1")

    if main_bad and not remote_bad:
        return {"verdict": "flip_to_remote", "reason":
                "主源自相矛盾（%s），远端链条自洽（%s）→ 采信远端方向"
                % (ma["detail"], ra["detail"]),
                "main_an": ma, "remote_an": ra}
    if remote_bad and not main_bad:
        return {"verdict": "keep_main", "reason":
                "远端自相矛盾（%s），主源链条自洽（%s）→ 保留主源，远端判错"
                % (ra["detail"], ma["detail"]),
                "main_an": ma, "remote_an": ra}
    if main_bad and remote_bad:
        return {"verdict": "manual", "reason":
                "双方链条均不自洽（主源：%s；远端：%s）→ 须人工定案"
                % (ma["detail"], ra["detail"]),
                "main_an": ma, "remote_an": ra}
    # 双方都自洽但方向相反
    return {"verdict": "manual", "reason":
            "双方链条各自自洽但方向相反（主源：%s；远端：%s）→ 真分歧，"
            "属口径/传导渠道理解差异，须人工判读"
            % (ma["detail"], ra["detail"]),
            "main_an": ma, "remote_an": ra}


if __name__ == "__main__":
    # 自检
    cases = [
        ("供应增加压制油价，短期对油价偏空。", "bear", "L3"),
        ("供给增加利好商品市场。", "bull", "L1"),
        ("库存增加推高油价。", "bull", "L1"),
        ("管道重启使原油供应恢复，供给增加压制油价。", "bear", "L3"),
        ("对股价构成利空压力", "bull", "L0"),
        ("属利好", "bear", "L0"),
    ]
    bad = 0
    for reason, bias, want in cases:
        got = analyze(reason, bias)
        ok = got["level"] == want
        if not ok:
            bad += 1
        print("%-6s %-4s want=%s got=%s  %s | %s"
              % ("OK" if ok else "FAIL", bias, want, got["level"],
                 reason[:26], got["detail"]))
    print("自检失败 %d 条" % bad)
