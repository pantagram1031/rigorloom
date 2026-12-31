import * as legacyActions from "../actions";
import { wp3t } from "../i18n/v2/wp3";
import type { CanvasChangeDecision, PageViewMode } from "../model/page";
import {
  activeHeadTexts,
  cellKey,
  getState,
  headCandidate,
  queuedCellOpAt,
  queuedRunOpAt,
  setState,
  type QueuedOp,
} from "../store";
import type { GraphCell, InspectResult, RegionText, TextRun, UiLanguage } from "../types";
import { mapSpanReplacementToRuns, resolveCellRunEdit, type CellRunEdit } from "../run_map";
import { belowLabelEditAt } from "../model/belowLabel.ts";
import { readRegion } from "../runtime";
import { classifyCellEditMode } from "../workspace/fieldLabels";
import {
  canvas,
  getCanvasSlice,
  getPublishedChanges,
  recordCanvasDecisions,
  restoreCanvasDecision,
  setCanvasSlice,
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
    const opId = queuedCellOpAt(state, edit.table, edit.row, edit.col)?.opId;
    if (opId) {
      await legacyActions.undoQueuedOp(opId);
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
    if (queued) await legacyActions.undoQueuedOp(queued.opId);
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

async function queueCanvasEdit(op: QueuedOp, sessionId: string | null): Promise<QueuedOp> {
  const saved = legacyActions.upsertQueueOp(op);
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

const DEFAULT_REGION_CHUNK = 40;

function isOpRejected(opId: string, sessionId: string): boolean {
  const published = getPublishedChanges().find((c) => c.id === opId);
  if (published) return published.decision === "rejected";
  return getCanvasSlice(sessionId).decisions[opId]?.decision === "rejected";
}

function overlayPendingSetRunOps(
  atPara: number,
  baseRuns: readonly TextRun[],
  sessionId: string,
): TextRun[] {
  const state = getState();
  if (state.draft.sessionId && state.draft.sessionId !== sessionId) {
    return baseRuns.map((run) => ({ ...run }));
  }
  const pending = new Map<number, string>();
  for (const op of state.draft.ops) {
    if (op.kind !== "set_run" || op.atPara !== atPara) continue;
    if (isOpRejected(op.opId, sessionId)) continue;
    pending.set(op.run, op.text);
  }
  return baseRuns.map((run) => ({
    ...run,
    text: pending.get(run.index) ?? run.text,
  }));
}

function mergeParagraphRegions(
  existing: readonly RegionText[],
  incoming: readonly RegionText[],
): RegionText[] {
  const incomingByPara = new Map<number, RegionText>();
  for (const region of incoming) {
    if (typeof region.at_para === "number") {
      incomingByPara.set(region.at_para, region);
    }
  }
  if (incomingByPara.size === 0) return existing.slice();
  const seen = new Set<number>();
  const next = existing.map((region) => {
    if (typeof region.at_para === "number" && !region.addr && incomingByPara.has(region.at_para)) {
      seen.add(region.at_para);
      return incomingByPara.get(region.at_para)!;
    }
    return region;
  });
  for (const [atPara, region] of incomingByPara.entries()) {
    if (!seen.has(atPara)) next.push(region);
  }
  return next;
}

function cacheParagraphRegions(
  sessionId: string,
  runId: string | null,
  regions: readonly RegionText[],
): void {
  const paraRegions = regions.filter((r) => typeof r.at_para === "number");
  if (paraRegions.length === 0) return;
  const state = getState();
  if (state.activeSessionId !== sessionId) return;
  if (runId) {
    const key = `${sessionId}:${runId}`;
    const existingHead = state.headTexts?.[key];
    if (existingHead) {
      setState({
        headTexts: {
          ...state.headTexts,
          [key]: mergeParagraphRegions(existingHead, paraRegions),
        },
      });
      return;
    }
  }
  const existingTexts = state.texts?.[sessionId] ?? [];
  setState({
    texts: {
      ...state.texts,
      [sessionId]: mergeParagraphRegions(existingTexts, paraRegions),
    },
  });
}

async function fetchParagraphRegions(
  sessionId: string,
  atParas: readonly number[],
  runId: string | null,
): Promise<Map<number, RegionText>> {
  const unique = [...new Set(atParas)];
  const map = new Map<number, RegionText>();
  if (unique.length === 0) return map;
  const chunkSize =
    typeof legacyActions.REGION_CHUNK === "number" && legacyActions.REGION_CHUNK > 0
      ? legacyActions.REGION_CHUNK
      : DEFAULT_REGION_CHUNK;
  const collected: RegionText[] = [];
  for (let i = 0; i < unique.length; i += chunkSize) {
    if (getState().activeSessionId !== sessionId) break;
    const chunk = unique.slice(i, i + chunkSize).map((atPara) => ({ atPara }));
    try {
      const { regions } = await readRegion(sessionId, chunk, runId);
      for (const region of regions) {
        if (typeof region.at_para === "number") {
          map.set(region.at_para, region);
          collected.push(region);
        }
      }
    } catch {
      // Honest partial: keep successfully fetched chunks and skip refused ones.
    }
  }
  if (collected.length > 0) {
    cacheParagraphRegions(sessionId, runId, collected);
  }
  return map;
}

async function replaceParagraphSpans(
  sessionId: string,
  atPara: number,
  baseRuns: readonly TextRun[],
  spans: ReadonlyArray<{ matchStart: number; matchEnd: number }>,
  replacement: string,
): Promise<boolean> {
  if (baseRuns.length === 0 || spans.length === 0) return false;
  const workingRuns = overlayPendingSetRunOps(atPara, baseRuns, sessionId);
  const beforeMap = new Map(workingRuns.map((run) => [run.index, run.text]));
  const orderedSpans = [...spans].sort((a, b) => b.matchStart - a.matchStart);

  for (const span of orderedSpans) {
    const mapped = mapSpanReplacementToRuns(
      workingRuns,
      span.matchStart,
      span.matchEnd,
      replacement,
    );
    if (mapped.kind === "refused") {
      if (orderedSpans.length === 1) return false;
      continue;
    }
    for (const edit of mapped.edits) {
      const target = workingRuns.find((run) => run.index === edit.run);
      if (target) target.text = edit.text;
    }
  }

  const changedRuns = workingRuns.filter((run) => run.text !== beforeMap.get(run.index));
  if (changedRuns.length === 0) return false;

  for (const run of changedRuns) {
    if (getState().activeSessionId !== sessionId) return false;
    const baseRun = baseRuns.find((item) => item.index === run.index);
    const queued = queuedRunOpAt(getState(), atPara, run.index);
    const before = queued?.before ?? baseRun?.text ?? "";
    if (queued && run.text === before) {
      await legacyActions.undoQueuedOp(queued.opId);
    } else {
      await queueCanvasEdit(
        {
          opId: queued?.opId ?? `op-find-p${atPara}r${run.index}`,
          kind: "set_run",
          atPara,
          run: run.index,
          text: run.text,
          before,
          origin: "user",
        },
        sessionId,
      );
    }
  }

  return true;
}

async function replaceMatchText(
  match: FindMatchItem,
  after: string,
  replacement?: string,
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
      await legacyActions.undoQueuedOp(queued.opId);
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
      }, sessionId);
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
    }, sessionId);
    return true;
  }

  if (match.targetType === "para" && match.atPara !== undefined) {
    const runId = headCandidate(state)?.runId ?? null;
    const fetched = await fetchParagraphRegions(sessionId, [match.atPara], runId);
    if (getState().activeSessionId !== sessionId) return false;
    const baseRuns = fetched.get(match.atPara)?.runs ?? [];
    if (baseRuns.length === 0) return false;
    const effectiveRuns = overlayPendingSetRunOps(match.atPara, baseRuns, sessionId);
    const joined = effectiveRuns.map((r) => r.text).join("");
    const expectedMatched = match.text.slice(match.matchStart, match.matchEnd);
    if (joined.slice(match.matchStart, match.matchEnd) !== expectedMatched) {
      return false;
    }
    const replacementText =
      replacement ??
      after.slice(
        match.matchStart,
        after.length - (match.text.length - match.matchEnd),
      );
    return replaceParagraphSpans(
      sessionId,
      match.atPara,
      baseRuns,
      [{ matchStart: match.matchStart, matchEnd: match.matchEnd }],
      replacementText,
    );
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
    replacement,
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
  if (!sessionId) return 0;
  const seenCells = new Set<string>();
  const paraOrder: number[] = [];
  const seenParas = new Set<number>();
  let count = 0;

  for (const match of matches) {
    if (getState().activeSessionId !== sessionId) return count;
    if (match.targetType === "cell") {
      const target = cellKey(match.table ?? 0, match.row ?? 0, match.col ?? 0);
      if (seenCells.has(target)) continue;
      seenCells.add(target);
      if (await replaceMatchText(match, match.text.replace(pattern, () => replacement))) {
        count += 1;
      }
    } else if (match.targetType === "para" && match.atPara !== undefined) {
      if (!seenParas.has(match.atPara)) {
        seenParas.add(match.atPara);
        paraOrder.push(match.atPara);
      }
    }
  }

  if (paraOrder.length > 0 && getState().activeSessionId === sessionId) {
    const runId = headCandidate(getState())?.runId ?? null;
    const fetched = await fetchParagraphRegions(sessionId, paraOrder, runId);
    for (const atPara of paraOrder) {
      if (getState().activeSessionId !== sessionId) break;
      const baseRuns = fetched.get(atPara)?.runs ?? [];
      if (baseRuns.length === 0) continue;
      const effectiveRuns = overlayPendingSetRunOps(atPara, baseRuns, sessionId);
      const joined = effectiveRuns.map((r) => r.text).join("");
      const spans: Array<{ matchStart: number; matchEnd: number }> = [];
      for (const m of joined.matchAll(pattern)) {
        if (m.index === undefined) continue;
        spans.push({ matchStart: m.index, matchEnd: m.index + m[0].length });
      }
      if (spans.length === 0) continue;
      if (await replaceParagraphSpans(sessionId, atPara, baseRuns, spans, replacement)) {
        count += 1;
      }
    }
  }

  return count;
}
