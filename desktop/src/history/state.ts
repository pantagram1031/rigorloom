/**
 * WP5 History per-document slice and pure revision helpers.
 *
 * Kept free of React DOM / CSS imports so headless node tests can import and
 * verify revision numbering, invertibility checks, comparison pairing, and
 * historical receipt summaries directly.
 */
import { defineDocSlice } from "../store.ts";
import type { Candidate, Receipt, UiLanguage } from "../types.ts";
import { proposerKind } from "../workspace/trust.ts";

export const SOURCE_SENTINEL = "__source__";

const NON_INVERTIBLE_OP_KINDS = new Set<string>(["delete_guides"]);

export interface HistoryDocSlice {
  selectedRunId: string | null;
  compareOpen: boolean;
  compareBaseRunId: string;
  compareTargetRunId: string | null;
}

export const INITIAL_HISTORY_SLICE: HistoryDocSlice = {
  selectedRunId: null,
  compareOpen: false,
  compareBaseRunId: SOURCE_SENTINEL,
  compareTargetRunId: null,
};

export const historySlice = defineDocSlice<HistoryDocSlice>(
  "history.pane",
  INITIAL_HISTORY_SLICE,
);

export interface HistoryRevision {
  revNum: number;
  runId: string;
  candidate: Candidate;
  receipt: Receipt | null;
}

/**
 * Sort candidates chronologically (oldest first) and assign 1-based revision
 * numbers, matching HistoryView and DocumentStrip.
 */
export function buildChronologicalRevisions(
  candidates: readonly Candidate[] | undefined,
  receipts: Readonly<Record<string, Receipt>>,
): HistoryRevision[] {
  if (!candidates || candidates.length === 0) return [];
  return candidates
    .filter((c): c is Candidate & { runId: string } => Boolean(c.runId))
    .slice()
    .sort((a, b) => (a.createdUtc ?? "").localeCompare(b.createdUtc ?? ""))
    .map((candidate, idx) => ({
      revNum: idx + 1,
      runId: candidate.runId,
      candidate,
      receipt: receipts[candidate.runId] ?? null,
    }));
}

export function revisionStepKinds(
  candidate: Candidate,
  receipt: Receipt | null,
): string[] {
  if (receipt && Array.isArray(receipt.steps)) {
    return receipt.steps.map((s) => s.kind);
  }
  return Array.isArray(candidate.opKinds) ? candidate.opKinds : [];
}

/**
 * Count non-invertible operations (e.g. `delete_guides`) in a revision.
 * Zero means the revision can safely be queued for a revert proposal.
 */
export function nonInvertibleCount(
  candidate: Candidate,
  receipt: Receipt | null,
): number {
  return revisionStepKinds(candidate, receipt).filter((k) =>
    NON_INVERTIBLE_OP_KINDS.has(k),
  ).length;
}

export function isRevisionInvertible(
  candidate: Candidate,
  receipt: Receipt | null,
): boolean {
  return nonInvertibleCount(candidate, receipt) === 0;
}

/** Find the immediate prior revision for a given revision item, or null if rooted at source. */
export function priorRevisionFor(
  chronological: readonly HistoryRevision[],
  item: HistoryRevision,
): HistoryRevision | null {
  const baseId = item.receipt?.base?.runId ?? item.candidate.base?.runId ?? null;
  if (baseId) {
    const byBase = chronological.find((r) => r.runId === baseId);
    if (byBase) return byBase;
  }
  if (item.revNum > 1) {
    return chronological.find((r) => r.revNum === item.revNum - 1) ?? null;
  }
  return null;
}

/**
 * Choose a sensible (baseRunId, targetRunId) pair when the user clicks Compare
 * on a revision (or on 원본 when `clickedRunId === null`).
 */
