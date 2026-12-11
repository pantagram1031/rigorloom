/**
 * WP5 기록 pane: lazy-loaded receipts for every revision, compact ApprovalBox
 * metadata, expandable technical details, and per-revision Compare / Export /
 * Propose revert actions with safe non-invertible handling.
 */
import { useEffect, useMemo, useRef, useState } from "react";

import { exportApplied, loadCandidates, loadReceipt, proposeUndoOf } from "../actions";
import { H } from "../i18n/v2/history";
import { errorCodeMessage } from "../i18n/vocabulary";
import { Parts, proposerLine } from "../panel/bits";
import { clockTime, tp } from "../panel/i18n";
import { panelSlice } from "../panel/state";
import { showRightTab } from "../shell/bindings";
import { getState, headCandidate, showToast, useWorkspace } from "../store";
import { ApprovalBox } from "../ui/ApprovalBox";
import { formatAppDateTime } from "../workspace/dates";
import { shortHash } from "../workspace/trust";
import {
  buildChronologicalRevisions,
  historySlice,
  nonInvertibleCount,
  openCompareForRevision,
  priorRevisionFor,
  selectHistoryRevision,
  SOURCE_SENTINEL,
  summarizeReceiptApproval,
} from "./state";
import "./history.css";

export function HistoryPane({ sessionId }: { sessionId: string | null }) {
  const lang = useWorkspace((s) => s.language);
  const rows = useWorkspace((s) => (sessionId ? s.candidates[sessionId] : undefined));
  const receipts = useWorkspace((s) => s.receipts);
  const receiptFailures = useWorkspace((s) => s.receiptFailures);
  const head = useWorkspace(headCandidate);
  const undoPhase = useWorkspace((s) => s.undoPhase);
  const undoError = useWorkspace((s) => s.undoError);
  const exporting = useWorkspace((s) => s.exportPhase === "starting");
  const sessionApplied = panelSlice.use(sessionId, (s) => s.applied);
  const selectedRunId = historySlice.use(sessionId, (s) => s.selectedRunId);

  const requestedReceiptsRef = useRef<Set<string>>(new Set());
  const [undoBusyRunId, setUndoBusyRunId] = useState<string | null>(null);

  // Ensure candidate listing is fresh when the History pane mounts.
  useEffect(() => {
    if (!sessionId) return;
    if (!rows || rows.length === 0) {
      void loadCandidates(sessionId);
    }
  }, [sessionId, rows?.length]);

  const chronological = useMemo(
    () => buildChronologicalRevisions(rows, receipts),
    [rows, receipts],
  );

  const revisions = useMemo(
    () => chronological.slice().reverse(),
    [chronological],
  );

  // Lazy + cached receipt fetching for every candidate revision.
  useEffect(() => {
    if (!sessionId) return;
    for (const rev of chronological) {
      if (receipts[rev.runId]) continue;
      if (requestedReceiptsRef.current.has(rev.runId)) continue;
      requestedReceiptsRef.current.add(rev.runId);
      void loadReceipt(rev.runId);
    }
  }, [sessionId, chronological, receipts]);

  if (!sessionId) return null;

  const handleExport = async (runId: string) => {
    if (await exportApplied(undefined, runId)) return;
    const { exportError, language } = getState();
    if (exportError) showToast(errorCodeMessage(exportError.code, language), 3200);
  };

  const handleProposeRevert = async (runId: string) => {
    setUndoBusyRunId(runId);
    try {
      const count = await proposeUndoOf(runId);
      if (count > 0) {
        showRightTab("changes");
      }
    } finally {
      setUndoBusyRunId(null);
    }
  };

  return (
    <section
      className="hist-pane"
      aria-label={H.t("wp5_history_aria", lang)}
      data-testid="history-pane"
    >
      {undoError ? (
        <div className="hist-error" role="alert" data-testid="history-undo-error">
          {undoError.message}
        </div>
      ) : null}

      {revisions.length === 0 ? (
        <p className="hist-none" data-testid="history-none">
          {H.t("wp5_history_none", lang)}
        </p>
      ) : null}

      <ol className="hist-list" data-testid="history-list">
        {revisions.map((item) => {
          const { revNum, runId, candidate, receipt } = item;
          const isHead = head?.runId === runId;
          const isSelected = selectedRunId === runId;
          const matchedSessionBox =
            sessionApplied && sessionApplied.runId === runId ? sessionApplied : null;
          const receiptBox = receipt ? summarizeReceiptApproval(candidate, receipt) : null;
          const opCount = receipt?.steps?.length ?? (Array.isArray(candidate.opKinds) ? candidate.opKinds.length : null);
          const nonInvCount = nonInvertibleCount(candidate, receipt);
          const invertible = nonInvCount === 0;
          const priorRev = priorRevisionFor(chronological, item);
          const receiptFailed = Boolean(receiptFailures[runId]);

          return (
            <li
              key={runId}
              className="hist-row"
              data-testid={`history-row-${revNum}`}
              aria-current={isHead ? "true" : undefined}
              data-selected={isSelected ? "true" : undefined}
              onClick={() => selectHistoryRevision(sessionId, runId)}
            >
              <div className="hist-row-head">
                <div className="hist-row-title-group">
                  <span className="hist-name">
                    {H.t("wp5_history_revision", lang, [revNum])}
                  </span>
                  {candidate.reverses ? (
                    <span className="hist-badge">{H.t("wp5_history_revert_tag", lang)}</span>
                  ) : null}
                </div>
                {isHead ? (
                  <span className="hist-badge hist-badge--current">
                    {H.t("wp5_history_current", lang)}
                  </span>
                ) : null}
              </div>

              <div className="hist-meta">
                {formatAppDateTime(candidate.createdUtc, lang)}
                {opCount !== null ? ` · ${H.t("wp5_history_ops", lang, [opCount])}` : null}
              </div>

              {matchedSessionBox ? (
                <ApprovalBox
                  compact
                  lang={lang}
                  data-testid={`history-box-${revNum}`}
                  hasChangedFact={matchedSessionBox.checked && matchedSessionBox.facts > 0}
                  propose={<Parts text={proposerLine(matchedSessionBox.sources, lang)} />}
                  check={
                    matchedSessionBox.checked
                      ? tp("wp4_box_check_body", lang, [matchedSessionBox.facts, matchedSessionBox.attn])
                      : tp("wp4_box_check_not_run", lang)
                  }
                  approve={tp("wp4_box_approved_direct", lang, [clockTime(matchedSessionBox.atUtc, lang)])}
                />
              ) : receiptBox ? (
                <ApprovalBox
                  compact
                  lang={lang}
                  data-testid={`history-box-${revNum}`}
                  hasChangedFact={receiptBox.checked && receiptBox.facts > 0}
                  propose={
                    <Parts
                      text={proposerLine(
                        { [receiptBox.sourceKey]: receiptBox.opCount },
                        lang,
                      )}
                    />
                  }
                  check={
                    receiptBox.checked
                      ? receiptBox.facts > 0 || receiptBox.attn > 0
                        ? tp("wp4_box_check_body", lang, [receiptBox.facts, receiptBox.attn])
                        : receiptBox.acceptance === false
                          ? H.t("wp5_check_attention", lang)
                          : H.t("wp5_check_verified", lang)
                      : tp("wp4_box_check_not_run", lang)
                  }
                  approve={
                    receiptBox.approvedUtc
                      ? tp("wp4_box_approved_direct", lang, [clockTime(receiptBox.approvedUtc, lang)])
                      : undefined
                  }
                />
              ) : receiptFailed ? (
                <p className="hist-receipt-note" data-attn="true" data-testid={`history-receipt-error-${revNum}`}>
                  {H.t("wp5_receipt_failed", lang)}
                </p>
              ) : (
                <p className="hist-receipt-note" data-testid={`history-receipt-loading-${revNum}`}>
                  {H.t("wp5_receipt_loading", lang)}
                </p>
              )}

              {!invertible ? (
                <p className="hist-noninvertible" data-testid={`history-noninvertible-${revNum}`}>
                  {priorRev
                    ? H.t("wp5_noninvertible_note", lang, [nonInvCount])
                    : H.t("wp5_noninvertible_no_prev", lang, [nonInvCount])}
                </p>
              ) : null}

              <div className="hist-actions" onClick={(e) => e.stopPropagation()}>
                <button
                  type="button"
                  className="hist-act hist-act--primary"
                  data-testid={`history-compare-${revNum}`}
                  onClick={() => openCompareForRevision(sessionId, chronological, runId)}
                >
                  {H.t("wp5_action_compare", lang)}
                </button>
                <span className="hist-act-sep" aria-hidden="true">·</span>
                <button
                  type="button"
                  className="hist-act"
                  data-testid={`history-export-${revNum}`}
                  disabled={exporting}
                  onClick={() => void handleExport(runId)}
                >
                  {H.t("wp5_action_export", lang)}
                </button>
                <span className="hist-act-sep" aria-hidden="true">·</span>
                <button
                  type="button"
                  className="hist-act"
                  data-testid={`history-revert-${revNum}`}
                  disabled={!invertible || undoPhase === "starting" || undoBusyRunId === runId}
                  onClick={() => void handleProposeRevert(runId)}
                >
                  {undoBusyRunId === runId
                    ? H.t("wp5_action_reverting", lang)
                    : H.t("wp5_action_revert", lang)}
                </button>
                {!invertible && priorRev ? (
                  <>
                    <span className="hist-act-sep" aria-hidden="true">·</span>
                    <button
                      type="button"
                      className="hist-act hist-act--primary"
                      data-testid={`history-export-prev-${revNum}`}
                      disabled={exporting}
                      onClick={() => void handleExport(priorRev.runId)}
                    >
                      {H.t("wp5_action_export_prev", lang, [priorRev.revNum])}
                    </button>
                  </>
                ) : null}
              </div>

              <details
                className="hist-details"
                data-testid={`history-details-${revNum}`}
                onClick={(e) => e.stopPropagation()}
              >
                <summary>{H.t("wp5_action_details", lang)}</summary>
                <dl className="hist-details-dl">
                  <dt>{H.t("wp5_detail_run_id", lang)}</dt>
                  <dd title={runId}>{shortHash(runId)}</dd>
                  {receipt?.planId ?? candidate.planId ? (
                    <>
                      <dt>{H.t("wp5_detail_plan_id", lang)}</dt>
                      <dd title={receipt?.planId ?? candidate.planId}>
                        {shortHash(receipt?.planId ?? candidate.planId)}
                      </dd>
                    </>
                  ) : null}
                  {receipt?.planHash ? (
                    <>
                      <dt>{H.t("wp5_detail_plan_hash", lang)}</dt>
                      <dd title={receipt.planHash}>{shortHash(receipt.planHash)}</dd>
                    </>
                  ) : null}
                  {candidate.sha256 ? (
                    <>
                      <dt>{H.t("wp5_detail_file_hash", lang)}</dt>
                      <dd title={candidate.sha256}>{shortHash(candidate.sha256)}</dd>
                    </>
                  ) : null}
                  {receipt?.approval?.approver ? (
                    <>
                      <dt>{H.t("wp5_detail_approver", lang)}</dt>
                      <dd title={receipt.approval.approver}>{receipt.approval.approver}</dd>
                    </>
                  ) : null}
                  {receipt?.base?.runId ? (
                    <>
                      <dt>{H.t("wp5_detail_base_run", lang)}</dt>
                      <dd title={receipt.base.runId}>{shortHash(receipt.base.runId)}</dd>
                    </>
                  ) : null}
                  {receipt?.reverses?.runId ? (
                    <>
                      <dt>{H.t("wp5_detail_reverses_run", lang)}</dt>
                      <dd title={receipt.reverses.runId}>{shortHash(receipt.reverses.runId)}</dd>
                    </>
                  ) : null}
                </dl>
              </details>
            </li>
          );
        })}

        <li
          className="hist-row"
          data-testid="history-row-source"
          aria-current={!head ? "true" : undefined}
          data-selected={selectedRunId === SOURCE_SENTINEL ? "true" : undefined}
          onClick={() => selectHistoryRevision(sessionId, SOURCE_SENTINEL)}
        >
          <div className="hist-row-head">
            <span className="hist-name">{H.t("wp5_history_source", lang)}</span>
            {!head ? (
              <span className="hist-badge hist-badge--current">
                {H.t("wp5_history_current", lang)}
              </span>
            ) : null}
          </div>
          {revisions.length > 0 ? (
            <div className="hist-actions" onClick={(e) => e.stopPropagation()}>
              <button
                type="button"
                className="hist-act hist-act--primary"
                data-testid="history-compare-source"
                onClick={() => openCompareForRevision(sessionId, chronological, SOURCE_SENTINEL)}
              >
                {H.t("wp5_action_compare", lang)}
              </button>
            </div>
          ) : null}
        </li>
      </ol>
    </section>
  );
}
