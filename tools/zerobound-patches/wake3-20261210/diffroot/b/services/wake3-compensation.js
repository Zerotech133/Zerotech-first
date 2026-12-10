// CMP-996 (REC-20261210-151600-wake3) sandbox helpers.
//
// This module is the single tested source of truth for three mechanism changes.
// The production callers (modules/run-dispatch/adapters/postgres.js,
// routes/issues.js, services/issue-thread-interactions.js and
// services/issue-thread-interaction-resolution.js) delegate their decision
// logic here, so the unit tests exercise the same code the server runs rather
// than a mirror of it.
//
// Everything below is pure and dependency-free so it can be run in an isolated
// sandbox (node --test) without the production dist or a live database.

export const COMPENSATION_WAKE_IDEMPOTENCY_PREFIX = "assignee-compensation:";
export const COMPENSATION_WAKE_REASON = "issue_assignee_changed_compensation";
export const SIGNOFF_RESOLVER_POLICY = "addressee";
export const SIGNOFF_RESOLVER_POLICY_SOURCE = "signoff_guard";

// Restriction ordering used when a company cap has to be folded into a policy.
// `addressee` is intentionally ranked ABOVE `not_creator`: a cap of
// `not_creator` must never *widen* an addressee-restricted sign-off (which would
// let any non-creator resolve it). A `human_only` cap still tightens `addressee`.
// The `not_creator` floor for addressee cards is enforced separately by
// `evaluateResolutionAudience` so the intersection still holds.
export const RESOLVER_POLICY_RESTRICTION_RANK = {
    anyone: 0,
    not_creator: 1,
    addressee: 2,
    human_only: 3,
};

// ---------------------------------------------------------------------------
// (1) Compensation wake after an issue_assignee_changed cancellation.
// ---------------------------------------------------------------------------

export function shouldCompensateAssigneeChange(decision) {
    if (!decision || decision.errorCode !== "issue_assignee_changed")
        return false;
    const current = decision.details?.currentAssigneeAgentId;
    return typeof current === "string" && current.trim().length > 0;
}

export function buildCompensationWakeupRow({ run, decision }) {
    const details = decision?.details ?? {};
    const currentAssigneeAgentId = details.currentAssigneeAgentId;
    if (typeof currentAssigneeAgentId !== "string" || !currentAssigneeAgentId.trim())
        throw new Error("assignee_compensation_requires_current_assignee");
    const previousAssigneeAgentId = details.previousAssigneeAgentId ?? run.agentId ?? null;
    const issueId = details.issueId ?? run.issueId ?? null;
    const context = run.contextSnapshot && typeof run.contextSnapshot === "object" ? run.contextSnapshot : {};
    return {
        companyId: run.companyId,
        agentId: currentAssigneeAgentId,
        source: "automation",
        triggerDetail: "system",
        reason: COMPENSATION_WAKE_REASON,
        status: "queued",
        runId: run.id,
        // Deterministic per cancelled run: a replay of the same cancellation can
        // never enqueue a second compensation wake for the new owner. A partial
        // unique index on (company_id, idempotency_key) for this prefix is the
        // durable database fence; `onConflictDoNothing` in the caller makes the
        // insert safe once that index exists.
        idempotencyKey: `${COMPENSATION_WAKE_IDEMPOTENCY_PREFIX}${run.id}`,
        requestedByActorType: "system",
        requestedByActorId: "run-dispatch.assignee-compensation",
        payload: {
            issueId,
            mutation: "assignee_changed",
            compensationWake: true,
            compensationWakeReason: "issue_assignee_changed",
            compensationWakeForRunId: run.id,
            previousAssigneeAgentId,
            currentAssigneeAgentId,
            interactionId: context.interactionId ?? null,
            sourceRunId: run.id,
        },
    };
}

// Idempotent: the caller must hold the issue+run lock (cancelStaleRunInTx does;
// a concurrent cancellation loses the `status = expectedStatus` update and
// returns `lost_race` before reaching here). A select-then-insert under that
// lock is safe; the deterministic idempotencyKey plus the caller's
// `onConflictDoNothing` are the durable dedupe tokens.
export async function compensateAssigneeChangedWake(tx, deps, { run, decision, now }) {
    if (!shouldCompensateAssigneeChange(decision))
        return { inserted: false, reason: "not_applicable" };
    const row = buildCompensationWakeupRow({ run, decision });
    const existing = await deps.findExistingCompensationWake(tx, row);
    if (existing)
        return { inserted: false, reason: "duplicate", wakeupId: existing.id ?? null };
    const inserted = await deps.insertWakeup(tx, row);
    if (!inserted)
        // A concurrent insert won the unique fence between our select and insert.
        return { inserted: false, reason: "duplicate_conflict" };
    await deps.appendEvent(tx, { run, decision, row, inserted, now });
    await deps.notify(tx, row);
    return { inserted: true, wakeupId: inserted.id ?? null, idempotencyKey: row.idempotencyKey };
}

