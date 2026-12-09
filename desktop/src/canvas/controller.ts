import { useSyncExternalStore } from "react";

import type {
  CanvasChangeDecision,
  CanvasChangeRef,
  PageFit,
  PageSource,
  PageViewMode,
} from "../model/page";
import { recordDecision, type DecisionRecord } from "../model/changes";
import type { RasterSource } from "../model/enginePage";
import {
  activeSession,
  defineDocSlice,
  EMPTY_DRAFT,
  getState,
  headCandidate,
  subscribeWorkspace,
  type Draft,
  type QueuedOp,
  type WorkspaceState,
} from "../store";

export const CANVAS_HISTORY_LIMIT = 256;

export interface QueueHistoryChange {
  prev: QueuedOp | null;
  next: QueuedOp | null;
}

export interface DecisionHistoryChange {
  itemId: string;
  contentHash: string;
  prev: DecisionRecord | undefined;
  next: DecisionRecord;
}

export type CanvasHistoryEntry =
  | {
      kind: "edit";
      changes: readonly QueueHistoryChange[];
    }
  | {
      kind: "batch";
      changes: readonly QueueHistoryChange[];
    }
  | {
      kind: "decision";
      changes: readonly DecisionHistoryChange[];
    };

export interface CanvasDocSlice {
  view: PageViewMode;
  selectedChangeId: string | null;
  selectedSeatKey: string | null;
  hoveredSeatKey: string | null;
  hoveredSeatLabel: string | null;
  decisions: Record<string, DecisionRecord>;
  historyUndoStack: CanvasHistoryEntry[];
  historyRedoStack: CanvasHistoryEntry[];
  historyBoundHash: string | null;
  pageFit: PageFit;
  zoom: number;
  effectiveZoomPct: number | null;
  page: number;
  pageCount: number;
  rasterSource: RasterSource | null;
  rasterApprox: boolean;
  fontRefresh: number;
  findRequest: "find" | "replace" | 1 | -1 | null;
  findQuery: string;
  replaceQuery: string;
  activeFindIndex: number;
  activeFindCellKey: string | null;
  drying: boolean;
  statusNotice: string | null;
  narrowReadZoom: boolean;
}

export const INITIAL_CANVAS_SLICE: CanvasDocSlice = {
  view: "marks",
  selectedChangeId: null,
  selectedSeatKey: null,
  hoveredSeatKey: null,
  hoveredSeatLabel: null,
  decisions: {},
  historyUndoStack: [],
  historyRedoStack: [],
  historyBoundHash: null,
  pageFit: "width",
  zoom: 1,
  effectiveZoomPct: null,
  page: 1,
  pageCount: 1,
  rasterSource: null,
  rasterApprox: false,
  fontRefresh: 0,
  findRequest: null,
  findQuery: "",
  replaceQuery: "",
  activeFindIndex: 0,
  activeFindCellKey: null,
  drying: false,
  statusNotice: null,
  narrowReadZoom: false,
};

export const canvasSlice = defineDocSlice<CanvasDocSlice>(
  "canvas.page",
  INITIAL_CANVAS_SLICE,
);

export function useCanvasSlice(sessionId?: string | null): CanvasDocSlice {
  return canvasSlice.use(sessionId);
}

export function getCanvasSlice(sessionId?: string | null): CanvasDocSlice {
  return canvasSlice.get(sessionId);
}

export function setCanvasSlice(
  patch: Partial<CanvasDocSlice> | ((prev: CanvasDocSlice) => CanvasDocSlice),
  sessionId?: string | null,
): void {
  const previous = canvasSlice.get(sessionId);
  const next = typeof patch === "function" ? patch(previous) : patch;
  if (next !== previous) canvasSlice.set(sessionId, next);
}

type DecidableChange = Pick<CanvasChangeRef, "id" | "contentHash" | "decision"> & {
  isStale?: boolean;
};

let applyingHistoryDepth = 0;
let lastObservedSessionId: string | null = null;
const lastObservedBySession = new Map<
  string,
  { headRunId: string | null; draft: Draft | null; boundHash: string | null }
