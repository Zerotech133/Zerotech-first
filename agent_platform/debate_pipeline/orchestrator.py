# -*- coding: utf-8 -*-
"""M2 辩论编排：议题包 → 红蓝对辩 → 评委评分（蓝图 §8.3 M2，CMP-171）。

角色映射（plan §4.3 逐字）：
    红方 = adversarial-review 质询席（挑战/质询）
    蓝方 = 被质询席（议题包 blue_position.seat，通常=问题归属席位）
    评委 = d1_debate_quality.score_debate（质量分，not_a_verdict=true）

复用存量（不重写引擎）：
    - engine/interpreter.converge_state 假收敛守卫（K-ORG-131 / T-20261008-002）：
      sim 超阈值且立场对立才算真收敛；立场同向/缺失=立场塌缩 collapsed，
      按轮次上限收场并显式标记——Day0 判例 601318 末轮 0.78 险被误判共识。
    - interpreter._debate 循环结构：开场陈词 → 逐轮反驳 → 轮次上限/相似度
      提前收敛 → 每轮 checkpoint。

载体异构防回音室：red_binding != blue_binding 强制（构造时校验，
deepseek/qwen 分属缺省），同载体直接 raise。

边界：评委分数是材料完备度 advisory，不是裁决；本模块不触发任何执行。
"""

import json
import time
import uuid
from pathlib import Path

from debate_pipeline._paths import ensure_platform_on_path

ensure_platform_on_path()

from interpreter import converge_state  # noqa: E402  engine/ 平铺目录
from d1_debate_quality import SCHEMA as SCORING_SCHEMA  # noqa: E402
from d1_debate_quality import score_debate  # noqa: E402

ORCHESTRATOR_SCHEMA = "debate_orchestrator/v1"

DEFAULT_RED_SEAT = "adversarial-review"
DEFAULT_RED_BINDING = "deepseek/deepseek-chat"
DEFAULT_BLUE_BINDING = "qwen/qwen3.5-9b"


class HomogeneousBindingError(ValueError):
    """红蓝载体同质（回音室风险）——构造期 fail-fast。"""


class JsonCheckpointer:
    """轻量辩论 checkpoint：每轮覆盖写 {dir}/{debate_id}.json，断点可读回。"""

    def __init__(self, dirpath):
        self.dir = Path(dirpath)
        self.dir.mkdir(parents=True, exist_ok=True)

    def save(self, debate_id, state):
        path = self.dir / ("%s.json" % debate_id)
        path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def load(self, debate_id):
        path = self.dir / ("%s.json" % debate_id)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


