// Builds a/ (pristine dist copies) and b/ (patched copies) so
// `git diff --no-index a b` yields an apply-ready unified diff.
import { mkdirSync, copyFileSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";

const DIST = "C:/Users/t/AppData/Local/Programs/ZeroBound/resources/app-runtime/server/dist";
const ROOT = "C:/Users/t/AppData/Roaming/ZeroBound/instances/default/isolated-workspaces/266d88d7-4401-4c39-a4bf-b78e5611487c/731eb66b-8bc8-4a91-b2ef-a8cc9a4d323c/sandbox/diffroot";

const FILES = [
  "modules/run-dispatch/adapters/postgres.js",
  "routes/issues.js",
  "services/issue-thread-interactions.js",
  "services/issue-thread-interaction-resolution.js",
];

function ensure(path) { mkdirSync(dirname(path), { recursive: true }); }

for (const rel of FILES) {
  for (const side of ["a", "b"]) {
    const dest = join(ROOT, side, rel);
    ensure(dest);
    copyFileSync(join(DIST, rel), dest);
  }
}

const MODULE_SRC = join(ROOT, "..", "src", "wake3-compensation.js");
const MODULE_DST = join(ROOT, "b", "services", "wake3-compensation.js");
ensure(MODULE_DST);
copyFileSync(MODULE_SRC, MODULE_DST);

// issue-thread-interaction-resolution.js is a small (238-line) file whose
// audience evaluator is fully replaced. Copy the reviewed final file verbatim
// instead of fragile multi-hundred-line string patches.
const RES_SRC = join(ROOT, "..", "src", "issue-thread-interaction-resolution.js");
const RES_DST = join(ROOT, "b", "services", "issue-thread-interaction-resolution.js");
ensure(RES_DST);
copyFileSync(RES_SRC, RES_DST);

function patch(rel, edits) {
  const file = join(ROOT, "b", rel);
  let text = readFileSync(file, "utf8");
  for (const [label, fromRaw, toRaw] of edits) {
    const candidates = [fromRaw, fromRaw.replace(/\n/g, "\r\n")];
    let from = candidates.find((c) => text.split(c).length - 1 === 1);
    if (!from) {
      const counts = candidates.map((c) => text.split(c).length - 1).join("/");
      throw new Error(`${rel} :: ${label} matched ${counts} times (expected 1)`);
    }
    const to = toRaw.replace(/\n/g, from.includes("\r\n") ? "\r\n" : "\n");
    text = text.replace(from, to);
  }
  writeFileSync(file, text);
  console.log(`patched ${rel}`);
}

// ---------------------------------------------------------------------------
// (1) postgres.js — compensate the new assignee after issue_assignee_changed.
// ---------------------------------------------------------------------------
patch("modules/run-dispatch/adapters/postgres.js", [
  ["import", `import { appendHeartbeatRunEvent } from "../../../services/heartbeat-run-events.js";`,
    `import { appendHeartbeatRunEvent } from "../../../services/heartbeat-run-events.js";
import { compensateAssigneeChangedWake } from "../../../services/wake3-compensation.js";`],
  ["compensation call", `        await appendHeartbeatRunEvent(tx, {
            companyId: row.companyId,
            runId: row.id,
            agentId: row.agentId,
            eventType: "lifecycle",
            stream: "system",
            level: "warn",
            message: decision.reason,
            payload: decision.details,
        });
        return {
            outcome: "cancelled",`,
    `        await appendHeartbeatRunEvent(tx, {
            companyId: row.companyId,
            runId: row.id,
            agentId: row.agentId,
            eventType: "lifecycle",
            stream: "system",
            level: "warn",
            message: decision.reason,
            payload: decision.details,
        });
        await compensateAssigneeChangedWake(tx, {
            findExistingCompensationWake: async (tx, wakeRow) => {
                const [existing] = await tx.select({ id: agentWakeupRequests.id }).from(agentWakeupRequests)
                    .where(and(eq(agentWakeupRequests.companyId, wakeRow.companyId), eq(agentWakeupRequests.idempotencyKey, wakeRow.idempotencyKey)));
                return existing ?? null;
            },
            insertWakeup: async (tx, wakeRow) => {
                // onConflictDoNothing + the partial unique index on
                // (company_id, idempotency_key) for the assignee-compensation
                // prefix make a concurrent replay a no-op instead of a duplicate.
                const [inserted] = await tx.insert(agentWakeupRequests).values(wakeRow).onConflictDoNothing().returning({ id: agentWakeupRequests.id });
                return inserted ?? null;
            },
            appendEvent: async (tx, { run: cancelledRun, row: wakeRow, inserted }) => {
                await appendHeartbeatRunEvent(tx, {
                    companyId: cancelledRun.companyId,
                    runId: cancelledRun.id,
                    agentId: cancelledRun.agentId,
                    eventType: "lifecycle",
                    stream: "system",
                    level: "info",
                    message: "Compensation wake queued for the new assignee after assignee change",
                    payload: {
                        compensationWake: true,
                        compensationWakeReason: "issue_assignee_changed",
                        wakeupRequestId: inserted?.id ?? null,
                        compensationWakeIdempotencyKey: wakeRow.idempotencyKey,
                        issueId: wakeRow.payload.issueId,
                        previousAssigneeAgentId: wakeRow.payload.previousAssigneeAgentId,
                        currentAssigneeAgentId: wakeRow.payload.currentAssigneeAgentId,
                        interactionId: wakeRow.payload.interactionId,
                        runId: cancelledRun.id,
                    },
                });
            },
            notify: async (tx, wakeRow) => {
                await notifyDeliveryWork(tx, DELIVERY_QUEUES.accounting, wakeRow.companyId);
            },
        }, { run: row, decision, now });
        return {
            outcome: "cancelled",`],
]);

// ---------------------------------------------------------------------------
// (2) issues.js — addressee-first wake target + annotations.
// ---------------------------------------------------------------------------
patch("routes/issues.js", [
  ["import", `import { taskInterruptionPresentation, taskInterruptionPresentations } from "../services/task-interruption-presentation.js";`,
    `import { taskInterruptionPresentation, taskInterruptionPresentations } from "../services/task-interruption-presentation.js";
import { resolveWakeTargetAgentId, buildWakeTargetAnnotations, shouldQueueResolvedInteractionWake } from "../services/wake3-compensation.js";`],
  ["route gate", `async function queueResolvedInteractionContinuationWakeup(input) {
    if (!input.issue.assigneeAgentId || isClosedIssueStatus(input.issue.status))
        return;`,
    `async function queueResolvedInteractionContinuationWakeup(input) {
    // An addressee-addressed continuation must still wake even when the issue
    // currently has no agent assignee; only a truly unresolvable target or a
    // closed issue suppresses the wake.
    if (!shouldQueueResolvedInteractionWake({ issue: input.issue, interaction: input.interaction, isClosedIssueStatus }))
        return;`],
  ["wake target", `    await input.heartbeat
        .wakeup(input.issue.assigneeAgentId, {`,
    `    const wakeTarget = resolveWakeTargetAgentId({ interaction: input.interaction, issue: input.issue });
    const wakeTargetAnnotations = buildWakeTargetAnnotations({ interaction: input.interaction, issue: input.issue });
    await input.heartbeat
        .wakeup(wakeTarget, {`],
  ["payload annotation", `            mutation: "interaction",
        },`,
    `            mutation: "interaction",
            wakeTargetAgentId: wakeTargetAnnotations.wakeTargetAgentId,
            addresseeAgentId: wakeTargetAnnotations.addresseeAgentId,
            assigneeAgentId: wakeTargetAnnotations.assigneeAgentId,
        },`],
  ["context annotation", `            ...(reviewPathContext ?? {}),
            wakeReason: "issue_commented",
            source: input.source,`,
    `            ...(reviewPathContext ?? {}),
            wakeReason: "issue_commented",
            wakeTarget: wakeTargetAnnotations,
            source: input.source,`],
  ["create annotation", `        const interaction = await issueThreadInteractionService(db).create(issue, {
            ...req.body,
            sourceRunId: req.actor.type === "agent"`,
    `        const wakeTargetAnnotation = buildWakeTargetAnnotations({
            interaction: { addresseeAgentId: req.body.addresseeAgentId ?? null },
            issue,
        });
        const interaction = await issueThreadInteractionService(db).create(issue, {
            ...req.body,
            payload: req.body.payload && typeof req.body.payload === "object"
                ? { ...req.body.payload, wakeTarget: wakeTargetAnnotation }
                : req.body.payload,
            sourceRunId: req.actor.type === "agent"`],
  ["activity assignee", `                addresseeAgentId: interaction.addresseeAgentId ?? null,
                addresseeUserId: interaction.addresseeUserId ?? null,`,
    `                addresseeAgentId: interaction.addresseeAgentId ?? null,
                addresseeUserId: interaction.addresseeUserId ?? null,
                assigneeAgentId: issue.assigneeAgentId ?? null,`],
]);

// ---------------------------------------------------------------------------
// (3a) issue-thread-interactions.js — sign-off confirmation cannot be anyone.
// ---------------------------------------------------------------------------
patch("services/issue-thread-interactions.js", [
  ["import", `import { normalizeEscapedLineBreaks } from "@zerobound/shared/validators/text";`,
    `import { normalizeEscapedLineBreaks } from "@zerobound/shared/validators/text";
import { resolveEffectiveResolverPolicy } from "./wake3-compensation.js";`],
  ["rank", `const RESOLVER_POLICY_RESTRICTION_RANK = {
    anyone: 0,
    not_creator: 1,
    human_only: 2,
};`,
    `// Rank moved to services/wake3-compensation.js (addressee ranks above
// not_creator so a not_creator cap can never widen an addressee sign-off).`],
  ["policy branch", `    let effectiveResolverPolicy = requestedResolverPolicy;
    let effectiveResolverPolicySource = "requested";
    if (args.hasToolAction || args.hasSecretProposal) {
        effectiveResolverPolicy = "human_only";
        effectiveResolverPolicySource = "governed_action";
    }
    else if (kindGovernance?.cap) {
        const cap = normalizeIssueThreadInteractionResolverPolicy(kindGovernance.cap);
        if (RESOLVER_POLICY_RESTRICTION_RANK[cap] >
            RESOLVER_POLICY_RESTRICTION_RANK[effectiveResolverPolicy]) {
            effectiveResolverPolicy = cap;
            effectiveResolverPolicySource = "company_cap";
        }
    }`,
    `    const cap = kindGovernance?.cap
        ? normalizeIssueThreadInteractionResolverPolicy(kindGovernance.cap)
        : null;
    const { effectiveResolverPolicy, effectiveResolverPolicySource } = resolveEffectiveResolverPolicy({
        kind: args.kind,
        requested: args.requested,
        requestedResolverPolicy,
        payload: args.payload,
        addresseeAgentId: args.addresseeAgentId,
        addresseeUserId: args.addresseeUserId,
        hasToolAction: args.hasToolAction,
        hasSecretProposal: args.hasSecretProposal,
        cap,
    });`],
  ["create call args", `            const policy = resolveInteractionPolicy({
                kind: data.kind,
                requested: data.resolverPolicy,
                governance,
                hasToolAction: data.kind === "request_confirmation" &&
                    data.payload.toolAction !== undefined,
                hasSecretProposal: data.kind === "request_confirmation" &&
                    data.payload.secretProposal !== undefined,
            });`,
    `            const policy = resolveInteractionPolicy({
                kind: data.kind,
                requested: data.resolverPolicy,
                governance,
                payload: data.payload,
                addresseeAgentId: data.addresseeAgentId ?? null,
                addresseeUserId: data.addresseeUserId ?? null,
                hasToolAction: data.kind === "request_confirmation" &&
                    data.payload.toolAction !== undefined,
                hasSecretProposal: data.kind === "request_confirmation" &&
                    data.payload.secretProposal !== undefined,
            });`],
]);

// ---------------------------------------------------------------------------
// (3b) issue-thread-interaction-resolution.js is copied verbatim from src/
// (see the MODULE/RES copy block above) — its audience evaluator delegates to
// wake3-compensation.js evaluateResolutionAudience and is covered by unit tests.
// ---------------------------------------------------------------------------

console.log("done");
