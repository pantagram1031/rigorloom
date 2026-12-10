/**
 * Centralized screen-reader announcement channel (WCAG 2.2 SC 4.1.3 / G199).
 *
 * Pure TypeScript store with zero React/JSX imports so non-DOM modules
 * (such as `store.ts` and `shell/bindings.ts`) can import it under both
 * Vite and Node `--experimental-strip-types`.
 */

export type AnnouncerPoliteness = "polite" | "assertive";

export interface AnnouncerChannelState {
  id: number;
  /** Raw announcement text without DOM-mutation zero-width marker. */
  raw: string;
  /** Text rendered into the live region; toggles trailing ZWSP on repeats. */
  text: string;
}

export interface AnnouncerState {
  polite: AnnouncerChannelState;
  assertive: AnnouncerChannelState;
}

export interface AnnounceOptions {
  politeness?: AnnouncerPoliteness;
  /**
   * Suppress announcement if an external live region (such as `Toast`) spoke
   * the exact same text within this window (ms). Defaults to 1000 ms.
   */
  dedupeWindowMs?: number;
}

const ZERO_WIDTH_SPACE = "\u200B";
const DEFAULT_DEDUPE_WINDOW_MS = 1000;

let nextId = 1;
let state: AnnouncerState = {
  polite: { id: 0, raw: "", text: "" },
  assertive: { id: 0, raw: "", text: "" },
};

let lastToastSpoken: { text: string; at: number } | null = null;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

export function getAnnouncerState(): AnnouncerState {
  return state;
}

export function subscribeAnnouncer(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Record a message already spoken by `Toast` so `announce()` can avoid
 * speaking the exact same string twice within the deduplication window.
 */
export function recordToastAnnouncement(text: string, now = Date.now()): void {
  const normalized = text.trim();
  if (!normalized) return;
  lastToastSpoken = { text: normalized, at: now };
}

/**
 * Push a message to the persistent polite or assertive announcer live region.
 * Repeated identical messages toggle a trailing zero-width space so assistive
 * technologies detect a DOM text mutation and re-announce (e.g. repeated Ctrl+S).
 */
export function announce(text: string, options: AnnounceOptions = {}): boolean {
  const normalized = text.trim();
  if (!normalized) return false;

  const politeness: AnnouncerPoliteness = options.politeness ?? "polite";
  const dedupeWindowMs = options.dedupeWindowMs ?? DEFAULT_DEDUPE_WINDOW_MS;

  if (
    dedupeWindowMs > 0 &&
    lastToastSpoken &&
    lastToastSpoken.text === normalized &&
    Date.now() - lastToastSpoken.at <= dedupeWindowMs
  ) {
    return false;
  }

  const prev = state[politeness];
  const nextText =
    prev.text === normalized ? `${normalized}${ZERO_WIDTH_SPACE}` : normalized;

  state = {
    ...state,
    [politeness]: {
      id: nextId++,
      raw: normalized,
      text: nextText,
    },
  };
  emit();
  return true;
}

/** Reset announcer state and deduplication history (primarily for tests). */
export function clearAnnouncements(): void {
  nextId = 1;
  lastToastSpoken = null;
  state = {
    polite: { id: 0, raw: "", text: "" },
    assertive: { id: 0, raw: "", text: "" },
  };
  emit();
}
