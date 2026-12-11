import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { H } from "../i18n/v2/history";
import * as rt from "../runtime";
import type { CandidateCompare, GuardDiffResult, UiLanguage } from "../types";
import { Button } from "../ui/Button";
import { Icon } from "../ui/icons";
import { Segmented } from "../ui/Segmented";
import { Sheet } from "../ui/Sheet";
import { Tag } from "../ui/Tag";
import { formatHistoryDateTime } from "../workspace/dates";
import { approvalModeLabel, historyProvenanceLine } from "../workspace/trust";
import {
  safeShortId,
  SOURCE_RUN_ID,
  type HistoryRevisionItem,
} from "./model";

export type HistoryDrawerMode = "compare" | "details";

export interface HistoryDrawerProps {
  open: boolean;
  mode: HistoryDrawerMode;
  onModeChange: (mode: HistoryDrawerMode) => void;
  onClose: () => void;
  sessionId: string;
  revisions: readonly HistoryRevisionItem[];
  selectedRunId: string | null;
  baseRunId: string;
  targetRunId: string;
  onBaseChange: (runId: string) => void;
  onTargetChange: (runId: string) => void;
  onRestore: (runId: string) => void;
  onExport: (runId: string) => void;
  undoBusyRunId: string | null;
  exportBusyRunId: string | null;
  undoDisabledGlobal: boolean;
  undoErrorMessage?: string | null;
  exportErrorMessage?: string | null;
  lang: UiLanguage;
}

const MAX_DIFF_ROWS = 24;

function ReceiptMetadata({
  item,
  lang,
}: {
  item: HistoryRevisionItem;
  lang: UiLanguage;
}) {
  const { runId, candidate, receipt, receiptCheck, revNum } = item;
  const approvedRaw = receipt?.approval?.resolvedUtc ?? null;
  const appliedRaw = receipt?.createdUtc ?? candidate.createdUtc ?? null;
  const planId = receipt?.planId ?? candidate.planId ?? null;
  const planHash = receipt?.planHash ?? null;
  const fileHash = receipt?.candidate?.sha256 ?? candidate.sha256 ?? null;
  const approver = receipt?.approval?.approver ?? null;
  const baseRun = receipt?.base?.runId ?? candidate.base?.runId ?? null;
  const reversedRun = receipt?.reverses?.runId ?? candidate.reverses?.runId ?? null;

  const provenance = historyProvenanceLine(
    {
      proposer:
        receipt?.proposer ??
        (typeof candidate.proposer === "string" ? candidate.proposer : null) ??
        receipt?.approval?.requestedBy ??
        null,
      provenance:
        receipt?.provenance ??
        (typeof candidate.provenance === "string" ? candidate.provenance : null) ??
        null,
      receiptCheck,
      acceptance: receipt?.checks?.acceptance ?? candidate.acceptance ?? null,
    },
    lang,
  );

  return (
    <div className="hs-provenance-card" data-testid={`history-drawer-receipt-${revNum}`}>
      <p className="hs-provenance-line" data-testid="history-drawer-provenance">
        {provenance}
      </p>
      <dl className="hs-meta-dl">
        <dt>{H.t("hist_meta_run_id", lang)}</dt>
        <dd>
          <code className="hs-mono" title={runId} data-testid="history-meta-run-id">
            {safeShortId(runId)}
          </code>
        </dd>
        {planId ? (
          <>
            <dt>{H.t("hist_meta_plan_id", lang)}</dt>
            <dd>
              <code className="hs-mono" title={planId} data-testid="history-meta-plan-id">
                {safeShortId(planId)}
              </code>
            </dd>
          </>
        ) : null}
        {planHash ? (
          <>
            <dt>{H.t("hist_meta_plan_hash", lang)}</dt>
            <dd>
              <code className="hs-mono" title={planHash} data-testid="history-meta-plan-hash">
                {safeShortId(planHash)}
              </code>
            </dd>
          </>
        ) : null}
        {fileHash ? (
          <>
            <dt>{H.t("hist_meta_file_hash", lang)}</dt>
            <dd>
              <code className="hs-mono" title={fileHash} data-testid="history-meta-file-hash">
                {safeShortId(fileHash)}
              </code>
            </dd>
          </>
        ) : null}
        <dt>{H.t("hist_meta_approval_method", lang)}</dt>
        <dd data-testid="history-meta-approval-method">{approvalModeLabel(lang)}</dd>
        <dt>{H.t("hist_meta_approved_at", lang)}</dt>
        <dd data-testid="history-meta-approved-at">
          {receipt
            ? formatHistoryDateTime(approvedRaw, lang, { useCaptureOverride: true })
            : H.t("hist_receipt_unavailable", lang)}
        </dd>
        <dt>{H.t("hist_meta_applied_at", lang)}</dt>
        <dd data-testid="history-meta-applied-at">
          {formatHistoryDateTime(appliedRaw, lang, { useCaptureOverride: true })}
        </dd>
        {approver ? (
          <>
            <dt>{H.t("hist_meta_approver", lang)}</dt>
            <dd data-testid="history-meta-approver">{approver}</dd>
          </>
        ) : null}
        {baseRun ? (
          <>
            <dt>{H.t("hist_meta_base_run", lang)}</dt>
            <dd>
              <code className="hs-mono" title={baseRun}>
                {safeShortId(baseRun)}
              </code>
            </dd>
          </>
        ) : null}
        {reversedRun ? (
          <>
            <dt>{H.t("hist_meta_reversed_run", lang)}</dt>
            <dd>
              <code className="hs-mono" title={reversedRun}>
                {safeShortId(reversedRun)}
              </code>
            </dd>
          </>
        ) : null}
      </dl>
    </div>
  );
}