>();

function resolveHistoryBoundHash(state: WorkspaceState, sessionId: string | null): string | null {
  if (!sessionId) return null;
  const draftHash = state.draft?.sessionId === sessionId ? state.draft.boundSha256 ?? null : null;
  if (draftHash) return draftHash;
  if (state.activeSessionId === sessionId) {
    const headSha = typeof headCandidate === "function" ? headCandidate(state)?.sha256 ?? null : null;
    if (headSha) return headSha;
    const sessionSha = typeof activeSession === "function" ? activeSession(state)?.source?.sha256 ?? null : null;
    if (sessionSha) return sessionSha;
  }
  const session = state.sessions?.find((s) => s.sessionId === sessionId);
  return session?.source?.sha256 ?? null;
}

export function clearCanvasHistory(sessionId?: string | null): void {
  const target = sessionId ?? (typeof getState === "function" ? getState().activeSessionId : null);
  const slice = getCanvasSlice(target);
  const boundHash = typeof getState === "function" ? resolveHistoryBoundHash(getState(), target) : null;
  if (
    slice.historyUndoStack.length === 0 &&
    slice.historyRedoStack.length === 0 &&
    slice.historyBoundHash === boundHash
  ) {
    return;
  }
  setCanvasSlice(
    {
      historyUndoStack: [],
      historyRedoStack: [],
      historyBoundHash: boundHash,
    },
    target,
  );
}

export async function withCanvasHistoryMutation<T>(fn: () => Promise<T> | T): Promise<T> {
  applyingHistoryDepth += 1;
  try {
    return await fn();
  } finally {
    applyingHistoryDepth = Math.max(0, applyingHistoryDepth - 1);
    if (typeof getState === "function") {
      const state = getState();
      const sid = state.activeSessionId;
      if (sid) {
        const headRunId = typeof headCandidate === "function" ? headCandidate(state)?.runId ?? null : null;
        const boundHash = resolveHistoryBoundHash(state, sid);
        lastObservedBySession.set(sid, { headRunId, draft: state.draft, boundHash });
        lastObservedSessionId = sid;
      }
    }
  }
}

function syncHistoryBindingFromState(state: WorkspaceState): void {
  const sid = state.activeSessionId;
  const prevSid = lastObservedSessionId;
  lastObservedSessionId = sid;
  if (!sid) return;

  const headRunId = typeof headCandidate === "function" ? headCandidate(state)?.runId ?? null : null;
  const boundHash = resolveHistoryBoundHash(state, sid);
  const prev = lastObservedBySession.get(sid);
  lastObservedBySession.set(sid, { headRunId, draft: state.draft, boundHash });

  const slice = getCanvasSlice(sid);
  const hasHistory = slice.historyUndoStack.length > 0 || slice.historyRedoStack.length > 0;
  const hashChanged =
    boundHash !== null &&
    slice.historyBoundHash !== null &&
    boundHash !== slice.historyBoundHash;
  const headChanged = prev !== undefined && prev.headRunId !== headRunId;
  const draftCleared =
    applyingHistoryDepth === 0 &&
    prevSid === sid &&
    prev !== undefined &&
    prev.draft !== EMPTY_DRAFT &&
    state.draft === EMPTY_DRAFT;

  if (hashChanged || headChanged || draftCleared) {
    if (hasHistory || slice.historyBoundHash !== boundHash) {
      setCanvasSlice(
        {
          historyUndoStack: [],
          historyRedoStack: [],
          historyBoundHash: boundHash,
        },
        sid,
      );
    }
  } else if (slice.historyBoundHash === null && boundHash !== null) {
    setCanvasSlice({ historyBoundHash: boundHash }, sid);
  }
}

if (typeof subscribeWorkspace === "function") {
  subscribeWorkspace(() => {
    if (typeof getState === "function") {
      syncHistoryBindingFromState(getState());
    }
  });
}