class DebateOrchestrator:
    """红蓝对辩编排器。llm 为鸭子类型：.chat(system, user, model) -> (text, status)
    （对齐 engine.llm.OllamaLLM 契约；测试注入 Mock）。"""

    def __init__(self, llm,
                 red_binding=DEFAULT_RED_BINDING,
                 blue_binding=DEFAULT_BLUE_BINDING,
                 red_seat=DEFAULT_RED_SEAT,
                 max_rounds=2,
                 checkpointer=None):
        if red_binding == blue_binding:
            raise HomogeneousBindingError(
                "载体异构防回音室：red_binding 与 blue_binding 不得相同"
                "（got %s）" % red_binding)
        if int(max_rounds) < 1:
            raise ValueError("max_rounds 必须 ≥1")
        self.llm = llm
        self.red_binding = red_binding
        self.blue_binding = blue_binding
        self.red_seat = red_seat
        self.max_rounds = int(max_rounds)
        self.checkpointer = checkpointer

    # ---------- prompt ----------
    def _red_system(self, pack):
        blue_seat = pack["blue_position"]["seat"]
        return ("[%s·red] 你是质询席（adversarial-review）。议题：《%s》。"
                "你的职责：对蓝方（%s）的辩护逐条质询，要求证据链与可证伪判据，"
                "不要客气、不要附和。开头必须标明「看多：」或「看空：」表明立场。"
                % (self.red_seat, pack["topic"], blue_seat))

    def _blue_system(self, pack):
        return ("[blue·%s] 你是被质询席。议题：《%s》。你的职责：就原建议动作"
                "陈述依据并逐条回应红方质询；不得无据倒戈，倒戈将被评为立场塌缩。"
                "开头必须标明「看多：」或「看空：」表明立场。"
                % (pack["blue_position"]["seat"], pack["topic"]))

    @staticmethod
    def _red_user(pack, extra=""):
        base = ("[议题包]\n%s\n\n[红方立场]\n%s" % (
            json.dumps(pack, ensure_ascii=False)[:1500],
            pack["red_position"]["brief"]))
        if extra:
            base += "\n\n[蓝方最新答辩]\n%s" % extra
        return base

    @staticmethod
    def _blue_user(pack, extra=""):
        base = ("[议题包]\n%s\n\n[蓝方立场]\n%s" % (
            json.dumps(pack, ensure_ascii=False)[:1500],
            pack["blue_position"]["brief"]))
        if extra:
            base += "\n\n[红方最新质询]\n%s" % extra
        return base

    # ---------- 主流程（复用 interpreter._debate 循环结构） ----------
    def run_debate(self, pack):
        t0 = time.time()
        debate_id = "DB-%s" % uuid.uuid4().hex[:12]
        topic = pack.get("topic") or ""
        transcript = []

        # 开场陈词（各自独立，对齐 _debate debate_open）
        red_text, red_status = self._chat(
            self._red_system(pack), self._red_user(pack), self.red_binding)
        blue_text, blue_status = self._chat(
            self._blue_system(pack), self._blue_user(pack), self.blue_binding)
        sim, converged, collapsed = converge_state(red_text, blue_text)
        transcript.append({"round": 0, "phase": "debate_open",
                           "red": red_text, "blue": blue_text,
                           "similarity": sim})
        self._checkpoint(debate_id, topic, 0, red_text, blue_text,
                         transcript, converged, collapsed)

        rounds_run = 0
        for r in range(1, self.max_rounds + 1):
            if converged:  # 真提前收敛才 break；collapsed 不 break，跑满轮次上限
                break
            red_reb, red_status = self._chat(
                self._red_system(pack), self._red_user(pack, blue_text),
                self.red_binding)
            blue_reb, blue_status = self._chat(
                self._blue_system(pack), self._blue_user(pack, red_text),
                self.blue_binding)
            sim, converged, collapsed = converge_state(red_reb, blue_reb)
            rounds_run = r
            transcript.append({"round": r, "phase": "debate_rebuttal",
                               "red": red_reb, "blue": blue_reb,
                               "similarity": sim,
                               "terminated_early": bool(converged)})
            red_text, blue_text = red_reb, blue_reb
            self._checkpoint(debate_id, topic, r, red_text, blue_text,
                             transcript, converged, collapsed)

        if converged:
            verdict = "early_converged"
        elif collapsed:
            verdict = "collapsed"
        else:
            verdict = "round_limit"

        record = self._build_record(debate_id, pack, topic, red_text, blue_text,
                                    rounds_run, sim, converged, collapsed,
                                    verdict, transcript,
                                    (time.time() - t0) * 1000)
        return record

    # ---------- 评委（d1_debate_quality） ----------
    @staticmethod
    def _score_record(pack, red_text, blue_text, verdict):
        """映射到 d1_debate_quality 四线口径：
        bull 线=红方（质询）末轮陈词，bear 线=蓝方（辩护）末轮陈词；
        sentiment/fundamental 线议题辩论无对应方，缺失即缺失（评分如实反映
        材料不完备，不做假补）。collapsed 时注入 dissent 供 disagreement_flags。"""
        rec = {
            "topic": pack.get("topic") or "",
            "bull": red_text,
            "bear": blue_text,
        }
        if verdict == "collapsed":
            rec["dissent"] = [
                "立场塌缩：表述趋同但立场同向/缺失，非共识（orchestrator 标注，"
                "K-ORG-131 口径）"]
        return rec

    def _build_record(self, debate_id, pack, topic, red_text, blue_text,
                      rounds_run, sim, converged, collapsed, verdict,
                      transcript, latency_ms):
        score = score_debate(self._score_record(pack, red_text, blue_text,
                                                verdict))
        return {
            "schema": ORCHESTRATOR_SCHEMA,
            "debate_id": debate_id,
            "topic_id": pack.get("topic_id") or "",
            "source_entry_id": pack.get("source_entry_id") or "",
            "topic": topic,
            "red": {
                "seat": self.red_seat,
                "role": "red",
                "binding": self.red_binding,
                "final": red_text,
            },
            "blue": {
                "seat": pack["blue_position"]["seat"],
                "role": "blue",
                "binding": self.blue_binding,
                "final": blue_text,
            },
            "rounds": rounds_run,
            "max_rounds": self.max_rounds,
            "similarity": round(float(sim), 4),
            "converged": bool(converged),
            "collapsed": bool(collapsed),
            "verdict": verdict,
            "transcript": transcript,
            "score": score,
            "scoring_schema": SCORING_SCHEMA,
            "latency_ms": round(latency_ms, 1),
            "not_a_verdict": True,
            "advisory": True,
            "replaces_d1": False,
            "boundary": "评委分数是材料完备度 advisory，不是裁决；"
                        "多空结论不直接触发交易/上线，终裁权归 D1 主席/议会厅/人。",
        }

    # ---------- 基础设施 ----------
    def _chat(self, system, user, model):
        return self.llm.chat(system, user, model)

    def _checkpoint(self, debate_id, topic, round_, red_text, blue_text,
                    transcript, converged, collapsed):
        if self.checkpointer is None:
            return
        self.checkpointer.save(debate_id, {
            "debate_id": debate_id,
            "topic": topic,
            "rounds_done": round_,
            "red_final": red_text,
            "blue_final": blue_text,
            "converged": bool(converged),
            "collapsed": bool(collapsed),
            "transcript": transcript,
            "saved_at": time.time(),
        })
