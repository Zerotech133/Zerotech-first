import { normalizeIssueThreadInteractionResolverPolicy } from "@zerobound/shared";
import { evaluateResolutionAudience } from "./wake3-compensation.js";
import { HttpError } from "../errors.js";
export const ISSUE_THREAD_INTERACTION_RESOLUTION_DENIAL_CODES = [
    "interaction_not_found",
    "interaction_run_attribution_required",
    "interaction_scope_denied",
    "interaction_human_only",
    "interaction_creator_excluded",
    "interaction_addressee_mismatch",
    "interaction_stale_target",
    "interaction_superseded",
    "interaction_already_resolved",
    "interaction_issue_closed",
    "interaction_governed_action_denied",
    "review_policy_denied",
];
/**
 * Canonicalize one stored resolver-policy value.
 *
 * Before provenance existed, `board_or_agents` excluded both the creator agent
 * and the creating run, so a pre-migration row must stay `not_creator` rather
 * than widening to canonical `anyone`. Every reader of the stored columns —
 * hydration, the audience evaluator, and the attention feed — goes through here
 * so none of them can disagree about a legacy row.
 */
export function canonicalizeStoredResolverPolicy(policy, resolverPolicyProvenance) {
    if (resolverPolicyProvenance === "legacy_inherited_restriction" && policy === "board_or_agents") {
        return "not_creator";
    }
    return normalizeIssueThreadInteractionResolverPolicy(policy);
}
function canonicalStoredPolicy(input) {
    return canonicalizeStoredResolverPolicy(input.effectiveResolverPolicy, input.resolverPolicyProvenance);
}
/**
 * The single pure audience evaluator for issue-thread interaction resolution.
 * Resource access, run validation, containment, and current-target checks must
 * happen before this evaluator. Mutation routes must re-run it at use time.
 *
 * The decision logic lives in services/wake3-compensation.js
 * (`evaluateResolutionAudience`) so it is unit-tested directly and enforces an
 * `addressee` card in addition to (not instead of) the `human_only`,
 * `not_creator`, and review-restriction constraints.
 */
export function evaluateIssueThreadInteractionResolverAudience(input) {
    const persistedPolicy = canonicalStoredPolicy(input);
    return evaluateResolutionAudience({ ...input, persistedPolicy });
}
export function issueThreadInteractionResolutionError(status, code, message, details = {}) {
    return new HttpError(status, message, { code, ...details });
}
export function assertIssueThreadInteractionResolverAudience(input) {
    const decision = evaluateIssueThreadInteractionResolverAudience(input);
    if (!decision.allowed) {
        throw issueThreadInteractionResolutionError(decision.status, decision.code, decision.message, { effectiveResolverPolicy: decision.effectiveResolverPolicy, ...(decision.details ?? {}) });
    }
    return decision;
}
/**
 * Resolves agent-owned attention with the same audience rules used by mutation
 * routes. Run attribution is deliberately represented by the interaction's
 * source run for the creator and by an opaque non-source run for other agents;
 * the real run is still authenticated at mutation time.
 */
export function issueThreadInteractionAttentionAgentAllowed(input) {
    const attentionRunId = input.interaction.createdByAgentId === input.agentId
        ? input.interaction.sourceRunId ?? "attention-owner-creator-run"
        : "attention-owner-non-source-run";
    return evaluateIssueThreadInteractionResolverAudience({
        actor: { type: "agent", agentId: input.agentId, runId: attentionRunId },
        interaction: input.interaction,
        additionalRestriction: input.additionalRestriction,
        governedAction: input.governedAction,
    }).allowed;
}
//# sourceMappingURL=issue-thread-interaction-resolution.js.map