export function pushCanvasHistory(
  entry: CanvasHistoryEntry,
  sessionId?: string | null,
): void {
  const target = sessionId ?? (typeof getState === "function" ? getState().activeSessionId : null);
  const slice = getCanvasSlice(target);
  const boundHash =
    typeof getState === "function"
      ? resolveHistoryBoundHash(getState(), target) ?? slice.historyBoundHash
      : slice.historyBoundHash;
  const undo = [...slice.historyUndoStack, entry].slice(-CANVAS_HISTORY_LIMIT);
  setCanvasSlice(
    {
      historyUndoStack: undo,
      historyRedoStack: [],
      historyBoundHash: boundHash,
    },
    target,
  );
}

export function recordCanvasDecisions(
  changes: readonly DecidableChange[],
  decision: CanvasChangeDecision,
): void {
  const slice = getCanvasSlice();
  let decisions = slice.decisions;
  const recorded: DecisionHistoryChange[] = [];
  for (const item of changes) {
    if (item.decision === decision) continue;
    const prev = decisions[item.id];
    const nextDecisions = recordDecision(decisions, item, decision);
    const nextRecord = nextDecisions[item.id];
    if (!nextRecord) continue;
    recorded.push({
      itemId: item.id,
      contentHash: item.contentHash,
      prev: prev?.contentHash === item.contentHash ? prev : undefined,
      next: nextRecord,
    });
    decisions = nextDecisions;
  }
  if (recorded.length > 0 && decisions !== slice.decisions) {
    const target = typeof getState === "function" ? getState().activeSessionId : null;
    const boundHash =
      typeof getState === "function"
        ? resolveHistoryBoundHash(getState(), target) ?? slice.historyBoundHash
        : slice.historyBoundHash;
    const undo = [
      ...slice.historyUndoStack,
      { kind: "decision" as const, changes: recorded },
    ].slice(-CANVAS_HISTORY_LIMIT);
    setCanvasSlice({
      decisions,
      historyUndoStack: undo,
      historyRedoStack: [],
      historyBoundHash: boundHash,
    });
  }
}

function decisionMatchesPublished(
  change: DecisionHistoryChange,
  published: readonly DecidableChange[],
): boolean {
  return published.some(
    (item) =>
      !item.isStale &&
      item.id === change.itemId &&
      item.contentHash === change.contentHash,
  );
}

export function applyDecisionChanges(
  decisions: Record<string, DecisionRecord>,
  changes: readonly DecisionHistoryChange[],
  published: readonly DecidableChange[],
  direction: "undo" | "redo",
): { decisions: Record<string, DecisionRecord>; firstId: string | null } {
  const valid = changes.filter((c) => decisionMatchesPublished(c, published));
  if (valid.length === 0) return { decisions, firstId: null };
  const next = { ...decisions };
  const ordered = direction === "undo" ? [...valid].reverse() : valid;
  for (const item of ordered) {
    if (direction === "undo") {
      if (item.prev) next[item.itemId] = item.prev;
      else delete next[item.itemId];
    } else {
      next[item.itemId] = item.next;
    }
  }
  return { decisions: next, firstId: valid[0].itemId };
}

/**
 * Pop the most recent non-stale decision entry from the unified undo stack
 * (keeping edit entries intact). Used by `change.undo` (`U`) in the review panel.
 */
export function restoreCanvasDecision(changes: readonly DecidableChange[]): string | null {
  const slice = getCanvasSlice();
  const undo = slice.historyUndoStack.slice();
  let mutated = false;
  for (let i = undo.length - 1; i >= 0; i -= 1) {
    const entry = undo[i];
    if (entry.kind !== "decision") continue;
    undo.splice(i, 1);
    mutated = true;
    const { decisions, firstId } = applyDecisionChanges(
      slice.decisions,
      entry.changes,
      changes,
      "undo",
    );
    if (!firstId) continue;
    const redo = [...slice.historyRedoStack, entry].slice(-CANVAS_HISTORY_LIMIT);
    setCanvasSlice({
      decisions,
      historyUndoStack: undo,
      historyRedoStack: redo,
    });
    return firstId;
  }
  if (mutated) setCanvasSlice({ historyUndoStack: undo });
  return null;
}

