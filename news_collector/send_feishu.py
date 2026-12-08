# -*- coding: utf-8 -*-
"""飞书文本消息发送器（复用 backup_alert.py 的已验证模式）

用法: python send_feishu.py <消息文件路径> [interactive] [--kind=X]
消息文件为 UTF-8 文本（避免命令行中文参数在各层 shell 的编码风险）；
第二参数 interactive 时文件内容即卡片 JSON。
--kind=X 可选，透传 feishu_client.send_msg（统一发送流水账目语义，
如 daily:alert / daily:report）；省略时行为与旧两参调用完全一致。
输出: SEND_OK / SEND_FAIL <原因>

通道顺序（OPS-1001d 同款判例）：
  1. OpenAPI 直连——读 ~/.lark-cli/config.json 静态 app 凭证
     （tenant_access_token + im/v1/messages），无人值守安全；
     lark-cli 1.0.5 起凭证由宿主外部注入，计划任务等独立进程
     无凭证可用（token_missing），OpenAPI 通道不受影响。
     无人值守/计划任务环境 token_missing 属预期，OpenAPI 直连为主路
     （D-20261130-001：Agent 端点不做）。
  2. lark-cli 回退——身份自适应 bot→user 双跳（保留原通路，
     Trae 宿主内调用时仍可用）。

  b1（CMP-265→CMP-271，2026-12-03 批）：hub 闸门策略性 deny（静默窗/
  配额等）不再带外重试——个人 open_id 兜底直接放弃并留证；保留的
  个人兜底跳前做 push_targets 登记域校验（域不符跳过，不撞
  99992361）；群兜底（send_content_to）不动。
"""

import json
import os
import subprocess
import sys
import time

# K-STOCK-414：旧机用户 Administrator 硬编码换机断链 → expanduser 动态推导
LARK_ROOT = os.path.join(
    os.path.expanduser("~"), ".trae-cn", "plugins", "trae-remote-official", "lark"
)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import push_targets  # noqa: E402
import logging

USER_ID = push_targets.target_id("个人") or ""  # bot 应用域 open_id（apps[0] 视角）
# D4（N8-2）user 应用域 open_id 参数化：env FEISHU_USER_ID_LARK 优先，
# push_targets「个人(user域)」条目次之（等价机制——条目待老田确认后
# 落入 news_config.json，该文件非本工位独占路径，本期不动），缺省回退
# 历史值；下方 122 行 bot/user 双跳逻辑不动。
USER_ID_LARK = (
    os.environ.get("FEISHU_USER_ID_LARK")
    or next(
        (
            t.get("id")
            for t in push_targets.targets()
            if t.get("name") == "个人(user域)"
        ),
        None,
    )
    or "ou_5c9c4f3c015cbdb3475a44e49a9c1866"
)  # user 应用域 open_id（另一身份维度，不属收件人表）


def find_lark_cli():
    # K-STOCK-396 exe 解耦：仓库 bin/ 固定副本优先（不受 Trae 插件目录
    # 升级/清除影响，2026-10-13 巡检判例），插件目录扫描降为回退。
    _bin = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "bin",
        "lark-cli.exe",
    )
    if os.path.isfile(_bin):
        return _bin
    if not os.path.isdir(LARK_ROOT):
        return None
    for d in sorted(os.listdir(LARK_ROOT), reverse=True):
        p = os.path.join(LARK_ROOT, d, "bin", "lark-cli.exe")
        if os.path.isfile(p):
            return p
    return None


