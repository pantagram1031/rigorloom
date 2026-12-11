/**
 * Full History pane for editor v2 (`pane:history`, order 100).
 *
 * Replaces the read-only placeholder in `desktop/src/editor/HistoryPane.tsx`
 * (order 1000) with inline Compare, Restore, Export, and Details actions per
 * revision, lazy receipt verification, non-invertible `delete_guides` refusal
 * handling, and a Sheet-based Compare & Receipt detail drawer.
 */
import { useEffect, useMemo, useRef, useState } from "react";

import {
  exportApplied,
  loadCandidates,
  loadReceipt,
  proposeUndoOf,
} from "../actions";
import { H } from "../i18n/v2/history";
import { Parts, proposerLine } from "../panel/bits";
import { clockTime, tp } from "../panel/i18n";
import { panelSlice } from "../panel/state";
import { showRightTab } from "../shell/bindings";
import { headCandidate, useWorkspace } from "../store";
import { ApprovalBox } from "../ui/ApprovalBox";
import { Button } from "../ui/Button";
import { Tag } from "../ui/Tag";
import { formatAppDateTime } from "../workspace/dates";
import { HistoryDrawer, type HistoryDrawerMode } from "./HistoryDrawer";
import {
  buildHistoryRevisions,
  defaultComparePair,
  SOURCE_RUN_ID,
} from "./model";
import "./history.css";

