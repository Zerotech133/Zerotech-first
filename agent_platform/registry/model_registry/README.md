# model_registry · 模型版本登记表

## 为什么有这个目录

`agent_platform/prompts/model_trainer.md`（DEV2 职责）写着：

> 职责：模型训练、评估、版本登记 `domain/model_registry`（**版本化保护律：只增不改，回退=登记新版本指向**）

这个目录之前不存在。现在它存在了。

## 事实来源

三条记录全部来自 2026-11-04 的训练回执，不是回忆：

| 记录 | 回执 |
|---|---|
| `sft-v2` | `deliverables/2026-11-04_百炼训练评测_回执.md` |
| `sft-v4d` | `deliverables/2026-11-04_SFTv4d评测回执.md` |
| `dpo-v3` | `deliverables/2026-11-04_DPO_v3训练回执.md` |

## 规则

1. **只增不改**：已经发布的记录不改字段，新结果追加一条新记录
2. **回退 = 登记新版本指向**：不在旧记录上改 `status`，而是新增一条 `supersedes` 指向
3. **指标必须带 n**：没有样本量的指标不算指标
4. **成本记录区间**：训练费用按账单为准，登记预估区间并标注

## 当前状态

| id | 任务 ID | 状态 | citation | grounded | 备注 |
|---|---|---|---:|---:|---|
| sft-v2 | ft-202611040546-c602 | superseded | 0.55 ❌ | 0.6184 ✅ | contexts 被丢弃的 bug 版本 |
| **sft-v4d** | ft-202611040909-f785 | **deployed** | **0.90** ✅ | 0.653 ✅ | 当前线上默认 |
| dpo-v3 | ft-202611041209-609c | training | — | — | 目标 citation ≥0.92 |

## 还在体系之外的

- **权重只在百炼云上**，本机无副本、无 sha256。登记表只记 model_code，不记权重哈希
- `tools/finetune/bailian_eval.py` 有 4 个版本散在 17 个 worktree（33,147 / 35,466 / 36,107 B），**评测真源未定** —— 在定下来之前，上面这些 citation 数字的"由哪个版本算出"无法回答