def _cred_candidates():
    """按可靠度列出 lark 静态凭据的候选路径。

    2026-11-05 修（S4U 告警静默链）：无 profile 的环境（S4U 计划任务、
    run-as-service）里 USERPROFILE/HOMEDRIVE/HOMEPATH 可能全缺，此时
    os.path.expanduser("~") 会**原样返回 '~'**，旧版直接拼出
    "~/.lark-cli/config.json" 去打开 → 必然失败 → 返回 (None, None) →
    转向 lark-cli 回退（同样依赖 profile）→ 任务失败后告警彻底没人知道。
    实测：清空三个变量后 expanduser 返回 '~'，旧版本 (None, None)。

    候选顺序：环境变量显式指定 > 正常家目录 > C:\\Users\\<USERNAME> >
    扫 C:\\Users\\*\\.lark-cli（本机只有少数账户，开销可忽略）。
    """
    cands = []
    envp = os.environ.get("LARK_CLI_CONFIG")
    if envp:
        cands.append(envp)
    home = os.path.expanduser("~")
    if home and home not in ("~", ""):
        cands.append(os.path.join(home, ".lark-cli", "config.json"))
    user = os.environ.get("USERNAME")
    if user:
        cands.append(os.path.join("C:\\Users", user, ".lark-cli", "config.json"))
    try:
        import glob

        cands.extend(sorted(glob.glob(os.path.join("C:\\Users", "*", ".lark-cli", "config.json"))))
    except Exception:  # noqa: BLE001
        pass
    seen, out = set(), []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _load_app_creds():
    """读 lark 静态凭据 config.json（backup_alert.load_app_creds 同款）。

    20261016换机：appSecret 非 str（1.0.5+ 外置引用 dict）即不可用
    → (None, None)，通道 1 干净失败走 lark-cli 回退（feishu_client 同款）。
    2026-11-05：家目录解析不再只认 ~（原因见 _cred_candidates）。
    """
    for cfg in _cred_candidates():
        try:
            with open(cfg, encoding="utf-8") as f:
                apps = json.load(f).get("apps") or []
            if apps:
                aid, sec = apps[0].get("appId"), apps[0].get("appSecret")
                if aid and isinstance(sec, str):
                    return aid, sec
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "silent-except %s: %s (%s)", "news_collector/send_feishu.py", exc, cfg
            )
    return None, None


def _send_openapi(
    content,
    msg_type,
    receive_id=None,
    receive_id_type="open_id",
    kind=None,
    critical=False,
):
    """OpenAPI 直连：K-STOCK-228 起内部委托 feishu_client（全仓唯一底座）。

    receive_id 缺省=USER_ID（OpenAPI 应用自身域 open_id，与凭证同应用）；
    K42-b 起可传群 chat_id（receive_id_type=chat_id）等多目标。
    P3.6-lite K-A：kind 非 None 时透传 feishu_client.send_msg（统一发送
    流水账目语义 daily:alert/daily:report）；None 时不传，旧调用零变化。
    CRITICAL-SEVERITY（2026-12-04 告警到人）：critical=True 透传 hub 闸 1
    的预警豁免（push_admin_server.py:1306）。**缺省 False（fail-closed）**：
    只有显式声明 P0/预警的调用方才享静默窗穿透，普通消息零行为变化。"""
    if receive_id is None:
        receive_id = USER_ID
    from feishu_client import send_msg  # 同目录（K-STOCK-228 出口收敛）

    kw = {}
    if kind is not None:
        kw["kind"] = kind
    if critical:
        kw["critical"] = True
    return send_msg(content, msg_type, receive_id, receive_id_type, **kw)


def _run_lark_cli(args, timeout=30, attempts=2):
    """lark-cli 子进程执行：网络类失败自动重试一次（2026-10-25 收口）。

    背景：夜间网络抖动时 lark-cli 兜底报 network/transport 错误，单次失败
    即丢消息（10-25 04:07/05:06/07:10 三批晨间推送实锤）。重试一次显著
    降低瞬时丢送；成功路径语义不变。
    """
    last = None
    for i in range(attempts):
        try:
            r = subprocess.run(
                args, capture_output=True, text=True, encoding="utf-8", timeout=timeout
            )
            blob = ((r.stdout or "") + (r.stderr or "")).lower()
            transient = any(
                k in blob
                for k in (
                    "network",
                    "transport",
                    "timeout",
                    "timed out",
                    "connection",
                    "econnreset",
                )
            )
            if transient and i + 1 < attempts:
                time.sleep(2)
                last = r
                continue
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            if i + 1 < attempts:
                time.sleep(2)
                continue
            raise
    return last


def _lark_cli_send_chat(content, msg_type, chat_id):
    """W3 清债：群目标兜底——lark-cli 以 bot 身份向 chat_id 发送。

    背景（2026-10-24）：OpenAPI 直发群目标失败时原来**没有任何兜底**，
    群副本直接丢失（FutQuantNotify 24h 丢 6 条）。lark-cli 已实测可用
    （`--as bot --chat-id oc_... ` 返回 ok=true）。→ (ok, detail)。
    """
    exe = find_lark_cli()
    if not exe:
        return False, "no lark-cli"
    try:
        r = _run_lark_cli(
            [
                exe,
                "im",
                "+messages-send",
                "--as",
                "bot",
                "--chat-id",
                chat_id,
                "--msg-type",
                msg_type,
                "--content",
                content,
            ],
            timeout=40,
        )
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:200]
    out = (r.stdout or "").strip()
    lines = out.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        seg = "\n".join(lines[i:]).strip()
        if not seg.startswith("{"):
            continue
        try:
            d = json.loads(seg)
        except ValueError:
            continue
        return d.get("ok") is True, str(d.get("message_id") or "")[:80]
    return False, (out or r.stderr or "")[:160]


