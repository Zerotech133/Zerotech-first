"""高危子集检测：双方链条各自自洽、但方向相反（2026-12-10 老田清单第 2 项）。

为什么需要这个模块
------------------
本轮（#466 pending 79 条）在「机器裁决 flip_to_remote」的 8 条里，
经第三方异族盲读 + 逐条读原文，**4 条被证伪** —— 机器四路判据在这个子集上
错误率约 50%。

根因：链条自洽性（C 判据）只能检验「reason 内部的因果链是否自洽」，
**检验不出两类错误**：
  ① **前提读反**：链条内部自洽，但引用的前提与原文相反
     （例：「非农超预期缓解加息担忧」被读成「超预期=利空」）
  ② **视角混淆**：方向词选对了对象，但主语/视角错位
     （例：「成本上升」被当成「商品涨价」）
这两类错误下，双方链条都「自洽」，质量分必然分出胜负，
但胜负本身是**掷硬币**。

处理方式
--------
不落「机器裁决」，直接标 **manual**（保留主源方向 + 登记待人工复核），
与「质量分持平」走同一条人工队列。理由：
  - 这类条目的机器输出没有信息量，强行落裁决会污染仲裁表
  - 保留主源方向是既有保守规则（老田裁定：不自动改写主源 news.jev），
    人工复核后若确需改，再走定案落库流程

判定条件（高危子集 = 同时满足）
------------------------------
  1. 主源与远端方向相反（bias 互为 bull/bear）
  2. **双方**链条自洽性均为 L3（各自内部因果链无矛盾）
  3. **T 判据（标题原文事实）不适用**或未能定方向
     —— 若标题能定方向，T 是最硬判据，此时不算高危

判据 2 是关键：只有「双方都自洽」时，机器才有资格下结论；
只要有一方不自洽（L0/L1），机器的判断仍有信息量。

同时提供 few-shot 样例库（人工判读反哺）
----------------------------------------
`load_human_samples()` 读取人工判读产出，导出「机器判错、人工判对」的
反例，供检测器词表扩充与回归使用。样例随库演进，不写死在本文件里。
"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"C:\aios\tools")

import jev_chain_consistency as CC  # noqa: E402

# 人工判读产出（可覆盖）
HUMAN_SAMPLES = Path(r"C:\Temp\wb_p200_manual_override.json")
# 机器裁决产出（含 verdict，便于找机器判错的样本）
MACHINE_VERDICT = Path(r"C:\Temp\wb_p200_divergence_verdict.json")


def is_opposite(b1, b2):
    """两方向是否互为 bull/bear。"""
    b1 = (b1 or "").lower()
    b2 = (b2 or "").lower()
    return (b1 == "bull" and b2 == "bear") or (b1 == "bear" and b2 == "bull")


def detect(main_reason, main_bias, remote_reason, remote_bias,
           main_level=None, remote_level=None,
           title_dir=None, main_title=None, remote_title=None,
           main_stocks=None):
    """检测是否属于「双方自洽但方向相反」高危子集。

    返回 dict:
      high_risk : bool
      reason    : str（判定依据）
      main_level / remote_level : str
      title_dir : str|None（标题事实判据结论，若已给定）
    """
    mb = (main_bias or "").lower()
    rb = (remote_bias or "").lower()

    if not is_opposite(mb, rb):
        return {"high_risk": False,
                "reason": "方向非相反（主源 %s / 远端 %s）→ 非高危子集" % (mb, rb),
                "main_level": main_level, "remote_level": remote_level,
                "title_dir": title_dir}

    # 标题事实判据优先：能定方向就不算高危
    if title_dir is None and (main_title or remote_title):
        try:
            from jev_title_fact import title_direction
            # ★传 stocks：事件叙述类词表需绑定标的才适用（见 jev_title_fact 说明）
            title_dir, _tb = title_direction(main_title or remote_title, main_stocks)
        except Exception:
            title_dir = None
    if title_dir:
        return {"high_risk": False,
                "reason": "标题原文事实判据已定方向 %s（一手文本最硬）→ 非高危子集"
                          % title_dir,
                "main_level": main_level, "remote_level": remote_level,
                "title_dir": title_dir}

    # 双方链条自洽性
    ma = CC.analyze(main_reason or "", mb)
    ra = CC.analyze(remote_reason or "", rb)
    ml = main_level or ma["level"]
    rl = remote_level or ra["level"]

    both_l3 = (ml == "L3" and rl == "L3")
    if not both_l3:
        return {"high_risk": False,
                "reason": "非双方自洽（主源 %s / 远端 %s）→ 机器判断仍有信息量"
                          % (ml, rl),
                "main_level": ml, "remote_level": rl, "title_dir": title_dir}

    return {
        "high_risk": True,
        "reason": "★高危子集：双方链条各自自洽(L3/L3)但方向相反(%s vs %s)。"
                  "链条自洽检验不出「前提读反」与「视角混淆」两类错误，"
                  "实测该子集机器裁决错误率约 50%% → 不落机器裁决，直接进人工队列"
                  % (mb, rb),
        "main_level": ml, "remote_level": rl, "title_dir": title_dir,
        "main_an": ma, "remote_an": ra,
    }


def load_human_samples(path=None):
    """读取人工判读样例。

    返回 list of dict: {id, final_bias, basis}
    """
    p = Path(path) if path else HUMAN_SAMPLES
    if not p.exists():
        return []
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    if isinstance(d, dict):
        for k, v in d.items():
            if k.startswith("_"):
                continue
            if isinstance(v, dict) and "final_bias" in v:
                out.append({"id": k, "final_bias": v["final_bias"],
                            "basis": v.get("basis", "")})
    return out


def load_machine_verdicts(path=None):
    """读取机器裁决产出。返回 list of dict（含 id / verdict / final_bias）。"""
    p = Path(path) if path else MACHINE_VERDICT
    if not p.exists():
        return []
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    if isinstance(d, list):
        for x in d:
            if isinstance(x, dict) and "id" in x:
                out.append(x)
    return out


def machine_wrong_samples(human=None, machine=None):
    """找出「机器判错、人工判对」的样本（few-shot 反哺源）。

    返回 list of {id, machine_final, human_final, agree}
    """
    hs = {x["id"]: x for x in (human if human is not None else load_human_samples())}
    ms = {x["id"]: x for x in (machine if machine is not None else load_machine_verdicts())}
    out = []
    for nid, h in hs.items():
        m = ms.get(nid)
        if not m:
            continue
        mf = m.get("final_bias") or m.get("verdict")
        agree = (mf == h["final_bias"])
        out.append({"id": nid, "machine_final": mf, "human_final": h["final_bias"],
                    "agree": agree, "machine_verdict": m.get("verdict"),
                    "basis": h.get("basis", "")})
    return out


if __name__ == "__main__":
    print("=== 高危子集检测自检 ===")
    # ① 方向相反 + 双方 L3 → 高危
    r1 = detect(
        "营收同比下降31.87%，但公司完成产能升级并已锁定长期订单",
        "bull",
        "营收同比下降31.87%，盈利能力承压",
        "bear")
    print("  ① 双方L3且方向相反 → high_risk=%s" % r1["high_risk"])
    print("     %s" % r1["reason"][:90])

    # ② 方向相反但主源不自洽 → 非高危
    r2 = detect("利好", "bull", "业绩下滑", "bear")
    print("  ② 主源不自洽 → high_risk=%s" % r2["high_risk"])
    print("     %s" % r2["reason"][:90])

    # ③ 方向相同 → 非高危
    r3 = detect("利好", "bull", "利空", "bull")
    print("  ③ 方向相同 → high_risk=%s" % r3["high_risk"])

    # ④ 标题能定方向 → 非高危
    r4 = detect("业绩超预期增长", "bull", "业绩下滑承压", "bear",
                main_title="业绩超预期增长")
    print("  ④ 标题可定方向 → high_risk=%s (title_dir=%s)"
          % (r4["high_risk"], r4.get("title_dir")))
    print("     %s" % r4["reason"][:90])

    print("")
    print("=== 人工样例库 ===")
    hs = load_human_samples()
    print("  人工判读样例: %d 条" % len(hs))
    ws = machine_wrong_samples()
    wrong = [x for x in ws if not x["agree"]]
    print("  可比对样本: %d 条，其中机器判错 %d 条" % (len(ws), len(wrong)))
    for x in wrong[:5]:
        print("    %-26s 机器=%s 人工=%s" % (x["id"][:26], x["machine_final"], x["human_final"]))
