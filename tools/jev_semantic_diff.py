"""jev 语义比对工具（2026-12-10，因 #467 存量回填引入）。

为什么需要这个模块
------------------
#467 的 model_conf 回填会给 245,173 条 news 的 jev **追加一个 key**，
结果是：
  - jev **原始字符串**全部变化（245,173 条）
  - jev 的 **key 顺序**全部变化（model_conf 追加到末尾）
  - jev **解析后的内容**除 model_conf 外**逐键不变**（实测 0 条差异）

而多个既有验收器用「jev 字符串全等」来判定「本次操作改了哪些行」：
    changed_ids = {i for i in ids if old_map[i] != cur_map[i]}
回填一旦上库，这些验收器会看到 245,173 条「变更」→ **大规模假红**，
且判据语义完全失真（companies 修正确实没碰这批条目）。

修法：把「字符串全等」换成「**语义比对**」——
  解析成 dict 后逐键比较，**忽略 IGNORED_KEYS 里的键**，
  且**不关心 key 顺序**。

判据语义保持不变：changed_ids 依然表示「本次操作真正改动了内容的行」，
只是不再被「纯追加镜像字段」污染。

★ 与既有纪律的一致性
---------------------
- 与「news 表是活表」口径一致：比对锚定「本次操作涉及的对象」，
  不用全表指纹；语义比对进一步把「镜像字段追加」排除在变更集合外。
- 与「目标 id 集合逐条 sha1 指纹」口径一致：指纹用于证明「我没改主源」，
  语义比对用于判定「哪些行被业务改动过」，两者职责不同，不要混用。

用法
----
    from jev_semantic_diff import load_semantic_map, semantic_changed_ids

    base_map = load_semantic_map(conn)      # id -> dict
    cur_map  = load_semantic_map(conn)
    changed  = semantic_changed_ids(base_map, cur_map)
"""
import json

# 纯镜像/派生字段：不计入「业务变更」
IGNORED_KEYS = ("model_conf",)


def _loads(raw):
    if not raw:
        return {}
    try:
        o = json.loads(raw)
    except Exception:
        return {"__raw__": raw}
    return o if isinstance(o, dict) else {"__raw__": raw}


def load_semantic_map(con, cols="id, jev", ignore_keys=IGNORED_KEYS):
    """从连接读取 id → 解析后 dict（已剔除 ignore_keys）。"""
    out = {}
    for r in con.execute("SELECT %s FROM news" % cols):
        nid = r[0]
        raw = r[1]
        d = _loads(raw)
        if ignore_keys:
            for k in ignore_keys:
                d.pop(k, None)
        out[nid] = d
    return out


def semantic_equal(a, b, ignore_keys=IGNORED_KEYS):
    """两个 jev 解析结果是否语义相等（忽略 ignore_keys 与 key 顺序）。"""
    if isinstance(a, dict) and isinstance(b, dict):
        if ignore_keys:
            a = {k: v for k, v in a.items() if k not in ignore_keys}
            b = {k: v for k, v in b.items() if k not in ignore_keys}
        return a == b
    return a == b


def semantic_changed_ids(base_map, cur_map, ignore_keys=IGNORED_KEYS):
    """返回真正发生「业务变更」的 id 集合（只看两库都有的行）。"""
    out = set()
    for nid, b in base_map.items():
        if nid not in cur_map:
            continue
        if not semantic_equal(b, cur_map[nid], ignore_keys):
            out.add(nid)
    return out


def semantic_changed_detail(base_map, cur_map, ignore_keys=IGNORED_KEYS):
    """返回 {id: [(key, old, new), ...]}，用于定位具体改了哪个字段。"""
    out = {}
    for nid, b in base_map.items():
        c = cur_map.get(nid)
        if c is None:
            continue
        if semantic_equal(b, c, ignore_keys):
            continue
        bb = b if isinstance(b, dict) else {}
        cc = c if isinstance(c, dict) else {}
        keys = set(bb) | set(cc)
        if ignore_keys:
            keys -= set(ignore_keys)
        diffs = [(k, bb.get(k), cc.get(k)) for k in sorted(keys)
                 if bb.get(k) != cc.get(k)]
        if diffs:
            out[nid] = diffs
    return out


if __name__ == "__main__":
    a = {"bias": "bull", "conf": 0.8, "model_conf": 0.8}
    b = {"bias": "bull", "conf": 0.8, "model_conf": 0.8}
    c = {"conf": 0.8, "bias": "bull", "model_conf": 0.8}
    d = {"bias": "bear", "conf": 0.8, "model_conf": 0.8}
    print("同内容+同序        :", semantic_equal(a, b))
    print("key 顺序不同        :", semantic_equal(a, c))
    print("bias 真的变了       :", semantic_equal(a, d))
    print("变更集(仅顺序差)    :", semantic_changed_ids({"1": a}, {"1": c}))
    print("变更集(bias 变了)   :", semantic_changed_ids({"1": a}, {"1": d}))
    print("变更明细            :", semantic_changed_detail({"1": a}, {"1": d}))
    raw = json.dumps(a, ensure_ascii=False)
    raw2 = json.dumps(c, ensure_ascii=False)
    print("字符串全等(原始)    :", raw == raw2, " <- 这就是旧判据会假红的原因")
    print("语义相等            :", semantic_equal(_loads(raw), _loads(raw2)))