def send_content_to(receive_id, receive_id_type, content, msg_type, kind=None):
    """多目标发送（群 chat_id 等）：OpenAPI 直连失败时**群兜底** lark-cli bot 身份。

    W3 清债（2026-10-24）：原实现"仅 OpenAPI、不走回退"——群副本在 400 时
    静默丢失。现改为：仅对 chat_id 目标、失败后尝试一次 lark-cli 群发
    （身份域仍为 bot app），失败如实 SEND_FAIL 留证。
    """
    # 黄忠信息治理 2026-12-08（REC-20261208-130436-6ead832c，老田批准）：
    # 已批停推群前置拦截——静默拒绝（不发送、不回退 lark-cli），防内部测试群
    # agent 推送（速报/警报）复活。解除须黄忠审批链撤销后移除条目。
    GOV_BLOCKED_CHATS = ("oc_6b97bee8b5340e071d0fc10cc6c8569f",)  # 内部测试
    if (receive_id_type or "") == "chat_id" and receive_id in GOV_BLOCKED_CHATS:
        print("SEND_FAIL governance_blocked (黄忠治理已批停推群)")
        return False
    ok, why = _send_openapi(content, msg_type, receive_id, receive_id_type, kind=kind)
    if ok:
        print("SEND_OK")
        return True
    if (receive_id_type or "") == "chat_id" and receive_id:
        fok, detail = _lark_cli_send_chat(content, msg_type, receive_id)
        if fok:
            _flow_record(True, receive_id)
            print("SEND_OK (lark-cli chat fallback)")
            return True
        _flow_record(False, receive_id)
        print("SEND_FAIL openapi:%s lark-cli:%s" % (str(why)[:120], str(detail)[:120]))
        return False
    print("SEND_FAIL " + str(why))
    _flow_record(False, receive_id)
    return False


def _flow_record(ok, target):
    """K-PUSH-001 底座埋点：lark-cli 回退通道结果落 push_flow 追溯账
    （OpenAPI 通道由 feishu_client.send_msg 埋点，本函数只记回退路）。
    fail-safe：任何异常吞掉，绝不影响发送主链路。"""
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if root not in sys.path:
            sys.path.insert(0, root)
        import push_flow

        push_flow.record(push_flow.infer_kind(), "lark-cli", target, 1, ok)
    except Exception as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "news_collector/send_feishu.py", exc)


def _hub_policy_deny(why):
    """b1-①（CMP-265→CMP-271，2026-12-03 批）：hub 明确策略性 deny 判定。

    send_content 的 openapi 失败 why 全部出自 feishu_client._hub_send
    （send_msg via_hub 默认 True，闸门唯一通路），只有两族：
    - 鉴权/传输失败（统一 "hub " 前缀）："hub authorization not
      configured" / "hub authorization denied" / "hub HTTP NNN" /
      "hub unavailable or invalid response" —— hub 自身故障，不是对本条
      消息的裁决，保留 lark-cli 兜底（hub 挂了不吞消息）；
    - 闸门对本条的明确否决（hub 200 + ok:false 的 why/error 原文）：
      静默窗 "silent window"（push_admin_server 闸 1）、配额
      "quota block: ..."（闸 2）、按钮注册 why3（闸 3）、参数缺失、
      老闸门缺字段时的字面 "hub deny" —— 属策略性 deny。
    send_feishu 全链路无 critical 出入口（critical 恒 False），命中即
    按 b1 语义放弃个人兜底；群兜底在 send_content_to，不受本判定影响。"""
    w = str(why or "").strip()
    if not w:
        return False
    if w.startswith("hub ") and w != "hub deny":
        return False
    return True


_LARK_CLI_APP_CACHE = {}