// ---------------------------------------------------------------------------
// (2) Wake target: the interaction addressee wins over the issue assignee, and
// an addressee-only wake is still valid when the issue has no agent assignee.
// ---------------------------------------------------------------------------

function nonEmpty(value) {
    return typeof value === "string" && value.trim().length > 0 ? value : null;
}

export function resolveWakeTargetAgentId({ interaction, issue }) {
    return nonEmpty(interaction?.addresseeAgentId) ?? nonEmpty(issue?.assigneeAgentId);
}

export function buildWakeTargetAnnotations({ interaction, issue }) {
    const addresseeAgentId = nonEmpty(interaction?.addresseeAgentId);
    const assigneeAgentId = nonEmpty(issue?.assigneeAgentId);
    return {
        wakeTargetAgentId: resolveWakeTargetAgentId({ interaction, issue }),
        addresseeAgentId,
        assigneeAgentId,
        addresseeIsAssignee: addresseeAgentId !== null && addresseeAgentId === assigneeAgentId,
        addresseeDiffersFromAssignee: addresseeAgentId !== null && addresseeAgentId !== assigneeAgentId,
        assigneeMissingButAddresseePresent: addresseeAgentId !== null && assigneeAgentId === null,
    };
}

// Route gate for queueResolvedInteractionContinuationWakeup. A wake must be sent
// whenever there is a resolvable target (addressee OR assignee). A missing issue
// assignee no longer suppresses an addressee-addressed continuation.
export function shouldQueueResolvedInteractionWake({ issue, interaction, isClosedIssueStatus }) {
    if (typeof isClosedIssueStatus === "function" && isClosedIssueStatus(issue?.status))
        return false;
    return resolveWakeTargetAgentId({ interaction, issue }) !== null;
}

// ---------------------------------------------------------------------------
// (3) Sign-off confirmation must not default to `anyone`.
// ---------------------------------------------------------------------------

export function detectSignoffCriteria({ kind, payload, addresseeAgentId, addresseeUserId }) {
    if (kind !== "request_confirmation")
        return false;
    // A card explicitly addressed to one agent/user is a targeted sign-off.
    if (nonEmpty(addresseeAgentId) || nonEmpty(addresseeUserId))
        return true;
    const p = payload && typeof payload === "object" && !Array.isArray(payload) ? payload : {};
    if (p.requiresSignoff === true || p.signoff === true)
        return true;
    if (p.resolveFromComment === true || p.requiresCommentAcknowledgement === true)
        return true;
    const target = p.target && typeof p.target === "object" ? p.target : null;
    if (target && (target.requiresSignoff === true || target.type === "issue_comment_signoff"))
        return true;
    return false;
}

function signoffAnyoneRejectedError() {
    const err = new Error("signoff_confirmation_resolver_policy_anyone_rejected");
    err.code = "signoff_confirmation_resolver_policy_anyone_rejected";
    return err;
}

export function deriveSignoffResolverPolicy({ requested, addresseeAgentId, addresseeUserId }) {
    const hasAddressee = Boolean(nonEmpty(addresseeAgentId) || nonEmpty(addresseeUserId));
    // An explicit `anyone` on a sign-off card is a governance hole: reject it
    // instead of silently widening the audience. An inherited default is
    // coerced below, so only a caller that *asks* for `anyone` is refused.
    if (requested === "anyone")
        throw signoffAnyoneRejectedError();
    return {
        effectiveResolverPolicy: hasAddressee ? SIGNOFF_RESOLVER_POLICY : "not_creator",
        effectiveResolverPolicySource: SIGNOFF_RESOLVER_POLICY_SOURCE,
    };
}

