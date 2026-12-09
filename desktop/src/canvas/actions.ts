import * as legacyActions from "../actions";
import { wp3t } from "../i18n/v2/wp3";
import type { CanvasChangeDecision, PageViewMode } from "../model/page";
import {
  activeHeadTexts,
  cellKey,
  getState,
  headCandidate,
  opTargetId,
  queuedCellOpAt,
  queuedRunOpAt,
  setState,
  showToast,
  upsertQueuedOp,
  type QueuedOp,
} from "../store";
import type { GraphCell, InspectResult, RegionText, TextRun, UiLanguage } from "../types";
import { resolveCellRunEdit, type CellRunEdit } from "../run_map";
import { belowLabelEditAt } from "../model/belowLabel.ts";
import { readRegion } from "../runtime";
import { classifyCellEditMode } from "../workspace/fieldLabels";
import {
  canvas,
  getCanvasSlice,
  getPublishedChanges,
  popCanvasHistoryStep,
  pushCanvasHistory,
  recordCanvasDecisions,
  restoreCanvasDecision,
  setCanvasSlice,
  withCanvasHistoryMutation,
  type QueueHistoryChange,
} from "./controller";

function autoCharPr(
  seat: { scriptAnomaly?: boolean; charPrSuggested?: string } | null | undefined,
  declared: string | undefined,
): string | undefined {
  if (declared) return declared;
  if (seat?.scriptAnomaly && seat.charPrSuggested) {
    return seat.charPrSuggested;
  }
  return undefined;
}

function graphCellAt(
  inspect: InspectResult | null | undefined,
  table: number,
  row: number,
  col: number,
): GraphCell | null {
  const tbl = inspect?.graph.tables.find((t) => t.index === table);
  return tbl?.cells.find((c) => c.addr.row === row && c.addr.col === col) ?? null;
}

function resolveCellLeadInfo(
  inspect: InspectResult | null | undefined,
  table: number,
  row: number,
  col: number,
): { hasObject: boolean; leadPara: number | null; leadParas: number[] } {
  const seat = legacyActions.seatAt(inspect ?? null, table, row, col);
  const gcell = graphCellAt(inspect, table, row, col);
  const hasObject = Boolean(seat?.hasObject ?? gcell?.hasObject);
  if (!hasObject) {
    return { hasObject: false, leadPara: null, leadParas: [] };
  }
  const rawParas = seat?.leadParas ?? gcell?.leadParas;
  const rawLead = seat?.leadPara !== undefined ? seat.leadPara : gcell?.leadPara;
  const leadParas = Array.isArray(rawParas)
    ? rawParas.filter((p): p is number => typeof p === "number" && Number.isInteger(p) && p >= 0)
    : typeof rawLead === "number" && Number.isInteger(rawLead) && rawLead >= 0
      ? [rawLead]
      : [];
  const leadPara =
    typeof rawLead === "number" && Number.isInteger(rawLead) && rawLead >= 0
      ? rawLead
      : leadParas[0] ?? null;
  return { hasObject: true, leadPara, leadParas };
}

/**
 * Open ANY table cell for in-place typing. Every cell is typable (`D1` Calls):
 * never emits a refusal when a cell already contains text or is `static`/`guide`.
 * If every paragraph in the cell holds an object (`hasObject && leadPara === null`),
 * opens in read-only state and reports why in the status bar.
 */
