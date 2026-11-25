# -*- coding: utf-8 -*-
"""jev_remote_judge.py — 远端 GPU 判读 runner（LM Studio OpenAI 兼容 API）。

同构纪律：判读 prompt、温度、token 预算、schema 校验、低置信重采样、
组装与锚点推导全部复用本机 news_ai 的既有实现（import 黑盒调用），
仅运输层从本机 Ollama /api/chat 换成远端 LM Studio /v1/chat/completions。
判读语义与 jev_judge_one_local 零分歧；src 标记 "remote"（meter.model 留模型名）。

背景：qwen3.5-9b 在 LM Studio 模板强制思考（/no_think、chat_template_kwargs、
system 位软开关均无效，实测 3 轮），故远端用非思考判读模型
qwen2.5-7b-instruct（HF 直链下载，2026-11-18）。

输入：jev_export_judge.py 的快照 jsonl（id/source/ts/title/stocks）。
输出：results_<stamp>.jsonl 每行 {"id","jev","model"}；失败行另落
      <out>.fail.jsonl 并在汇总打印，供回填脚本跳过与记账。

用法:
  python jev_remote_judge.py --in data/jev_judge/export_X.jsonl --limit 1000
"""

import json
import os
import sys
import time
import datetime

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import news_ai as N  # noqa: E402  黑盒复用校验/组装链（同构纪律）

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_API = "http://10.8.0.4:1235/v1/chat/completions"
DEFAULT_MODEL = "qwen2.5-7b-instruct"
NUM_PREDICT = 320          # 与 jev_judge_one_local num_predict 同值
TEMPERATURE = 0.1          # 同值
DEFAULT_TIMEOUT = 120

# LM Studio 需 json_schema 强制（对应 Ollama format:json 的角色）；
# 枚举与 base prompt 逐字对齐，_validate_jev 仍是最终裁决。
_JEV_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "jev",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "bias": {"type": "string",
                         "enum": ["bull", "bear", "neutral"]},
                "conf": {"type": "number"},
                "scope": {"type": "string",
                          "enum": ["cn", "hk", "us", "commodity",
                                   "crypto", "fx", "macro", ""]},
                "event_type": {"type": "string",
                               "enum": ["earnings", "policy", "rate",
                                        "trade", "supply", "demand",
                                        "price", "ma", "equity", "credit",
                                        "risk", "tech", "macro", "geo",
                                        "other"]},
                "impact": {"type": "string",
                           "enum": ["low", "medium", "high"]},
                "companies": {"type": "array",
                              "items": {"type": "string"}},
                "reason": {"type": "string"},
                "horizon": {"type": "string",
                            "enum": ["intraday", "days", "weeks",
                                     "long", "unknown"]},
                "prob": {"type": "object", "properties": {
                    "bull": {"type": "number"},
                    "bear": {"type": "number"},
                    "neutral": {"type": "number"}},
                    "required": ["bull", "bear", "neutral"]},
            },
            "required": ["bias", "conf", "scope", "event_type", "impact",
                         "companies", "reason", "horizon", "prob"],
        },
    },
}


