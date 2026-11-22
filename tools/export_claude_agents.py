# -*- coding: utf-8 -*-
"""
K-ORG-036 F6: 27 在编岗人设 → Claude Code --agents JSON 导出（子代理化）。
来源单一事实源 = portal/agent_ide_bundle.json（org.json+prompts 烘焙产物）。
产出 agent_platform/registry/claude_agents.json：
  { "<agent_id>": {"description", "prompt", "tools", "model"} }
映射规则：
  description  = 名字·职级·一句话职能
  prompt       = bundle 人设 + 追加【工作边界】段（由 grants_write 推导，模型文本不可绕→以
                 PreToolUse 钩子兜底，此处为提示层纪律）
  tools        = 质检/安全只读（Read,Grep）；研发全能（Read,Edit,Grep,Glob,Bash）；其余只读三件套
  model        = model_policy.yaml 的 roles.<席位>.primary（模型绑定单一真源）> 岗卡 claude_model
                 > 岗级特例 > 部门默认（决策/研发/质检岗 glm-4.6；轻量产出岗 glm-4.5-flash）
"""
import json
import os
import sys

BUNDLE_PATH = "portal/agent_ide_bundle.json"
OUT_PATH = "agent_platform/registry/claude_agents.json"
# 模型绑定的单一真源（model_policy.yaml 自述：「模型策略单一真源（Phase 0）…替代三套注册表的散绑定」）
POLICY_PATH = "agent_platform/registry/model_policy.yaml"

FULL_TOOLS = "Read,Edit,Grep,Glob,Bash"
RO_TOOLS = "Read,Grep,Glob"
AUDIT_TOOLS = "Read,Grep"  # 质检/安全：只读边界（SEC1 判例）

SMART = "glm-4.6"
LITE = "glm-4.5-flash"
SMART_DEPTS = {"chief", "dev", "quality"}

# provider 前缀：policy 里写 provider/model，导出件只存短名
_PROVIDER_PREFIXES = {"glm", "deepseek", "ollama", "openai", "openai-direct", "nova"}

_POLICY_MODELS = None  # 惰性加载缓存：None=未加载，{} = policy 不可用（全部回落旧逻辑）


def short_model(binding):
    """provider/model → 模型短名；不带已知 provider 前缀的原样返回。"""
    b = str(binding or "").strip()
    if "/" in b:
        head, tail = b.split("/", 1)
        if head.strip() in _PROVIDER_PREFIXES:
            return tail.strip()
    return b


def _load_policy_models():
    """读取 model_policy.yaml 的 roles.<id>.primary，返回 {席位: 短名}。

    设计约束（2026-11-19 T36）：policy 或 yaml 不可用时**绝不能把导出链带崩**——
    一律返回 {}，让 model_for() 完全回落到原「岗卡 > 特例 > 部门默认」逻辑。
    同理，policy 里没有 role 条目的席位也不在返回表里，自然回落。
    """
    try:
        import yaml
    except Exception as exc:  # pragma: no cover - 环境缺 yaml 时走这里
        print("[warn] PyYAML 不可用，model 回落 岗卡>特例>部门默认：%s" % exc)
        return {}
    path = POLICY_PATH
    if not os.path.isabs(path):
        path = os.path.join(os.getcwd(), path)
    try:
        with open(path, encoding="utf-8") as f:
            pol = yaml.safe_load(f) or {}
    except Exception as exc:  # 文件缺失/语法错误
        print("[warn] model_policy 不可读（%s），model 回落 岗卡>特例>部门默认：%s" % (path, exc))
        return {}
    out = {}
    for aid, spec in (pol.get("roles") or {}).items():
        primary = (spec or {}).get("primary")
        if primary:
            out[str(aid).strip()] = short_model(primary)
    print("[info] model_policy 提供 %d 个席位 primary：%s" % (len(out), ", ".join(sorted(out))))
    return out


def policy_models():
    global _POLICY_MODELS
    if _POLICY_MODELS is None:
        _POLICY_MODELS = _load_policy_models()
    return _POLICY_MODELS

TOOLS_BY_DEPT = {
    "quality": AUDIT_TOOLS,
    "dev": FULL_TOOLS,
}


def tools_for(agent):
    # K-ORG-053: 组织图动态注册岗可带 claude_tools 覆盖（架构即注册表）
    return agent.get("claude_tools") or TOOLS_BY_DEPT.get(agent["dept"], RO_TOOLS)


# K-ORG-052: 岗级模型特例——A0A(E1 轻量调度)走 Lite，不随 chief 部门吃 SMART
MODEL_OVERRIDES = {"A0A": LITE}


def model_for(agent):
    # precedence（T36）：policy roles.<席位>.primary > 岗卡 claude_model > 岗级特例 > 部门默认
    # 理由：model_policy.yaml 自述「模型策略单一真源…替代三套注册表的散绑定」，
    # 导出件是被投影方，不该反过来压过真源；policy 缺条目时逐级回落，行为与改前一致。
    from_policy = policy_models().get(str(agent.get("id") or "").strip())
    if from_policy:
        return from_policy
    # K-ORG-053: 岗卡 claude_model > 岗级特例 > 部门默认
    if agent.get("claude_model"):
        return agent["claude_model"]
    if agent.get("id") in MODEL_OVERRIDES:
        return MODEL_OVERRIDES[agent["id"]]
    return SMART if agent["dept"] in SMART_DEPTS else LITE