export function popCanvasHistoryStep(
  direction: "undo" | "redo",
  changes: readonly DecidableChange[],
  sessionId?: string | null,
): { entry: CanvasHistoryEntry; restoredDecisionId: string | null } | null {
  const target = sessionId ?? (typeof getState === "function" ? getState().activeSessionId : null);
  const slice = getCanvasSlice(target);
  const source =
    direction === "undo"
      ? slice.historyUndoStack.slice()
      : slice.historyRedoStack.slice();
  const opposite =
    direction === "undo"
      ? slice.historyRedoStack.slice()
      : slice.historyUndoStack.slice();

  let pruned = false;
  while (source.length > 0) {
    const entry = source.pop()!;
    if (entry.kind === "decision") {
      const { decisions, firstId } = applyDecisionChanges(
        slice.decisions,
        entry.changes,
        changes,
        direction,
      );
      if (!firstId) {
        pruned = true;
        continue;
      }
      opposite.push(entry);
      const cappedOpposite = opposite.slice(-CANVAS_HISTORY_LIMIT);
      setCanvasSlice(
        direction === "undo"
          ? {
              decisions,
              historyUndoStack: source,
              historyRedoStack: cappedOpposite,
            }
          : {
              decisions,
              historyUndoStack: cappedOpposite,
              historyRedoStack: source,
            },
        target,
      );
      return { entry, restoredDecisionId: firstId };
    }

    opposite.push(entry);
    const cappedOpposite = opposite.slice(-CANVAS_HISTORY_LIMIT);
    setCanvasSlice(
      direction === "undo"
        ? {
            historyUndoStack: source,
            historyRedoStack: cappedOpposite,
          }
        : {
            historyUndoStack: cappedOpposite,
            historyRedoStack: source,
          },
      target,
    );
    return { entry, restoredDecisionId: null };
  }

  if (pruned) {
    setCanvasSlice(
      direction === "undo"
        ? { historyUndoStack: source }
        : { historyRedoStack: source },
      target,
    );
  }
  return null;
}

// --- Exposed `canvas` controller API (J1 §5) --------------------------------

type SelectListener = (itemId: string | null) => void;
const selectListeners = new Set<SelectListener>();
const contextListeners = new Set<() => void>();
let activeChangesSnapshot: readonly CanvasChangeRef[] = [];
let activePageSource: PageSource | null = null;
let activeKnownPagesRev: string | null = null;
let activeKnownPages = new Map<string, number>();
let scrollRequestNonce = 0;
let lastSelectOrigin: "canvas" | "external" = "external";

function subscribeCanvasContext(cb: () => void): () => void {
  contextListeners.add(cb);
  return () => {
    contextListeners.delete(cb);
  };
}

export function publishCanvasContext(
  changes: readonly CanvasChangeRef[],
  pageSource: PageSource | null,
): void {
  const prevSource = activePageSource;
  activeChangesSnapshot = changes;
  activePageSource = pageSource;
  let pagesChanged = false;
  if (!pageSource) {
    if (activeKnownPages.size > 0) {
      activeKnownPages = new Map();
      activeKnownPagesRev = null;
      pagesChanged = true;
    }
  } else {
    if (pageSource.rev !== activeKnownPagesRev) {
      activeKnownPages = new Map();
      activeKnownPagesRev = pageSource.rev;
      pagesChanged = true;
    }
    if (pageSource.kind === "engine") {
      let nextMap: Map<string, number> | null = null;
      const record = (k: string | undefined, p: number) => {
        if (!k) return;
        const cur = (nextMap ?? activeKnownPages).get(k);
        if (cur !== p) {
          if (!nextMap) nextMap = new Map(activeKnownPages);
          nextMap.set(k, p);
        }
      };
      for (const s of pageSource.seats()) {
        if (typeof s.page === "number" && Number.isFinite(s.page) && s.page >= 1) {
          record(s.key, s.page);
          record(s.address, s.page);
        }
      }
      const total = Math.max(1, pageSource.pageCount());
      for (let p = 1; p <= total; p += 1) {
        const layer = pageSource.layer(p, "clean");
        if (layer.kind === "engine") {
          for (const box of layer.boxes) {
            if (box.address) record(box.address, p);
          }
        }
      }
      if (nextMap) {
        activeKnownPages = nextMap;
        pagesChanged = true;
      }
    }
  }
  if (prevSource !== pageSource || pagesChanged) {
    for (const cb of contextListeners) {
      cb();
    }
  }
}

