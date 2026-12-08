# -*- coding: utf-8 -*-
r"""unit 内容分型（M/T/U）入库打标工具 —— 规则带版本号，默认 dry-run。

背景：单元每天新增约 1.6 条，"内容分型"原先靠人工临时判断，无法解释历史判定、
无法批量重算。本工具把分型固化为可版本化规则，入库即打标。

用法（Git Bash / Windows，只用标准库）：
  python tools/kb_corpus/unit_classify.py --input <jsonl>                        # dry-run
  python tools/kb_corpus/unit_classify.py --input <jsonl> --write                # 落盘到同名 _classified.jsonl
  python tools/kb_corpus/unit_classify.py --input <jsonl> --write --out <new>    # 落盘到指定新文件
  python tools/kb_corpus/unit_classify.py --input <jsonl> --write --rule-version v2 --reclassify
  python tools/kb_corpus/unit_classify.py --input <jsonl> --json                 # 机器可读摘要
  python tools/kb_corpus/unit_classify.py --input <jsonl> --id-map <map.jsonl>   # 用 id 迁移表补 pit

存量 unit 的 evidence.file 只有 `<项目>.md`、unit_id 只有序号，单独跑无法推出时点，
故支持 `--id-map` 读取 id-migrator 产出的 `_unit_id_map.jsonl`
（字段 legacy_unit_id / unit_id / video_key / seq），按 legacy_unit_id 取 video_key 再解析 pit。
映射表缺失或损坏不致命：退回原有解析顺序并告警。

写入字段（原有字段全部保留，只追加）：
  unit_class              M / T / U
  classify_rule_version   规则版本，默认 v2.1
  pit                     时点；来源见下
  expire_at               T 类 = pit + 3 天；其余 null（pit 为 null 时亦为 null）
  content_hash            sha256(claim)[:16]

pit 解析顺序：unit 自带 pit(self) → --id-map 映射(unit_id_map) → evidence.file → unit_id。
自带 pit 优先于映射表：记录自身的时点是自述事实，避免被外部映射表静默改写；
两者不一致时计入 `pit_conflicts` 告警。

`--id-map` 默认指向 `C:/项目/知识库/35_知识提炼/_unit_id_map.jsonl`（id-migrator 产出）。
默认表尚未生成时静默退回（摘要里 `id_map.error=映射表不存在`）；显式指定的表缺失/损坏则告警。
映射表按 `legacy_unit_id`（主键）与 `unit_id`（兜底键）**全等**匹配，不做前缀/模糊匹配，
因此 `legacy_whole_video`（整篇粒度，带 legacy 标记）与段级哈希命名空间的 unit 不会被混淆。

--reclassify 语义：全量重算且不丢历史 —— 已有 unit_class 先搬进 unit_class_prev，
旧规则版本搬进 classify_rule_version_prev，每行写 reclassified_at。

安全约束：默认 dry-run；只有 --write 才落盘，且只写 --out 指定的新文件；
不覆盖输入文件、不覆盖已存在的输出文件；不做删除；不触碰数据库。

已知缺陷（v1，待 v2 规则修）
--------------------------------
规则 v1 已冻结为基线锚点（拆条器 / 段切分器 / 健康报表共同引用 20/83/5），
以下缺陷**不在本版本修**，仅登记备查：改动判定逻辑会让"规则变了"与"管道变了"无法归因。
  1. `..._0063` t=6/k=6 落 U，实为方法论 —— `k>t` 与 `t>k` 双严格不等留下数词平局缝隙
  2. `..._0032` 含"第…课"硬优先压过 T（t=3>k=2）
  3. "禅中说禅第五时刻"类中文数字漏检（`第\s*\d+\s*课` 未覆盖汉字数字）
  4. `t>=3 且 k>=3` 占 50/108（46%），判定实际由 `t>k` 单点决定，长文本（中位 1247 字）
     天然 TIME 词更多 → 系统性偏 T
  5. 规则无"中性/过渡"档，所有非 M 非 T 都落 U，U 被当成垃圾桶
  6. 合并单元按主视频立类，不取成员最高优先级。实测 `..._0063` 主 U 而成员 1002_2058 为 M，
     导致该 M 内容在 legacy 口径不进抽取队列。v2 段切分按 114 条全量、不合并，该视频独立成段
     并被正确判 M，故只在 legacy 口径存在，**不修**。

库域（规则 d1，2026-11-20 加）
--------------------------------
`unit_domain`（finance/non_finance）答的是"锚点够不够"，不是"属不属于交易技术库"。
叠一层 `kb_domain` 三值：trading / macro_research / off_domain，**研报层按来源定域、
不看锚点**（实测理由见 kb_domain 的 docstring：20/463 全误判）。这一层不改 M/T/U 判定，
只影响"这条该不该进交易技术复核批"。

v2.1 词表（2026-11-20 批准）
--------------------------------
v2 首刷拦下 12,790 条；拟合发现其中约 274 条人判 pass 的交易术语被词表漏掉
（笔 / 级别 / 多头 / 胜率 / 支撑位 / 空头 / 拉升 / 多空 / 回撤 / 破位 / 低吸 / 压力位）。
v2.1 只把这 12 词补成中锚点（2 分），阈值、强锚点表、M/T 判据均不变；
v2 常量与 RULES["v2"] 原样保留，旧剥离清单可逐条反算。
另设 RULES["v2-disk"]：首刷落盘档生成于「补书籍词」之前（强表少 8 词），
当前 v2 常量已含补词，故落盘 6,948 只能用 v2-disk 逐条反算，不能拿当前 v2 冒充。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 同目录模块（覆盖表读取与匹配的唯一真相源；纯数据，不含判定逻辑）
sys.path.insert(0, str(Path(__file__).resolve().parent))
import unit_overrides as uo  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover - 非 utf8 终端兜底
    pass

RULE_VERSION_DEFAULT = "v2.1"
EXPIRE_DAYS_T = 3
TZ_CN = timezone(timedelta(hours=8))
DEFAULT_ID_MAP = "C:/项目/知识库/35_知识提炼/_unit_id_map_20261120.jsonl"
# 人工核实的人工分型覆盖表（只覆盖 unit_class，不改规则基线）
OVERRIDES_PATH = uo.DEFAULT_PATH

# 旧的 `_unit_id_map.jsonl`（108 行，只覆盖北斗股术）已被上表替代：它作为历史台账保留，
# 不再作默认值。新表由 tools/kb_corpus/unit_pit_index.py 从源 md 反解生成，
# 覆盖 18,369 行 / 19,738 单元（93.1%），未覆盖的 1,369 条逐条有因（见该脚本报告）。

# ---------------------------------------------------------------- 分型规则 v1
# 规则固定，一行一字不得改动；判定顺序也是规则的一部分（先 M，再 T，最后 U）。
TIME = re.compile(
    r"(今天|上午|下午|收盘|开盘|放量|缩量|账户|个股红|赚钱效应|承接|低开高走|高开低走|板块上|指数|日复盘)"
)
METH = re.compile(
    r"(第\s*\d+\s*课|核心内容|方法论|规则|条件|如果.{0,20}就|操作要点|口诀|标准|定义|意味着)"
)


def classify_v1(claim: str) -> str:
    """v1：M=方法论 / T=时效复盘 / U=未定。"""
    t = len(TIME.findall(claim))
    k = len(METH.findall(claim))
    if ("第" in claim and "课" in claim) or (k >= 3 and k > t):
        unit_class = "M"  # 方法论
    elif t > k:
        unit_class = "T"  # 时效复盘
    else:
        unit_class = "U"  # 未定
    return unit_class


# ---------------------------------------------------------------- 金融锚点词（v2 硬门槛）
# 病根：v1 的 M 判定靠 METH 正则（含「定义/标准/意味着」），科技博主讲 Agent、SysML
# 建模、创业流水也能命中，于是一批批"假 M"要靠人工在复核台账里剔（off_domain 占
# reject 的 64%）。v2 在分型前先过一道锚点硬门槛：命中不足直接判 non_finance。
#
# 门槛不是拍脑袋定的：拿全量存量跑分布体检（tools/kb_corpus/_calib_anchor_gate_20261120.py），
# 北斗股术 100% / 第二期 72% / 8 博主 59% / 全文案 45% / 缠论 40% / 创业笔记 12%，
# 被拦的抽查过，是文件头（source:/license:/lessons:）与序言闲谈，不是技术段。
ANCHOR_STRONG = re.compile(
    r"(缠论|缠中说禅|中枢|背驰|线段|分型|盘整|一买|二买|三买|一类买点|二类买点|三类买点|"
    r"买点|卖点|止损|止盈|止损位|止盈位|仓位|加仓|减仓|建仓|清仓|持仓|空仓|满仓|"
    r"涨停板|涨停|跌停|打板|连板|游资|主力|庄家|量价|量能|换手率|量比|委比|盘口|挂单|内外盘|"
    r"均线系统|均线|波浪理论|江恩|道氏|MACD|KDJ|布林带|RSI|金叉|死叉|"
    r"回测|阿尔法|贝塔|对冲|因子|择时|程序化交易|量化交易|"
    r"期权|期货|可转债|打新|周线|日线|月线|季线|筹码|短拆|换股|抛出|接回|"
    r"成交量|放量|缩量|选股|换手|"
    # 2026-11-20 补：书籍层（量学/缠论原著）的核心词，漏了它们会把整本书判成非金融。
    # 实测 伏击涨停/涨停密码 516 条里 490 条被判 non_finance，抽查全是量柱/量线论述。
    r"量柱|量线|量波|量学|操盘|看盘|盘口语言|盘感)"
)
ANCHOR_MID = re.compile(
    r"(K线|成交额|振幅|题材股|龙头股|龙头|价值投资|趋势交易|"
    r"市盈率|估值|基本面|财报|年报|季报|ETF|仓位管理|止损纪律|做多|做空|"
    r"股价|股市|A股|港股|美股|牛股|妖股|"
    r"股票|大盘|指数|板块|个股|上证|深证|创业板|科创板|北交所|基金|投资|理财|市场)"
)
# 落盘 v2 产物（_reclass_v2_20261120/，6,948 放行）生成于补词之前。
# 后来为避免整本量学/缠论书判成非金融，补了强词 量柱/量线/量波/量学/操盘/看盘/盘感
# 与中词 股价/股市/A股/港股/美股/牛股/妖股，但未重刷存量。以下 v2-disk 两表由
# `_probe_v2_disk_words_20261120.py` 从落盘档留存的 anchor_hits 反推（非凭记忆）：
# 当前 v2 相对落盘多出的正是这 14 个词，其余差异只是 hits 前 8 截断造成的位移。
_BOOK_STRONG_EXTRA = "量柱|量线|量波|量学|操盘|看盘|盘口语言|盘感"
_BOOK_MID_EXTRA = "股价|股市|A股|港股|美股|牛股|妖股"
ANCHOR_STRONG_DISK_TEXT = ANCHOR_STRONG.pattern.replace("|" + _BOOK_STRONG_EXTRA, "")
ANCHOR_MID_DISK_TEXT = ANCHOR_MID.pattern.replace("|" + _BOOK_MID_EXTRA, "")
for _label, _before, _after in (("强", ANCHOR_STRONG.pattern, ANCHOR_STRONG_DISK_TEXT),
                                ("中", ANCHOR_MID.pattern, ANCHOR_MID_DISK_TEXT)):
    if _before == _after:
        raise RuntimeError(f"v2-disk {_label}表剥离失败：补词串未命中，检查词表")
ANCHOR_STRONG_DISK = re.compile(ANCHOR_STRONG_DISK_TEXT)
ANCHOR_MID_DISK = re.compile(ANCHOR_MID_DISK_TEXT)
del _label, _before, _after
ANCHOR_WEAK = re.compile(r"(涨|跌|交易|行情|牛市|熊市)")
# v2.1 词表（2026-11-20 批准启用）：12 个中锚点词，来自
# _calib_wordlist_20261120.py 的「未被现表覆盖 且 在被拦的人判 pass 里命中 ≥30」。
# 只加中锚点（2 分），强/弱锚点表与门槛均不动；v2 常量保持原样以便旧口径复现。
ANCHOR_MID_EXTRA_V21 = (
    "笔", "级别", "多头", "胜率", "支撑位", "空头",
    "拉升", "多空", "回撤", "破位", "低吸", "压力位",
)
ANCHOR_MID_V21 = re.compile(
    ANCHOR_MID.pattern[:-1] + "|" + "|".join(ANCHOR_MID_EXTRA_V21) + ")"
)
for _w in ANCHOR_MID_EXTRA_V21:
    if not ANCHOR_MID_V21.fullmatch(_w):
        raise RuntimeError(f"v2.1 词表未生效：{_w}")
    if any(rx.search(_w) for rx in (ANCHOR_MID, ANCHOR_STRONG, ANCHOR_WEAK)):
        raise RuntimeError(f"v2.1 新增词已被 v2 覆盖，会重复计分：{_w}")
del _w

# 行情类强词：出现在段子、新闻、广告里的概率远高于技术论述。
# 短文档不拿它们当"技术锚点"，否则「今天涨停了」这种句子能直接过关。
ANCHOR_MARKET = re.compile(r"(涨停板|涨停|跌停|打板|连板|游资)")
CTA = re.compile(
    r"(点个?赞|点赞关注|关注我|加微信|扫码|进群|私信|评论区|领取|福利|免费领|下单|购买|课程报名|公众号|星球|小黄车|橱窗)"
)
ANCHOR_MIN_SCORE = 6      # 强 3 / 中 2 / 弱 1；6 分 = 两个独立概念同时出现
ANCHOR_MIN_STRONG = 1     # 必须至少一个高区分度词，挡住"涨/跌/市场"堆出来的分


def anchor_stats(text: str, wordlist_version: str = "v2") -> dict:
    """锚点计分。同一词只计一次（重复刷词不加分）。

    wordlist_version="v2.1" 只在词表上多 12 个中锚点词（ANCHOR_MID_EXTRA_V21）；
    默认 "v2" 保持旧口径逐字节可复现，避免历史剥离清单无法反算。
    """
    strong_rx = ANCHOR_STRONG_DISK if wordlist_version == "v2-disk" else ANCHOR_STRONG
    if wordlist_version == "v2-disk":
        mid_rx = ANCHOR_MID_DISK
    elif wordlist_version == "v2.1":
        mid_rx = ANCHOR_MID_V21
    else:
        mid_rx = ANCHOR_MID
    s_hits = set(strong_rx.findall(text))
    m_hits = set(mid_rx.findall(text)) - s_hits
    w_hits = set(ANCHOR_WEAK.findall(text))
    score = 3 * len(s_hits) + 2 * len(m_hits) + len(w_hits)
    hits = sorted(s_hits) + sorted(m_hits)
    return {
        "anchor_score": score,
        "anchor_strong": len(s_hits),
        "anchor_distinct": len(s_hits) + len(m_hits) + len(w_hits),
        "anchor_hits": hits[:8],
        "cta_hit": bool(CTA.search(text)),
        "wordlist_version": wordlist_version,
    }


def is_finance_anchored(text: str, st: dict = None, wordlist_version: str = None) -> bool:
    """金融锚点硬门槛（v2 / v2.1 共用判据，差别只在词表）。

    门槛随文本长度分两档，理由不是凑数：书籍层的概念句只有 30-80 字
    （「量柱有七种形态」），长视频段 300-800 字。同一个 6 分门槛会把整本书判成
    非金融（实测 490/516），而把短句门槛降成 3 分又会让「今天涨停了」过关。

      长文 (>=120 字)：score >= 6   —— 单词命中有可能是顺带提及，要累积
      短文 (< 120 字)：score >= 5   —— 一个强锚点 + 一个中词，才够

    两档都要求 strong >= 1：光靠「涨/跌/市场」堆出来的分一律不认。
    v2.1 只扩词表，不改这两档阈值。
    """
    wl = wordlist_version or (st or {}).get("wordlist_version") or "v2"
    st = st or anchor_stats(text, wl)
    if st["anchor_strong"] < ANCHOR_MIN_STRONG:
        return False
    # v2-disk 是首刷当时的真实口径：统一 6 分，没有后来的"短文一个技术强词即过"。
    # 四组合探针对落盘 19,738 条标签验证：老词表 + 统一 6 + strong>=1 → 6,948，0 不一致。
    if wl == "v2-disk":
        return st["anchor_score"] >= ANCHOR_MIN_SCORE
    if len(text) >= 120:
        return st["anchor_score"] >= ANCHOR_MIN_SCORE
    # 短概念句（书籍层 30-80 字）：命中的强锚点里有技术类（非纯行情词），一个就够；
    # 只有行情词时仍要攒到 5 分，避免「今天涨停了」过关。
    strong_rx = ANCHOR_STRONG_DISK if wl == "v2-disk" else ANCHOR_STRONG
    core_hits = {h for h in strong_rx.findall(text) if not ANCHOR_MARKET.fullmatch(h)}
    return bool(core_hits) or st["anchor_score"] >= 5


def classify_v2(claim: str, st: dict = None) -> str:
    """v2：先过金融锚点硬门槛，命中不足直接 U；过了再走 v1 的 M/T 判定。

    只加前置闸，不改 v1 的 M/T 判据 —— 这样「规则变了」与「管道变了」仍可分开归因：
    v2 相对 v1 的全部差异 = 被闸拦掉的那批，逐条可列。
    """
    st = st or anchor_stats(claim)
    if not is_finance_anchored(claim, st):
        return "U"
    return classify_v1(claim)


def classify_v2_disk(claim: str, st: dict = None) -> str:
    """v2-disk：首刷落盘档的历史口径（强表未补书籍词），仅供审计反算，不作默认。"""
    st = st or anchor_stats(claim, "v2-disk")
    if not is_finance_anchored(claim, st, "v2-disk"):
        return "U"
    return classify_v1(claim)


def classify_v21(claim: str, st: dict = None) -> str:
    """v2.1：与 v2 同一道闸、同一套 M/T 判据，只换扩词后的中锚点表。

    单列版本而不是原地改 v2，是为了让 `_reclass_v2_20261120/` 那一轮
    12,790 条剥离仍可按当时的词表逐条反算（审计可追溯）。
    """
    st = st or anchor_stats(claim, "v2.1")
    if not is_finance_anchored(claim, st, "v2.1"):
        return "U"
    return classify_v1(claim)


# 版本注册表。未注册的版本不臆造语义：沿用 v1 判定逻辑，仅标签不同，并在摘要里告警。
# v1 仍是基线条（文件头写明：拆条器/段切分器/健康报表共同引用 20/83/5），逻辑不动。
RULES = {"v1": classify_v1, "v2-disk": classify_v2_disk,
         "v2": classify_v2, "v2.1": classify_v21}
FALLBACK_RULE = "v1"

# ---------------------------------------------------------------- 库域三层（规则 d1）
# 为什么在「金融/非金融」之外还要再切一层：`finance` 是"锚点够不够"，不是"属不属于
# 交易技术库"。研报层 463 条里锚点判 finance 的只有 20 条，逐条核过，**没有一条**是
# 交易技术，全是宏观景气与产业线索；命中的是 放量 / 量价 / 中枢 / 主力 / 期货 这类
# 在宏观文本里同样高频的词（"专项债发行明显放量""螺纹钢量价共振""800G 需求持续放量"）。
# 也就是说：研报层的域不能靠词判，必须靠来源判。靠词判的后果是 443 条宏观研报被当成
# "非金融噪声"，而它们既不该丢、也不该混在交易技术批里让人逐条挑。
KB_DOMAIN_TRADING = "trading"          # 交易技术（进复核批、进因子）
KB_DOMAIN_MACRO = "macro_research"     # 宏观/政策/产业研报（独立成域，不进交易技术批）
KB_DOMAIN_OFF = "off_domain"           # 域外内容（视频层的段子/科技/创业流水等）
SOURCE_DOMAIN_OVERRIDE = {"研报": KB_DOMAIN_MACRO}
DOMAIN_RULES_VERSION = "d1"


def kb_domain(source: str, claim: str, st: dict = None, wordlist_version: str = "v2.1"):
    """库域三分，返回 (domain, reason)。

    来源优先：`source` 命中 SOURCE_DOMAIN_OVERRIDE 的直接定域，**不参与锚点判定**——
    研报层用锚点判会把宏观稿误标成交易技术（实测 20/463 全误，见上方说明）。
    其余来源走锚点尺子：过闸 = trading，不过 = off_domain。
    默认词表 v2.1（下游筛批口径）；传 "v2" 可复现 d1 当时的判定。
    """
    src = (source or "").strip()
    if src in SOURCE_DOMAIN_OVERRIDE:
        return SOURCE_DOMAIN_OVERRIDE[src], "source:" + src
    st = st or anchor_stats(claim or "", wordlist_version)
    if is_finance_anchored(claim or "", st, wordlist_version):
        return KB_DOMAIN_TRADING, "anchor_pass"
    return KB_DOMAIN_OFF, "anchor_block"

# -------------------------------------------------------------------- 时点
VIDEO_KEY = re.compile(r"(20\d{2})(\d{2})(\d{2})_(\d{2})(\d{2})")
PID_DATE = re.compile(r"(20\d{2})(\d{2})(\d{2})")   # 项目名里的批次日期（无时分）


def _parse_dt(text: str):
    """把 ISO 风格时间串解析为带 +08:00 的 datetime，失败返回 None。"""
    s = str(text).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ_CN)
    return dt.astimezone(TZ_CN)


def _fmt_dt(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def _evidence_file(rec: dict) -> str:
    ev = rec.get("evidence")
    if isinstance(ev, dict):
        val = ev.get("file")
        return val if isinstance(val, str) else ""
    return ""


def _pit_from_video_key(text: str):
    """从含 YYYYMMDD_HHMM 的串解析时点，失败返回 None。"""
    m = VIDEO_KEY.search(text or "")
    if not m:
        return None
    y, mo, d, hh, mm = (int(x) for x in m.groups())
    try:
        return datetime(y, mo, d, hh, mm, tzinfo=TZ_CN)
    except ValueError:
        return None


def load_id_map(path):
    """读取 id-migrator 的 _unit_id_map.jsonl。

    返回 (by_legacy, by_unit, meta)。任何异常都不抛出——退回空映射并记录到 meta["error"]，
    由调用方告警后按原有顺序解析，保证单点坏文件不会让整批打标失败。
    """
    meta = {"path": str(path), "loaded": False, "rows": 0, "invalid": 0, "error": None}
    by_legacy, by_unit = {}, {}
    p = Path(path)
    try:
        if not p.is_file():
            meta["error"] = "映射表不存在"
            return by_legacy, by_unit, meta
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                meta["rows"] += 1
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    meta["invalid"] += 1
                    continue
                if not isinstance(row, dict):
                    meta["invalid"] += 1
                    continue
                vk = row.get("video_key")
                if not isinstance(vk, str) or not VIDEO_KEY.search(vk):
                    meta["invalid"] += 1
                    continue
                legacy = row.get("legacy_unit_id")
                new_id = row.get("unit_id")
                if isinstance(legacy, str) and legacy:
                    by_legacy.setdefault(legacy, vk)
                if isinstance(new_id, str) and new_id:
                    by_unit.setdefault(new_id, vk)
        meta["loaded"] = bool(by_legacy or by_unit)
        if not meta["loaded"]:
            meta["error"] = "映射表无可用的 legacy_unit_id + video_key 行"
    except OSError as exc:
        meta["error"] = f"映射表读取失败: {exc}"
        return {}, {}, meta
    return by_legacy, by_unit, meta


def resolve_pit(rec: dict, id_map=None):
    """解析时点。返回 (pit_str_or_None, source, pit_dt_or_None)。

    顺序：unit 自带 pit(self) → id_map 映射(unit_id_map) → evidence.file → unit_id → unresolved。
    自带 pit 若无法解析，原值照搬保留（不丢数据），但 pit_dt 为 None，且不再用映射表覆盖。
    """
    raw = rec.get("pit")
    if isinstance(raw, str) and raw.strip():
        dt = _parse_dt(raw)
        if dt is not None:
            return _fmt_dt(dt), "self", dt
        return raw.strip(), "self(unparsed)", None
    if isinstance(raw, datetime):
        dt = raw if raw.tzinfo else raw.replace(tzinfo=TZ_CN)
        return _fmt_dt(dt), "self", dt

    if id_map is not None:
        by_legacy, by_unit = id_map
        uid = str(rec.get("unit_id") or "")
        legacy = rec.get("legacy_unit_id")
        vk = None
        for key in (legacy if isinstance(legacy, str) else None, uid):
            if not key:
                continue
            vk = by_legacy.get(key) or by_unit.get(key)
            if vk:
                break
        if vk:
            dt = _pit_from_video_key(vk)
            if dt is not None:
                return _fmt_dt(dt), "unit_id_map", dt

    for source, text in (
        ("evidence_file", _evidence_file(rec)),
        ("unit_id", str(rec.get("unit_id") or "")),
    ):
        dt = _pit_from_video_key(text)
        if dt is None:
            continue
        # ★ 陷阱：项目名里带日期时，unit_id 里必然出现 `20261108_0001` 这种串，
        #   正则能从中"解析出"一个时点——但那只是批次号，不是这条内容的发布时点。
        #   实测：缠论 179 条、全部文案 527 条曾因此得到"2026-11-10 00:31"这类假 pit，
        #   T 类 expire_at 跟着算错。这里拒收，并单独计数让人看得见，不静默吞掉。
        if source == "unit_id" and _same_date_as_project(rec, dt):
            return None, "unit_id(批次日期)", None
        return _fmt_dt(dt), source, dt
    return None, "unresolved", None


def _same_date_as_project(rec: dict, dt: datetime) -> bool:
    """unit_id 解析出的日期是否就是 project_id 里那个批次日期。

    project_id 里的批次日期不带时分（`视频号学习_全部文案_20261108`），
    所以这里用只认 8 位日期的正则，不能用 VIDEO_KEY（它要求 `_HHMM`）。
    """
    m = PID_DATE.search(str(rec.get("project_id") or ""))
    if not m:
        return False
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) == (dt.year, dt.month, dt.day)


# ------------------------------------------------------------------ 人工覆盖表
# 为什么需要（2026-12-09 实测驱动）：
#   v1/v2 判定依赖**显式**方法论术语（定义/规则/标准/口诀）。但中文交易视频讲方法论
#   几乎都用口语句式（「我们要求…」「我们定义是…」「至少要大于8%」），METH 正则完全看不见。
#   同时长文本天然 TIME 词更多 → 规则文件头「已知缺陷」第4条已登记「系统性偏 T」。
#   实测口径：全库 1378 条视频号视频里，此类「METH<3 但口语方法论信号≥3」仅 3 条（0.2%），
#   **不构成系统性词表失效** —— 故不动全局规则（v1 是归因锚点，一行一字不得改动）。
#   正确处置：个案走**显式覆盖表**，可审、可回滚、留痕，不污染规则基线。
#
# 覆盖表条目必填：project_id + video_key（精确匹配）+ unit_class + reason + reviewed_by。
# 缺 reason / reviewed_by 的条目一律拒绝加载（防止无据覆盖悄悄进生产）。
_OVERRIDES_CACHE: dict | None = None


def load_overrides(path: Path | None = None) -> tuple[dict, list[str]]:
    """加载覆盖表 → (table, 拒绝原因列表)。实现委托给 unit_overrides（单一真相源）。"""
    return uo.load_overrides(path)


def lookup_override(rec: dict, table: dict) -> dict | None:
    """按 unit 精确匹配优先、video 匹配兜底。实现委托给 unit_overrides。"""
    return uo.lookup(rec, table)


# ------------------------------------------------------------------ 单条打标
def annotate(rec: dict, rule_version: str, reclassify: bool, now_iso: str, stats: dict,
             id_map=None, overrides_table: dict | None = None) -> dict:
    """返回追加字段后的新记录（不改动入参）。"""
    out = dict(rec)  # 保留原有字段与顺序
    claim = rec.get("claim")
    claim = claim if isinstance(claim, str) else ""

    impl_version = rule_version if rule_version in RULES else FALLBACK_RULE
    if rule_version not in RULES:
        stats["unregistered_rule_versions"].add(rule_version)
    st = anchor_stats(claim, impl_version) if impl_version in ("v2-disk", "v2", "v2.1") else None
    unit_class = RULES[impl_version](claim, st) if st is not None else RULES[impl_version](claim)

    # 人工覆盖（2026-12-09）：规则判定之后、expire_at 计算之前。
    # 放在此处的原因：T→M 覆盖后 expire_at 走下面的 else 分支自然置 null，
    # 方法论卡不会被 3 天过期调度误杀；M→T 覆盖则仍按 T 生成 expire_at。
    ov = lookup_override(rec, overrides_table) if overrides_table else None
    if ov is not None:
        stats["override_applied"] = stats.get("override_applied", 0) + 1
        if ov.get("unit_class") != unit_class:
            stats["override_changed"] = stats.get("override_changed", 0) + 1
            stats.setdefault("override_details", []).append({
                "unit_id": rec.get("unit_id"),
                "rule_class": unit_class,
                "override_class": ov.get("unit_class"),
                "reason": ov.get("reason"),
                "reviewed_by": ov.get("reviewed_by"),
            })
        # 留痕：规则原判与覆盖引用都写进记录，「为什么这条被改判」在数据层即可查
        out["unit_class_rule"] = unit_class
        out["unit_class_override_ref"] = uo.override_ref(ov)
        unit_class = ov.get("unit_class")

    pit_str, pit_source, pit_dt = resolve_pit(rec, id_map)
    if pit_str is None:
        stats["pit_failed"] += 1
    else:
        stats["pit_ok"] += 1
    stats["pit_sources"][pit_source] = stats["pit_sources"].get(pit_source, 0) + 1

    # 自带 pit 与映射表 video_key 不一致时留痕（不覆盖，只告警）
    if id_map is not None and pit_source == "self":
        by_legacy, by_unit = id_map
        uid = str(rec.get("unit_id") or "")
        legacy = rec.get("legacy_unit_id")
        vk = None
        for key in (legacy if isinstance(legacy, str) else None, uid):
            if key and (by_legacy.get(key) or by_unit.get(key)):
                vk = by_legacy.get(key) or by_unit.get(key)
                break
        map_dt = _pit_from_video_key(vk) if vk else None
        if map_dt is not None and pit_dt is not None and map_dt != pit_dt:
            stats["pit_conflicts"].append((rec.get("unit_id"), _fmt_dt(pit_dt), _fmt_dt(map_dt)))

    expire_at = None
    if unit_class == "T":
        if pit_dt is not None:
            expire_at = _fmt_dt(pit_dt + timedelta(days=EXPIRE_DAYS_T))
            stats["expire_generated"] += 1
        else:
            stats["t_expire_missing"] += 1
            stats["warn_rows"].append((rec.get("unit_id"), "T 类 pit 无法解析，expire_at 置 null"))

    if reclassify:
        prev = rec.get("unit_class")
        if isinstance(prev, str) and prev:
            out["unit_class_prev"] = prev
            stats["prev_kept"] += 1
            prev_ver = rec.get("classify_rule_version")
            if isinstance(prev_ver, str) and prev_ver and prev_ver != rule_version:
                out["classify_rule_version_prev"] = prev_ver
        out["reclassified_at"] = now_iso
        stats["reclassified"] += 1

    out["unit_class"] = unit_class
    out["classify_rule_version"] = rule_version
    if st is not None:
        # 只在 v2 写锚点字段：v1 的输出保持逐字节可复现（基线条不能因加字段而变胖）
        out["unit_domain"] = "finance" if is_finance_anchored(claim, st, impl_version) else "non_finance"
        out["anchor_score"] = st["anchor_score"]
        out["anchor_strong"] = st["anchor_strong"]
        out["anchor_hits"] = st["anchor_hits"]
        out["cta_hit"] = st["cta_hit"]
        if out["unit_domain"] == "non_finance":
            stats["domain_out"] += 1
            if st["cta_hit"]:
                stats["cta_out"] += 1
    out["pit"] = pit_str
    out["expire_at"] = expire_at
    out["content_hash"] = hashlib.sha256(claim.encode("utf-8")).hexdigest()[:16]
    stats["counts"][unit_class] = stats["counts"].get(unit_class, 0) + 1
    return out


# ---------------------------------------------------------------------- 输出
def _pct(n: int, total: int) -> str:
    return f"{(n / total * 100):.1f}%" if total else "0.0%"


def print_report(res: dict, total: int, samples: dict) -> None:
    counts = res["counts"]
    print("=" * 66)
    print(f"unit 内容分型 · 规则 {res['rule_version']} · {'写入模式' if res['write'] else 'DRY-RUN（未落盘）'}")
    print("=" * 66)
    print(f"输入      : {res['input']}")
    print(f"记录数    : {total}")
    print(f"输出      : {res['out'] if res['write'] else '(dry-run 不产生文件)'}")
    print("-" * 66)
    print("分型计数：")
    for cls in ("M", "T", "U"):
        n = counts.get(cls, 0)
        label = {"M": "方法论", "T": "时效复盘", "U": "未定"}[cls]
        print(f"  {cls} {label:<6} {n:>4} 条   占比 {_pct(n, total)}")
    if res.get("domain"):
        print("-" * 66)
        fin = res["domain"].get("finance", 0)
        non = res["domain"].get("non_finance", 0)
        print(f"领域硬门槛 : finance {fin} 条 ({_pct(fin, total)}) / "
              f"non_finance {non} 条 ({_pct(non, total)})")
        if non:
            print(f"             non_finance 已被挡在 M/T 之外（含 CTA 话术 {res.get('cta_out', 0)} 条）")
    print("-" * 66)
    print(f"pit 解析成功 : {res['pit_ok']} / {total}  ({_pct(res['pit_ok'], total)})")
    print(f"pit 解析失败 : {res['pit_failed']}")
    labels = (
        ("self", "自带 pit"),
        ("unit_id_map", "id 迁移表"),
        ("evidence_file", "evidence.file"),
        ("unit_id", "unit_id"),
        ("self(unparsed)", "自带 pit 脏值"),
        ("unit_id(批次日期)", "unit_id 里只有项目批次日期"),
        ("unresolved", "解析不出"),
    )
    print("pit 来源分布 : " + ", ".join(f"{k}={res['pit_sources'].get(k, 0)}" for k, _ in labels))
    print(f"expire_at 生成 : {res['expire_generated']} 条（T 类 pit+{EXPIRE_DAYS_T} 天）")
    if res["t_expire_missing"]:
        print(f"⚠ T 类但 pit 缺失 : {res['t_expire_missing']} 条 —— expire_at 置 null")
    if res["id_map"]:
        im = res["id_map"]
        if im["loaded"]:
            print(
                f"id-map        : {im['path']}（{im['rows']} 行，可用 legacy/unit 键映射"
                f"{'，无效行 ' + str(im['invalid']) if im['invalid'] else ''}）"
            )
        else:
            print(f"⚠ id-map 不可用 : {im['path']} —— {im['error']}（已退回原有解析顺序）")
    if res["pit_conflicts"]:
        print(f"⚠ 自带 pit 与映射表不一致 : {len(res['pit_conflicts'])} 条（保留自带值）")
    if res["reclassified"]:
        print(f"reclassify    : 重算 {res['reclassified']} 条，沿用旧 unit_class {res['prev_kept']} 条")
    ov = res.get("overrides") or {}
    if ov.get("applied"):
        print(
            f"人工覆盖     : 命中 {ov['applied']} 条（改判 {ov.get('changed', 0)} 条）"
            f" —— {ov.get('path')}"
        )
        for det in (ov.get("details") or [])[:3]:
            print(
                f"  - {det.get('unit_id')}: {det.get('rule_class')} → {det.get('override_class')}"
                f"（{det.get('reason', '')[:40]}）"
            )
    if ov.get("rejected"):
        print(f"⚠ 覆盖表拒载 {len(ov['rejected'])} 条：" + "；".join(ov["rejected"][:3]))
    if res["unregistered_rule_versions"]:
        print(
            "⚠ 未注册规则版本 "
            + ", ".join(sorted(res["unregistered_rule_versions"]))
            + f"：沿用 {FALLBACK_RULE} 判定逻辑，仅标签不同"
        )
    print("-" * 66)
    for cls in ("M", "T", "U"):
        print(f"样例 {cls}：")
        rows = samples.get(cls, [])
        if not rows:
            print("  (无)")
        for uid, head in rows:
            print(f"  - {uid} | {head}")
    print("=" * 66)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="unit 内容分型（M/T/U）打标，默认 dry-run。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--input", required=True, help="输入 jsonl")
    ap.add_argument("--out", default=None, help="输出 jsonl（新文件），默认 <输入名>_classified.jsonl")
    ap.add_argument("--write", action="store_true", help="真正落盘；缺省仅 dry-run")
    ap.add_argument("--rule-version", default=RULE_VERSION_DEFAULT,
                    help="规则版本，默认 v2.1（v1 基线、v2 首刷口径均冻结可复现）")
    ap.add_argument("--reclassify", action="store_true", help="全量重算并保留旧判定")
    ap.add_argument(
        "--id-map",
        default=None,
        help="id-migrator 的 _unit_id_map.jsonl，用于补 pit（缺省用 " + DEFAULT_ID_MAP + "）",
    )
    ap.add_argument(
        "--overrides",
        default=None,
        help="人工分型覆盖表 json（缺省用 " + str(OVERRIDES_PATH) + "）",
    )
    ap.add_argument("--json", action="store_true", help="以 JSON 输出摘要")
    ap.add_argument("--samples", type=int, default=3, help="每类样例条数，默认 3")
    args = ap.parse_args(argv)

    src = Path(args.input)
    if not src.is_file():
        print(f"[错误] 输入文件不存在：{src}", file=sys.stderr)
        return 2

    out_path = Path(args.out) if args.out else src.with_name(f"{src.stem}_classified.jsonl")
    # 安全：绝不写输入文件本身（含符号链接/大小写差异）
    same = out_path.resolve() == src.resolve()
    if not same and out_path.exists():
        try:
            same = out_path.samefile(src)
        except OSError:
            same = False
    if same:
        print(f"[错误] --out 不能指向输入文件：{out_path}", file=sys.stderr)
        return 2
    if args.write and out_path.exists():
        print(f"[错误] 输出文件已存在，拒绝覆盖：{out_path}\n       请换一个新路径。", file=sys.stderr)
        return 2

    records = []
    bad_lines = []
    with src.open("r", encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                bad_lines.append((i, str(exc)))
                continue
            if isinstance(obj, dict):
                records.append(obj)
            else:
                bad_lines.append((i, "非 JSON 对象"))
    if bad_lines:
        print(f"[错误] 输入存在无法解析的行（{len(bad_lines)} 条），先修数据再跑：", file=sys.stderr)
        for i, msg in bad_lines[:5]:
            print(f"  第 {i} 行: {msg}", file=sys.stderr)
        return 2

    stats = {
        "counts": {},
        "pit_ok": 0,
        "pit_failed": 0,
        "pit_sources": {},
        "expire_generated": 0,
        "t_expire_missing": 0,
        "reclassified": 0,
        "prev_kept": 0,
        "unregistered_rule_versions": set(),
        "warn_rows": [],
        "pit_conflicts": [],
        "domain_out": 0,
        "cta_out": 0,
    }
    id_map = None
    id_map_meta = None
    # 缺省即读约定路径（集成后自动生效）；默认表尚未生成属正常状态，静默退回；
    # 用户显式指定的表缺失/损坏才告警，避免"还没生成"被当成配置错误反复刷屏。
    id_map_path = args.id_map if args.id_map else DEFAULT_ID_MAP
    id_map_explicit = bool(args.id_map)
    by_legacy, by_unit, id_map_meta = load_id_map(id_map_path)
    if id_map_meta["loaded"]:
        id_map = (by_legacy, by_unit)
    elif id_map_explicit:
        print(
            "⚠ [告警] id-map 不可用：{} —— {}，退回原有解析顺序".format(
                id_map_meta["path"], id_map_meta["error"]
            ),
            file=sys.stderr,
        )

    now_iso = _fmt_dt(datetime.now(TZ_CN))
    # 人工覆盖表（2026-12-09）：个案处置，不动规则基线。
    # 缺省即读约定路径，集成后自动生效；表不存在属正常状态（静默退回），
    # 显式指定却缺失/损坏才告警，避免"还没生成"被当成配置错误反复刷屏。
    ov_path = Path(args.overrides) if args.overrides else OVERRIDES_PATH
    ov_explicit = bool(args.overrides)
    overrides_table, ov_rejected = load_overrides(ov_path)
    ov_meta = {
        "path": str(ov_path),
        "loaded": bool(overrides_table),
        "entries": len(overrides_table),
        "rejected": ov_rejected,
        "error": None,
    }
    if not overrides_table and ov_explicit:
        ov_meta["error"] = "覆盖表不存在或无可用条目"
        print(
            "⚠ [告警] 覆盖表不可用：{} —— 已退回纯规则判定".format(ov_path),
            file=sys.stderr,
        )
    elif ov_rejected:
        print(
            "⚠ [告警] 覆盖表有 {} 条被拒载：{}".format(
                len(ov_rejected), "；".join(ov_rejected[:3])
            ),
            file=sys.stderr,
        )

    annotated = [
        annotate(r, args.rule_version, args.reclassify, now_iso, stats, id_map, overrides_table)
        for r in records
    ]

    samples = {}
    for rec in annotated:
        cls = rec["unit_class"]
        bucket = samples.setdefault(cls, [])
        if len(bucket) < args.samples:
            claim = rec.get("claim") if isinstance(rec.get("claim"), str) else ""
            bucket.append((rec.get("unit_id", "<no unit_id>"), claim[:40]))

    total = len(annotated)
    dom = {}
    for rec in annotated:
        d = rec.get("unit_domain")
        if d:
            dom[d] = dom.get(d, 0) + 1
    result = {
        "rule_version": args.rule_version,
        "write": bool(args.write),
        "input": str(src),
        "out": str(out_path),
        "total": total,
        "counts": {k: stats["counts"].get(k, 0) for k in ("M", "T", "U")},
        "ratio": {k: round(stats["counts"].get(k, 0) / total, 4) if total else 0.0 for k in ("M", "T", "U")},
        "domain": dom,
        "domain_out": stats["domain_out"],
        "cta_out": stats["cta_out"],
        "pit_ok": stats["pit_ok"],
        "pit_failed": stats["pit_failed"],
        "pit_rate": round(stats["pit_ok"] / total, 4) if total else 0.0,
        "pit_sources": {
            k: stats["pit_sources"].get(k, 0)
            for k in ("self", "unit_id_map", "evidence_file", "unit_id",
                   "self(unparsed)", "unit_id(批次日期)", "unresolved")
        },
        "expire_generated": stats["expire_generated"],
        "t_expire_missing": stats["t_expire_missing"],
        "id_map": id_map_meta,
        "pit_conflicts": [
            {"unit_id": u, "self": s, "id_map": m} for u, s, m in stats["pit_conflicts"]
        ],
        "reclassified": stats["reclassified"],
        "prev_kept": stats["prev_kept"],
        "overrides": {
            **ov_meta,
            "applied": stats.get("override_applied", 0),
            "changed": stats.get("override_changed", 0),
            "details": stats.get("override_details", []),
        },
        "unregistered_rule_versions": sorted(stats["unregistered_rule_versions"]),
        "warnings": [{"unit_id": uid, "msg": msg} for uid, msg in stats["warn_rows"]],
        "samples": {k: [{"unit_id": u, "claim_head": h} for u, h in v] for k, v in samples.items()},
        "written": False,
    }

    if args.write:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8", newline="\n") as f:
            for rec in annotated:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        result["written"] = True
        result["bytes"] = out_path.stat().st_size

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_report(result, total, samples)
        if result["warnings"]:
            shown = result["warnings"][:5]
            print(f"告警（{len(result['warnings'])} 条，展示前 {len(shown)}）：")
            for w in shown:
                print(f"  - {w['unit_id']}: {w['msg']}")
            print("=" * 66)

    return 0


if __name__ == "__main__":
    sys.exit(main())