export function beginCellEditV2(
  table: number,
  row: number,
  col: number,
  options?: {
    multiline?: boolean;
    inspect?: InspectResult | null;
    texts?: RegionText[];
    /** The cell's whole text, read for this edit (see below). */
    fullText?: string;
    runs?: TextRun[];
  },
): boolean {
  const state = getState();
  const sessionId = state.activeSessionId;
  const inspect = options?.inspect ?? (sessionId ? state.inspects[sessionId] ?? null : null);
  const texts = activeHeadTexts(state) ?? options?.texts ?? (sessionId ? state.texts[sessionId] ?? [] : []);
  const queued = queuedCellOpAt(state, table, row, col);
  const key = cellKey(table, row, col);
  // Until the cell's text is read, only the graph's cut-short preview is
  // known. An editor opened on it would write that preview back over the
  // rest of the cell, so the editor opens once the whole text is read.
  const cellRegion = texts.find((r) => (r.table ?? 0) === table &&
    r.addr?.row === row && r.addr?.col === col);
  const hasRegionText = cellRegion?.text !== undefined;
  if (options?.fullText === undefined && !queued && !hasRegionText && sessionId &&
      graphCellAt(inspect, table, row, col)?.truncated) {
    setState({ selection: { kind: "cell", table, row, col } });
    setCanvasSlice({ selectedSeatKey: key, statusNotice: wp3t("cell_text_loading", state.language) });
    void readCellRegion(sessionId, table, row, col).then((region) => {
      const now = getState();
      const sel = now.selection;
      if (now.activeSessionId !== sessionId || now.inlineEdit || sel?.kind !== "cell" ||
          sel.table !== table || sel.row !== row || sel.col !== col) return;
      if (region === null) {
        setCanvasSlice({ statusNotice: wp3t("cell_text_unread", now.language) });
        return;
      }
      beginCellEditV2(table, row, col, { ...options, fullText: region.text, runs: region.runs });
    });
    return true;
  }
  const seat = legacyActions.seatAt(inspect, table, row, col);
  const { hasObject, leadPara, leadParas } = resolveCellLeadInfo(inspect, table, row, col);
  const isObjectOnlyReadOnly = hasObject && leadPara === null;
  const readOnlyMessage = isObjectOnlyReadOnly
    ? wp3t("cell_object_only_readonly", state.language)
    : undefined;
  const baseText =
    options?.fullText ??
    (queued?.kind === "replace_at_cell" && queued.run !== undefined
      ? legacyActions.seatText(inspect, texts, table, row, col)
      : queued?.before ?? legacyActions.seatText(inspect, texts, table, row, col));
  const isStatic = !seat;
  const multiline =
    Boolean(options?.multiline) ||
    (queued?.kind === "fill_cell" && queued.lines !== undefined) ||
    Boolean(queued?.text.includes("\n")) ||
    baseText.includes("\n");
  const runs = options?.runs ?? cellRegion?.runs;

  setCanvasSlice({
    selectedSeatKey: key,
    statusNotice: readOnlyMessage ?? null,
  });

  setState({
    selection: { kind: "cell", table, row, col },
    inlineEdit: {
      kind: "cell",
      table,
      row,
      col,
      ...(hasObject ? { leadPara, leadParas } : {}),
      ...(isObjectOnlyReadOnly ? { readOnly: true, readOnlyMessage } : {}),
      ...(runs ? { runs } : {}),
      before: baseText,
      charPr: autoCharPr(seat, queued?.charPr),
      opId: queued?.opId ?? null,
      replaceExisting: isStatic || baseText.trim().length > 0,
      multiline,
    },
  });
  return true;
}

export interface CommitCellEditResult {
  committed: boolean;
  op?: QueuedOp;
  modeLabelKey?: "fill_cell" | "replace_at_cell:append" | "replace_at_cell:replace";
  hasFormText?: boolean;
  bodyStyleMatched?: boolean;
}

/**
 * Commit an in-place cell edit. The engine overlay may stay open through
 * its debounced commit while the new raster is still being drawn.
 */
/** A cell's whole text and runs on the head the editor shows, or null if it cannot be read. */
async function readCellRegion(
  sessionId: string,
  table: number,
  row: number,
  col: number,
): Promise<{ text: string; runs?: TextRun[] } | null> {
  try {
    const runId = headCandidate(getState())?.runId ?? null;
    const { regions } = await readRegion(sessionId, [{ table, row, col }], runId);
    const region = regions.find((item) => (item.table ?? 0) === table &&
      item.addr?.row === row && item.addr?.col === col);
    return typeof region?.text === "string" ? { text: region.text, runs: region.runs } : null;
  } catch {
    return null;
  }
}

/**
 * The run of a one-paragraph cell that a whole-cell edit changes, read from
 * the head the editor shows. Any failure to read leaves the edit a whole-cell
 * edit.
 */