def _lark_cli_app(exe):
    """b1-②（CMP-265→CMP-271）：lark-cli 当前生效 app（profile 绑定域）。

    CMP-265 实测：lark-cli profile 绑定域（whoami 的 appId，如
    cli_aa74f6de54badccd）独立于 ~/.lark-cli/config.json apps 数组
    （config bind 体系），是 lark-cli 实际发送身份的唯一权威出口。
    whoami 仅在 openapi 主路失败后的兜底路径调用一次，按 exe 路径进程内
    缓存；失败/输出不可解析返回 None（域未知 → 域校验放行，保留
    Trae 宿主原通路，零行为变化）。"""
    exe = exe or find_lark_cli()
    if not exe:
        return None
    if exe in _LARK_CLI_APP_CACHE:
        return _LARK_CLI_APP_CACHE[exe]
    app = None
    try:
        r = subprocess.run(
            [exe, "whoami"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        out = (r.stdout or "").strip()
        lines = out.splitlines()
        for i in range(len(lines) - 1, -1, -1):  # K-STOCK-400 末段 JSON 优先
            seg = "\n".join(lines[i:]).strip()
            if not seg.startswith("{"):
                continue
            try:
                app = str(json.loads(seg).get("appId") or "") or None
                break
            except ValueError:
                continue
    except Exception:  # noqa: BLE001
        app = None
    _LARK_CLI_APP_CACHE[exe] = app
    return app


def _target_registered_app(uid):
    """b1-②（CMP-265→CMP-271）：push_targets 登记域查询。

    直接复用 feishu_client._target_app_guard（全仓唯一登记域判定出处，
    W3-D 语义：登记了 app 的 open_id 返回该 app_id；chat_id/未登记条目
    返回 None 不拦）。feishu_client 延迟导入惯例保持（同 _send_openapi）；
    任何异常按未登记处理（零行为变化）。"""
    try:
        from feishu_client import _target_app_guard

        return _target_app_guard(uid)
    except Exception:  # noqa: BLE001
        return None


def send_text(text, kind=None, severity=None):
    return send_content(
        json.dumps({"text": text}, ensure_ascii=False),
        "text",
        kind=kind,
        severity=severity,
    )


# ── CRITICAL-SEVERITY（2026-12-04 告警到人 / 断言 C）────────────────────
# 分级只有三档，依据写在代码里、可被单测覆盖：
#   P0  → critical=True：hub 闸 1 豁免静默（预警类不可吞，压着风险过夜不可接受）
#   P1  → 不豁免：仍在 22:00-07:30 静默窗被拦，但**必须落死信账可查**
#   P2  → 同 P1（保留档位，语义=可延后；当前与 P1 行为一致，不做静默丢弃）
# 缺省（None/未知档）一律按 P1 处理：fail-closed，绝不因参数缺失而获得穿透。
SEVERITY_ALIASES = {
    "p0": "P0",
    "critical": "P0",
    "预警": "P0",
    "p1": "P1",
    "p2": "P2",
}


def normalize_severity(severity):
    """档位归一：P0/P1/P2；None/垃圾值 → P1（fail-closed，不穿透静默窗）。"""
    if not severity:
        return "P1"
    return SEVERITY_ALIASES.get(str(severity).strip().lower(), "P1")


def severity_is_critical(severity):
    return normalize_severity(severity) == "P0"


def _dead_letter_on_deny(why, kind, target, payload=None):
    """闸门 deny（静默窗/配额）落死信账——deny 不等于「送达成功」，也绝不允许
    「DENY 之后无声消失」。返回 dead_id 或 None（portal 不可用即返回 None，
    此时至少还有 hub 侧 _flow_gate_deny 的 deny 行，不静默）。"""
    try:
        sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "portal")))
        import dead_letter

        return dead_letter.register(
            kind or "auto:send_feishu",
            "hub-gate",
            target or USER_ID,
            why,
            payload=payload,
        )
    except Exception:  # noqa: BLE001 —— 死信登记失败不得反噬发送主链
        return None