export function getPublishedChanges(): readonly CanvasChangeRef[] {
  return activeChangesSnapshot;
}

export function getPublishedPageSource(): PageSource | null {
  return activePageSource;
}

export function getPublishedKnownPages(): ReadonlyMap<string, number> {
  return activeKnownPages;
}

const CELL_KEY = /^c:(\d+):(\d+):(\d+)$/;
let measuredPagesKey: string | null = null;
let measuredPageNumbers = new Set<number>();

/** True when `page` of this revision has already been measured in the background. */
export function isPageMeasured(rev: string, page: number): boolean {
  return measuredPagesKey === rev && measuredPageNumbers.has(page);
}

/**
 * Record the addresses one page's engine geometry holds, measured in the
 * background so that pages the user has not opened are known too. An address
 * keeps the first page it was found on; a revision other than the published
 * one is ignored.
 */
export function publishMeasuredPage(rev: string, page: number, addresses: readonly string[]): void {
  if (rev !== activeKnownPagesRev || !Number.isSafeInteger(page) || page < 1) return;
  if (measuredPagesKey !== rev) {
    measuredPagesKey = rev;
    measuredPageNumbers = new Set();
  }
  measuredPageNumbers.add(page);
  let next: Map<string, number> | null = null;
  for (const address of addresses) {
    if (!address || activeKnownPages.has(address) || next?.has(address)) continue;
    next ??= new Map(activeKnownPages);
    next.set(address, page);
  }
  if (!next) return;
  activeKnownPages = next;
  for (const cb of contextListeners) cb();
}

/**
 * The page a target is known to be on: a cell (`c:t:r:c`), a paragraph, or a
 * change (by its cell or paragraph). Null when no drawn or measured page holds it.
 */
export function knownPageOf(target: {
  cellKey?: string | null;
  atPara?: number | null;
  itemId?: string | null;
}): number | null {
  let cellKey = target.cellKey ?? null;
  let atPara = target.atPara ?? null;
  if (target.itemId) {
    const change = activeChangesSnapshot.find((item) => item.id === target.itemId);
    cellKey ??= change?.cellKey ?? null;
    atPara ??= change?.atPara ?? null;
  }
  const keys: string[] = [];
  if (cellKey) {
    keys.push(cellKey);
    const cell = CELL_KEY.exec(cellKey);
    if (cell) keys.push(`t${cell[1]}/r${cell[2]}/c${cell[3]}`);
  }
  if (atPara !== null && Number.isFinite(atPara)) keys.push(`p${atPara}`);
  for (const key of keys) {
    const page = activeKnownPages.get(key);
    if (typeof page === "number" && Number.isSafeInteger(page) && page >= 1) return page;
  }
  return null;
}

/** Turn the canvas to a target's known page; true when the page changed. */
export function turnToTargetPage(target: Parameters<typeof knownPageOf>[0]): boolean {
  const page = knownPageOf(target);
  const slice = getCanvasSlice();
  if (page === null || page === slice.page || page > Math.max(1, slice.pageCount)) return false;
  setCanvasSlice({ page });
  return true;
}

/** The known-pages map; a new map whenever a page is drawn or measured. */
export function usePublishedKnownPages(): ReadonlyMap<string, number> {
  return useSyncExternalStore(
    subscribeCanvasContext,
    getPublishedKnownPages,
    getPublishedKnownPages,
  );
}

