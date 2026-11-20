# Hermes 本地补丁层

本目录存放**对 hermes 本体的最小补丁**，目的是：让这些改动从"脏工作区里的未提交修改"变成**受控、可复现、升级后可重放**的补丁。

## 为什么需要这一层

`hermes update` 会对 `~/.hermes/hermes-agent` 做 git 操作：

- **工作区有未提交改动** → 可能 pull 冲突，甚至卡住升级；
- **改动本身没有记录** → 升级覆盖后就没人知道原来改过什么、为什么改。

补丁层把这两件事都变成显式的：补丁留在我们自己的仓里（有 review、有 commit），应用是幂等的、可检查的。

## 清单

| 补丁 | 目标文件 | 作用 | 标记串（用于判"是否已应用"） |
|---|---|---|---|
| `hermes-feishu-drop-info.patch` | `plugins/platforms/feishu/adapter.py` | 把飞书入站准入拒绝的日志从 `DEBUG`（且不含 msg/chat）改成 **`INFO` + `reason/chat/msg/self_open/self_user/allow_bots/group_policy/mention`** | `DROP inbound event: reason=%s chat=%s msg=%s` |

## 用法

```powershell
# 只检查状态（不写盘，任何情况都可跑）
python -X utf8 tools\apply_hermes_patches.py --status

# 应用全部未应用的补丁（幂等：已应用的跳过）
python -X utf8 tools\apply_hermes_patches.py --apply

# 只处理某一个
python -X utf8 tools\apply_hermes_patches.py --apply --only hermes-feishu-drop-info.patch

# 回滚
python -X utf8 tools\apply_hermes_patches.py --revert --only hermes-feishu-drop-info.patch
```

## 升级后怎么重放

三种方式，按可靠性排序：

1. **升级流程里显式调用**（推荐）：`hermes update` 之后立刻跑
   `python -X utf8 tools\apply_hermes_patches.py --apply`，成功才继续；
2. **每小时巡检**：采集器（`tools/feishu_inbound_ledger.py`）的 `drop_line_missing` 自检会发现"补丁没了"，
   告警文案里带上 `--apply` 的修复命令；
3. **开机自检**：计划任务里加一步 `--status`，`drift`/`missing` 就告警。

## 状态语义

`--status` 每行给出四态之一：

| 状态 | 含义 | 处置 |
|---|---|---|
| `applied` | 目标文件已含标记串 | 无需动作 |
| `appliable` | 未应用，且 `git apply --check` 通过 | 可以 `--apply` |
| `drift` | 未应用，且上下文对不上（上游改了这段） | **不要强推**：上游可能已自带同等改动（先看 `git log -S "DROP inbound event"`），否则手工 rebase 补丁 |
| `missing-target` | 目标文件不存在（checkout 路径变了 / 未安装） | 检查 `--hermes-agent` 参数 |

## 边界

- **只改 `~/.hermes/hermes-agent`（运行中的 checkout）**；`%LOCALAPPDATA%\hermes\installs\...\workspace\...` 下的副本**不动**——本机不跑它们，改了只会让"哪份在跑"更难判断。
- 补丁只加日志，不改任何准入判定逻辑（不改 `_admit` 的返回值）。
- 补丁不含密钥、不含路径常量。