def scope_block(agent):
    """【工作边界】段：写权限白名单推导。"""
    gw = agent.get("grants_write") or []
    gr = agent.get("grants_read") or []
    lines = ["", "## 工作边界（K-ORG-035 F6 纪律段）",
             "- 允许读取域：%s" % (", ".join(gr) or "无"),
             "- 允许写入域：%s" % (", ".join(gw) or "无（只读岗，禁止任何写操作）"),
             "- 禁改：org_baseline.json、哨文件、A0 日报链、tasks.json 登记区",
             "- 越界产出无效；QA1 复核以本边界为判据之一。"]
    return "\n".join(lines)


def profile_block(agent):
    """【从业画像】段：attributes 注入 prompt 文本（K-ORG-076·F6a 验收
    「任意岗可拉起子代理·人设与注册表一致」——消费端只读 prompt 也能拿到
    从业经验/擅长/已学知识库，不依赖结构化字段是否被读取）。"""
    at = agent.get("attributes") or {}
    exp = (at.get("experience") or "").strip()
    spec = [s for s in (at.get("specialties") or []) if str(s).strip()]
    kn = [k for k in (at.get("knowledge") or []) if str(k).strip()]
    if not (exp or spec or kn):
        return ""
    lines = ["", "## 从业画像"]
    if exp:
        lines.append("- 从业经验：%s" % exp)
    if spec:
        lines.append("- 擅长：%s" % "、".join(spec))
    if kn:
        lines.append("- 已学知识库：%s" % "、".join(kn))
    return "\n".join(lines)


def write_incremental(master_path, model_updates, new_seats=None):
    """WO-10：以现有主册为基底做**字节级增量写回**。

    - 老席只同步 `model` 一行；新增席按 bundle 导出的对象最小插入。
    - 其余字段（含 llm_binding / binding_source 等主册专有字段）、缩进、
      换行风格逐字保留；不调用 json.dump 重序列化整册。
    - 任何断言失败抛 AssertionError，调用方据此回滚（写盘在全部断言之后）。
    """
    import re as _re
    import difflib as _difflib
    raw = open(master_path, "rb").read()
    before_obj = json.loads(raw.decode("utf-8-sig"))
    text = raw.decode("utf-8")
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    indent = "  "
    if len(lines) > 1:
        _m = _re.match(r'^(\s*)"[^"]+": \{$', lines[1])
        if _m:
            indent = _m.group(1)
    top_pat = _re.compile(r"^" + _re.escape(indent) + r'"([^"]+)": \{$')
    tops = [(i, _mm.group(1)) for i, l in enumerate(lines)
            for _mm in [top_pat.match(l)] if _mm]
    assert len(tops) == len(before_obj), "顶层键数 %d 与 JSON 席位 %d 不一致" % (
        len(tops), len(before_obj))
    assert len(set(k for _, k in tops)) == len(tops), "顶层键重复"
    close_candidates = [i for i, l in enumerate(lines) if l == "}"]
    assert close_candidates, "找不到顶层闭合行"
    close_idx = max(close_candidates)
    assert close_idx > tops[-1][0], "顶层闭合位置异常"
    bounds = {}
    for n, (i, k) in enumerate(tops):
        bounds[k] = (i, tops[n + 1][0] if n + 1 < len(tops) else close_idx)
    model_pat = _re.compile(r'^(\s*)"model":\s*"([^"]*)"(,?)$')
    updated, unchanged = [], []
    for aid, want in sorted(model_updates.items()):
        if aid not in bounds:
            continue  # 新席由 new_seats 插入
        s, e = bounds[aid]
        hits = [(j, _mm) for j in range(s, e)
                for _mm in [model_pat.match(lines[j])] if _mm]
        assert len(hits) == 1, "%s: model 行命中 %d 条" % (aid, len(hits))
        j, _mm = hits[0]
        if _mm.group(2) == want:
            unchanged.append(aid)
            continue
        lines[j] = _mm.group(1) + '"model": "' + want + '"' + _mm.group(3)
        updated.append(aid)
    inserted = []
    pending = {k: v for k, v in (new_seats or {}).items() if k not in before_obj}
    if pending:
        last_close = close_idx - 1
        assert lines[last_close].strip() == "}", "末尾席位闭合行异常"
        lines[last_close] = lines[last_close].rstrip() + ","
        blocks = []
        keys = sorted(pending)
        for n, aid in enumerate(keys):
            seg = json.dumps({aid: pending[aid]}, ensure_ascii=False, indent=2).split("\n")
            assert seg[0] == "{" and seg[-1] == "}", "新席序列化异常: " + aid
            inner = seg[1:-1]
            if n < len(keys) - 1:
                inner[-1] = inner[-1].rstrip() + ","
            blocks.extend(inner)
        lines[last_close + 1:last_close + 1] = nl.join(blocks).split(nl)
        inserted = keys
    new_text = nl.join(lines)
    new_raw = new_text.encode("utf-8")
    after_obj = json.loads(new_raw.decode("utf-8"))
    assert len(after_obj) == len(before_obj) + len(inserted), "席位数不符"
    for aid, old in before_obj.items():
        new = after_obj.get(aid)
        assert isinstance(new, dict), "席位丢失: " + aid
        changed = [k for k in set(old) | set(new)
                   if k != "model" and old.get(k) != new.get(k)]
        assert not changed, "%s 非 model 字段变化: %s" % (aid, changed)
        assert new.get("model") == model_updates.get(aid, old.get("model")), aid
    for f in ("llm_binding", "binding_source"):
        b = sum(1 for v in before_obj.values() if isinstance(v, dict) and v.get(f))
        a = sum(1 for v in after_obj.values() if isinstance(v, dict) and v.get(f))
        assert a == b, "%s 计数 %d -> %d" % (f, b, a)
    if nl == "\r\n":
        assert new_raw.count(b"\r\n") >= raw.count(b"\r\n"), "CRLF 丢失"
    _sm = _difflib.SequenceMatcher(None, text.split(nl), new_text.split(nl),
                                   autojunk=False)
    ops = [op for op in _sm.get_opcodes() if op[0] != "equal"]
    deleted = sum(op[2] - op[1] for op in ops)
    with open(master_path, "wb") as f:
        f.write(new_raw)
    return {
        "updated": updated, "unchanged": unchanged, "inserted": inserted,
        "ops": len(ops), "deleted_lines": deleted,
        "before_bytes": len(raw), "after_bytes": len(new_raw),
        "nl": "CRLF" if nl == "\r\n" else "LF",
        "summary": "updated=%d unchanged=%d inserted=%d ops=%d deleted=%d" % (
            len(updated), len(unchanged), len(inserted), len(ops), deleted),
    }