def build_prompt(title, stocks):
    """与 news_ai.jev_judge_one_local 的 base prompt 逐字同构。"""
    tag = ("（关联标的：%s）" % "/".join(stocks)) if stocks else ""
    return (
        "财经快讯：%s%s\n判断该快讯对相关市场【资产价格】的短期影响方向，只输出 JSON："
        '{"bias":"bull|bear|neutral","conf":0.0到1.0,'
        '"scope":"cn|hk|us|commodity|crypto|fx|macro",'
        '"event_type":"<事件类别枚举>","impact":"low|medium|high",'
        '"companies":["相关A股代码"],"reason":"30字内判断依据（只写依据本身）",'
        '"horizon":"intraday|days|weeks|long",'
        '"prob":{"bull":0.0,"bear":0.0,"neutral":0.0}}，'
        "不要输出其他内容。"
        "scope 枚举（资产/市场范围）：cn A股、hk 港股、us 美股、commodity 商品、"
        "crypto 加密、fx 外汇、macro 宏观（无法确定时填空字符串，不要猜）。"
        "event_type 枚举：earnings业绩/policy政策/rate利率/trade贸易/supply供给/"
        "demand需求/price价格/ma并购/equity股权/credit债务/risk风险/tech技术/"
        "macro宏观/geo地缘/other其他。impact：low低/medium中/high高。"
        "companies 只填明确关联的A股代码（6位数字），"
        "无则空数组。"
        "判向前依次过两道门（只输出最终 JSON，不输出分析过程）。"
        "1.证据门：E0=只有发布、举办、开幕、研讨、评论、见闻、综述、表态或常规披露，"
        "无新增订单、业绩、价格、供需、政策等可验证事实；E1=有经营、技术或项目进展但无量化；"
        "E2=有明确订单、业绩、价格、供需、政策落地等事实；"
        "E3=另有金额、比例、持续时间或业务占比。去掉褒贬形容词后没有新增事实即为E0。"
        "E0必须 neutral+low；E1仅在标的与经营直接相关时允许弱 bull/bear 且 impact=low，"
        "否则 neutral+low；medium/high 必须有E3量化依据。"
        "2.传导门：非 neutral 必须能形成“事件→收入/成本/供需/经营/估值渠道→相关市场/行业/公司”"
        "的直接链条，并从受影响资产视角判断；缺标的或渠道、只有假想或二次间接传导时不得给方向，"
        "判 neutral+low。海外社会/领事/公共卫生、弱地缘及短时故障，无明确资产暴露和可观察渠道时"
        "判 neutral；不得从短时故障直接推导营收损失，也不得把消费者视角当作公司视角。"
        "3.reason 必须写原文具体事实和传导渠道，与 bias 一致；"
        "不得只写“利好/利空/提振/情绪”。"
        "口径：只看对资产价格的直接影响——外交会晤、一般性产业与技术进展、常规信息披露、"
        "国债/政策性金融债发行供给等属 neutral；明确的需求扩张、超预期业绩、降息等利好才判 bull；"
        "明确的供给冲击、业绩暴雷、加息、制裁等才判 bear。" % (title[:100], tag)
    )


class RemoteJudge(object):
    def __init__(self, api=DEFAULT_API, model=DEFAULT_MODEL,
                 timeout=DEFAULT_TIMEOUT, session=None):
        self.api = api
        self.model = model
        self.timeout = timeout
        self.sess = session or requests.Session()
        # 判例（2026-11-18 试跑首翻车）：requests 默认吃环境变量代理，
        # 10.8.0.4 内网直连被本机代理劫持 → LM Studio 403/连接重置，
        # 1000 行全灭。LAN 判读必须 trust_env=False 直连。
        self.sess.trust_env = False

    def ask(self, prompt):
        """单次请求 → dict。与本地 _ask 契约一致：返回解析后的 JSON 对象。"""
        r = self.sess.post(self.api, json={
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "temperature": TEMPERATURE,
            "max_tokens": NUM_PREDICT,
            "response_format": _JEV_SCHEMA,
        }, timeout=self.timeout)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"].get("content") or ""
        return json.loads(content)

    def judge(self, title, stocks):
        """单条判读 → 组装后的 jev dict；失败返回 None（与本地同契约）。"""
        if not title:
            return None
        _t0 = time.time()
        base = build_prompt(title, stocks)
        try:
            j = self.ask(base)
        except Exception as e:
            print("jev_remote parse FAIL %s" % str(e)[:100], file=sys.stderr)
            try:
                j = self.ask(base + "（注意：上次输出无法解析，请只输出合法 JSON，"
                                    "不要任何多余文字）")
            except Exception as e2:
                print("jev_remote retry FAIL %s" % str(e2)[:100],
                      file=sys.stderr)
                return None
        if not isinstance(j, dict):
            return None
        try:
            j["bias"] = (j.get("bias") or "").strip().lower()
            j["scope"] = N._normalize_scope(j.get("scope"))
            j = N._validate_jev(j)
        except ValueError:
            return None
        # K-ORG-163 低置信自一致性重采样（与本地同口径）
        if j["conf"] < N._JEV_RECALIB_CONF:
            _bias2, _conf2 = N._resample_consistency(
                lambda: self.ask(base), j["bias"])
            j["bias"], j["conf"] = _bias2, _conf2
        j, _s1_guard = N.guard_reason_bias(j, title)
        scope = j.get("scope", "")
        d = {
            "bias": j["bias"],
            "bias_cn": N._BIAS_CN[j["bias"]],
            "conf": j["conf"],
            "scope": scope,
            "scope_cn": N._SCOPE_CN.get(scope, scope or ""),
            "event_type": j["event_type"],
            "event_cn": N._EVENT_CN[j["event_type"]],
            "impact": j["impact"],
            "impact_cn": N._IMPACT_CN[j["impact"]],
            "companies": j["companies"],
            "horizon": j.get("horizon", "unknown"),
            "prob": j.get("prob") or {},
            "src": "remote",
        }
        d["bias_probs"] = dict(d["prob"])
        if _s1_guard:
            d["jev_guard"] = _s1_guard
        d["meter"] = {
            "ms": int((time.time() - _t0) * 1000),
            "model": self.model,
            "src": "remote",
        }
        _reason = str(j.get("reason") or "").strip()[:60]
        d["reason"] = _reason or N.jev_reason(title, d["bias_cn"],
                                              d["scope_cn"])
        return N._derive_anchor(d)


