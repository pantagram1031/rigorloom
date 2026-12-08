import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type RefObject } from "react";

import { wp3t, type Wp3VocabKey } from "../i18n/v2/wp3";
import type { CanvasChangeRef } from "../model/page";
import type { UiLanguage } from "../types";
import { isImeComposing } from "../ui/attributes";

export type CanvasNavTargetKind = "cell" | "para" | "mark";

export interface CanvasNavTarget {
  /** Stable unique ID within the active page (e.g. `cell:c:0:1:2`, `para:p:3`, `mark:op-1`). */
  id: string;
  kind: CanvasNavTargetKind;
  /** CSS attribute selector used to locate the target DOM element inside the sheet container. */
  selector: string;
  /** Grid coordinates when `kind === "cell"`. */
  table?: number;
  row?: number;
  col?: number;
  colSpan?: number;
  /** Paragraph index when `kind === "para"`. */
  atPara?: number;
  /** Change ID when `kind === "mark"`. */
  changeId?: string;
}

export function canvasCellTargetId(cellKey: string): string {
  return `cell:${cellKey}`;
}

export function canvasParaTargetId(atPara: number): string {
  return `para:p:${atPara}`;
}

export function canvasMarkTargetId(changeId: string): string {
  return `mark:${changeId}`;
}

function escapeAttrValue(value: string): string {
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
    return CSS.escape(value);
  }
  return value.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
}

export function cellTargetSelector(cellKey: string): string {
  return `[data-cell-key="${escapeAttrValue(cellKey)}"]`;
}

export function paraTargetSelector(atPara: number): string {
  return `[data-para-key="p:${atPara}"]`;
}

export function markTargetSelector(changeId: string): string {
  return `[data-mark-item="${escapeAttrValue(changeId)}"]`;
}

export interface CanvasNavKeyLike {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  shiftKey?: boolean;
  isComposing?: boolean;
  keyCode?: number;
  nativeEvent?: {
    isComposing?: boolean;
    keyCode?: number;
    key?: string;
    stopPropagation?: () => void;
  };
  preventDefault?: () => void;
  stopPropagation?: () => void;
}

/**
 * Resolve the next roving-tabindex target ID for a navigation key press.
 * Returns `null` when the key is not a navigation key or when no move is possible.
 */
export function resolveNextCanvasTargetId(
  targets: readonly CanvasNavTarget[],
  currentId: string,
  event: Pick<CanvasNavKeyLike, "key" | "ctrlKey" | "metaKey" | "altKey">,
): string | null {
  if (targets.length === 0 || event.altKey) return null;
  const currentIdx = targets.findIndex((t) => t.id === currentId);
  if (currentIdx < 0) return targets[0]?.id ?? null;

  const current = targets[currentIdx];
  const key = event.key;
  const isMod = Boolean(event.ctrlKey || event.metaKey);

  if (key === "Home" && isMod) {
    return targets[0]?.id ?? null;
  }
  if (key === "End" && isMod) {
    return targets[targets.length - 1]?.id ?? null;
  }

  if (
    current.kind === "cell" &&
    current.table !== undefined &&
    current.row !== undefined &&
    current.col !== undefined
  ) {
    const tableCells = targets.filter(
      (t): t is CanvasNavTarget & { table: number; row: number; col: number } =>
        t.kind === "cell" &&
        t.table === current.table &&
        t.row !== undefined &&
        t.col !== undefined,
    );

    const rowMap = new Map<number, Array<CanvasNavTarget & { table: number; row: number; col: number }>>();
    for (const c of tableCells) {
      const list = rowMap.get(c.row) ?? [];
      list.push(c);
      rowMap.set(c.row, list);
    }
    const rowNumbers = [...rowMap.keys()].sort((a, b) => a - b);
    for (const list of rowMap.values()) {
      list.sort((a, b) => a.col - b.col);
    }

    const rowIdx = rowNumbers.indexOf(current.row);
    const sameRow = rowMap.get(current.row) ?? [];
    const colIdx = sameRow.findIndex((c) => c.id === current.id);

    if (key === "Home") {
      return sameRow[0]?.id ?? current.id;
    }
    if (key === "End") {
      return sameRow[sameRow.length - 1]?.id ?? current.id;
    }
    if (key === "ArrowRight") {
      if (colIdx >= 0 && colIdx + 1 < sameRow.length) {
        return sameRow[colIdx + 1].id;
      }
      // At end of row: advance to first cell of next row in the same table if any.
      if (rowIdx >= 0 && rowIdx + 1 < rowNumbers.length) {
        const nextRowCells = rowMap.get(rowNumbers[rowIdx + 1]) ?? [];
        if (nextRowCells.length > 0) return nextRowCells[0].id;
      }
      // Otherwise advance to the next target after this table in document order.
      const lastTableIdx = findLastTableTargetIndex(targets, current.table);
      return lastTableIdx + 1 < targets.length ? targets[lastTableIdx + 1].id : current.id;
    }
    if (key === "ArrowLeft") {
      if (colIdx > 0) {
        return sameRow[colIdx - 1].id;
      }
      // At start of row: move to last cell of previous row in the same table if any.
      if (rowIdx > 0) {
        const prevRowCells = rowMap.get(rowNumbers[rowIdx - 1]) ?? [];
        if (prevRowCells.length > 0) return prevRowCells[prevRowCells.length - 1].id;
      }
      // Otherwise move to the previous target before this table in document order.
      const firstTableIdx = findFirstTableTargetIndex(targets, current.table);
      return firstTableIdx > 0 ? targets[firstTableIdx - 1].id : current.id;
    }
    if (key === "ArrowDown") {
      if (rowIdx >= 0 && rowIdx + 1 < rowNumbers.length) {
        const nextRowCells = rowMap.get(rowNumbers[rowIdx + 1]) ?? [];
        const picked = pickClosestColumnCell(nextRowCells, current.col, current.colSpan ?? 1);
        if (picked) return picked.id;
      }
      // Past last row of table: move to next target after this table.
      const lastTableIdx = findLastTableTargetIndex(targets, current.table);
      return lastTableIdx + 1 < targets.length ? targets[lastTableIdx + 1].id : current.id;
    }
    if (key === "ArrowUp") {
      if (rowIdx > 0) {
        const prevRowCells = rowMap.get(rowNumbers[rowIdx - 1]) ?? [];
        const picked = pickClosestColumnCell(prevRowCells, current.col, current.colSpan ?? 1);
        if (picked) return picked.id;
      }
      // Above first row of table: move to previous target before this table.
      const firstTableIdx = findFirstTableTargetIndex(targets, current.table);
      return firstTableIdx > 0 ? targets[firstTableIdx - 1].id : current.id;
    }
    return null;
  }

  // Linear roving navigation for loose paragraphs and inline diff marks.
  if (key === "Home") {
    return targets[0]?.id ?? null;
  }
  if (key === "End") {
    return targets[targets.length - 1]?.id ?? null;
  }
  if (key === "ArrowDown" || key === "ArrowRight") {
    return targets[Math.min(targets.length - 1, currentIdx + 1)]?.id ?? current.id;
  }
  if (key === "ArrowUp" || key === "ArrowLeft") {
    return targets[Math.max(0, currentIdx - 1)]?.id ?? current.id;
  }
  return null;
}