// Single source of truth for the effective resolver policy on interaction
// creation. Called by services/issue-thread-interactions.js resolveInteractionPolicy.
//
// `requested` is the raw caller value (undefined when inherited). An explicit
// `anyone` on a sign-off card is rejected deterministically, BEFORE the
// governed-action branch, so a sign-off card that also carries a toolAction /
// secretProposal cannot silently downgrade "reject anyone" into `human_only`.
export function resolveEffectiveResolverPolicy({
    kind,
    requested,
    requestedResolverPolicy,
    payload,
    addresseeAgentId,
    addresseeUserId,
    hasToolAction,
    hasSecretProposal,
    cap,
}) {
    const isSignoff = detectSignoffCriteria({ kind, payload, addresseeAgentId, addresseeUserId });
    if (isSignoff && requested === "anyone")
        throw signoffAnyoneRejectedError();
    let effectiveResolverPolicy = requestedResolverPolicy;
    let effectiveResolverPolicySource = "requested";
    if (hasToolAction || hasSecretProposal) {
        effectiveResolverPolicy = "human_only";
        effectiveResolverPolicySource = "governed_action";
    }
    else if (isSignoff) {
        const signoffPolicy = deriveSignoffResolverPolicy({ requested, addresseeAgentId, addresseeUserId });
        effectiveResolverPolicy = signoffPolicy.effectiveResolverPolicy;
        effectiveResolverPolicySource = signoffPolicy.effectiveResolverPolicySource;
    }
    if (effectiveResolverPolicySource !== "governed_action" && cap &&
        RESOLVER_POLICY_RESTRICTION_RANK[cap] > RESOLVER_POLICY_RESTRICTION_RANK[effectiveResolverPolicy]) {
        effectiveResolverPolicy = cap;
        effectiveResolverPolicySource = "company_cap";
    }
    return { effectiveResolverPolicy, effectiveResolverPolicySource };
}

// Audience enforcement for the new `addressee` policy value. Kept pure so the
// resolution path can reuse one predicate.
export function evaluateAddresseeOnlyAudience({ actor, interaction }) {
    if (!actor)
        return { allowed: false, code: "interaction_addressee_mismatch" };
    if (actor.type === "system")
        return { allowed: true, reason: "allow_system" };
    if (actor.type === "user") {
        const addressedUser = nonEmpty(interaction?.addresseeUserId);
        if (!addressedUser || addressedUser !== actor.userId) {
            return {
                allowed: false,
                code: "interaction_addressee_mismatch",
                message: "This sign-off interaction must be resolved by its addressed principal",
            };
        }
        return { allowed: true, reason: "allow_addressee" };
    }
    const addressedAgent = nonEmpty(interaction?.addresseeAgentId);
    if (!addressedAgent || addressedAgent !== actor.agentId) {
        return {
            allowed: false,
            code: "interaction_addressee_mismatch",
            message: "Only the addressed agent may resolve this sign-off interaction",
        };
    }
    return { allowed: true, reason: "allow_addressee" };
}

function reviewRestrictionExcludesActor(restriction, actor) {
    return restriction?.policy === "not_creator"
        && restriction.source === "issue_review"
        && (restriction.excludedActor === null
            || (restriction.excludedActor?.type === actor.type
                && restriction.excludedActor.id === actor.id));
}

function reviewPolicyDeniedDecision(effectiveResolverPolicy, requesterKnown) {
    return {
        allowed: false,
        effectiveResolverPolicy,
        status: 403,
        code: "review_policy_denied",
        message: requesterKnown
            ? "Review policy `not_creator` requires someone other than the writer who moved the issue into `in_review` to approve or reject it."
            : "Review policy `not_creator` requires a different writer, but the review requester could not be determined.",
        details: {
            policy: "not_creator",
            allowedActor: "writer_other_than_review_requester",
        },
    };
}