def run(in_path, out_path, limit, judge, progress_every=25):
    """跑批量。返回 detail dict。失败行落 <out>.fail.jsonl。"""
    rows = []
    with open(in_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    if limit and limit < len(rows):
        rows = rows[:limit]
    ok_rows, fail_rows = [], []
    t0 = time.time()
    with open(out_path, "w", encoding="utf-8", newline="\n") as fo, \
            open(out_path + ".fail.jsonl", "w", encoding="utf-8",
                 newline="\n") as ff:
        for i, row in enumerate(rows, 1):
            try:
                d = judge.judge(row.get("title"), row.get("stocks") or [])
            except Exception as e:          # 防单行异常炸批
                d = None
                print("row %d exception %s" % (i, str(e)[:80]),
                      file=sys.stderr)
            if d is None:
                fail_rows.append({"id": row.get("id"), "line": i})
                ff.write(json.dumps({"id": row.get("id"), "line": i},
                                    ensure_ascii=False) + "\n")
            else:
                ok_rows.append({"id": row["id"], "jev": d,
                                "model": judge.model})
                fo.write(json.dumps({"id": row["id"], "jev": d,
                                     "model": judge.model},
                                    ensure_ascii=False) + "\n")
            if progress_every and i % progress_every == 0:
                el = time.time() - t0
                print("progress %d/%d  ok=%d fail=%d  %.1fs  %.0f rows/h"
                      % (i, len(rows), len(ok_rows), len(fail_rows),
                         el, len(ok_rows) / el * 3600.0), flush=True)
    el = time.time() - t0
    detail = {
        "in": in_path, "out": out_path, "rows": len(rows),
        "ok": len(ok_rows), "fail": len(fail_rows),
        "elapsed_s": round(el, 1),
        "rows_per_h": round(len(ok_rows) / el * 3600.0, 0) if el else 0,
        "model": judge.model,
        "judged_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    return detail


def main():
    ap = __import__("argparse").ArgumentParser(
        description="remote GPU judge runner (LM Studio)")
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--api", default=DEFAULT_API)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    ap.add_argument("--progress-every", type=int, default=25)
    a = ap.parse_args()
    out = a.out or os.path.join(
        HERE, "data", "jev_judge",
        "results_%s.jsonl" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    d = run(a.inp, out, a.limit, RemoteJudge(a.api, a.model, a.timeout),
            a.progress_every)
    d["out"] = out
    print(json.dumps(d, ensure_ascii=False))
    return 0 if d["rows"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