async function cellRunEdit(
  sessionId: string | null,
  edit: { table: number; row: number; col: number },
  before: string,
  after: string,
): Promise<CellRunEdit> {
  if (!sessionId || before.includes("\n") || after.includes("\n")) return { kind: "none" };
  try {
    const runId = headCandidate(getState())?.runId ?? null;
    const { regions } = await readRegion(sessionId, [{ table: edit.table, row: edit.row, col: edit.col }], runId);
    const region = regions.find((item) => (item.table ?? 0) === edit.table &&
      item.addr?.row === edit.row && item.addr?.col === edit.col);
    return resolveCellRunEdit(before, after, region?.runs ?? []);
  } catch {
    return { kind: "none" };
  }
}

export async function commitCellEditV2(
  nextValue: string,
  options?: {
    inspect?: InspectResult | null;
    keepOpen?: boolean;
  },
): Promise<CommitCellEditResult> {
  const state = getState();
  const edit = state.inlineEdit;
  if (!edit || edit.kind !== "cell") {
    return { committed: false };
  }
  if (edit.readOnly) {
    if (!options?.keepOpen) {
      setState({ inlineEdit: null, sawComposition: false });
    }
    return { committed: false };
  }

  setState({
    ...(options?.keepOpen ? {} : { inlineEdit: null }),
    lastCommit: { value: nextValue, composed: state.sawComposition },
    sawComposition: false,
  });

  const before = edit.before;
  if (nextValue === before || (before.trim().length === 0 && nextValue === "")) {
    const prev = queuedCellOpAt(state, edit.table, edit.row, edit.col);
    if (prev) {
      await removeCanvasEdit(prev, state.activeSessionId);
    }
    return { committed: false };
  }

  const sessionId = state.activeSessionId;
  const inspect = options?.inspect ?? (sessionId ? state.inspects[sessionId] ?? null : null);
  const seat = legacyActions.seatAt(inspect, edit.table, edit.row, edit.col);
  const leadInfo = resolveCellLeadInfo(inspect, edit.table, edit.row, edit.col);
  const leadPara = edit.leadPara !== undefined ? edit.leadPara : leadInfo.leadPara;
  if (leadInfo.hasObject && leadPara === null) {
    return { committed: false };
  }
  const resolvedCharPr = autoCharPr(seat, edit.charPr);
  const classification = classifyCellEditMode(before, nextValue);
  const opId =
    edit.opId ?? `op-t${edit.table}r${edit.row}c${edit.col}`;

  let nextOp: QueuedOp;
  let modeLabelKey: CommitCellEditResult["modeLabelKey"];
  let runEdit: CellRunEdit = { kind: "none" };
  // A printed cell whose label sits at the top (T273) gets a value on the
  // lines under it: the fill keeps the label and writes only below it (T271).
  // Other cells keep the edit of their own text.
  const underLabel = seat
    ? null
    : belowLabelEditAt(inspect, edit.table, edit.row, edit.col, before, nextValue);

  if (underLabel) {
    modeLabelKey = "fill_cell";
    nextOp = {
      opId,
      kind: "fill_cell",
      table: edit.table,
      row: edit.row,
      col: edit.col,
      text: underLabel.text,
      belowLabel: underLabel.belowLabel,
      before,
      origin: "user",
    };
  } else if (classification.kind === "fill_cell") {
    modeLabelKey = "fill_cell";
    nextOp = {
      opId,
      kind: "fill_cell",
      table: edit.table,
      row: edit.row,
      col: edit.col,
      text: nextValue,
      ...(nextValue.includes("\n") ? { lines: nextValue.split(/\r?\n/) } : {}),
      ...(resolvedCharPr ? { charPr: resolvedCharPr } : {}),
      before,
      origin: "user",
    };
  } else if ((runEdit = await cellRunEdit(sessionId, edit, before, nextValue)).kind === "run") {
    // A cell whose text is split into runs of different character shapes: only
    // the run that changed is rewritten, so the others keep their shapes.
    modeLabelKey = "replace_at_cell:replace";
    nextOp = {
      opId,
      kind: "replace_at_cell",
      table: edit.table,
      row: edit.row,
      col: edit.col,
      run: runEdit.run,
      text: runEdit.text,
      mode: "replace",
      expect: runEdit.runText,
      ...(resolvedCharPr ? { charPr: resolvedCharPr } : {}),
      before,
      runStart: runEdit.runStart,
      origin: "user",
    };
  } else {
    const isAppend =
      classification.mode === "append" && nextValue.startsWith(before);
    const opMode = isAppend ? "append" : "replace";
    const opText = isAppend ? nextValue.slice(before.length) : nextValue;
    modeLabelKey = isAppend ? "replace_at_cell:append" : "replace_at_cell:replace";
    nextOp = {
      opId,
      kind: "replace_at_cell",
      table: edit.table,
      row: edit.row,
      col: edit.col,
      text: opText,
      mode: opMode,
      ...(before ? { expect: before } : {}),
      ...(resolvedCharPr ? { charPr: resolvedCharPr } : {}),
      before,
      origin: "user",
    };
  }

  const queued = await queueCanvasEdit(nextOp, sessionId);

  return {
    committed: true,
    op: queued,
    modeLabelKey,
    hasFormText: classification.hasFormText,
    bodyStyleMatched: Boolean(resolvedCharPr && seat?.scriptAnomaly),
  };
}