def send_content(content, msg_type, kind=None, severity=None):
    """msg_type: text / interactive（content 为消息 JSON 字符串）。

    通道 1 OpenAPI 直连（静态凭证，无人值守安全）；失败回退通道 2
    lark-cli：身份自适应（strict-mode 放开时 bot+bot域ID 优先；
    strict user 模式回退 user+user域ID——两应用域 open_id 不通用，
    跨域发送报 99992361 open_id cross app）。
    kind 仅透传 OpenAPI 通道（feishu_client.send_msg 账目语义），
    lark-cli 回退通道无 kind 概念，不受影响。
    b1（CMP-265→CMP-271，2026-12-03 批）：hub 明确策略性 deny 时个人
    open_id 兜底直接放弃留证；保留的个人兜底跳前做 push_targets 登记域
    校验，域不符跳过不撞 99992361。
    severity（2026-12-04）：P0 → critical=True 穿透静默窗；P1/P2/缺省 →
    不穿透，但闸门 deny 必落死信账（三档语义见 normalize_severity）。"""
    critical = severity_is_critical(severity)
    ok, why = _send_openapi(content, msg_type, kind=kind, critical=critical)
    if ok:
        print("SEND_OK")
        return True
    if _hub_policy_deny(why):
        # b1-①：闸门对本条消息的明确否决（非 critical 才可能走到这里——
        # critical=True 时 hub 闸 1 已豁免）→ 个人 open_id 兜底放弃。
        # 流水证据已由 hub 侧 _flow_gate_deny 落 hub-gate deny 行。
        # 2026-12-04：deny 不再等于「没人知道」——补一条死信账（可查、次日
        # 汇总可见），否则 22:00-07:30 的告警就是纯粹的黑洞。
        dead_id = _dead_letter_on_deny(why, kind, USER_ID, payload=content)
        print(
            "SEND_FAIL openapi:%s hub-deny personal-fallback-skipped(b1) dead_letter=%s"
            % (why, dead_id or "NONE")
        )
        return False
    exe = find_lark_cli()
    if not exe:
        _flow_record(False, USER_ID)  # K-PUSH-001 埋点：openapi败且无回退
        print("SEND_FAIL openapi:%s no lark-cli" % why)
        return False
    # b1-②：个人兜底跳前登记域校验——open_id 是 app 维度，登记 app ≠
    # lark-cli 生效 app 的跳次必然 cross app（99992361），直接跳过；
    # 未登记目标/whoami 不可知时零行为变化（保留 Trae 宿主原通路）。
    lark_app = _lark_cli_app(exe)
    last = why
    attempted = 0
    for ident, uid in ((["--as", "bot"], USER_ID), ([], USER_ID_LARK)):
        want = _target_registered_app(uid)
        if want and lark_app and want != lark_app:
            last = "domain-guard skip: %s registered %s != lark-cli app %s" % (
                uid,
                want,
                lark_app,
            )
            continue
        attempted += 1
        try:
            r = _run_lark_cli(
                [exe, "im", "+messages-send"]
                + ident
                + ["--user-id", uid, "--msg-type", msg_type, "--content", content],
                timeout=30,
            )
            try:
                # K-STOCK-400：末尾 JSON 优先——lark-cli stdout 若混入告警/
                # 版本提示/BOM，整体解析必败 → 误判失败 → 换 user 域重发
                # → 用户双收。20261016换机补充：新版 lark-cli 输出 pretty-
                # print 多行 JSON（末行仅 "}"），需从末个 "{" 行拼接解析。
                out = (r.stdout or "").strip()
                ok = False
                lines = out.splitlines()
                for i in range(len(lines) - 1, -1, -1):
                    seg = "\n".join(lines[i:]).strip()
                    if not seg.startswith("{"):
                        continue
                    try:
                        ok = json.loads(seg).get("ok") is True
                        break
                    except Exception:
                        continue
            except Exception:
                ok = False
            if ok:
                _flow_record(True, uid)  # K-PUSH-001 埋点：回退成功
                print("SEND_OK")
                return True
            last = (r.stdout or r.stderr or "")[:200]
        except Exception as e:
            last = str(e)[:200]
    if not attempted:
        # 双跳全被域校验拦截：未发起任何 lark-cli 调用，不补失败埋点
        print(
            "SEND_FAIL openapi:%s personal-fallback-domain-guarded(b1): %s"
            % (str(why)[:120], last)
        )
        return False
    _flow_record(False, USER_ID)  # K-PUSH-001 埋点：回退双身份均失败
    print("SEND_FAIL " + last)
    return False


if __name__ == "__main__":
    # P3.6-lite K-A：argv 追加可选 --kind=X（flag 形式，位置参已占用，
    # 且旧一参/两参调用零变化）；非 --kind= 前缀参数按原位置参解析。
    # 2026-12-04：新增 --severity=P0|P1|P2 与 --critical 别名（等价 P0）。
    # 两者都只在**显式传入**时生效；不传 = P1 = 不穿透静默窗（fail-closed）。
    kind = None
    severity = None
    pos = []
    for a in sys.argv[1:]:
        if a.startswith("--kind="):
            kind = a.split("=", 1)[1] or None
        elif a.startswith("--severity="):
            severity = a.split("=", 1)[1] or None
        elif a == "--critical":
            severity = "P0"
        elif a == "--p0":
            severity = "P0"
        else:
            pos.append(a)
    if not pos:
        print("SEND_FAIL no message file arg")
        sys.exit(2)
    from alert_io import sniff_read_text  # E1: BOM 嗅探（utf-16/utf-8-sig/utf-8）

    msg = sniff_read_text(pos[0]).strip()  # 兼容旧 BOM 防御语义
    if not msg:
        print("SEND_FAIL empty message")
        sys.exit(2)
    if len(pos) > 1 and pos[1] == "interactive":
        # 文件内容即卡片 JSON
        sys.exit(0 if send_content(msg, "interactive", kind=kind, severity=severity) else 1)
    sys.exit(0 if send_text(msg, kind=kind, severity=severity) else 1)