function findFirstTableTargetIndex(targets: readonly CanvasNavTarget[], table: number): number {
  for (let i = 0; i < targets.length; i += 1) {
    if (targets[i].kind === "cell" && targets[i].table === table) return i;
  }
  return 0;
}

function findLastTableTargetIndex(targets: readonly CanvasNavTarget[], table: number): number {
  for (let i = targets.length - 1; i >= 0; i -= 1) {
    if (targets[i].kind === "cell" && targets[i].table === table) return i;
  }
  return targets.length - 1;
}

function pickClosestColumnCell<T extends { col: number; colSpan?: number }>(
  rowCells: readonly T[],
  targetCol: number,
  targetSpan: number,
): T | null {
  if (rowCells.length === 0) return null;
  // Prefer a cell whose column span covers `targetCol`.
  const exact = rowCells.find((cell) => {
    const span = Math.max(1, cell.colSpan ?? 1);
    return targetCol >= cell.col && targetCol < cell.col + span;
  });
  if (exact) return exact;
  // Otherwise prefer any overlapping span, then nearest column center.
  const targetEnd = targetCol + Math.max(1, targetSpan);
  const overlap = rowCells.find((cell) => {
    const span = Math.max(1, cell.colSpan ?? 1);
    return cell.col < targetEnd && cell.col + span > targetCol;
  });
  if (overlap) return overlap;

  let best = rowCells[0];
  let bestDist = Math.abs(best.col - targetCol);
  for (let i = 1; i < rowCells.length; i += 1) {
    const dist = Math.abs(rowCells[i].col - targetCol);
    if (dist < bestDist) {
      best = rowCells[i];
      bestDist = dist;
    }
  }
  return best;
}

/**
 * Resolve the effective active target ID from `preferredId` and the current ordered targets.
 * Guarantees that at most one target receives `tabIndex={0}` whenever targets exist.
 */
export function resolveActiveCanvasTargetId(
  targets: readonly CanvasNavTarget[],
  preferredId: string | null,
): string | null {
  if (targets.length === 0) return null;
  if (preferredId && targets.some((t) => t.id === preferredId)) {
    return preferredId;
  }
  return targets[0].id;
}

function compactPreview(text: string | null | undefined, maxLen = 60): string {
  if (!text) return "";
  const cleaned = text.replace(/\s+/g, " ").trim();
  if (cleaned.length <= maxLen) return cleaned;
  return `${cleaned.slice(0, maxLen - 1)}…`;
}

/** Compose an accessible label for a table grid cell from its field label, location, and text preview. */
export function buildCellAriaLabel(options: {
  label?: string | null;
  location: string;
  textPreview?: string | null;
}): string {
  const label = options.label?.trim() || null;
  const location = options.location.trim();
  const preview = compactPreview(options.textPreview);
  const parts: string[] = [];
  if (label) parts.push(label);
  if (location) parts.push(location);
  if (preview && preview !== label) parts.push(preview);
  return parts.join(" · ");
}