export async function commitEngineRunEdit(value: string, text: string, keepOpen: boolean): Promise<void> {
  const state = getState();
  const edit = state.inlineEdit;
  if (edit?.kind !== "run") return;
  setState({
    ...(keepOpen ? {} : { inlineEdit: null }),
    lastCommit: { value, composed: state.sawComposition },
    sawComposition: false,
  });
  const queued = queuedRunOpAt(state, edit.atPara, edit.run);
  if (text === edit.before) {
    if (queued) await removeCanvasEdit(queued, state.activeSessionId);
    return;
  }
  await queueCanvasEdit({
    kind: "set_run", opId: queued?.opId ?? `op-p${edit.atPara}r${edit.run}`,
    atPara: edit.atPara, run: edit.run, text, before: edit.before, origin: "user",
  }, state.activeSessionId);
}

/**
 * Show honest status-bar notice when a user clicks an uneditable paragraph
 * (`D1 §3(b) 3`: `이 문단은 아직 화면에서 고칠 수 없습니다`).
 */
export function notifyParagraphNotEditable(language: UiLanguage = getState().language): void {
  setCanvasSlice({ statusNotice: wp3t("para_not_editable_status", language) });
}

export function clearCanvasStatusNotice(): void {
  setCanvasSlice({ statusNotice: null });
}

/**
 * Decide a pending change (`accepted` | `rejected` | `pending`), pushing onto
 * the per-document decision undo stack. Accepting advances selection to the next
 * undecided change (`D1 §3(c) 7`).
 */
export function decideCanvasItem(
  itemId: string,
  decision: CanvasChangeDecision,
): void {
  const changes = getPublishedChanges();
  const target = changes.find((c) => c.id === itemId);
  if (!target || (target.isStale && decision !== "pending") || target.decision === decision) return;

  recordCanvasDecisions([target], decision);
  if (decision === "accepted") {
    const idx = changes.indexOf(target);
    const next = changes.slice(idx + 1).find((c) => c.decision === "pending") ??
      changes.slice(0, idx).find((c) => c.decision === "pending");
    if (next) canvas.select(next.id);
  }
}

export function undoCanvasDecision(): boolean {
  const changes = getPublishedChanges();
  if (changes.some((change) => change.isStale)) return false;
  const id = restoreCanvasDecision(changes);
  if (!id) return false;
  canvas.select(id);
  return true;
}

function queueAddress(op: QueuedOp): string {
  if (op.kind === "fill_cell" || op.kind === "replace_at_cell") {
    return cellKey(op.table, op.row, op.col);
  }
  return opTargetId(op);
}

function formatQueueTargetLabel(op: QueuedOp | null, language: UiLanguage): string | null {
  if (!op) return null;
  if (op.kind === "fill_cell" || op.kind === "replace_at_cell") {
    return wp3t("seat_location_no_page", language, [op.table + 1, op.row + 1, op.col + 1]);
  }
  return null;
}

function selectQueueTarget(op: QueuedOp | null, sessionId: string | null): void {
  if (!op || !sessionId) return;
  if (op.kind === "fill_cell" || op.kind === "replace_at_cell") {
    setCanvasSlice(
      {
        selectedSeatKey: cellKey(op.table, op.row, op.col),
        selectedChangeId: op.opId,
      },
      sessionId,
    );
  } else {
    setCanvasSlice({ selectedChangeId: op.opId }, sessionId);
  }
}