export function defaultComparePair(
  chronological: readonly HistoryRevision[],
  clickedRunId: string | null,
): { baseRunId: string; targetRunId: string } | null {
  if (chronological.length === 0) return null;
  if (!clickedRunId || clickedRunId === SOURCE_SENTINEL) {
    const newest = chronological[chronological.length - 1];
    return { baseRunId: SOURCE_SENTINEL, targetRunId: newest.runId };
  }
  const target = chronological.find((r) => r.runId === clickedRunId);
  if (!target) {
    const newest = chronological[chronological.length - 1];
    const prev = chronological.length >= 2 ? chronological[chronological.length - 2] : null;
    return { baseRunId: prev ? prev.runId : SOURCE_SENTINEL, targetRunId: newest.runId };
  }
  const prior = priorRevisionFor(chronological, target);
  return {
    baseRunId: prior ? prior.runId : SOURCE_SENTINEL,
    targetRunId: target.runId,
  };
}

export interface ReceiptApprovalSummary {
  sourceKey: "user" | "agent" | "test" | "revert";
  opCount: number;
  checked: boolean;
  facts: number;
  attn: number;
  acceptance: boolean | null;
  approvedUtc: string | null;
}

/**
 * Derive compact ApprovalBox data from a loaded Receipt (for historical runs
 * loaded from disk, not only the current session's `panelSlice.applied`).
 */
export function summarizeReceiptApproval(
  candidate: Candidate,
  receipt: Receipt,
): ReceiptApprovalSummary {
  const opCount = Array.isArray(receipt.steps)
    ? receipt.steps.length
    : Array.isArray(candidate.opKinds)
      ? candidate.opKinds.length
      : 0;

  let sourceKey: ReceiptApprovalSummary["sourceKey"];
  if (receipt.reverses || candidate.reverses) {
    sourceKey = "revert";
  } else {
    const candProposer = typeof candidate.proposer === "string" ? candidate.proposer : null;
    const candProvenance = typeof candidate.provenance === "string" ? candidate.provenance : null;
    const kind = proposerKind(
      receipt.proposer ?? candProposer ?? receipt.approval?.requestedBy ?? null,
      receipt.provenance ?? candProvenance ?? null,
    );
    sourceKey = kind === "mock" ? "test" : kind;
  }

  const checks = receipt.checks;
  const guardRow = checks?.checks?.find((c) => c.checker === "guard");
  const facts =
    guardRow && typeof guardRow.changedFacts === "number"
      ? guardRow.changedFacts
      : guardRow && typeof guardRow.facts === "number"
        ? guardRow.facts
        : 0;
  const attn =
    guardRow && typeof guardRow.warn === "number"
      ? guardRow.warn
      : guardRow && typeof guardRow.attn === "number"
        ? guardRow.attn
        : 0;
  const checked = Boolean(checks?.ranAll || guardRow?.state === "ran");
  const acceptance = typeof checks?.acceptance === "boolean" ? checks.acceptance : null;
  const approvedUtc = receipt.approval?.resolvedUtc ?? receipt.createdUtc ?? candidate.createdUtc ?? null;

  return { sourceKey, opCount, checked, facts, attn, acceptance, approvedUtc };
}

export function openCompareForRevision(
  sessionId: string,
  chronological: readonly HistoryRevision[],
  clickedRunId: string | null,
): void {
  const pair = defaultComparePair(chronological, clickedRunId);
  if (!pair) return;
  historySlice.patch(sessionId, {
    selectedRunId: clickedRunId ?? pair.targetRunId,
    compareOpen: true,
    compareBaseRunId: pair.baseRunId,
    compareTargetRunId: pair.targetRunId,
  });
}

export function closeCompareTray(sessionId: string): void {
  historySlice.patch(sessionId, { compareOpen: false });
}

export function setCompareBase(sessionId: string, baseRunId: string): void {
  historySlice.patch(sessionId, { compareBaseRunId: baseRunId });
}

export function setCompareTarget(sessionId: string, targetRunId: string): void {
  historySlice.patch(sessionId, { compareTargetRunId: targetRunId });
}

export function selectHistoryRevision(sessionId: string, runId: string | null): void {
  historySlice.patch(sessionId, { selectedRunId: runId });
}

/** Format a short clock string for approval timestamps without pulling panel/i18n into pure helpers. */
export function formatApprovalClock(iso: string | null | undefined, lang: UiLanguage): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  try {
    return d.toLocaleTimeString(lang === "ko" ? "ko-KR" : "en-US", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  } catch {
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
}