// Single source of truth for resolver audience. Called by
// services/issue-thread-interaction-resolution.js
// evaluateIssueThreadInteractionResolverAudience.
//
// Unlike the first revision, an `addressee` card does NOT early-return on a
// successful addressee match: the `human_only`, `not_creator` (creator floor),
// and review-restriction constraints are still enforced on top, so
// `addressee` + company cap `not_creator` truly intersect (a creator who is also
// the addressee cannot self-sign) and `addressee` + `human_only` forces a human.
export function evaluateResolutionAudience(input) {
    const persistedPolicy = input.persistedPolicy;
    const additionalRestriction = typeof input.additionalRestriction === "string"
        ? { policy: input.additionalRestriction }
        : input.additionalRestriction;
    const interaction = input.interaction ?? {};
    // human_only and not_creator are independent constraints, not a linear
    // severity scale: their intersection means "a human other than the creator".
    // `addressee` implies the not_creator floor (a sign-off is never a self-sign)
    // in addition to the addressee-only audience.
    const humanOnly = Boolean(input.governedAction)
        || persistedPolicy === "human_only"
        || additionalRestriction?.policy === "human_only";
    const creatorExcluded = persistedPolicy === "not_creator"
        || persistedPolicy === "addressee"
        || additionalRestriction?.policy === "not_creator";
    const addresseeOnly = persistedPolicy === "addressee";
    const effectiveResolverPolicy = addresseeOnly
        ? "addressee"
        : humanOnly
            ? "human_only"
            : creatorExcluded
                ? "not_creator"
                : "anyone";
    if (addresseeOnly) {
        const decision = evaluateAddresseeOnlyAudience({ actor: input.actor, interaction });
        if (!decision.allowed) {
            return {
                allowed: false,
                effectiveResolverPolicy,
                status: 403,
                code: decision.code,
                message: decision.message ?? "Only the addressed principal may resolve this sign-off interaction",
            };
        }
    }
    if (input.actor?.type === "system") {
        return { allowed: true, effectiveResolverPolicy, reason: "allow_system" };
    }
    if (input.actor?.type === "user") {
        if (interaction.addresseeUserId
            && interaction.addresseeUserId !== input.actor.userId) {
            return {
                allowed: false,
                effectiveResolverPolicy,
                status: 403,
                code: "interaction_addressee_mismatch",
                message: "Only the addressed user may resolve this issue-thread interaction",
            };
        }
        if (creatorExcluded && interaction.createdByUserId === input.actor.userId) {
            return {
                allowed: false,
                effectiveResolverPolicy,
                status: 403,
                code: "interaction_creator_excluded",
                message: "This issue-thread interaction requires a resolver other than its creator",
            };
        }
        if (reviewRestrictionExcludesActor(additionalRestriction, { type: "user", id: input.actor.userId })) {
            return reviewPolicyDeniedDecision(effectiveResolverPolicy, additionalRestriction?.excludedActor !== null);
        }
        return {
            allowed: true,
            effectiveResolverPolicy,
            reason: interaction.addresseeUserId
                ? "allow_addressee"
                : interaction.addresseeAgentId
                    ? "allow_human_override"
                    : "allow_human",
        };
    }
    if (!input.actor?.agentId || !input.actor?.runId?.trim()) {
        return {
            allowed: false,
            effectiveResolverPolicy,
            status: 422,
            code: "interaction_run_attribution_required",
            message: "A valid authenticated agent run is required to resolve this issue-thread interaction",
        };
    }
    if (input.governedAction) {
        return {
            allowed: false,
            effectiveResolverPolicy,
            status: 403,
            code: "interaction_governed_action_denied",
            message: "This interaction is bound to a governed action that requires independent authorization",
        };
    }
    // Enforce human_only on the flag (not the effective label): an addressee
    // card that also carries a human_only cap/restriction must still reject an
    // agent, even though its public label stays `addressee`.
    if (humanOnly) {
        return {
            allowed: false,
            effectiveResolverPolicy,
            status: 403,
            code: "interaction_human_only",
            message: "This issue-thread interaction is human-only",
        };
    }
    if (interaction.addresseeUserId) {
        return {
            allowed: false,
            effectiveResolverPolicy,
            status: 403,
            code: "interaction_addressee_mismatch",
            message: "This issue-thread interaction is addressed to a specific user",
        };
    }
    if (interaction.addresseeAgentId && interaction.addresseeAgentId !== input.actor.agentId) {
        return {
            allowed: false,
            effectiveResolverPolicy,
            status: 403,
            code: "interaction_addressee_mismatch",
            message: "Only the addressed agent or an authorized human may resolve this issue-thread interaction",
        };
    }
    if (creatorExcluded
        && (interaction.createdByAgentId === input.actor.agentId
            || (Boolean(interaction.sourceRunId) && interaction.sourceRunId === input.actor.runId))) {
        return {
            allowed: false,
            effectiveResolverPolicy,
            status: 403,
            code: "interaction_creator_excluded",
            message: "This issue-thread interaction requires a resolver other than its creator or creating run",
        };
    }
    if (reviewRestrictionExcludesActor(additionalRestriction, { type: "agent", id: input.actor.agentId })) {
        return reviewPolicyDeniedDecision(effectiveResolverPolicy, additionalRestriction?.excludedActor !== null);
    }
    return {
        allowed: true,
        effectiveResolverPolicy,
        reason: interaction.addresseeAgentId ? "allow_addressee" : "allow_anyone",
    };
}