def main(out_path=None):
    # WO-10 (2026-11-20)：默认生产运行走增量写回；显式 --out 保留全量导出语义。
    incremental = out_path is None

    # T36：加 out_path 形参，便于「导出到临时目录做验证」而不覆盖生产
    # claude_agents.json；不传则行为与改前完全一致（写 OUT_PATH）。
    out_path = out_path or OUT_PATH
    bundle = json.load(open(BUNDLE_PATH, encoding="utf-8"))
    out = {}
    for aid, a in bundle["agents"].items():
        parts = [(a.get("prompt") or "").rstrip()]
        pb = profile_block(a)
        if pb:
            parts.append(pb)
        parts.append(scope_block(a))
        out[aid] = {
            "description": "%s·%s·%s" % (a.get("name", aid),
                                         a.get("grade", ""),
                                         a.get("team_desc") or a.get("grade_note", "")),
            "prompt": "\n".join(parts),
            "tools": tools_for(a),
            "model": model_for(a),
            # K-ORG-059: 属性透传（从业经验/擅长/知识库）——F6a 子代理化消费面
            "attributes": a.get("attributes") or {},
        }
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    # WO-10 (2026-11-20)：生产路径增量写回，保留主册专有字段 / CRLF / 最小 diff。
    if incremental:
        stats = write_incremental(
            out_path, {k: v["model"] for k, v in out.items()}, new_seats=out)
        print("incremental %d agents -> %s (%s)"
              % (len(out), out_path, stats["summary"]))
    else:
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("exported %d agents -> %s" % (len(out), out_path))
    # 自检：岗数与 bundle 一致（K-ORG-053 去硬编码：组织图动态注册随时扩编）
    n_bundle = len(bundle["agents"])
    assert len(out) == n_bundle, (len(out), n_bundle)
    for aid, e in out.items():
        assert all(e.get(k) for k in ("description", "prompt", "tools", "model")), aid
        assert "工作边界" in e["prompt"], aid
        assert "从业画像" in e["prompt"], aid  # K-ORG-076: 属性已入 prompt 文本
    assert out["QA1"]["tools"] == AUDIT_TOOLS and out["SEC1"]["tools"] == AUDIT_TOOLS
    assert out["SEC2"]["tools"] == AUDIT_TOOLS  # K-ORG-052: 走形检查岗只读
    assert out["A0A"]["model"] == LITE and out["SEC2"]["model"] == SMART
    assert out["DEV2"]["tools"] == FULL_TOOLS
    n_smart = sum(1 for e in out.values() if e["model"] == SMART)
    print("selfcheck OK: %d agents (bundle %d), QA1/SEC1/SEC2 read-only, smart=%d lite=%d"
          % (len(out), n_bundle, n_smart, len(out) - n_smart))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    _argv = sys.argv[1:]
    _out = None
    if "--out" in _argv:
        _i = _argv.index("--out")
        if _i + 1 >= len(_argv) or not _argv[_i + 1].strip():
            sys.exit("--out 需要一个输出路径（例：--out C:\\Temp\\claude_agents.tmp.json）")
        _out = _argv[_i + 1]
    main(_out)
