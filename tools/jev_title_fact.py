"""标题原文事实判据（#463 / #466 的第四方证据）。

为什么需要
----------
主源与远端的 reason 都是**模型生成的二手解释**（实测有把「伊朗还剩2000万桶原油」
读成「库存增加→供给宽松→bear」这类误读）。标题是数据源给的**一手文本**，
在两者与标题冲突时，一手文本优先 —— 这与 #465 裁决的精神一致
（原文事实不得改写；链条定方向）。

判据口径
--------
T1 标题含**供给事实词** → 推出价格方向（供给增加→bear / 供给减少→bull）
T2 标题无事实词但含**价格方向词** → 直接取方向（需排除「预计/预期/或将」
   等预测性修饰，预测不是事实）
T3 都无 → 本判据不适用（返回 None）

词表分层
--------
- 供给减少类：封锁/停产/关停/罢工/减产/中断/事故/撤离/检修/减量/停摆/销毁…
- 供给增加类：增产/产量增长/库存增加/供给增加/复产/投产/新增产能/解除封锁…
- 方向词类：上涨/下跌/承压/走强/走弱/上涨/下跌/利好/利空/应声上涨…

匹配规则：按长度降序贪心，避免子串冲突（「减产」优先于「产」，
「恢复供应」优先于「供应」）与方向词互相吞并。
"""
import re

SUPPLY_DOWN_FACT = [
    "供给中断", "供应中断", "生产中断", "运输中断",
    "停产", "关停", "罢工", "减产", "事故", "撤离", "检修", "减量",
    "停摆", "销毁", "封锁", "中断", "断供", "停运", "限产",
    "供应减少", "供给减少", "库存去化", "库存下降", "需求收缩",
]
SUPPLY_UP_FACT = [
    "恢复供应", "供应恢复", "恢复生产", "解除封锁", "复产",
    "产量增长", "产量增加", "产量提升", "产量上升", "产量增",
    "库存增加", "库存累积", "市场供给", "储备释放",
    "供给增加", "供应增加", "供给提升", "供应提升", "供给恢复",
    "增加供给", "增加供应", "供给扩", "供应扩",
    "产能释放", "新增产能", "产能扩张", "扩产", "增产", "投产",
    "出口创新高", "供应宽松", "供给宽松",
    "需求增加", "需求增长", "订单增加", "抢货", "补库需求",
]
DIRECTION_FACT = [
    "应声上涨", "大幅上涨", "持续上涨", "明显上涨", "价格上涨", "上涨",
    "应声下跌", "大幅下跌", "持续下跌", "明显下跌", "价格下跌", "下跌",
    "承压", "走强", "走弱", "偏强", "偏弱", "利好", "利空", "支撑",
    "反弹", "回落", "上行", "下行", "提振", "飙升", "暴跌",
]
PREDICT_MODIFIERS = ["预计", "预期", "或将", "可能", "有望", "料将", "预计将",
                      "据悉", "传", "拟", "计划", "若"]

_FACT_RE = re.compile(r"[\s，。、；：！？（）()「」“”\"',.;:!?\[\]【】\-—…·|/\\]+")

# ★2026-12-10 补：语序变体。标题常写「新增100万吨年铜产量」「产量预计增加」，
#   固定词表收不到 → 需按「产量 + 增量词」的组合模式识别为供给增加。
#   注意排除「减产/产量减少/产量下滑」等方向相反的写法（由 DOWN 表先占位）。
OUTPUT_UP_RE = re.compile(
    r"(产量|产能).{0,10}(增加|新增|提升|增长|上升|翻倍|扩)"
    r"|(增加|新增|提升|增长|上升|翻倍|扩).{0,10}产量"
    r"|产量.{0,4}翻倍")


def _assign(text, groups):
    """按长度降序贪心分配词项，避免子串吞并。groups = [(words, label), ...]"""
    t = text or ""
    found = {}
    for words, label in groups:
        for w in sorted(words, key=len, reverse=True):
            if w not in t:
                continue
            if any(w in fw and w != fw for fw in found):
                continue
            for fw in list(found):
                if fw in w and fw != w:
                    del found[fw]
            found[w] = label
    return found


def title_direction(title):
    """返回 (direction, basis)。direction ∈ 'bull' | 'bear' | None。"""
    t = title or ""
    if not t:
        return None, "标题为空"

    facts = _assign(t, [(SUPPLY_DOWN_FACT, "down"), (SUPPLY_UP_FACT, "up")])
    down = [w for w, l in facts.items() if l == "down"]
    up = [w for w, l in facts.items() if l == "up"]

    if down and not up:
        return "bull", "标题含供给减少事实（%s）→ 供给减少支撑价格" % "、".join(down[:2])
    if up and not down:
        return "bear", "标题含供给增加事实（%s）→ 供给增加压制价格" % "、".join(up[:2])
    if not down and not up and OUTPUT_UP_RE.search(t):
        return "bear", "标题含产量/产能增量表述（%s）→ 供给增加压制价格" % (
            OUTPUT_UP_RE.search(t).group(0)[:18])
    if down and up:
        # 双向事实 → 不用事实判据，退回方向词
        facts = {}
    else:
        pass

    # T2 方向词（排除预测性修饰）
    dirs = _assign(t, [(DIRECTION_FACT, "dir")])
    if dirs:
        w = list(dirs.keys())[0]
        # 预测性修饰：若修饰词出现在方向词前 12 字内，视为预期而非事实
        hit = [m for m in PREDICT_MODIFIERS if m in t]
        if hit:
            return None, "标题方向词「%s」带预测性修饰（%s），不作事实判据" % (w, "、".join(hit[:2]))
        up_w = ["上涨", "走强", "偏强", "利好", "支撑", "反弹", "上行", "提振", "飙升"]
        if any(x in w for x in up_w):
            return "bull", "标题直述价格方向「%s」" % w
        return "bear", "标题直述价格方向「%s」" % w

    return None, "标题无供给事实词也无方向词"


if __name__ == "__main__":
    cases = [
        ("伊朗称将很快封锁霍尔木兹海峡的“非法”航道。", "bull"),
        ("铜矿工人投票决定罢工，资产面临中断", "bull"),
        ("美国估计伊朗还剩2000万桶原油", None),
        ("委内瑞拉石油产量增8%", "bear"),
        ("原油价格应声上涨", "bull"),
        ("英国石油公司关停两座平台生产", "bull"),
        ("产量预期提升", "bear"),
        ("预计油价将上涨", None),
        ("储备释放增加市场供给", "bear"),
    ]
    bad = 0
    for title, want in cases:
        got, basis = title_direction(title)
        ok = got == want
        bad += 0 if ok else 1
        print("%-6s want=%-5s got=%-5s | %-34s | %s"
              % ("OK" if ok else "FAIL", str(want), str(got), title[:32], basis[:46]))
    print("自检失败 %d 条" % bad)
