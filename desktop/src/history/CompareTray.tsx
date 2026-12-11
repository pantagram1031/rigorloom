/**
 * WP5 Docked Bottom Comparison Tray: renders beneath the active document canvas
 * inside `canvasBottom`, keeping the 208px History sidebar scannable.
 *
 * Calls `rt.compareCandidate` and `rt.guardDiff` for any two revisions (or
 * 원본 vs revision) and displays paragraph-level diff cards.
 */
import { useEffect, useMemo, useState } from "react";

import { H } from "../i18n/v2/history";
import * as rt from "../runtime";
import type { SlotProps } from "../shell/slots";
import { useWorkspace } from "../store";
import type { CandidateCompare, GuardDiffResult } from "../types";
import {
  buildChronologicalRevisions,
  closeCompareTray,
  historySlice,
  setCompareBase,
  setCompareTarget,
  SOURCE_SENTINEL,
} from "./state";
import "./history.css";

export function CompareTray({ sessionId }: SlotProps) {
  const lang = useWorkspace((s) => s.language);
  const rows = useWorkspace((s) => (sessionId ? s.candidates[sessionId] : undefined));
  const receipts = useWorkspace((s) => s.receipts);
  const slice = historySlice.use(sessionId);

  const [busy, setBusy] = useState(false);
  const [compareResult, setCompareResult] = useState<CandidateCompare | null>(null);
  const [diffResult, setDiffResult] = useState<GuardDiffResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const chronological = useMemo(
    () => buildChronologicalRevisions(rows, receipts),
    [rows, receipts],
  );

  const baseRunId = slice.compareBaseRunId || SOURCE_SENTINEL;
  const targetRunId =
    slice.compareTargetRunId && chronological.some((r) => r.runId === slice.compareTargetRunId)
      ? slice.compareTargetRunId
      : chronological.length > 0
        ? chronological[chronological.length - 1].runId
        : "";

  useEffect(() => {
    if (!sessionId || !slice.compareOpen || !targetRunId || targetRunId === baseRunId) {
      setCompareResult(null);
      setDiffResult(null);
      setError(null);
      setBusy(false);
      return;
    }

    let cancelled = false;
    setBusy(true);
    setError(null);

    Promise.all([
      rt
        .compareCandidate(
          sessionId,
          targetRunId,
          baseRunId === SOURCE_SENTINEL ? { source: true } : { runId: baseRunId },
        )
        .catch(() => null),
      rt
        .guardDiff({
          sessionId,
          runId: targetRunId,
          againstRunId: baseRunId === SOURCE_SENTINEL ? null : baseRunId,
        })
        .catch(() => null),
    ])
      .then(([cmp, diff]) => {
        if (cancelled) return;
        setCompareResult(cmp);
        setDiffResult(diff);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(String(err));
      })
      .finally(() => {
        if (!cancelled) setBusy(false);
      });

    return () => {
      cancelled = true;
    };
  }, [sessionId, slice.compareOpen, baseRunId, targetRunId]);

  if (!sessionId || !slice.compareOpen || chronological.length === 0) {
    return null;
  }

  const changedRows = diffResult?.changed ?? [];

  return (
    <section
      className="hist-tray"
      aria-label={H.t("wp5_compare_title", lang)}
      data-testid="history-compare-tray"
      data-docked="true"
    >
      <header className="hist-tray-head">
        <div className="hist-tray-controls">
          <span className="hist-tray-title">{H.t("wp5_compare_title", lang)}</span>
          <span className="hist-tray-sep" aria-hidden="true">|</span>
          <select
            className="hist-tray-select"
            aria-label={H.t("wp5_compare_base_label", lang)}
            data-testid="history-compare-base"
            value={baseRunId}
            onChange={(e) => setCompareBase(sessionId, e.target.value)}
          >
            <option value={SOURCE_SENTINEL}>
              {H.t("wp5_compare_base_prefix", lang, [H.t("wp5_history_source", lang)])}
            </option>
            {chronological.map((r) => (
              <option key={r.runId} value={r.runId}>
                {H.t("wp5_compare_base_prefix", lang, [H.t("wp5_history_revision", lang, [r.revNum])])}
              </option>
            ))}
          </select>
          <select
            className="hist-tray-select"
            aria-label={H.t("wp5_compare_target_label", lang)}
            data-testid="history-compare-target"
            value={targetRunId}
            onChange={(e) => setCompareTarget(sessionId, e.target.value)}
          >
            {chronological.map((r) => (
              <option key={r.runId} value={r.runId}>
                {H.t("wp5_compare_target_prefix", lang, [H.t("wp5_history_revision", lang, [r.revNum])])}
              </option>
            ))}
          </select>
          {!busy && diffResult && baseRunId !== targetRunId ? (
            <span className="hist-tray-count" data-testid="history-compare-count">
              {H.t("wp5_compare_changed_count", lang, [changedRows.length])}
            </span>
          ) : null}
        </div>
        <button
          type="button"
          className="hist-tray-close"
          aria-label={H.t("wp5_compare_close", lang)}
          data-testid="history-compare-close"
          onClick={() => closeCompareTray(sessionId)}
        >
          ×
        </button>
      </header>

      <div className="hist-tray-body">
        {busy ? (
          <p className="hist-tray-note" data-testid="history-compare-loading">
            {H.t("wp5_compare_loading", lang)}
          </p>
        ) : error ? (
          <div className="hist-error" role="alert" data-testid="history-compare-error">
            {error}
          </div>
        ) : baseRunId === targetRunId ? (
          <p className="hist-tray-note" data-testid="history-compare-same">
            {H.t("wp5_compare_same", lang)}
          </p>
        ) : changedRows.length > 0 ? (
          <ul className="hist-diff-list" data-testid="history-compare-list">
            {changedRows.map((row) => (
              <li
                key={row.paragraph}
                className="hist-diff-card"
                data-testid={`history-diff-para-${row.paragraph}`}
              >
                <div className="hist-diff-loc">
                  {H.t("wp5_compare_paragraph", lang, [row.paragraph + 1])}
                </div>
                <div className="hist-diff-line">
                  <span className="hist-diff-before">
                    {row.before || H.t("wp5_compare_empty", lang)}
                  </span>
                  <span className="hist-diff-arrow" aria-hidden="true">→</span>
                  <span className="hist-diff-after">
                    {row.after || H.t("wp5_compare_empty", lang)}
                  </span>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="hist-tray-note" data-testid="history-compare-same">
            {H.t("wp5_compare_same", lang)}
          </p>
        )}

        {compareResult && !busy && baseRunId !== targetRunId ? (
          <details className="hist-details hist-tray-meta" data-testid="history-compare-details">
            <summary>{H.t("wp5_action_details", lang)}</summary>
            <dl className="hist-details-dl">
              <dt>{H.t("wp5_compare_regions_equal", lang)}</dt>
              <dd>
                {compareResult.regionsEqual === null
                  ? H.t("wp5_compare_unknown", lang)
                  : compareResult.regionsEqual
                    ? H.t("wp5_compare_yes", lang)
                    : H.t("wp5_compare_no", lang)}
              </dd>
              <dt>{H.t("wp5_compare_regions_compared", lang)}</dt>
              <dd>{String(compareResult.regionsCompared)}</dd>
              <dt>{H.t("wp5_compare_normalizer", lang)}</dt>
              <dd>{compareResult.normalizer}</dd>
            </dl>
          </details>
        ) : null}
      </div>
    </section>
  );
}