export function HistoryDrawer({
  open,
  mode,
  onModeChange,
  onClose,
  sessionId,
  revisions,
  selectedRunId,
  baseRunId,
  targetRunId,
  onBaseChange,
  onTargetChange,
  onRestore,
  onExport,
  undoBusyRunId,
  exportBusyRunId,
  undoDisabledGlobal,
  undoErrorMessage,
  exportErrorMessage,
  lang,
}: HistoryDrawerProps) {
  const [compareBusy, setCompareBusy] = useState(false);
  const [compareResult, setCompareResult] = useState<CandidateCompare | null>(null);
  const [diffResult, setDiffResult] = useState<GuardDiffResult | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [receiptExpanded, setReceiptExpanded] = useState(true);

  const activeItem =
    revisions.find((r) => r.runId === (mode === "compare" ? targetRunId : selectedRunId)) ??
    revisions.find((r) => r.runId === selectedRunId) ??
    revisions[revisions.length - 1] ??
    null;

  useEffect(() => {
    if (!open || mode !== "compare" || !sessionId || !targetRunId || targetRunId === baseRunId) {
      setCompareBusy(false);
      setCompareResult(null);
      setDiffResult(null);
      setCompareError(null);
      return;
    }

    let cancelled = false;
    setCompareBusy(true);
    setCompareError(null);

    Promise.all([
      rt
        .compareCandidate(
          sessionId,
          targetRunId,
          baseRunId === SOURCE_RUN_ID ? { source: true } : { runId: baseRunId },
        )
        .catch(() => null),
      rt
        .guardDiff({
          sessionId,
          runId: targetRunId,
          againstRunId: baseRunId === SOURCE_RUN_ID ? null : baseRunId,
        })
        .catch(() => null),
    ])
      .then(([cmp, diff]) => {
        if (cancelled) return;
        setCompareResult(cmp);
        setDiffResult(diff);
        if (!cmp && !diff) {
          setCompareError(H.t("hist_error_compare", lang));
        }
      })
      .catch(() => {
        if (cancelled) return;
        setCompareError(H.t("hist_error_compare", lang));
      })
      .finally(() => {
        if (!cancelled) setCompareBusy(false);
      });

    return () => {
      cancelled = true;
    };
  }, [open, mode, sessionId, baseRunId, targetRunId, lang]);

  if (!open || !activeItem) return null;

  const title =
    mode === "compare"
      ? H.t("hist_drawer_compare_title", lang, [activeItem.revNum])
      : H.t("hist_drawer_details_title", lang, [activeItem.revNum]);

  const receiptBadgeLabel =
    activeItem.receiptCheck === "verified"
      ? H.t("hist_receipt_verified", lang)
      : activeItem.receiptCheck === "failed"
        ? H.t("hist_receipt_failed", lang)
        : H.t("hist_receipt_pending", lang);

  const regionStatusText = compareResult
    ? compareResult.regionsEqual === true
      ? H.t("hist_compare_regions_match", lang, [compareResult.regionsCompared])
      : compareResult.regionsEqual === false
        ? H.t("hist_compare_regions_diff", lang, [compareResult.regionsCompared])
        : H.t("hist_compare_regions_none", lang)
    : null;

  const footer = (
    <div className="hs-drawer-footer-actions">
      {activeItem.isInvertible ? (
        <Button
          variant="outline"
          size="sm"
          data-testid="history-drawer-restore"
          disabled={undoDisabledGlobal || undoBusyRunId === activeItem.runId}
          onClick={() => onRestore(activeItem.runId)}
        >
          {undoBusyRunId === activeItem.runId
            ? H.t("hist_action_restoring", lang)
            : H.t("hist_action_propose_restore", lang)}
        </Button>
      ) : activeItem.baseRunId && activeItem.baseRevNum !== null ? (
        <Button
          variant="outline"
          size="sm"
          data-testid="history-drawer-export-prev"
          disabled={exportBusyRunId === activeItem.baseRunId}
          onClick={() => onExport(activeItem.baseRunId!)}
        >
          {H.t("hist_action_export_revision", lang, [activeItem.baseRevNum])}
        </Button>
      ) : null}
      <Button
        variant="outline"
        size="sm"
        data-testid="history-drawer-export"
        disabled={exportBusyRunId === activeItem.runId}
        onClick={() => onExport(activeItem.runId)}
      >
        {exportBusyRunId === activeItem.runId
          ? H.t("hist_action_exporting", lang)
          : H.t("hist_action_export_revision", lang, [activeItem.revNum])}
      </Button>
    </div>
  );

  const drawerContent = (
    <div className="hs-drawer-host" data-testid="history-drawer-host">
      <Sheet
        open={open}
        onClose={onClose}
        placement="dialog"
        lang={lang}
        title={title}
        footer={footer}
        className="hs-drawer"
        data-testid="history-drawer"
      >
        <div className="hs-drawer-mode-bar">
          <Segmented<HistoryDrawerMode>
            ariaLabel={H.t("hist_drawer_mode_aria", lang)}
            value={mode}
            onChange={onModeChange}
            options={[
              { value: "compare", label: H.t("hist_tab_compare", lang) },
              { value: "details", label: H.t("hist_tab_details", lang) },
            ]}
          />
          <Tag
            tone={activeItem.receiptCheck === "failed" ? "attn" : "outline"}
            data-testid="history-drawer-receipt-status"
          >
            {receiptBadgeLabel}
          </Tag>
        </div>

        {!activeItem.isInvertible ? (
          <p className="hs-noninvertible" role="status" data-testid="history-drawer-noninvertible">
            {H.t("hist_noninvertible_notice", lang, [activeItem.deleteGuideCount])}
          </p>
        ) : null}

        {undoErrorMessage ? (
          <p className="hs-alert" role="alert" data-testid="history-drawer-undo-error">
            {undoErrorMessage}
          </p>
        ) : null}

        {exportErrorMessage ? (
          <p className="hs-alert" role="alert" data-testid="history-drawer-export-error">
            {exportErrorMessage}
          </p>
        ) : null}

        {mode === "compare" ? (
          <>
            <div className="hs-compare-controls">
              <label className="hs-select-field">
                <span className="hs-select-label">{H.t("hist_compare_base", lang)}</span>
                <select
                  className="hs-select"
                  data-testid="history-compare-base"
                  value={baseRunId}
                  onChange={(e) => onBaseChange(e.target.value)}
                >
                  <option value={SOURCE_RUN_ID}>{H.t("hist_source", lang)}</option>
                  {revisions.map((r) => (
                    <option key={r.runId} value={r.runId}>
                      {H.t("hist_revision", lang, [r.revNum])}
                    </option>
                  ))}
                </select>
              </label>

              <label className="hs-select-field">
                <span className="hs-select-label">{H.t("hist_compare_target", lang)}</span>
                <select
                  className="hs-select"
                  data-testid="history-compare-target"
                  value={targetRunId}
                  onChange={(e) => onTargetChange(e.target.value)}
                >
                  {revisions.map((r) => (
                    <option key={r.runId} value={r.runId}>
                      {H.t("hist_revision", lang, [r.revNum])}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {compareBusy ? (
              <p className="hs-note" data-testid="history-compare-loading">
                {H.t("hist_compare_loading", lang)}
              </p>
            ) : compareError ? (
              <p className="hs-alert" role="alert" data-testid="history-compare-error">
                {compareError}
              </p>
            ) : baseRunId === targetRunId ? (
              <p className="hs-note" data-testid="history-compare-same">
                {H.t("hist_compare_same", lang)}
              </p>
            ) : (
              <>
                <div className="hs-compare-summary" data-testid="history-compare-summary">
                  {diffResult ? (
                    <span>
                      {diffResult.changed.length > 0
                        ? H.t("hist_compare_changed", lang, [diffResult.changed.length])
                        : H.t("hist_compare_no_diff", lang)}
                    </span>
                  ) : null}
                  {regionStatusText ? (
                    <span data-testid="history-compare-region-status">
                      {diffResult ? "· " : ""}
                      {regionStatusText}
                    </span>
                  ) : null}
                </div>

                {diffResult && diffResult.changed.length > 0 ? (
                  <ul className="hs-diff-list" data-testid="history-compare-list">
                    {diffResult.changed.slice(0, MAX_DIFF_ROWS).map((row) => (
                      <li
                        key={row.paragraph}
                        className="hs-diff-card"
                        data-testid={`history-diff-para-${row.paragraph}`}
                      >
                        <div className="hs-diff-card-head">
                          {H.t("hist_compare_para", lang, [row.paragraph])}
                        </div>
                        <div className="hs-diff-card-body">
                          {row.before ? (
                            <div
                              className="hs-diff-before"
                              aria-label={H.t("hist_compare_before", lang)}
                            >
                              {row.before}
                            </div>
                          ) : null}
                          <div
                            className="hs-diff-after"
                            aria-label={H.t("hist_compare_after", lang)}
                          >
                            {row.after}
                          </div>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : null}

                {diffResult && diffResult.changed.length > MAX_DIFF_ROWS ? (
                  <p className="hs-note">
                    {H.t("hist_compare_more", lang, [diffResult.changed.length - MAX_DIFF_ROWS])}
                  </p>
                ) : null}

                {compareResult ? (
                  <dl className="hs-meta-dl" data-testid="history-compare-meta">
                    <dt>{H.t("hist_meta_region_status", lang)}</dt>
                    <dd>{regionStatusText}</dd>
                    <dt>{H.t("hist_compare_normalizer", lang)}</dt>
                    <dd>{compareResult.normalizer}</dd>
                  </dl>
                ) : null}
              </>
            )}

            <details
              className="hs-receipt-disclosure"
              open={receiptExpanded}
              onToggle={(e) => setReceiptExpanded((e.currentTarget as HTMLDetailsElement).open)}
              data-testid="history-drawer-receipt-toggle"
            >
              <summary className="hs-receipt-summary">
                <span>{H.t("hist_receipt_section", lang)}</span>
                <Icon name={receiptExpanded ? "chevronDown" : "chevronRight"} size={16} />
              </summary>
              <div className="hs-receipt-body">
                <ReceiptMetadata item={activeItem} lang={lang} />
              </div>
            </details>
          </>
        ) : (
          <ReceiptMetadata item={activeItem} lang={lang} />
        )}
      </Sheet>
    </div>
  );

  if (typeof document !== "undefined" && document.body) {
    return createPortal(drawerContent, document.body);
  }
  return drawerContent;
}
