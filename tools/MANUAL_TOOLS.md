# tools/ 手工维护类脚本登记（2026-11-21）

这里登记**不被任何计划任务/脚本自动调用**的工具，避免它们变成"没人知道存在"的孤儿。
接线状态分三种：`已接线`（有调用方）/ `手工`（只在需要时人工跑）/ `待接线`（该接但还没接）。

| 脚本 | 用途 | 典型用法 | 接线状态 |
|---|---|---|---|
| `regen_zhaoyun_seat_card.py` | 只重生成赵云一张 SEAT_CARD（跟随能力卡，默认 dry-run，写后回读校验） | `python -X utf8 tools/regen_zhaoyun_seat_card.py --apply` | **已接线**：`tools/start_refresh_capabilities.ps1` 第三步（每日 09:05 `HermesCapsRefresh`） |
| `refresh_index_stat.py` | 刷新 `.git/index` 里过期的 stat，清掉"`git status` 报 M、`git diff` 为空"的假 M；写前备份索引 | `python -X utf8 tools/refresh_index_stat.py`（dry-run）/ `--apply` | **手工**：EOL 大改、批量改写文件之后跑一次 |
| `eol_renormalize_worktree.py` | 把"仅 EOL 不同"的文件按 blob 字节重写（LF），为 `core.autocrlf=false` 收口；遵守 `.gitattributes` 的 `eol=crlf` 例外 | `python -X utf8 tools/eol_renormalize_worktree.py`（dry-run）/ `--apply` | **手工**：切换 autocrlf 前后的收口 |

## 相关约束

- 两个 EOL/索引工具都**不改提交历史、不碰未跟踪文件**；真内容差异一律跳过，只处理"去掉 CR 后与 blob 逐字节相等"的文件。
- `refresh_index_stat.py --apply` 会写 `.git/index.bak-statclean-<ts>`；回滚 = 把备份拷回 `.git/index`。
- 能力卡注入器 `seat_capability_inject.py` 默认**拒绝覆盖**已存在的 `CAPABILITIES.json`；补齐用 `--merge`，整体重写用 `--force`（若会丢 `domains/tier` 等字段，必须再加 `--accept-field-loss`）。
- `build_agent_ide_bundle.py` **没有 argparse**：传任何参数都会被忽略并直接执行、重写 `portal/agent_ide_bundle.json`。需要"只生成不落盘"时不要直接跑它。
