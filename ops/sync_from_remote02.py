# -*- coding: utf-8 -*-
"""从远端 02（10.8.0.2）增量同步产线数据到本机收件箱。

背景（2026-11-26 查清）：
    · 远端 02 的 `_pipeline/data/clean/` 只保留 **3 天**（滚动窗口）
    · 本机上次同步是 2026-11-21，11-21~11-23 的 clean 已被滚掉，不可恢复
    · 所以必须**每天拉**，且本机要**累积保存**（远端会滚掉，本机不能跟着滚）

设计：
    本机 `data/_inbox/vid1/daily_clean/daily_clean.jsonl` 是**累积仓**：
      1. 读本机已有（可能没有）
      2. scp 拉远端所有 clean/*.jsonl
      3. 按 `clean_id` 去重合并
      4. 写回本机
      5. 写 manifest 交给 `ingest --auto`（或 --replace）

不直接写 `_curated/`：走收件箱 → ingest 闸门，血缘与登记一条不变。

用法：
    python ops/sync_from_remote02.py                 # 同步 clean
    python ops/sync_from_remote02.py --dry-run       # 只看会拉什么
    python ops/sync_from_remote02.py --no-ingest     # 只落收件箱不投递
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# 累积仓必须放在 _inbox **外面**：
#   ingest 成功后会把收件箱里的源文件移到 `_accepted/` 留档，累积仓跟着被搬走，
#   下次同步就从 0 行开始 —— 实测第二次跑时日志显示「本机已有: 0 行」，
#   而远端只留 3 天，等于历史永远攒不起来。
# 所以：累积仓常驻 `_sync_cache/`，每次镜像一份到收件箱供 ingest 消费。
CACHE_DS = REPO / "quant_backtest" / "data" / "_sync_cache" / "vid1" / "daily_clean"
ACCUM = CACHE_DS / "daily_clean.jsonl"

INBOX_DS = REPO / "quant_backtest" / "data" / "_inbox" / "vid1" / "daily_clean"
MANIFEST = INBOX_DS / "manifest.json"

KEY_FILE = Path.home() / ".ssh" / "id_ed25519_10_8_0_4"
REMOTE_HOST = "admin@10.8.0.2"
REMOTE_DIR = "C:/Users/admin/Documents/deepseek-harness/default-workspace/_pipeline/data/clean"

SSH_OPTS = [
    "-o", "ConnectTimeout=10",
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=no",
    "-o", "LogLevel=ERROR",
]


_LOG_FILE = REPO / "quant_backtest" / "data" / "_inbox" / "_auto" / (
    "sync_remote02_%s.log" % datetime.now().strftime("%Y%m%d"))


def log(msg: str) -> None:
    """同时打屏与落文件。

    必须落文件：计划任务用 pythonw.exe 跑，无控制台，print 会直接丢掉 ——
    出问题时没有任何线索可查。
    """
    line = "[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_FILE.open("a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _run(args: list[str], timeout: int = 300, cwd: str | None = None,
         retry_connect: int = 3) -> tuple[int, str, str]:
    """跑一条子进程命令。

    `retry_connect`：仅对 **ssh/scp 的连接层失败** 重试。
    2026-11-27 08:00 实测 DataHub-SyncRemote02 rc=1，三处日志都是
    `ssh: connect to host 10.8.0.2 port 22: Connection timed out`，
    而 09:12 手工 TCP 22 通（0.8s / ping 46ms）—— ZeroTier 网段瞬时抖动。
    一次 30 秒超时就让整轮同步失败，代价太大。

    只重试「连不上」，**不重试业务层非零退出**：
      · ssh 连接失败 → rc=255 且 stderr 含 connect/timeout/refused
      · 业务命令失败（如 move 找不到文件）→ rc≠255，立即返回，不重试
    """
    last = (1, "", "")
    for attempt in range(1, max(1, retry_connect) + 1):
        try:
            r = subprocess.run(args, capture_output=True, text=True,
                               encoding="utf-8", errors="replace",
                               timeout=timeout, stdin=subprocess.DEVNULL,
                               cwd=cwd)
            rc, out, err = r.returncode, r.stdout or "", r.stderr or ""
        except subprocess.TimeoutExpired:
            rc, out, err = 124, "", "timeout"
        last = (rc, out, err)
        if rc != 255:
            return last
        blob = (err or "").lower()
        if not any(k in blob for k in ("connect to host", "connection timed out",
                                       "connection refused", "no route to host",
                                       "could not resolve")):
            return last
        if attempt < retry_connect:
            wait = 5 * attempt          # 5s / 10s
            print("    [ssh] 连接失败（attempt %d/%d），%ds 后重试: %s"
                  % (attempt, retry_connect, wait, err.strip()[:80]))
            time.sleep(wait)
    return last


def list_remote() -> list[str]:
    """返回远端 clean 目录下的 *.jsonl 文件名列表。"""
    cmd = "dir /b \"%s\\*.jsonl\"" % REMOTE_DIR.replace("/", "\\")
    rc, out, err = _run(["ssh"] + SSH_OPTS + ["-i", str(KEY_FILE), REMOTE_HOST, cmd])
    if rc != 0:
        raise RuntimeError("列远端失败 rc=%d: %s" % (rc, err.strip()[:200]))
    return [ln.strip() for ln in out.splitlines() if ln.strip().endswith(".jsonl")]


def scp_down(remote_name: str, local: Path) -> bool:
    src = "%s:%s/%s" % (REMOTE_HOST, REMOTE_DIR, remote_name)
    rc, out, err = _run(["scp"] + SSH_OPTS + ["-i", str(KEY_FILE), src, str(local)])
    if rc != 0:
        log("  scp %s 失败 rc=%d %s" % (remote_name, rc, err.strip()[:150]))
        return False
    return True


def load_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(o, dict):
                out.append(o)
    return out


def write_jsonl(p: Path, rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        for o in rows:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    tmp.replace(p)


_RE_URL_DATE = re.compile(r"/(20\d{2})/(\d{2})/(\d{2})/")
_RE_ISO_DATE = re.compile(r"^(20\d{2})[-/]?(\d{2})[-/]?(\d{2})")


def normalize_dates(rows: list[dict]) -> tuple[list[dict], dict]:
    """给每行加统一的 `trade_date`（YYYYMMDD）与 `t_quality`。

    为什么必须归一：
      · 远端 `t` 混了 4 种时区（+00:00 216 / Z 495 / 无时区 1291 / +08:00 1352），
        原样存下去下游没法比较
      · 39 行 `t` 为空（全是「海外标题」news），但 url 里有日期
        （https://www.cnbc.com/2026/11/25/xxx）

    处理顺序：t 能解析就用 t → 否则从 url 抽 → 都没有则 trade_date 留空，
    并标 t_quality=missing（由调用方决定丢还是留）。
    """
    stats = {"from_t": 0, "from_url": 0, "missing": 0}
    for o in rows:
        d = None
        t = str(o.get("t") or "").strip()
        if t:
            m = _RE_ISO_DATE.match(t)
            if m:
                d = "%s%s%s" % (m.group(1), m.group(2), m.group(3))
        if d:
            o["trade_date"] = d
            o["t_quality"] = "from_t"
            stats["from_t"] += 1
            continue
        u = str(o.get("url") or "") + " " + str(o.get("clean_id") or "")
        m = _RE_URL_DATE.search(u)
        if m and "19900101" <= "%s%s%s" % (m.group(1), m.group(2), m.group(3)) <= "20991231":
            o["trade_date"] = "%s%s%s" % (m.group(1), m.group(2), m.group(3))
            o["t_quality"] = "from_url"
            stats["from_url"] += 1
            continue
        o["trade_date"] = None
        o["t_quality"] = "missing"
        stats["missing"] += 1
    return rows, stats


# ── 视频号元信息源（link_details*.json）──
REMOTE_LD_DIR = "D:/1thn/视频提取/app/logs"
LD_CACHE_DS = REPO / "quant_backtest" / "data" / "_sync_cache" / "vid1" / "video_meta"
LD_ACCUM = LD_CACHE_DS / "video_meta.jsonl"
LD_INBOX_DS = REPO / "quant_backtest" / "data" / "_inbox" / "vid1" / "video_meta"

# ── transcripts 源（一视频一 txt，走 tar 打包）──
REMOTE_TR_DIR = "C:/Users/admin/Documents/deepseek-harness/default-workspace/_pipeline/data/transcripts"
REMOTE_TR_TAR = "C:/Users/admin/Documents/deepseek-harness/default-workspace/_pipeline/data/_sync/asr_txt.tar"
TR_CACHE_DS = REPO / "quant_backtest" / "data" / "_sync_cache" / "vid1" / "youtube_transcripts"
TR_ACCUM = TR_CACHE_DS / "youtube_transcripts.jsonl"
TR_INBOX_DS = REPO / "quant_backtest" / "data" / "_inbox" / "vid1" / "youtube_transcripts"


def sync_video_meta(dry_run: bool = False, no_ingest: bool = False) -> int:
    """同步视频号元信息（link_details*.json）。

    远端 `D:\\1thn\\视频提取\\app\\logs\\` 下有两类：
        link_details.json              当天（未归档，会被下次覆盖）
        link_details_YYYYMMDD.json     历史快照（每天一份，约 6~50 KB）

    每份是 `{"resolved_at": "...", "links": N, "rows": [...]}`。
    一行 = 一个视频号视频的元信息，含 like/fav/forward/comment 四个互动指标 ——
    这是「爆款评论洞察」的原料。

    日期列：用 `resolved_at`（我们解析的时间），不是 `create_time_str`（视频发布时间）。
    判数据新鲜度要看「什么时候采的」，不是「视频什么时候发的」。

    累积仓同样放 `_sync_cache/`（`_inbox` 会被 ingest 消费掉）。
    """
    log("=== video_meta 源（视频号元信息）===")
    if dry_run:
        log("  dry-run，跳过")
        return 0

    # 列远端所有 link_details*.json
    cmd = 'dir /b "%s\\link_details*.json"' % REMOTE_LD_DIR.replace("/", "\\")
    rc, out, err = _run(["ssh"] + SSH_OPTS + ["-i", str(KEY_FILE), REMOTE_HOST, cmd], timeout=120)
    if rc != 0:
        log("  列远端失败 rc=%d %s" % (rc, err.strip()[:150]))
        return 1
    names = [ln.strip() for ln in out.splitlines() if ln.strip().endswith(".json")]
    log("  远端 %d 个 link_details 文件: %s" % (len(names), names))
    if not names:
        return 0

    # scp 全部到临时目录
    import tempfile as _tmp
    new_rows = 0
    with _tmp.TemporaryDirectory() as td:
        for name in names:
            local = Path(td) / name
            rc, out, err = _run(["scp"] + SSH_OPTS + [
                "-i", str(KEY_FILE),
                "%s:%s/%s" % (REMOTE_HOST, REMOTE_LD_DIR, name), str(local)], timeout=180)
            if rc != 0:
                log("    scp %s 失败" % name)
                continue
            try:
                d = json.loads(local.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                log("    %s 解析失败: %s" % (name, str(e)[:80]))
                continue
            rows = d.get("rows") or []
            resolved = str(d.get("resolved_at") or "")
            resolved_date = resolved.replace("-", "")[:8]
            for r in rows:
                if not isinstance(r, dict):
                    continue
                r["_resolved_at"] = resolved
                r["_resolved_date"] = resolved_date
                r["_src_file"] = name
            log("    %s -> %d 条（resolved_at=%s）" % (name, len(rows), resolved))
            if rows:
                # 直接合并进累积
                pass
            # 暂存到 td 供后面合并
            (Path(td) / (name + ".rows.json")).write_text(
                json.dumps(rows, ensure_ascii=False), encoding="utf-8")

        # 合并所有
        have = load_jsonl(LD_ACCUM)
        merged = dict((o["video_id"], o) for o in have if o.get("video_id"))
        before = len(merged)
        for name in names:
            f = Path(td) / (name + ".rows.json")
            if not f.exists():
                continue
            for o in json.loads(f.read_text(encoding="utf-8")):
                vid = o.get("video_id")
                if vid:
                    merged[vid] = o
        all_rows = list(merged.values())
        all_rows.sort(key=lambda o: (str(o.get("_resolved_date") or ""), str(o.get("video_id") or "")))
        write_jsonl(LD_ACCUM, all_rows)
        log("  累积仓: %d 行（本次新增 %d）" % (len(all_rows), len(all_rows) - before))
        write_jsonl(LD_INBOX_DS / "video_meta.jsonl", all_rows)
        log("  镜像到收件箱")

    LD_INBOX_DS.mkdir(parents=True, exist_ok=True)
    (LD_INBOX_DS / "manifest.json").write_text(json.dumps({
        "dataset": "video_meta",
        "team": "vid1",
        "domain": "alt",
        "freq": "D",
        "date_col": "_resolved_date",
        "key_cols": ["video_id"],
        "producer": "张嶷·军情司（VID1）",
        "upstream": ("远端 02（10.8.0.2）D:\\1thn\\视频提取\\app\\logs\\link_details*.json，"
                     "视频号采集链（weixin.qq.com/sph/ + TikHub）每次解析的元信息；"
                     "每天一份历史快照 + 一份当天（会被覆盖），本机按 video_id 累积去重"),
        "description": ("视频号视频元信息：账号/标题/描述/发布时间/时长/文件大小/封面 + "
                        "四个互动指标（点赞/收藏/转发/评论）。爆款识别的原料"),
        "rows": len(all_rows),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    if no_ingest:
        log("  --no-ingest，跳过投递")
        return 0

    dest = REPO / "quant_backtest" / "data" / "_curated" / "vid1" / "video_meta"
    cmd2 = [sys.executable, "-X", "utf8", "-m", "data_hub", "ingest",
            "--from", "vid1/video_meta"]
    if dest.exists():
        cmd2.append("--replace")
    rc, out, err = _run(cmd2, timeout=600, cwd=str(REPO / "tools"))
    log("  投递 rc=%d" % rc)
    for line in (out + err).splitlines():
        if any(k in line for k in ('"status"', '"rows"', '"gate"')):
            log("    " + line.strip())
    return 0 if rc == 0 else 1


def sync_transcripts(dry_run: bool = False, no_ingest: bool = False) -> int:
    """同步 YouTube ASR 转写稿。

    远端 1013 个 *.asr.txt（14 MB）。逐个 scp 的 SSH 开销占大头
    （实测小文件 82 KB/s、打包后 2.5 MB/s，快 30 倍），所以：
        远端 tar 打包 → scp 一个 tar → 本机解包 → 合成 jsonl

    累积仓放 `_sync_cache/`（同 clean 的理由：`_inbox` 会被 ingest 消费掉）。
    """
    import tarfile as _tar
    import tempfile as _tmp

    log("=== transcripts 源 ===")
    if dry_run:
        log("  dry-run，跳过")
        return 0

    # 远端打包（2026-11-27 改：打到临时名再 move /y 覆盖）
    # 原来直接 `tar -cf <正式名>`。实测 2026-11-27：远端 asr_txt.tar 一直是
    # 11-26 16:20 的旧文件（1013 个），而远端已有 1194 个 asr.txt ——
    # 该文件正被上一次 scp 下载占用时 bsdtar 写失败，但 ssh 的 rc 仍是 0，
    # 于是每次都「成功」下载同一个旧 tar，178 个新文件永远同步不到。
    # 现在打到带时间戳的临时名（不冲突），再 move /y 覆盖。
    # tar 若失败，move 找不到临时文件会报错 → ssh rc≠0 → 被下面的 if 抓住。
    _sync_w = REMOTE_TR_TAR.rsplit("/", 1)[0].replace("/", "\\")
    _tmp_tar_w = _sync_w + "\\asr_txt_" + time.strftime("%Y%m%d_%H%M%S") + ".tar"
    cmd = ('if not exist "%s" mkdir "%s" & cd /d "%s" & '
           'tar -cf "%s" *.asr.txt & move /y "%s" "%s"') % (
        _sync_w, _sync_w,
        REMOTE_TR_DIR.replace("/", "\\"),
        _tmp_tar_w, _tmp_tar_w,
        REMOTE_TR_TAR.replace("/", "\\"))
    rc, out, err = _run(["ssh"] + SSH_OPTS + ["-i", str(KEY_FILE), REMOTE_HOST, cmd],
                        timeout=300)
    if rc != 0:
        log("  远端打包失败 rc=%d %s" % (rc, err.strip()[:150]))
        return 1

    # 拉 tar
    with _tmp.TemporaryDirectory() as td:
        local_tar = Path(td) / "asr_txt.tar"
        rc, out, err = _run(["scp"] + SSH_OPTS + [
            "-i", str(KEY_FILE), "%s:%s" % (REMOTE_HOST, REMOTE_TR_TAR), str(local_tar)],
            timeout=600)
        if rc != 0:
            log("  scp 失败 rc=%d %s" % (rc, err.strip()[:150]))
            return 1
        log("  tar 已下载: %.1f MB" % (local_tar.stat().st_size / 1024 / 1024))

        # 解包
        ex = Path(td) / "unpack"
        ex.mkdir()
        with _tar.open(local_tar) as tf:
            members = [m for m in tf.getmembers() if m.name.endswith(".asr.txt")]
            tf.extractall(ex, members=members)
        log("  解出 %d 个 *.asr.txt" % len(members))

        # 合成
        out_jsonl = Path(td) / "youtube_transcripts.jsonl"
        rc, out, err = _run([sys.executable, "-X", "utf8",
                             str(REPO / "ops" / "prep_asr_transcripts.py"),
                             str(ex), str(out_jsonl)], timeout=600)
        for line in out.splitlines():
            if any(k in line for k in ("行数", "跳过", "总字数", "按日")):
                log("  " + line.strip())
        if rc != 0:
            log("  合成失败 rc=%d %s" % (rc, err.strip()[:150]))
            return 1

        # 合并到累积仓（按 vid 去重）
        have = load_jsonl(TR_ACCUM)
        merged = dict((o["vid"], o) for o in have if o.get("vid"))
        before = len(merged)
        for o in load_jsonl(out_jsonl):
            v = o.get("vid")
            if v:
                merged[v] = o
        all_rows = list(merged.values())
        all_rows.sort(key=lambda o: (str(o.get("trade_date") or ""), str(o.get("vid") or "")))
        write_jsonl(TR_ACCUM, all_rows)
        log("  累积仓: %d 行（本次新增 %d）" % (len(all_rows), len(all_rows) - before))

        write_jsonl(TR_INBOX_DS / "youtube_transcripts.jsonl", all_rows)
        log("  镜像到收件箱")

    TR_INBOX_DS.mkdir(parents=True, exist_ok=True)
    (TR_INBOX_DS / "manifest.json").write_text(json.dumps({
        "dataset": "youtube_transcripts",
        "team": "vid1",
        "domain": "alt",
        "freq": "D",
        "date_col": "trade_date",
        "key_cols": ["vid"],
        "producer": "张嶷·军情司（VID1）",
        "upstream": ("远端 02（10.8.0.2）_pipeline/data/transcripts/*.asr.txt，"
                     "YouTube ASR 转写稿；tar 打包 + scp + prep_asr_transcripts.py 合成，"
                     "本机累积（远端会滚掉旧文件）"),
        "description": ("YouTube 视频语音转写稿：vid（11 位）+ 全文 + 字数 + 抓取日期。"
                        "与 vid1__video_transcripts（视频号）是两个不同源"),
        "rows": len(all_rows),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    if no_ingest:
        log("  --no-ingest，跳过投递")
        return 0

    dest = REPO / "quant_backtest" / "data" / "_curated" / "vid1" / "youtube_transcripts"
    cmd2 = [sys.executable, "-X", "utf8", "-m", "data_hub", "ingest",
            "--from", "vid1/youtube_transcripts"]
    if dest.exists():
        cmd2.append("--replace")
    rc, out, err = _run(cmd2, timeout=900, cwd=str(REPO / "tools"))
    log("  投递 rc=%d" % rc)
    for line in (out + err).splitlines():
        if any(k in line for k in ('"status"', '"rows"', '"gate"')):
            log("    " + line.strip())
    return 0 if rc == 0 else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从远端 02 同步产线数据")
    ap.add_argument("--dry-run", action="store_true", help="只看会拉什么，不落盘")
    ap.add_argument("--no-ingest", action="store_true", help="只落收件箱，不投递")
    ap.add_argument("--source", default="all",
                    choices=["clean", "transcripts", "video_meta", "all"],
                    help="同步哪个源（默认 all）")
    args = ap.parse_args(argv)

    t0 = time.time()
    if not KEY_FILE.exists():
        log("密钥不存在: %s" % KEY_FILE)
        return 1

    if args.source == "transcripts":
        rc = sync_transcripts(dry_run=args.dry_run, no_ingest=args.no_ingest)
        log("完成，用时 %.1fs" % (time.time() - t0))
        return rc
    if args.source == "video_meta":
        rc = sync_video_meta(dry_run=args.dry_run, no_ingest=args.no_ingest)
        log("完成，用时 %.1fs" % (time.time() - t0))
        return rc
    if args.source == "all":
        rc1 = _main_clean(args)
        rc2 = sync_transcripts(dry_run=args.dry_run, no_ingest=args.no_ingest)
        rc3 = sync_video_meta(dry_run=args.dry_run, no_ingest=args.no_ingest)
        log("全部完成，用时 %.1fs" % (time.time() - t0))
        return 0 if (rc1 == 0 and rc2 == 0 and rc3 == 0) else 1

    return _main_clean(args)


def _main_clean(args) -> int:
    t0 = time.time()   # 拆函数后 t0 不再是 main() 的局部变量
    # 1) 远端文件清单
    try:
        remote = sorted(list_remote())
    except RuntimeError as e:
        log(str(e))
        return 1
    log("远端 clean/: %d 个文件 %s" % (len(remote), remote))
    if not remote:
        log("远端没有文件，退出")
        return 0

    # 2) 本机已有
    have = load_jsonl(ACCUM)
    have_keys = {o.get("clean_id") for o in have if o.get("clean_id")}
    log("本机已有: %d 行 / %d 个 clean_id" % (len(have), len(have_keys)))

    if args.dry_run:
        for name in remote:
            log("  会拉: %s" % name)
        log("dry-run，未拉取")
        return 0

    # 3) 逐个 scp，合并去重
    added_files = 0
    added_rows = 0
    merged = dict((o["clean_id"], o) for o in have if o.get("clean_id"))
    # 保留没有 clean_id 的行（极端情况）
    nocid = [o for o in have if not o.get("clean_id")]

    with tempfile.TemporaryDirectory() as td:
        for name in remote:
            tmp = Path(td) / name
            if not scp_down(name, tmp):
                continue
            rows = load_jsonl(tmp)
            added_files += 1
            new_cnt = 0
            for o in rows:
                cid = o.get("clean_id")
                if not cid:
                    nocid.append(o)
                    continue
                if cid not in merged:
                    new_cnt += 1
                merged[cid] = o          # 后者覆盖（远端更新）
            added_rows += new_cnt
            log("  %s -> %d 行（新增 %d）" % (name, len(rows), new_cnt))

    # 4) 归一日期列（远端 t 混 4 种时区、39 行 t 为空需从 url 补）
    all_rows = list(merged.values()) + nocid
    all_rows, dstat = normalize_dates(all_rows)
    log("日期归一: from_t=%d from_url=%d missing=%d" % (
        dstat["from_t"], dstat["from_url"], dstat["missing"]))
    # trade_date 仍为空的：
    #   累积仓要**保留**，只在镜像到收件箱时剔除。
    #   否则它们每轮都从远端被「重新发现」→ 又报一次新增 → 又被过滤，
    #   表现为「连跑两次第二次仍报新增 10」，违反幂等预期（实测踩到）。
    missing_n = sum(1 for o in all_rows if not o.get("trade_date"))
    if missing_n:
        log("  trade_date 仍为空 %d 行（累积仓保留，收件箱剔除）" % missing_n)
    # 按 t 排序（没有 t 的排后面）
    all_rows.sort(key=lambda o: str(o.get("t") or ""))
    write_jsonl(ACCUM, all_rows)
    log("累积仓: %d 行（本次新增 %d） -> %s" % (len(all_rows), added_rows, ACCUM))

    # 镜像一份到收件箱（ingest 只认 _inbox/<team>/<dataset>/）
    _filter_missing_for_inbox = [o for o in all_rows if o.get("trade_date")]
    write_jsonl(INBOX_DS / "daily_clean.jsonl", _filter_missing_for_inbox)
    log("镜像到收件箱: %d 行（累积 %d，剔除无日期 %d）" % (
        len(_filter_missing_for_inbox), len(all_rows),
        len(all_rows) - len(_filter_missing_for_inbox)))

    # 5) 写 manifest
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps({
        "dataset": "daily_clean",
        "team": "vid1",
        "domain": "alt",
        "freq": "D",
        "date_col": "trade_date",
        "key_cols": ["clean_id"],
        "note": "trade_date 由 t 归一（YYYYMMDD），t 缺失时从 url 补；原始 t 保留不动",
        "producer": "张嶷·军情司（VID1）",
        "upstream": ("远端 02（10.8.0.2）_pipeline/data/clean/*.jsonl，"
                     "经 ops/sync_from_remote02.py 增量同步并本机累积"
                     "（远端只留 3 天滚动窗口，本机不跟着滚）"),
        "description": ("产线每日清洗后的线索池：source/kind/ref/时间/标题/正文/URL/权重/flags。"
                        "覆盖 youtube / bilibili / weibo 等来源"),
        "rows": len(_filter_missing_for_inbox),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log("manifest: rows=%d（= 收件箱行数）" % len(_filter_missing_for_inbox))

    # 6) 投递
    if args.no_ingest:
        log("--no-ingest，跳过投递")
        return 0

    exists = ACCUM.with_name("part_0000.parquet")
    dest = REPO / "quant_backtest" / "data" / "_curated" / "vid1" / "daily_clean"
    replace = dest.exists()
    cmd = [sys.executable, "-X", "utf8", "-m", "data_hub", "ingest",
           "--from", "vid1/daily_clean"]
    if replace:
        cmd.append("--replace")
    # `-m data_hub` 要求 cwd 在 tools/ 下，否则模块找不到
    rc, out, err = _run(cmd, timeout=600, cwd=str(REPO / "tools"))
    log("投递 rc=%d%s" % (rc, "（--replace）" if replace else ""))
    for line in (out + err).splitlines():
        if any(k in line for k in ('"status"', '"rows"', '"gate"', '"issues"')):
            log("  " + line.strip())

    log("完成，用时 %.1fs" % (time.time() - t0))
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