export function HistoryPane({ sessionId }: { sessionId: string | null }) {
  const lang = useWorkspace((s) => s.language);
  const rows = useWorkspace((s) => (sessionId ? s.candidates[sessionId] : undefined));
  const receipts = useWorkspace((s) => s.receipts);
  const receiptFailures = useWorkspace((s) => s.receiptFailures);
  const appliedState = useWorkspace((s) => s.applied);
  const undoPhase = useWorkspace((s) => s.undoPhase);
  const undoError = useWorkspace((s) => s.undoError);
  const exportError = useWorkspace((s) => s.exportError);
  const head = useWorkspace(headCandidate);
  const applied = panelSlice.use(sessionId, (s) => s.applied);

  const requestedReceiptsRef = useRef<Set<string>>(new Set());
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerMode, setDrawerMode] = useState<HistoryDrawerMode>("compare");
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [baseRunId, setBaseRunId] = useState<string>(SOURCE_RUN_ID);
  const [targetRunId, setTargetRunId] = useState<string>("");
  const [undoBusyRunId, setUndoBusyRunId] = useState<string | null>(null);
  const [exportBusyRunId, setExportBusyRunId] = useState<string | null>(null);

  // Reset per-session local UI state when switching tabs/documents.
  useEffect(() => {
    requestedReceiptsRef.current = new Set();
    setDrawerOpen(false);
    setSelectedRunId(null);
    setBaseRunId(SOURCE_RUN_ID);
    setTargetRunId("");
  }, [sessionId]);

  // Ensure candidate listing is fresh on pane mount or new apply.
  useEffect(() => {
    if (!sessionId) return;
    const list = rows ?? [];
    if (
      list.length === 0 ||
      (appliedState?.sessionId === sessionId &&
        appliedState.runId &&
        !list.some((c) => c.runId === appliedState.runId))
    ) {
      void loadCandidates(sessionId);
    }
  }, [sessionId, appliedState?.sessionId, appliedState?.runId, rows]);

  const { chronological, display } = useMemo(
    () => buildHistoryRevisions(rows ?? [], receipts, receiptFailures ?? {}),
    [rows, receipts, receiptFailures],
  );

  // Lazy + cached receipt fetching per candidate.
  useEffect(() => {
    if (!sessionId) return;
    for (const rev of chronological) {
      if (receipts[rev.runId]) continue;
      if (requestedReceiptsRef.current.has(rev.runId)) continue;
      requestedReceiptsRef.current.add(rev.runId);
      void loadReceipt(rev.runId);
    }
  }, [sessionId, chronological, receipts]);

  const ensureReceipt = (runId: string) => {
    if (receipts[runId]) return;
    if (!requestedReceiptsRef.current.has(runId)) {
      requestedReceiptsRef.current.add(runId);
    }
    void loadReceipt(runId);
  };

  const openCompare = (runId: string) => {
    const pair = defaultComparePair(chronological, runId);
    setSelectedRunId(runId);
    setBaseRunId(pair.baseRunId);
    setTargetRunId(pair.targetRunId);
    setDrawerMode("compare");
    setDrawerOpen(true);
    ensureReceipt(runId);
  };

  const openDetails = (runId: string) => {
    const pair = defaultComparePair(chronological, runId);
    setSelectedRunId(runId);
    setBaseRunId(pair.baseRunId);
    setTargetRunId(pair.targetRunId);
    setDrawerMode("details");
    setDrawerOpen(true);
    ensureReceipt(runId);
  };

  const handleRestore = async (runId: string) => {
    setUndoBusyRunId(runId);
    try {
      const queued = await proposeUndoOf(runId);
      if (queued > 0) {
        setDrawerOpen(false);
        showRightTab("changes");
      }
    } finally {
      setUndoBusyRunId(null);
    }
  };

  const handleExport = async (runId: string) => {
    setExportBusyRunId(runId);
    try {
      await exportApplied(undefined, runId);
    } finally {
      setExportBusyRunId(null);
    }
  };

  if (!sessionId) return null;

  return (
    <section
      className="hs-pane"
      aria-label={H.t("hist_aria", lang)}
      data-testid="history-pane"
      data-docked=""
    >
      <div className="hs-scroll">
        {undoError ? (
          <div className="hs-alert" role="alert" data-testid="history-undo-error">
            {undoError.message}
          </div>
        ) : null}

        {exportError ? (
          <div className="hs-alert" role="alert" data-testid="history-export-error">
            {exportError.message}
          </div>
        ) : null}

        {display.length === 0 ? (
          <p className="hs-none" data-testid="history-none">
            {H.t("hist_none", lang)}
          </p>
        ) : null}

        <ol className="hs-list">
          {display.map((rev) => {
            const isHead = head?.runId === rev.runId;
            const isSelected = drawerOpen && selectedRunId === rev.runId;
            const box = applied && applied.runId === rev.runId ? applied : null;
            const isRestoring = undoBusyRunId === rev.runId;
            const isExporting = exportBusyRunId === rev.runId;

            return (
              <li
                key={rev.runId}
                className={`hs-row${isSelected ? " hs-row--selected" : ""}`}
                data-testid={`history-row-${rev.revNum}`}
                aria-current={isHead ? "true" : undefined}
              >
                <div className="hs-row-head">
                  <div className="hs-row-title-group">
                    <span className="hs-row-name">
                      {H.t("hist_revision", lang, [rev.revNum])}
                    </span>
                    {isHead ? (
                      <Tag tone="outline">{H.t("hist_current", lang)}</Tag>
                    ) : null}
                    {rev.candidate.reverses ? (
                      <Tag tone="neutral">{H.t("hist_revert", lang)}</Tag>
                    ) : null}
                  </div>
                  {rev.changeCount > 0 ? (
                    <span className="hs-row-count">
                      {H.t("hist_changes_count", lang, [rev.changeCount])}
                    </span>
                  ) : null}
                </div>

                <div className="hs-row-meta">
                  {formatAppDateTime(rev.candidate.createdUtc, lang, {
                    useCaptureOverride: true,
                  })}
                </div>

                {box ? (
                  <ApprovalBox
                    compact
                    lang={lang}
                    data-testid={`history-box-${rev.revNum}`}
                    hasChangedFact={box.checked && box.facts > 0}
                    propose={<Parts text={proposerLine(box.sources, lang)} />}
                    check={
                      box.checked
                        ? tp("wp4_box_check_body", lang, [box.facts, box.attn])
                        : tp("wp4_box_check_not_run", lang)
                    }
                    approve={tp("wp4_box_approved_direct", lang, [
                      clockTime(box.atUtc, lang),
                    ])}
                  />
                ) : null}

                {!rev.isInvertible ? (
                  <p
                    className="hs-noninvertible"
                    data-testid={`history-noninvertible-${rev.revNum}`}
                  >
                    {H.t("hist_noninvertible_notice", lang, [rev.deleteGuideCount])}
                  </p>
                ) : null}

                <div
                  className="hs-actions"
                  data-testid={`history-actions-${rev.revNum}`}
                >
                  <Button
                    variant="outline"
                    size="sm"
                    className="hs-action-btn"
                    data-testid={`history-compare-${rev.revNum}`}
                    onClick={() => openCompare(rev.runId)}
                  >
                    {H.t("hist_action_compare", lang)}
                  </Button>

                  <Button
                    variant="outline"
                    size="sm"
                    className="hs-action-btn"
                    data-testid={`history-restore-${rev.revNum}`}
                    disabled={
                      !rev.isInvertible ||
                      undoPhase === "starting" ||
                      isRestoring
                    }
                    title={
                      !rev.isInvertible
                        ? H.t("hist_noninvertible_short", lang)
                        : undefined
                    }
                    onClick={() => void handleRestore(rev.runId)}
                  >
                    {isRestoring
                      ? H.t("hist_action_restoring", lang)
                      : H.t("hist_action_restore", lang)}
                  </Button>

                  <Button
                    variant="outline"
                    size="sm"
                    className="hs-action-btn"
                    data-testid={`history-export-${rev.revNum}`}
                    disabled={isExporting}
                    onClick={() => void handleExport(rev.runId)}
                  >
                    {isExporting
                      ? H.t("hist_action_exporting", lang)
                      : H.t("hist_action_export", lang)}
                  </Button>

                  <Button
                    variant="outline"
                    size="sm"
                    className="hs-action-btn"
                    data-testid={`history-details-${rev.revNum}`}
                    onClick={() => openDetails(rev.runId)}
                  >
                    {H.t("hist_action_details", lang)}
                  </Button>

                  {!rev.isInvertible && rev.baseRunId && rev.baseRevNum !== null ? (
                    <Button
                      variant="outline"
                      size="sm"
                      className="hs-action-btn"
                      data-testid={`history-export-prev-${rev.revNum}`}
                      disabled={exportBusyRunId === rev.baseRunId}
                      onClick={() => void handleExport(rev.baseRunId!)}
                    >
                      {H.t("hist_action_export_revision", lang, [rev.baseRevNum])}
                    </Button>
                  ) : null}
                </div>
              </li>
            );
          })}

          <li
            className="hs-row"
            data-testid="history-row-source"
            aria-current={!head ? "true" : undefined}
          >
            <div className="hs-row-head">
              <div className="hs-row-title-group">
                <span className="hs-row-name">{H.t("hist_source", lang)}</span>
                {!head ? (
                  <Tag tone="outline">{H.t("hist_current", lang)}</Tag>
                ) : null}
              </div>
              <span className="hs-row-count">
                {H.t("hist_source_initial", lang)}
              </span>
            </div>
          </li>
        </ol>
      </div>

      <HistoryDrawer
        open={drawerOpen}
        mode={drawerMode}
        onModeChange={setDrawerMode}
        onClose={() => setDrawerOpen(false)}
        sessionId={sessionId}
        revisions={chronological}
        selectedRunId={selectedRunId}
        baseRunId={baseRunId}
        targetRunId={targetRunId}
        onBaseChange={setBaseRunId}
        onTargetChange={(nextRunId) => {
          setTargetRunId(nextRunId);
          setSelectedRunId(nextRunId);
          ensureReceipt(nextRunId);
        }}
        onRestore={(runId) => void handleRestore(runId)}
        onExport={(runId) => void handleExport(runId)}
        undoBusyRunId={undoBusyRunId}
        exportBusyRunId={exportBusyRunId}
        undoDisabledGlobal={undoPhase === "starting"}
        undoErrorMessage={undoError?.message ?? null}
        exportErrorMessage={exportError?.message ?? null}
        lang={lang}
      />
    </section>
  );
}