export function usePublishedPageSource(): PageSource | null {
  return useSyncExternalStore(
    subscribeCanvasContext,
    getPublishedPageSource,
    getPublishedPageSource,
  );
}

export function getScrollRequestState(): { nonce: number; origin: "canvas" | "external" } {
  return { nonce: scrollRequestNonce, origin: lastSelectOrigin };
}

export interface CanvasController {
  select(itemId: string | null, options?: { fromCanvas?: boolean }): void;
  onSelect(cb: SelectListener): () => void;
  setView(view: PageViewMode): void;
  getView(): PageViewMode;
}

export const canvas: CanvasController = {
  select(itemId, options) {
    lastSelectOrigin = options?.fromCanvas ? "canvas" : "external";
    if (!options?.fromCanvas) {
      scrollRequestNonce += 1;
    }
    setCanvasSlice({ selectedChangeId: itemId });
    // A change picked outside the canvas may be on a page not drawn yet.
    if (itemId && !options?.fromCanvas) turnToTargetPage({ itemId });
    for (const cb of selectListeners) {
      cb(itemId);
    }
  },
  onSelect(cb) {
    selectListeners.add(cb);
    return () => {
      selectListeners.delete(cb);
    };
  },
  setView(view) {
    setCanvasSlice({ view });
  },
  getView() {
    return getCanvasSlice().view;
  },
};

type ScrollTarget = { cellKey?: string | null; atPara?: number | null; itemId?: string | null };
const PAGE_TURN_SCROLL_WAIT_MS = 3000;
let pageTurnScrollRequest = 0;

function findTarget(container: HTMLElement, opts: ScrollTarget): HTMLElement | null {
  const esc = (v: string) =>
    typeof CSS !== "undefined" && typeof CSS.escape === "function" ? CSS.escape(v) : v;

  let targetEl: HTMLElement | null = null;
  if (opts.itemId) {
    targetEl = container.querySelector<HTMLElement>(`[data-mark-item="${esc(opts.itemId)}"]`);
  }
  if (!targetEl && opts.cellKey) {
    targetEl = container.querySelector<HTMLElement>(`[data-cell-key="${esc(opts.cellKey)}"]`);
  }
  if (!targetEl && opts.atPara !== undefined && opts.atPara !== null) {
    targetEl = container.querySelector<HTMLElement>(`[data-para-key="${opts.atPara}"]`);
  }
  return targetEl;
}

export function scrollCanvasToTarget(opts: ScrollTarget): void {
  if (typeof document === "undefined") return;
  const container = document.querySelector<HTMLElement>('[data-testid="canvas-scroll"]');
  if (!container) return;

  const targetEl = findTarget(container, opts);
  if (!targetEl) {
    // The target is on a page that is not drawn. Turn to its page once that
    // page is known (it may still be measuring, or another call may already
    // have turned it), then scroll once the target is drawn.
    if (getCanvasSlice().pageCount <= 1) return;
    if (typeof requestAnimationFrame !== "function") {
      turnToTargetPage(opts);
      return;
    }
    const request = ++pageTurnScrollRequest;
    const deadline = Date.now() + PAGE_TURN_SCROLL_WAIT_MS;
    let turned = false;
    const retry = () => {
      if (request !== pageTurnScrollRequest) return;
      const live = document.querySelector<HTMLElement>('[data-testid="canvas-scroll"]');
      if (live && findTarget(live, opts)) {
        scrollCanvasToTarget(opts);
        return;
      }
      // Turn at most once, so a page the user turns to meanwhile is kept.
      if (!turned) turned = turnToTargetPage(opts) || knownPageOf(opts) !== null;
      if (Date.now() < deadline) requestAnimationFrame(retry);
    };
    retry();
    return;
  }

  const cRect = container.getBoundingClientRect();
  const tRect = targetEl.getBoundingClientRect();
  const targetTop = container.scrollTop + (tRect.top - cRect.top) - container.clientHeight / 3;
  const reduced =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  container.scrollTo({
    top: Math.max(0, targetTop),
    behavior: reduced ? "auto" : "smooth",
  });
}
