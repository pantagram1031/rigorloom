/**
 * Pure helpers for the v2 History pane and Compare/Details drawer.
 * Zero React or DOM imports so Node unit tests can import directly.
 */
import type { Candidate, Receipt } from "../types.ts";
import { shortHash, type ReceiptCheck } from "../workspace/trust.ts";

export const SOURCE_RUN_ID = "__source__";

const LONG_HEX_RE = /[0-9a-f]{13,}/i;

export interface HistoryRevisionItem {
  revNum: number;
  runId: string;
  candidate: Candidate;
  receipt: Receipt | null;
  receiptCheck: ReceiptCheck;
  stepKinds: string[];
  changeCount: number;
  deleteGuideCount: number;
  isInvertible: boolean;
  baseRunId: string | null;
  baseRevNum: number | null;
}

/**
 * Build chronological (oldest-first) and display (newest-first) revision lists
 * with invertibility and base-revision resolution.
 */
export function buildHistoryRevisions(
  candidates: readonly Candidate[],
  receipts: Readonly<Record<string, Receipt>>,
  receiptFailures: Readonly<Record<string, string>>,
): { chronological: HistoryRevisionItem[]; display: HistoryRevisionItem[] } {
  const valid = candidates
    .filter((c): c is Candidate & { runId: string } => Boolean(c.runId))
    .slice()
    .sort((a, b) => (a.createdUtc ?? "").localeCompare(b.createdUtc ?? ""));

  const byRunId = new Map<string, number>();
  valid.forEach((c, idx) => {
    byRunId.set(c.runId, idx + 1);
  });

  const chronological: HistoryRevisionItem[] = valid.map((candidate, idx) => {
    const revNum = idx + 1;
    const runId = candidate.runId;
    const receipt = receipts[runId] ?? null;
    const receiptCheck: ReceiptCheck = receipt
      ? "verified"
      : receiptFailures[runId]
        ? "failed"
        : "pending";
    const stepKinds = receipt?.steps?.map((s) => s.kind) ?? candidate.opKinds ?? [];
    const deleteGuideCount = stepKinds.filter((k) => k === "delete_guides").length;
    const isInvertible = deleteGuideCount === 0;

    const explicitBaseId = receipt?.base?.runId ?? candidate.base?.runId ?? null;
    let baseRunId: string | null = null;
    let baseRevNum: number | null = null;
    if (explicitBaseId && byRunId.has(explicitBaseId)) {
      baseRunId = explicitBaseId;
      baseRevNum = byRunId.get(explicitBaseId) ?? null;
    } else if (idx > 0) {
      baseRunId = valid[idx - 1].runId;
      baseRevNum = idx;
    }

    return {
      revNum,
      runId,
      candidate,
      receipt,
      receiptCheck,
      stepKinds,
      changeCount: stepKinds.length,
      deleteGuideCount,
      isInvertible,
      baseRunId,
      baseRevNum,
    };
  });

  return {
    chronological,
    display: chronological.slice().reverse(),
  };
}

/**
 * Compute the default (base, target) comparison pair for a chosen target revision.
 */
export function defaultComparePair(
  chronological: readonly HistoryRevisionItem[],
  preferredTargetRunId?: string | null,
): { baseRunId: string; targetRunId: string } {
  if (chronological.length === 0) {
    return { baseRunId: SOURCE_RUN_ID, targetRunId: "" };
  }
  const target =
    (preferredTargetRunId
      ? chronological.find((r) => r.runId === preferredTargetRunId)
      : null) ?? chronological[chronological.length - 1];

  const baseRunId =
    target.baseRunId && chronological.some((r) => r.runId === target.baseRunId)
      ? target.baseRunId
      : SOURCE_RUN_ID;

  return { baseRunId, targetRunId: target.runId };
}

/**
 * Format hashes and runtime identifiers safely for visible chrome text so no
 * visible token ever exceeds 12 contiguous hex digits (no_long_hex_hashes rule).
 */
export function safeShortId(value: string | null | undefined): string {
  if (!value) return "—";
  if (LONG_HEX_RE.test(value)) {
    return shortHash(value);
  }
  return value;
}