async function applyQueueHistoryChanges(
  changes: readonly QueueHistoryChange[],
  direction: "undo" | "redo",
  sessionId: string | null,
): Promise<void> {
  const ordered = direction === "undo" ? [...changes].reverse() : changes;
  await withCanvasHistoryMutation(async () => {
    if (typeof legacyActions.replaceQueueOps === "function") {
      let ops = getState().draft.ops.slice();
      let rewritten = false;
      for (const change of ordered) {
        const targetOp = direction === "undo" ? change.prev : change.next;
        const removedOp = direction === "undo" ? change.next : change.prev;
        if (targetOp) {
          const result = upsertQueuedOp(ops, { ...targetOp });
          ops = result.ops;
          if (result.replaced.some((item) => item.origin === "agent")) rewritten = true;
        } else if (removedOp) {
          const addr = queueAddress(removedOp);
          ops = ops.filter((item) => {
            const match = queueAddress(item) === addr || item.opId === removedOp.opId;
            if (match && item.origin === "agent") rewritten = true;
            return !match;
          });
        }
      }
      await legacyActions.replaceQueueOps(ops, { rewritten });
    } else {
      for (const change of ordered) {
        const targetOp = direction === "undo" ? change.prev : change.next;
        const removedOp = direction === "undo" ? change.next : change.prev;
        if (targetOp) {
          await legacyActions.upsertQueueOp({ ...targetOp });
        } else if (removedOp) {
          const existing = getState().draft.ops.find(
            (item) => queueAddress(item) === queueAddress(removedOp) || item.opId === removedOp.opId,
          );
          if (existing) {
            if (typeof legacyActions.removeOp === "function") {
              await legacyActions.removeOp(existing.opId);
            } else {
              await legacyActions.undoQueuedOp(existing.opId);
            }
          }
        }
      }
    }
  });

  const focusChange = ordered[ordered.length - 1];
  const focusOp = direction === "undo" ? focusChange?.prev : focusChange?.next;
  if (focusOp) {
    selectQueueTarget(focusOp, sessionId);
  }
}

export function canUndoCanvasHistory(sessionId?: string | null): boolean {
  return getCanvasSlice(sessionId).historyUndoStack.length > 0;
}

export function canRedoCanvasHistory(sessionId?: string | null): boolean {
  return getCanvasSlice(sessionId).historyRedoStack.length > 0;
}

async function runCanvasHistoryStep(direction: "undo" | "redo"): Promise<boolean> {
  const state = getState();
  const sessionId = state.activeSessionId;
  if (!sessionId) return false;
  const changes = getPublishedChanges();
  const step = popCanvasHistoryStep(direction, changes, sessionId);
  if (!step) return false;

  const lang = state.language;
  if (step.entry.kind === "decision") {
    if (step.restoredDecisionId) {
      canvas.select(step.restoredDecisionId);
    }
    if (typeof showToast === "function") {
      showToast(
        wp3t(direction === "undo" ? "history_undo_decision" : "history_redo_decision", lang),
        2000,
      );
    }
    return true;
  }

  await applyQueueHistoryChanges(step.entry.changes, direction, sessionId);
  if (typeof showToast === "function") {
    if (step.entry.kind === "batch") {
      showToast(
        wp3t(
          direction === "undo" ? "history_undo_batch" : "history_redo_batch",
          lang,
          [step.entry.changes.length],
        ),
        2200,
      );
    } else {
      const sample = step.entry.changes[0]?.next ?? step.entry.changes[0]?.prev ?? null;
      const label = formatQueueTargetLabel(sample, lang);
      const message = label
        ? wp3t(direction === "undo" ? "history_undo_edit" : "history_redo_edit", lang, [label])
        : wp3t(
            direction === "undo" ? "history_undo_edit_generic" : "history_redo_edit_generic",
            lang,
          );
      showToast(message, 2200);
    }
  }
  return true;
}

export function undoCanvasHistory(): Promise<boolean> {
  return runCanvasHistoryStep("undo");
}

export function redoCanvasHistory(): Promise<boolean> {
  return runCanvasHistoryStep("redo");
}

const VIEW_CYCLE: readonly PageViewMode[] = ["marks", "clean", "base"];

