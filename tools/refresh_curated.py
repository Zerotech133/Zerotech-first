# -*- coding: utf-8 -*-
"""重建「整理层」tushare_curated（raw → curated）。

背景
----
数据根 `data/tushare/` 是**原始落地层**：写入管线（staging_materialize /
history_backfill / full_refresh / tail_fill）每天按日/按票切片落盘，
228,930 个 parquet。合并成 51 个目录级文件能把全量扫描从分钟级压到秒级，
但**不能替换原始层**——否则写入管线第二天就重新铺出几万个碎文件。

所以采取两层结构：
    data/tushare/          原始层（写入方不动，永远保留）
    data/tushare_curated/  整理层（本脚本产物，纯派生，可随时重建）

用法
----
    python tools/refresh_curated.py --dry-run        # 只出计划（会扫 footer，约 2 分钟）
    python tools/refresh_curated.py                  # 重建到 <out>.tmp 并校验，不替换
    python tools/refresh_curated.py --replace        # 校验通过后替换正式目录（**永久删除旧层**）
    python tools/refresh_curated.py --replace --keep-prev
                                                     # 替换但把旧层改名为 <out>.prev 保留一代（可回滚）
    python tools/refresh_curated.py --replace --keep-prev --from-tmp
                                                     # 不再合并：直接切换已校验的 <out>.tmp
                                                     # （weekly runner 在 STAGE 校验全 OK 后使用）

安全设计
--------
1. 永远先写 `<out>.tmp`，校验通过才切换——中断不会毁掉现有整理层。
2. 校验口径：产物表数 == 合并表数；产物总行数 == 源目录逐文件 footer 累加（跳过 0 行）；
   **且两侧都不能有读不出的文件**（源侧 footer 读失败、产物侧 footer 读失败、merge 报的
   `totals.files_failed` 三者都必须为 0）。任一条不满足就 exit 1，**不替换**。
   （只比两侧总数时，坏文件在两边同时消失会判成 OK——审查 F5。）
3. 路径围栏：`--out` 与 `<out>.tmp` 都对 `--src` 做双向 realpath containment——
   等于 src / 是 src 的祖先 / 在 src 之内，三种都显式报错并 exit 2，不写不删。
   没有这条时 `--out .../quant_backtest/data` 能通过校验，替换时把整个数据根删掉。
4. `--dirs` 与 `--replace` **互斥**：子集重建只写出那几张表，拿去替换整层会把其余表
   全删（51 张变 1 张且校验仍打印 OK），运行期直接 `parser.error` 拒绝。
5. `--replace` 两阶段切换：`out → out.old` → `tmp → out` → 成功后删 `out.old`；
   任何一步失败都把 `out.old` 改回 `out` 并 exit 1（Windows 上目录 rename 会因目录内
   文件被占用而 PermissionError，所以不能先 rmtree 再 rename）。
6. `--replace` 会**永久删除**旧整理层（本机回收站不可用：进程是 Low IL，
   SHFileOperationW 会静默退化为硬删）。所以它要求显式开关，且先打印将删什么。
7. 按 AGENTS.md §3，真跑前后在 C:\\Temp\\kg_sync_task.log 补记（`--no-log` 可关）。
8. `--keep-prev`（EXEC-R17，2026-10-25 用户批准）：切换成功后旧层**不再永久删除**，
   改名为 `<out>.prev` 保留一代（同卷 rename 瞬时；若已有 `.prev` 先清掉上一代，
   磁盘只保留 1 代）；回滚 = 停写后把 `.prev` 改回 `<out>`。不带 `--keep-prev` 时
   行为与旧版完全一致（永久删除，向后兼容）。Windows 上回收站不可用（Low IL），
   所以旧层的「可回滚性」只能靠这一代的 rename。
9. `--from-tmp`（EXEC-R17）：只用于「已有一份通过 STAGE 校验的 `<out>.tmp`」时做切换，
   **不再重新合并**（否则 weekly runner 会把 22~52 分钟的合并跑两遍）。切换前仍复查
   产物 footer（表数/可读性）+ 缩水护栏（新层表数/行数不得少于旧层）；不读原始层、
   不写 `<out>.tmp`，因此**跳过 kg_sync 活跃守卫**（STAGE 收尾会写一条 kg_sync 日志，
   套守卫会把 runner 的下一步误挡）。必须与 `--replace` 同用，且与 `--dirs` /
   `--dry-run` 互斥。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
import logging

REPO = Path(__file__).resolve().parent.parent
DEFAULT_SRC = REPO / "quant_backtest" / "data" / "tushare"
DEFAULT_OUT = REPO / "quant_backtest" / "data" / "tushare_curated"
MERGE_TOOL = Path(__file__).resolve().parent / "merge_parquet.py"
KG_LOG = Path(r"C:\Temp\kg_sync_task.log")


def _kg_sync_active(log_path: Path, stale_hours: float = 6.0) -> tuple:
    """只看 kg_sync 自己的 START / OK 标记行，判断它是否仍在写原始层。

    返回 (state, detail)：state 为 True(在跑) / False(已结束) / None(无标记无法判断)。

    为什么不用进程探测（2026-11-26 实测两次踩空）：
      ① kg_sync 的 python 工作进程叫 build_catalog.py / event_graph.py /
         kg_build_p3_evt.py …… 命令行里根本没有 "kg_sync" 字样，按名字匹配不到；
      ② 若把 "kg_sync" 写进探测命令，PowerShell 子进程会匹配到它自己
         （实测返回 [38120, 62064]，都是那条探测命令自身的进程）。

    为什么不用 mtime：KG_LOG 有多个写入方 —— kg_sync 的 START/OK 行 +
    registry_align 每 5-10 分钟的 apply 行。2026-11-22 周日 09:00 重建被连拒 4 次
    （原文「38.6 分钟前被写入」），而 kg_sync 当天 06:58 就已结束，误拒让分钟线
    从 11-06 起停更 20 天。日志语义不受其它写入方干扰。

    崩溃兜底：若只有 START 没有 OK，且该行距今超过 stale_hours，判为已死
    （返回 False 并在 detail 里标 stale_start），避免一个中途崩掉的批次把重建
    永久挡在门外。
    """
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None, "日志读不出"

    last_start_idx = last_ok_idx = -1
    last_start_line = last_ok_line = ""
    for i, ln in enumerate(lines):
        if "kg_sync START" in ln or "kg_sync start" in ln:
            last_start_idx, last_start_line = i, ln
        elif "kg_sync OK" in ln:
            last_ok_idx, last_ok_line = i, ln

    if last_start_idx < 0 and last_ok_idx < 0:
        return None, "日志里没有 START/OK 标记"
    if last_start_idx > last_ok_idx:
        # START 之后没有 OK。先看这条 START 有多老，防「崩溃后永久拒绝」。
        age_h = None
        try:
            stamp = last_start_line.split("|")[0].strip()[:19]
            age_h = (time.time() - time.mktime(time.strptime(stamp, "%Y-%m-%dT%H:%M:%S"))) / 3600.0
        except Exception:  # noqa: BLE001
            age_h = None
        if age_h is not None and age_h > stale_hours:
            return False, f"stale_start({age_h:.1f}h): {last_start_line[:70]}"
        return True, f"未闭合的 START: {last_start_line[:70]}"
    return False, f"最后 OK 晚于 START: {last_ok_line[:70]}"

    return pids

# 全量重建时必须排除的目录（否则 exit 1，永远走不到 --replace）：
# `stk_pledge` 一个目录放了两张表（<code>.parquet 7 列 stat / <code>_detail.parquet
# 14 列 detail），merge 判 multi_table 拒绝合并。它总共 10 个文件 / 104 KB，而下游
# 有 6 处按"一只票一个文件"读它，拆表属跨仓重构——所以整理层从一开始就不含它。
# 不排除的话：全量 refresh → dirs_skipped=1 → exit 1 → 无法 --replace，
# 每周 routine 永远是"能暂存、不能切换"的半截状态（2026-10-22 实测）。
DEFAULT_EXCLUDES = ("stk_pledge",)

# EXEC-R17（2026-10-25 用户批准）：--keep-prev 保留的上一代目录名后缀。
# 旧 live 层 `<out>` 切换成功后 rename 为 `<out>.prev`，保留一代供回滚；
# 与 `<out>.old`（两阶段切换的中间态/失败残骸）语义不同，勿混用。
PREV_SUFFIX = ".prev"

# 2026-11-20 T52（老田批准 · C 方案）：在线仍是 1 代（EXEC-R17 不变），但**被轮换掉的那一代
# 不再直接 rmtree**，而是整目录 rename 进 <out>.parent/_archive_prev/<stamp>/ 做离线归档。
# 为什么选「目录移动」而不是 tar.zst：
#   parquet 本身已压缩，zstd 再压只有 5–10% 收益；而压缩要**完整读一遍 7.1 GB 再写一遍**，
#   多耗 10+ 分钟且中间还要额外的临时空间。同卷 rename 是元数据操作——0 字节、0 秒，
#   解档同样是一条 rename。省下的那 0.4–0.7 GB 不值得每周多花十几分钟。
ARCHIVE_DIRNAME = "_archive_prev"
ARCHIVE_KEEP_DEFAULT = 3          # 离线保留代数；可用 --archive-keep 或环境变量覆盖
ARCHIVE_KEEP_ENV = "ANALYSIS_CURATED_ARCHIVE_KEEP"


def _say(msg: str = "") -> None:
    print(msg, flush=True)


def _log(line: str, enabled: bool) -> None:
    if not enabled:
        return
    try:
        KG_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(KG_LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as exc:
        _say(f"  [WARN] 写 kg_sync 日志失败（不影响主流程）：{exc}")


def _tail(text: str, limit: int = 20) -> str:
    """取文本末尾若干行（诊断「输出无法解析」时唯一的线索来源）。"""
    lines = [ln for ln in (text or "").strip().splitlines() if ln.strip()]
    return "\n".join(lines[-limit:])


def _dump_stderr(stderr: str) -> None:
    """把 merge 的 stderr 尾部打出来。

    以前 subprocess 的 stderr 被整包丢弃，失败时只有一句「输出无法解析」，
    现场什么线索都没有（审查 M2）。
    """
    tail = _tail(stderr)
    if not tail:
        _say("  merge stderr 为空（没有更多线索）")
        return
    _say("  merge stderr 尾部：")
    for line in tail.splitlines():
        _say(f"    {line}")


def run_merge(src: Path, out: Path, dirs: list[str] | None,
              dry_run: bool) -> tuple[int, dict | None, str]:
    """调 merge_parquet。返回 (退出码, JSON payload, stderr 全文)。

    ``--overwrite`` 是必须的：默认跑失败后 tmp 里留着上一轮产物，再跑会被
    ``skipped_out_exists`` 挡住，等于永远没法重试（审查 M1）。
    """
    argv = [sys.executable, "-B", str(MERGE_TOOL),
            "--src", str(src), "--out", str(out), "--json"]
    for name in DEFAULT_EXCLUDES:
        argv += ["--exclude", name]
    if dirs:
        argv += ["--dirs", *dirs]
    if dry_run:
        argv += ["--dry-run"]
    else:
        argv += ["--empty-sidecar", str(out / "_empty_tickers.json")]
        argv += ["--overwrite"]
    proc = subprocess.run(argv, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    payload = None
    try:
        payload = json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "tools/refresh_curated.py", exc)
    return proc.returncode, payload, proc.stderr or ""


def count_source_rows(src: Path, dirs: list[str]) -> tuple[int, int, list[str]]:
    """逐文件 footer 累加（跳过 0 行）。返回 (行数, 跳过文件数, 出错文件)。"""
    import pyarrow.parquet as pq

    total = 0
    skipped = 0
    failed: list[str] = []
    for name in dirs:
        d = src / name
        if not d.is_dir():
            continue
        for f in d.glob("*.parquet"):
            try:
                n = pq.ParquetFile(f).metadata.num_rows
            except Exception:  # noqa: BLE001
                failed.append(f.name)
                continue
            if n == 0:
                skipped += 1
            else:
                total += n
    return total, skipped, failed


def count_product_rows(out: Path) -> tuple[int, int, list[str]]:
    """产物侧 footer 累加。返回 (行数, 表数, 读失败文件)。

    这里以前把异常直接吞掉：产物里若有读不出的文件，它既不计行也不计表，可能凑巧
    让两侧总数相等而判 OK。现在把失败文件名带出来，由调用方硬失败（审查 F5）。
    """
    import pyarrow.parquet as pq

    rows = 0
    tables = 0
    failed: list[str] = []
    for f in out.glob("*.parquet"):
        try:
            n = pq.ParquetFile(f).metadata.num_rows
        except Exception:  # noqa: BLE001
            failed.append(f.name)
            continue
        rows += n
        tables += 1
    return rows, tables, failed


def _real(path: Path) -> str:
    """规范化 realpath（大小写不敏感比较，Windows 用）。"""
    return os.path.normcase(os.path.realpath(str(path)))


def _is_within(child: Path, parent: Path) -> bool:
    """child 的 realpath 是否落在 parent 之内（跨盘符返回 False）。"""
    try:
        rp_child, rp_parent = _real(child), _real(parent)
        return os.path.commonpath([rp_child, rp_parent]) == rp_parent
    except ValueError:
        return False


def containment_error(label: str, path: Path, src: Path) -> str | None:
    """`path` 与 `src` 的 containment 校验。安全返回 None，否则返回人话。

    三种情况都必须拒绝，且各有各的话（审查 F4）：
      1. path == src            → 直接顶替原始层；
      2. path 是 src 的祖先     → 替换时 rmtree 会把整个数据根连 raw/staging/catalog 删掉；
      3. path 在 src 之内       → 产物混进原始层，污染后续写入管线。
    """
    rp_path, rp_src = _real(path), _real(src)
    if rp_path == rp_src:
        return "%s 与 --src 是同一个目录（%s），会直接覆盖原始层" % (label, src)
    if _is_within(src, path):
        return ("%s 是 --src 的祖先目录（%s 包含 %s）；替换时会把整个数据根"
                "（raw/写入区）一起删掉" % (label, path, src))
    if _is_within(path, src):
        return "%s 落在 --src 之内（%s 在 %s 里）；产物会混进原始层" % (label, path, src)
    return None


def check_shrink(out: Path, new_rows: int, new_tables: int,
                 allow_reason: str = "") -> list[str]:
    """护栏（EXEC-R17，2026-10-25 用户批准）：新层表数/行数不得少于旧 live 层。

    只在 --replace（含 --from-tmp）时调用；out 不存在 = 首次替换，直接通过。
    旧层若有读不出 footer 的文件，行数基准不完整 → 只比表数并 WARN。
    返回失败原因列表（空列表 = 通过）。
    """
    if not out.is_dir():
        return []
    old_rows, old_tables, old_failed = count_product_rows(out)
    _say(f"  旧层：{old_tables} 张表 / {old_rows:,} 行")
    problems = []
    if old_failed:
        _say(f"  [WARN] 旧层 {len(old_failed)} 个文件 footer 读不出"
             f"（{', '.join(old_failed[:5])}"
             f"{' …' if len(old_failed) > 5 else ''}）——行数基准不完整，只比表数")
    if new_tables < old_tables:
        problems.append(f"表数 {new_tables} < 旧层 {old_tables}")
        # 表数减少永远不放行（那是真的少了一张表），直接返回
        return problems
    if not old_failed and new_rows < old_rows:
        problems.append(f"行数 {new_rows:,} < 旧层 {old_rows:,}"
                        f"（差 {old_rows - new_rows:,}）")
    if not problems:
        _say(f"  [OK] 护栏：新层 {new_tables} 表 / {new_rows:,} 行 ≥ 旧层 "
             f"{old_tables} 表 / {old_rows:,} 行")
        return problems
    if allow_reason:
        # 2026-11-26 加：显式放行「行数缩水但表数不减」。
        # 背景：护栏原假设「行数只增不减」，但整理层会做去重 ——
        # 2026-11-26 实测 live 的 daily.parquet 有 696,600 行重复
        # (ts_code, trade_date)，新层唯一键数 = 总行数 = 18,485,859，
        # 日期范围两边都是 19910102~20261125。这是修正而不是丢数据。
        # 默认不传 --allow-shrink 时行为完全不变（仍然拒绝）。
        _say(f"  [WARN] 护栏拦下但按 --allow-shrink 放行：{'；'.join(problems)}")
        _say(f"         声明原因：{allow_reason}")
        return []
    return problems


def _archive_root(out: Path) -> Path:
    return out.parent / ARCHIVE_DIRNAME


def _dir_bytes(p: Path) -> int:
    total = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def _list_archives(out: Path) -> list[Path]:
    """按名字（= 归档时间戳）升序返回归档目录列表。"""
    root = _archive_root(out)
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir())


def _archive_prev(prev: Path, out: Path, keep: int) -> Path | None:
    """把要被轮换掉的 `.prev` 整目录移进离线归档区；返回归档路径（失败返回 None）。

    同卷 rename —— 0 字节、0 秒。附带写一份 `_ARCHIVE_INFO.json`，记录这一代原本的
    `.prev` 时间戳/文件数/字节数，日后靠它判断"哪一代"。
    """
    root = _archive_root(out)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _say(f"  [WARN] 归档目录创建失败（{type(exc).__name__}: {exc}）")
        return None
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = root / stamp
    n = 1
    while dest.exists():                      # 同一秒内多次轮换也不会撞名
        dest = root / f"{stamp}_{n}"
        n += 1
    size = _dir_bytes(prev)
    try:
        # rename 之后 prev 这个名字就不存在了——必须在移动前把 mtime 抓下来，
        # 否则写 _ARCHIVE_INFO.json 时会 FileNotFoundError，被下面 except 吞掉（T52 自测抓到）
        was_mtime = time.strftime("%Y-%m-%d %H:%M:%S",
                                  time.localtime(prev.stat().st_mtime))
    except OSError:
        was_mtime = "unknown"
    try:
        prev.rename(dest)                     # 同卷：元数据操作，不复制字节
    except OSError as exc:
        _say(f"  [WARN] 归档失败（{type(exc).__name__}: {exc}）；上一代仍在 {prev}")
        return None
    try:
        info = {
            "archived_at": dest.name,
            "source": prev.name,
            "was_prev_mtime": was_mtime,
            "files": sum(1 for f in dest.rglob("*") if f.is_file()),
            "bytes": size,
            "note": "解档：python tools/refresh_curated.py --restore-archive " + dest.name,
        }
        (dest / "_ARCHIVE_INFO.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    _say(f"[REPLACE] --keep-prev：上一代已归档 → {dest}"
         f"（{size / 1024**3:.2f} GiB，同卷 rename，未额外占盘）")
    _prune_archives(out, keep)
    return dest


def _prune_archives(out: Path, keep: int) -> None:
    """归档代数控到 keep 代，超出按**最旧**清理。keep<=0 表示不限。"""
    if keep <= 0:
        return
    archives = _list_archives(out)
    if len(archives) <= keep:
        return
    for old in archives[: len(archives) - keep]:
        try:
            size = _dir_bytes(old)
            shutil.rmtree(old)
            _say(f"[REPLACE] --keep-prev：归档超过 {keep} 代，清理最旧 {old.name}"
                 f"（{size / 1024**3:.2f} GiB）")
        except OSError as exc:
            _say(f"  [WARN] 清理旧归档 {old.name} 失败（{type(exc).__name__}: {exc}）")


def _restore_archive(out: Path, name: str, force: bool) -> int:
    """把某个归档目录解回为 `<out>.prev`（一条命令回滚到指定代）。"""
    root = _archive_root(out)
    src = root / name
    if not src.is_dir():
        _say(f"错误：找不到归档 {src}")
        _say(f"      现有归档：{[p.name for p in _list_archives(out)] or '（无）'}")
        return 2
    prev = out.with_name(out.name + PREV_SUFFIX)
    if prev.exists():
        if not force:
            _say(f"错误：{prev.name} 已存在。先移走它，或加 --force（会先把当前 .prev 归档）")
            return 2
        if _archive_prev(prev, out, _archive_keep()) is None:
            return 2
    try:
        src.rename(prev)
    except OSError as exc:
        _say(f"错误：解档失败（{type(exc).__name__}: {exc}）")
        return 2
    _say(f"[解档] {src.name} → {prev}")
    _say(f"       回滚：停写后把 {prev.name} 改回 {out.name}")
    return 0


def _archive_keep() -> int:
    raw = os.environ.get(ARCHIVE_KEEP_ENV)
    if raw and raw.strip():
        try:
            return int(raw.strip())
        except ValueError:
            pass
    return ARCHIVE_KEEP_DEFAULT


def _retire_old(out: Path, old: Path, keep_prev: bool, archive_keep: int | None = None) -> None:
    """切换成功后处置旧层（两阶段中间态 `<out>.old`）。

    --keep-prev（EXEC-R17）：旧层不删，rename 为 `<out>.prev` 保留一代（回滚把手）。
    已有 `.prev` 时**不再直接删**（2026-11-20 T52 改）：先整目录归档到
    `<out>.parent/_archive_prev/<stamp>/`，再 rename。在线仍只有 1 代（EXEC-R17 语义不变），
    回滚深度由「1 代」变成「1 代在线 + N 代离线」。清理/改名失败只 WARN——
    新层已生效，旧层仍以 `.old` 名义留在盘上，人工可改名，不假装成功。
    默认行为（向后兼容）：永久删除旧层，与 2026-10-22 版一致。
    """
    if not keep_prev:
        try:
            shutil.rmtree(old)
            _say(f"[REPLACE] 已删除旧层 {old}")
        except OSError as exc:
            _say(f"  [WARN] 旧层已切走但删除失败（{type(exc).__name__}: {exc}）：{old}"
                 f"（不影响新层使用，但下次替换前需人工清掉它）")
        return
    prev = out.with_name(out.name + PREV_SUFFIX)
    if prev.exists():
        keep = _archive_keep() if archive_keep is None else archive_keep
        if _archive_prev(prev, out, keep) is None:
            _say(f"  [WARN] 上一代 {prev} 归档失败；本次旧层保留为 {old.name}"
                 f"（新层已生效，可人工改名）")
            return
    try:
        old.rename(prev)
        _say(f"[REPLACE] --keep-prev：旧层已保留为 {prev}")
        _say(f"          回滚：停写后把 {prev.name} 改回 {out.name}"
             f"（`Move-Item`/`ren` 均可）")
    except OSError as exc:
        _say(f"  [WARN] 旧层改名 {prev.name} 失败（{type(exc).__name__}: {exc}）；"
             f"旧层仍在 {old}（新层已生效，可人工改名）")


def swap_out(out: Path, tmp: Path, keep_prev: bool = False) -> int:
    """两阶段切换整理层：out → out.old，tmp → out；成功后删 out.old 或保留为 out.prev。

    返回 0 成功 / 1 失败（失败时保证 out 仍是替换前的旧层，除非回滚本身也失败）。
    Windows 上目录 rename 会因「目录内有文件被占用」抛 PermissionError，所以
    「rmtree 旧层 + rename 新层」的老写法一旦失手就是旧层已毁、新层未就位（审查 F3）。
    keep_prev=True（EXEC-R17）时旧层 rename 为 `<out>.prev` 保留一代，供回滚。
    """
    old = out.with_name(out.name + ".old")
    if not tmp.is_dir():
        _say(f"错误：临时目录不存在，拒绝替换：{tmp}")
        return 1
    if old.exists():
        # 上次切换的残骸：不敢自动删（可能是唯一的一份），要人工确认后再跑
        _say(f"错误：残留目录 {old} 已存在，请先人工确认并清掉它，本次不替换")
        return 1

    moved_old = False
    if out.exists():
        try:
            out.rename(old)
        except OSError as exc:
            _say(f"错误：旧层改名为 {old.name} 失败（{type(exc).__name__}: {exc}）")
            _say(f"      整理层原样未动：{out}")
            return 1
        moved_old = True

    try:
        tmp.rename(out)
    except OSError as exc:
        _say(f"错误：新层就位失败（{type(exc).__name__}: {exc}），开始回滚")
        if moved_old:
            try:
                old.rename(out)
                _say(f"  已回滚：{out} 仍是替换前的旧层")
            except OSError as exc2:
                _say(f"  [FAIL] 回滚也失败（{type(exc2).__name__}: {exc2}）！"
                     f"旧层在 {old}，新层在 {tmp}，请人工改名恢复")
                return 1
        return 1

    if moved_old:
        _retire_old(out, old, keep_prev)
    return 0


def do_replace(out: Path, tmp: Path, keep_prev: bool, started: float,
               new_tables: int, new_rows: int, log_on: bool) -> int:
    """打印替换信息 + 两阶段切换 + 落日志（普通 --replace 与 --from-tmp 共用）。"""
    _say()
    _say(f"[REPLACE] 两阶段切换整理层：{out}")
    if out.exists():
        old_files = sum(1 for _ in out.glob("*"))
        old_size = sum(f.stat().st_size for f in out.glob("*") if f.is_file())
        disposition = (f"切换成功后旧层改名为 {out.name}{PREV_SUFFIX} 保留一代"
                       f"（--keep-prev；更早的一代归档到 {ARCHIVE_DIRNAME}/，"
                       f"保留 {_archive_keep()} 代）" if keep_prev
                       else "切换成功后**永久删除**")
        _say(f"          现有 {old_files} 个条目 / {old_size / 1024**3:.2f} GiB"
             f"（{disposition}）")
    _say(f"          新层 {new_tables} 张表：{tmp}")
    rc = swap_out(out, tmp, keep_prev=keep_prev)
    if rc != 0:
        _say("  [FAIL] 替换未完成，旧整理层保持不变")
        _log(f"refresh_curated REPLACE failed {time.strftime('%Y-%m-%dT%H:%M:%S')} "
             f"(exit={rc})", log_on)
        return 1
    _say(f"[REPLACE] 完成：{out}")
    _say(f"耗时 {time.time() - started:.1f}s")
    _log(f"refresh_curated REPLACE ok {time.strftime('%Y-%m-%dT%H:%M:%S')} "
         f"({new_rows} rows{', keep_prev' if keep_prev else ''})", log_on)
    return 0


def _replace_from_tmp(args, out: Path, tmp: Path, log_on: bool) -> int:
    """`--from-tmp`：不重新合并，直接切换已通过 STAGE 校验的 `<out>.tmp`。

    weekly runner 先跑 STAGE（含源侧 footer 校验），确认 校验1/2 + 2/2 全 OK
    后再调本路径；若走普通 `--replace`，脚本会重新合并一遍（22~52 分钟）。
    这里仍做三件事：产物 footer 复查（可读性/表数>0）→ 缩水护栏 → 两阶段切换。
    """
    _say("=== 切换整理层（--from-tmp：复用已校验的临时层，不重新合并）===")
    _say(f"目标（整理层）: {out}")
    _say(f"临时目录     : {tmp}")
    _say(f"模式         : REPLACE{'+KEEP-PREV' if args.keep_prev else ''}（FROM-TMP）")
    _say("说明：from-tmp 不读原始层、不写 tmp，故跳过 kg_sync 活跃守卫"
         "（STAGE 收尾会写 kg_sync 日志，套守卫会误挡自己的下一步）")
    _say()
    if not tmp.is_dir():
        _say(f"错误：临时目录不存在（先跑一次 STAGE）：{tmp}")
        return 2
    started = time.time()
    new_rows, new_tables, new_failed = count_product_rows(tmp)
    _say(f"临时层：{new_tables} 张表 / {new_rows:,} 行")
    if new_failed:
        _say(f"  [FAIL] 临时层有 {len(new_failed)} 个文件 footer 读不出"
             f"（{', '.join(new_failed[:5])}）——拒绝切换")
        return 1
    if new_tables <= 0:
        _say("  [FAIL] 临时层没有 parquet 表——拒绝切换")
        return 1
    problems = check_shrink(out, new_rows, new_tables,
                            getattr(args, "allow_shrink", ""))
    if problems:
        _say("  [FAIL] 护栏：新层相对旧层缩水 —— " + "；".join(problems))
        _say(f"         不替换，临时目录保留：{tmp}")
        _log("refresh_curated REPLACE blocked from-tmp (shrink guard) "
             + time.strftime("%Y-%m-%dT%H:%M:%S"), log_on)
        return 1
    return do_replace(out, tmp, args.keep_prev, started, new_tables,
                      new_rows, log_on)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重建 tushare 整理层（raw → curated）")
    parser.add_argument("--src", default=str(DEFAULT_SRC))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--dirs", nargs="+", default=None, help="只重建这些子目录")
    parser.add_argument("--dry-run", action="store_true", help="只出计划，不写盘")
    parser.add_argument("--replace", action="store_true",
                        help="校验通过后替换正式目录（默认切换成功后永久删除旧整理层；"
                             "加 --keep-prev 则保留一代）")
    parser.add_argument("--keep-prev", action="store_true",
                        help="与 --replace 同用：旧 live 层改名为 <out>.prev 保留一代"
                             "（回滚把手；磁盘需多留一代空间）；不带时行为与旧版一致"
                             "（永久删除）。2026-11-20 T52 起：被轮换掉的那一代不再删除，"
                             "而是整目录归档到 <out>.parent/_archive_prev/")
    parser.add_argument("--archive-keep", type=int, default=None,
                        help=f"离线归档保留代数（默认 {ARCHIVE_KEEP_DEFAULT}，0=不限；"
                             f"也可用环境变量 {ARCHIVE_KEEP_ENV}）")
    parser.add_argument("--list-archives", action="store_true",
                        help="列出 _archive_prev/ 下的离线归档（不改任何数据）")
    parser.add_argument("--restore-archive", default=None, metavar="NAME",
                        help="把某个离线归档解回为 <out>.prev（一条命令回滚到指定代）")
    parser.add_argument("--from-tmp", action="store_true",
                        help="不重新合并：直接切换已存在的 <out>.tmp（供 weekly runner "
                             "在 STAGE 校验全 OK 后调用；必须与 --replace 同用，"
                             "与 --dirs/--dry-run 互斥）")
    parser.add_argument("--no-log", action="store_true", help="不写 kg_sync_task.log")
    parser.add_argument("--allow-shrink", default="", metavar="REASON",
                        help="显式放行「行数缩水但表数不减」（如去重/清理后的整理层）；"
                             "原因会写进输出。表数减少永远不放行。默认拒绝，行为不变。")
    parser.add_argument("--skip-verify", action="store_true",
                        help="跳过逐文件 footer 复核（不推荐）")
    parser.add_argument("--guard-minutes", type=float, default=10.0,
                        help="kg_sync 日志在这么多分钟内有写入就拒绝开工（默认 10；0 关闭）")
    parser.add_argument("--force", action="store_true",
                        help="无视 kg_sync 活跃守卫（--guard-minutes 0 的显式替代）")
    args = parser.parse_args(argv)

    # ---- EXEC-R17（2026-10-25 用户批准）组合约束：在运行期拒绝歧义组合。
    if args.keep_prev and not args.replace:
        parser.error("--keep-prev 只能与 --replace 同用（它决定替换后旧层怎么处置）")
    if args.from_tmp and not args.replace:
        parser.error("--from-tmp 只能与 --replace 同用（它只负责切换，不负责生成）")
    if args.from_tmp and args.dirs:
        parser.error("--from-tmp 与 --dirs 互斥：子集产物不能做整层切换")
    if args.from_tmp and args.dry_run:
        parser.error("--from-tmp 与 --dry-run 互斥：切换动作没有预览模式"
                     "（要预览 STAGE 请用普通 --dry-run）")

    src = Path(args.src)
    out = Path(args.out)
    tmp = out.with_name(out.name + ".tmp")
    prev = out.with_name(out.name + PREV_SUFFIX)
    log_on = not args.no_log

    # ---- T52（2026-11-20）：离线归档的两条只读/还原命令，早于任何守卫与写盘。
    if args.archive_keep is not None:
        # 统一入口：下游 _archive_keep() 只读环境变量，避免把参数穿透到 swap_out/_retire_old
        os.environ[ARCHIVE_KEEP_ENV] = str(args.archive_keep)

    if args.list_archives:
        archives = _list_archives(out)
        _say(f"离线归档目录：{_archive_root(out)}")
        if not archives:
            _say("  （无归档）")
        for p_ in archives:
            info_p = p_ / "_ARCHIVE_INFO.json"
            extra = ""
            if info_p.is_file():
                try:
                    info = json.loads(info_p.read_text(encoding="utf-8"))
                    extra = (f"  原 .prev mtime={info.get('was_prev_mtime')}"
                             f"  文件={info.get('files')}")
                except (OSError, ValueError):
                    pass
            _say(f"  {p_.name}  {_dir_bytes(p_) / 1024**3:.2f} GiB{extra}")
        _say(f"保留代数上限：{_archive_keep()}（0=不限；--archive-keep 或 {ARCHIVE_KEEP_ENV}）")
        _say(f"解档：python tools/refresh_curated.py --restore-archive <名字> --out {out}")
        return 0

    if args.restore_archive:
        return _restore_archive(out, args.restore_archive, args.force)

    # ---- 硬约束 1（审查 F2）：--dirs 是「子集重建」，--replace 是「整层替换」。
    # 两者合用会把「只有这几张表」的产物顶替整层，其余表被永久删除（51 张 → 1 张），
    # 而校验还照样打印 OK。它们不是同义/互斥的 argparse 选项对，只能运行期拒绝。
    if args.dirs and args.replace:
        parser.error("--dirs 与 --replace 不能同时使用：--dirs 只重建子集（%s），"
                     "--replace 会把整层替换成这个子集、其余表被永久删除。"
                     "整层重建请去掉 --dirs；只想先看子集产物请去掉 --replace。"
                     % " ".join(args.dirs))

    if not src.is_dir():
        _say(f"错误：源目录不存在 {src}")
        return 2

    # ---- 开工守卫（每周 routine 的关键闸门）：kg_sync 正在写原始层时重建，
    # 会读到写了一半的数据集（写一半的 parquet 读不出 footer → F5 会拦，但那时
    # 已经浪费 52 分钟）。所以用「kg_sync 日志最近有写入」作为活跃信号。
    # EXEC-R17：--from-tmp 只切换已存在的 <out>.tmp（不读原始层、不写 tmp），
    # 且 STAGE 收尾自己会写一条 "STAGE ok" 到 kg_sync 日志——若对 from-tmp 也套
    # 这个 60 分钟守卫，weekly runner 在 STAGE 后立刻 replace 必被自己误挡，故豁免。
    if (args.guard_minutes > 0 and not args.force and not args.from_tmp
            and KG_LOG.is_file()):
        # 2026-11-26 修：判据从 mtime 改为「kg_sync 自己的 START/OK 标记」。
        # 理由见 _kg_sync_active() 的 docstring（11-22 被 registry_align 的日志写入误拒）。
        state, detail = _kg_sync_active(KG_LOG)
        if state is True:
            _say(f"拒绝开工：kg_sync 似乎仍在写原始层（{detail}）。")
            _say("  等同步结束后重跑；确认无风险可加 --force（或 --guard-minutes 0）。")
            return 2
        if state is None:
            # 日志里没有任何 START/OK 标记（首次运行 / 日志被轮转）→ 保守回退 mtime
            try:
                idle = (time.time() - KG_LOG.stat().st_mtime) / 60.0
            except OSError:
                idle = None
            if idle is not None and idle < args.guard_minutes:
                _say(f"拒绝开工：{detail}；且 {KG_LOG} 在 {idle:.1f} 分钟前还有写入"
                     f"（阈值 {args.guard_minutes:g} 分钟）。")
                _say("  等同步结束后重跑；确认无风险可加 --force（或 --guard-minutes 0）。")
                return 2
        else:
            _say(f"守卫通过：kg_sync 已结束（{detail}）")


    # ---- 硬约束 2（审查 F4）：out / tmp 与 src 的三种重叠关系逐一显式拒绝。
    # 没这条时 `--out ...\quant_backtest\data` 能通过全部校验，替换时 rmtree 会把
    # 整个数据根（raw / staging / catalog）连根删掉。
    _paths = [(f"--out {out}", out), (f"临时目录 {tmp}", tmp)]
    if args.keep_prev:
        # EXEC-R17：保留位与 out 同目录，同样做 containment 校验（防御性，正常必然通过）
        _paths.append((f"--keep-prev 保留位 {prev}", prev))
    for _label, _path in _paths:
        _err = containment_error(_label, _path, src)
        if _err:
            _say(f"错误：{_err}")
            _say("      拒绝执行（exit 2）：未写入、未删除任何文件")
            return 2

    if not MERGE_TOOL.is_file():
        _say(f"错误：找不到合并工具 {MERGE_TOOL}")
        return 2

    # ---- EXEC-R17（2026-10-25 用户批准）：STAGE 已校验通过后的「只切换」路径。
    # 不重新合并、不读原始层；切换前仍做产物 footer 复查 + 缩水护栏。
    if args.from_tmp:
        return _replace_from_tmp(args, out, tmp, log_on)

    _say("=== 重建整理层 tushare_curated ===")
    _say(f"源（原始层）: {src}")
    _say(f"目标（整理层）: {out}")
    _say(f"临时目录     : {tmp}")
    _mode = ("DRY-RUN" if args.dry_run else
             ("REPLACE+KEEP-PREV" if args.replace and args.keep_prev else
              ("REPLACE" if args.replace else "STAGE-ONLY")))
    _say(f"模式         : {_mode}")
    _say()

    started = time.time()
    code, payload, merge_stderr = run_merge(
        src, tmp if not args.dry_run else out, args.dirs, args.dry_run)
    if payload is None:
        _say(f"错误：合并工具输出无法解析（exit={code}）")
        _dump_stderr(merge_stderr)
        return 2
    totals = payload.get("totals") or {}
    # 注意：dry-run 时 status 是 "planned"，真跑是 "merged"，缺行的产物是 "partial"。
    # 三种都要算，否则 --dirs 子集真跑会把期望表数算成 0（2026-10-22 自测抓到过），
    # 而 partial 的目录明明写了盘、却会被算成「0 个目录 / 0 张表」，把失败信息也说错。
    planned_dirs = [d for d in payload.get("dirs", [])
                    if d.get("status") in ("planned", "merged", "partial")]
    tables = sum(int(d.get("tables") or 1) for d in planned_dirs)

    _say(f"计划：{len(planned_dirs)} 个目录 / {tables} 张表 / "
         f"{totals.get('files_in', 0):,} 文件 / {totals.get('rows_out', 0):,} 行")
    if args.dry_run:
        if code != 0:
            _say(f"[WARN] 合并工具退出码 {code}（源里有坏文件或目录被跳过）——"
                 f"本次只是预览不写盘，但照这个源真跑一定失败")
            _dump_stderr(merge_stderr)
        _say(f"耗时 {time.time() - started:.1f}s（未写盘）")
        return 0

    if code != 0:
        # 2026-11-20 T53（老田 07:15 批准，T49 工单 B+D 合并方案）：**按退出码分流**，
        # 不再靠计数兜底。merge_parquet.py 现在把「有目录被跳过」拆成两类退出码：
        #   rc=4 = 只有 ST_EMPTY（目录里 0 个 parquet）→ **合法**，降 WARN 继续走校验；
        #   rc=1 = ST_CONFLICT（一目录两表/两套 schema）/ ST_EXISTS（输出已存在）/
        #          真有失败（dirs_failed、dirs_partial、files_failed）→ **立即不替换**。
        # 为什么必须改：T44 那版是「硬失败计数为 0 就一律放行」，把 ST_CONFLICT 也一起
        # 降级成 WARN 了 —— 而冲突意味着**少一张表**。护栏（check_shrink）只比「新层 ≥ 旧层」，
        # 当旧层本身就更小（旧层落后 / 首次上线 / 上一轮少表）时，少 1 张照样通过：
        # 62 张新层对 51 张旧层，缺一张也是 61 ≥ 51，看不出差别。
        # 结构性冲突必须在退出码层面就是硬的，不能依赖下游计数兜。
        quick = payload.get("dirs") or []
        hard_failed = (int(totals.get("dirs_failed") or 0)
                       + int(totals.get("dirs_partial") or 0)
                       + int(totals.get("files_failed") or 0))
        dirs_empty = int(totals.get("dirs_empty") or 0)
        dirs_conflict = int(totals.get("dirs_conflict") or 0)
        dirs_exists = int(totals.get("dirs_exists") or 0)
        if code == 4 and hard_failed == 0 and dirs_conflict == 0 and dirs_exists == 0:
            _say(f"[WARN] 合并工具 exit=4：{dirs_empty} 个目录里 0 个 parquet（合法跳过）"
                 f"——不是失败，继续走行数/表数校验")
        else:
            skipped_names = [f'{d.get("dir")}[{d.get("status")}]' for d in quick
                             if d.get("status") not in ("planned", "merged", "partial")]
            _say(f"错误：合并失败 exit={code}（硬失败 {hard_failed} 项 / "
                 f"结构冲突 {dirs_conflict} / 已存在 {dirs_exists}）；"
                 f"被跳过 {len(skipped_names)} 个目录"
                 f"{'：' + ', '.join(skipped_names[:8]) if skipped_names else ''}——不替换")
            if (code == 1 and hard_failed == 0 and dirs_conflict == 0
                    and dirs_exists == 0 and dirs_empty):
                _say("      注：这个组合说明 merge_parquet 还是 T53 之前的版本"
                     "（空目录也返回 1）；两侧必须同批升级，否则空目录会继续卡住周更")
            _dump_stderr(merge_stderr)
            return 1

    target_dirs = args.dirs or [d["dir"] for d in planned_dirs]
    merge_files_failed = int(totals.get("files_failed") or 0)
    prod_rows, prod_tables = None, None
    _say()
    _say("校验 1/2：产物行数 vs 源 footer 累加（逐文件，跳过 0 行）")
    if args.skip_verify:
        _say("  [skip] 按 --skip-verify 跳过（行数 / 表数 / 坏文件都不核对）")
    else:
        src_rows, skipped, failed = count_source_rows(src, target_dirs)
        prod_rows, prod_tables, prod_failed = count_product_rows(tmp)
        _say(f"  源   : {src_rows:,} 行（跳过 0 行文件 {skipped}，读失败 {len(failed)}）")
        _say(f"  产物 : {prod_rows:,} 行 / {prod_tables} 张表（读失败 {len(prod_failed)}）")
        # 坏文件必须硬失败：同一个坏文件在两侧同时被跳过时，比总数会「恰好相等」
        # 而判 OK（审查 F5）。所以「没有坏文件」本身就是校验条件之一。
        if failed:
            _say(f"  [FAIL] 源侧 {len(failed)} 个文件读不出 footer"
                 f"（{', '.join(failed[:5])}{' …' if len(failed) > 5 else ''}）——"
                 f"行数基准不可信，不替换")
            return 1
        if prod_failed:
            _say(f"  [FAIL] 产物侧 {len(prod_failed)} 个文件读不出 footer"
                 f"（{', '.join(prod_failed[:5])}）——产物不可信，不替换")
            return 1
        if merge_files_failed:
            _say(f"  [FAIL] 合并阶段有 {merge_files_failed} 个文件失败"
                 f"（totals.files_failed）——产物缺行，不替换")
            return 1
        if src_rows != prod_rows:
            _say(f"  [FAIL] 行数不符，差 {src_rows - prod_rows:,} 行——不替换，临时目录保留：{tmp}")
            return 1
        _say("  [OK] 行数完全一致，且两侧都没有读不出的文件")

    _say("校验 2/2：表数")
    if args.skip_verify:
        _say(f"  [skip] 按 --skip-verify 跳过（计划 {tables} 张表，未核对产物）")
    else:
        if prod_tables != tables:
            _say(f"  [FAIL] 表数不符：计划 {tables} / 实际 {prod_tables}——不替换")
            return 1
        _say(f"  [OK] {tables} 张表齐全")

    # ---- 护栏（EXEC-R17，2026-10-25 用户批准）：新层相对旧 live 层不得缩水。
    # 独立于 --skip-verify：用两侧 footer 直算，避免「重建出更少的层」顶替 live。
    if args.replace:
        if prod_tables is None:  # --skip-verify：产物计数按护栏需要补算
            prod_rows, prod_tables, _guard_failed = count_product_rows(tmp)
            if _guard_failed:
                _say(f"  [FAIL] 产物侧 {len(_guard_failed)} 个文件 footer 读不出"
                     f"（{', '.join(_guard_failed[:5])}）——不替换")
                return 1
        problems = check_shrink(out, prod_rows, prod_tables,
                            getattr(args, "allow_shrink", ""))
        if problems:
            _say("  [FAIL] 护栏：新层相对旧层缩水 —— " + "；".join(problems))
            _say(f"         不替换，临时目录保留：{tmp}")
            return 1

    if not args.replace:
        _say()
        _say(f"已写入 {tmp}（未替换正式目录）。加 --replace 才会切换。")
        _log(f"refresh_curated STAGE ok {time.strftime('%Y-%m-%dT%H:%M:%S')} "
             f"({totals.get('rows_out', 0)} rows)", log_on)
        return 0

    return do_replace(out, tmp, args.keep_prev, started, prod_tables, prod_rows,
                      log_on)


if __name__ == "__main__":
    sys.exit(main())