/** Compose an accessible label for a loose body paragraph on the canvas. */
export function buildParagraphAriaLabel(options: {
  atPara: number;
  textPreview?: string | null;
  language: UiLanguage;
}): string {
  const preview = compactPreview(options.textPreview);
  if (preview) {
    return wp3t("canvas_para_aria", options.language, [options.atPara + 1, preview]);
  }
  return wp3t("canvas_para_aria_empty", options.language, [options.atPara + 1]);
}

const MARK_STATE_KEY: Record<
  "pending" | "accepted" | "rejected" | "fact" | "stale" | "test",
  Wp3VocabKey
> = {
  pending: "canvas_mark_state_pending",
  accepted: "canvas_mark_state_accepted",
  rejected: "canvas_mark_state_rejected",
  fact: "canvas_mark_state_fact",
  stale: "canvas_mark_state_stale",
  test: "canvas_mark_state_test",
};

/** Compose an accessible label for an inline diff mark describing its number, state, and diff preview. */
export function buildMarkAriaLabel(options: {
  change: Pick<CanvasChangeRef, "n" | "before" | "after" | "decision">;
  state: "pending" | "accepted" | "rejected" | "fact" | "stale" | "test";
  language: UiLanguage;
}): string {
  const stateText = wp3t(MARK_STATE_KEY[options.state], options.language);
  const sample =
    options.change.decision === "rejected"
      ? options.change.before
      : options.change.after || options.change.before;
  const preview = compactPreview(sample, 48);
  if (preview) {
    return wp3t("canvas_mark_aria", options.language, [options.change.n, stateText, preview]);
  }
  return wp3t("canvas_mark_aria_no_preview", options.language, [options.change.n, stateText]);
}

export interface CanvasKeyboardNavController {
  activeId: string | null;
  tabIndexFor: (id: string) => 0 | -1;
  onTargetFocus: (id: string) => void;
  focusTarget: (id: string, options?: { preventScroll?: boolean }) => boolean;
  restoreFocus: (preferredId?: string | null) => boolean;
  handleKeyDown: (id: string, event: KeyboardEvent | CanvasNavKeyLike) => boolean;
}

/**
 * Shared roving-tabindex focus controller for the document canvas (`<article className="rl-paper">`
 * and legacy `<article className="page-sheet">`).
 *
 * Maintains a single Tab stop (`tabIndex={0}`) on the active canvas target while all other
 * interactive targets receive `tabIndex={-1}`, and routes Arrow / Home / End navigation across
 * non-spacer grid cells, loose paragraphs, and inline diff marks.
 */
export function useCanvasKeyboardNav(
  containerRef: RefObject<HTMLElement | null>,
  targets: readonly CanvasNavTarget[],
): CanvasKeyboardNavController {
  const [requestedActiveId, setRequestedActiveId] = useState<string | null>(null);
  const activeId = useMemo(
    () => resolveActiveCanvasTargetId(targets, requestedActiveId),
    [targets, requestedActiveId],
  );
  const targetsRef = useRef(targets);
  targetsRef.current = targets;
  const activeIdRef = useRef(activeId);
  activeIdRef.current = activeId;

  useEffect(() => {
    if (requestedActiveId !== null && activeId !== requestedActiveId) {
      setRequestedActiveId(activeId);
    }
  }, [activeId, requestedActiveId]);

  const tabIndexFor = useCallback(
    (id: string): 0 | -1 => (id === activeId ? 0 : -1),
    [activeId],
  );

  const onTargetFocus = useCallback((id: string) => {
    setRequestedActiveId(id);
    activeIdRef.current = id;
  }, []);

  const focusTarget = useCallback(
    (id: string, options?: { preventScroll?: boolean }): boolean => {
      const target = targetsRef.current.find((t) => t.id === id);
      if (!target) return false;
      setRequestedActiveId(id);
      activeIdRef.current = id;
      const container = containerRef.current;
      if (!container) return false;
      const el = container.querySelector<HTMLElement>(target.selector);
      if (!el) return false;
      el.focus({ preventScroll: options?.preventScroll ?? false });
      return true;
    },
    [containerRef],
  );

  const restoreFocus = useCallback(
    (preferredId?: string | null): boolean => {
      const targetId = resolveActiveCanvasTargetId(
        targetsRef.current,
        preferredId ?? activeIdRef.current,
      );
      if (!targetId) return false;
      return focusTarget(targetId, { preventScroll: true });
    },
    [focusTarget],
  );

  const handleKeyDown = useCallback(
    (id: string, event: KeyboardEvent | CanvasNavKeyLike): boolean => {
      if (isImeComposing(event)) return false;
      const nextId = resolveNextCanvasTargetId(targetsRef.current, id, event);
      if (!nextId) return false;
      event.preventDefault?.();
      event.stopPropagation?.();
      event.nativeEvent?.stopPropagation?.();
      if (nextId !== id) {
        focusTarget(nextId);
      }
      return true;
    },
    [focusTarget],
  );

  return {
    activeId,
    tabIndexFor,
    onTargetFocus,
    focusTarget,
    restoreFocus,
    handleKeyDown,
  };
}