export function cycleCanvasView(): PageViewMode {
  const cur = getCanvasSlice().view;
  const next = VIEW_CYCLE[(VIEW_CYCLE.indexOf(cur) + 1) % VIEW_CYCLE.length];
  canvas.setView(next);
  return next;
}

export function stepCanvasChange(delta: -1 | 1): string | null {
  const changes = getPublishedChanges();
  if (changes.length === 0) return null;
  const slice = getCanvasSlice();
  const idx = changes.findIndex((c) => c.id === slice.selectedChangeId);
  const start = idx >= 0 ? idx : 0;
  const nextIdx = (start + delta + changes.length) % changes.length;
  const nextId = changes[nextIdx].id;
  canvas.select(nextId);
  return nextId;
}

export function fitCanvasWidth(): void {
  setCanvasSlice({ pageFit: "width", narrowReadZoom: false });
}

export function fitCanvasPage(): void {
  setCanvasSlice({ pageFit: "page", narrowReadZoom: false });
}

export function stepCanvasZoom(delta: number): void {
  const slice = getCanvasSlice();
  const next = Math.min(2.0, Math.max(0.5, Math.round((slice.zoom + delta) * 100) / 100));
  setCanvasSlice({ pageFit: "free", zoom: next });
}

export function setCanvasZoom(zoom: number): void {
  const next = Math.min(2.0, Math.max(0.5, Math.round(zoom * 100) / 100));
  setCanvasSlice({ pageFit: "free", zoom: next });
}

export function toggleNarrowReadZoom(): void {
  setCanvasSlice((prev) => ({
    ...prev,
    narrowReadZoom: !prev.narrowReadZoom,
  }));
}

export function triggerApprovalDryAnimation(durationMs = 400): void {
  setCanvasSlice({ drying: true });
  if (typeof window !== "undefined") {
    window.setTimeout(() => {
      setCanvasSlice({ drying: false });
    }, durationMs);
  }
}

export interface FindMatchItem {
  id: string;
  targetType: "cell" | "para";
  cellKey?: string;
  table?: number;
  row?: number;
  col?: number;
  atPara?: number;
  run?: number;
  label: string;
  locationLabel: string;
  text: string;
  matchStart: number;
  matchEnd: number;
}

interface QueueCanvasEditOptions {
  batchCollector?: QueueHistoryChange[];
}

async function removeCanvasEdit(
  prev: QueuedOp,
  sessionId: string | null,
  options?: QueueCanvasEditOptions,
): Promise<void> {
  const prevSnapshot = { ...prev };
  await withCanvasHistoryMutation(async () => {
    if (typeof legacyActions.removeOp === "function") {
      await legacyActions.removeOp(prev.opId);
    } else {
      await legacyActions.undoQueuedOp(prev.opId);
    }
  });
  const change: QueueHistoryChange = { prev: prevSnapshot, next: null };
  if (options?.batchCollector) {
    options.batchCollector.push(change);
  } else if (sessionId) {
    pushCanvasHistory({ kind: "edit", changes: [change] }, sessionId);
  }
}

async function queueCanvasEdit(
  op: QueuedOp,
  sessionId: string | null,
  options?: QueueCanvasEditOptions,
): Promise<QueuedOp> {
  const beforeState = getState();
  const existing = op.kind === "fill_cell" || op.kind === "replace_at_cell"
    ? queuedCellOpAt(beforeState, op.table, op.row, op.col)
    : op.kind === "set_run" ? queuedRunOpAt(beforeState, op.atPara, op.run) : null;
  const prevSnapshot = existing ? { ...existing } : null;

  const saved = await legacyActions.upsertQueueOp(op);
  const nextSnapshot = { ...saved };

  const change: QueueHistoryChange = { prev: prevSnapshot, next: nextSnapshot };
  if (options?.batchCollector) {
    options.batchCollector.push(change);
  } else if (sessionId) {
    pushCanvasHistory({ kind: "edit", changes: [change] }, sessionId);
  }

  // The runtime proposal settles asynchronously. The store publishes the queue
  // before that request, so selection and its decision stay with this edit.
  const state = getState();
  const queued = op.kind === "fill_cell" || op.kind === "replace_at_cell"
    ? queuedCellOpAt(state, op.table, op.row, op.col)
    : op.kind === "set_run" ? queuedRunOpAt(state, op.atPara, op.run) : null;
  if (sessionId && queued) {
    setCanvasSlice({ selectedChangeId: queued.opId }, sessionId);
  }
  return saved;
}

async function replaceMatchText(
  match: FindMatchItem,
  after: string,
  options?: QueueCanvasEditOptions,
): Promise<boolean> {
  const state = getState();
  const sessionId = state.activeSessionId;
  if (!sessionId || after === match.text) return false;

  if (match.targetType === "cell" && match.table !== undefined && match.row !== undefined && match.col !== undefined) {
    const { table, row, col } = match;
    const queued = queuedCellOpAt(state, table, row, col);
    const inspect = state.inspects[sessionId] ?? null;
    const texts = activeHeadTexts(state) ?? state.texts[sessionId] ?? [];
    const before =
      queued && !(queued.kind === "replace_at_cell" && queued.run !== undefined)
        ? queued.before
        : legacyActions.seatText(inspect, texts, table, row, col);
    const seat = legacyActions.seatAt(inspect, table, row, col);
    const charPr = autoCharPr(seat, queued?.charPr);
    if (after === before && queued) {
      await removeCanvasEdit(queued, sessionId, options);
      return true;
    }
    // A replacement under a printed label keeps the label (T274).
    const underLabel = seat ? null : belowLabelEditAt(inspect, table, row, col, before, after);
    if (underLabel) {
      await queueCanvasEdit({
        opId: `op-find-t${table}r${row}c${col}`,
        kind: "fill_cell",
        table, row, col,
        text: underLabel.text,
        belowLabel: underLabel.belowLabel,
        before,
        origin: "user",
      }, sessionId, options);
      return true;
    }
    await queueCanvasEdit({
      opId: `op-find-t${table}r${row}c${col}`,
      table, row, col, text: after, before,
      origin: "user",
      ...(charPr ? { charPr } : {}),
      ...(before
        ? { kind: "replace_at_cell", mode: "replace", expect: before }
        : { kind: "fill_cell", ...(after.includes("\n") ? { lines: after.split(/\r?\n/) } : {}) }),
    }, sessionId, options);
    return true;
  }

  if (match.targetType === "para" && match.atPara !== undefined) {
    const run = match.run ?? 0;
    const queued = queuedRunOpAt(state, match.atPara, run);
    await queueCanvasEdit({
      opId: `op-find-p${match.atPara}r${run}`,
      kind: "set_run",
      atPara: match.atPara,
      run,
      text: after,
      before: queued?.before ?? match.text,
      origin: "user",
    }, sessionId, options);
    return true;
  }

  return false;
}

export function findTextPattern(query: string): RegExp {
  return new RegExp(query.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "giu");
}

export function replaceFindMatch(
  match: FindMatchItem,
  query: string,
  replacement: string,
): Promise<boolean> {
  const matched = match.text.slice(match.matchStart, match.matchEnd);
  if (!query.trim() || !matched || findTextPattern(query).exec(matched)?.[0] !== matched) {
    return Promise.resolve(false);
  }
  return replaceMatchText(
    match,
    match.text.slice(0, match.matchStart) + replacement + match.text.slice(match.matchEnd),
  );
}

export async function replaceAllFindMatches(
  matches: readonly FindMatchItem[],
  query: string,
  replacement: string,
): Promise<number> {
  const needle = query.trim();
  if (!needle) return 0;
  const pattern = findTextPattern(needle);
  const sessionId = getState().activeSessionId;
  const seen = new Set<string>();
  const batchCollector: QueueHistoryChange[] = [];
  let count = 0;

  for (const match of matches) {
    if (getState().activeSessionId !== sessionId) break;
    const target = match.targetType === "cell"
      ? cellKey(match.table ?? 0, match.row ?? 0, match.col ?? 0)
      : `p:${match.atPara}#${match.run ?? 0}`;
    if (seen.has(target)) continue;
    seen.add(target);
    if (
      await replaceMatchText(
        match,
        match.text.replace(pattern, () => replacement),
        { batchCollector },
      )
    ) {
      count += 1;
    }
  }
  if (sessionId && batchCollector.length > 0) {
    pushCanvasHistory({ kind: "batch", changes: batchCollector }, sessionId);
  }
  return count;
}
