/**
 * Key classification and focus guards for the legacy v1 Review screen.
 *
 * Keeps native Enter activation working on interactive controls (WCAG 2.2
 * SC 2.1.1) and scopes unmodified single-character shortcuts to focus inside
 * the change list (WCAG 2.2 SC 2.1.4 focus-only exception).
 */

export const REVIEW_CHAR_KEY_CODES: ReadonlySet<string> = new Set([
  "KeyJ",
  "KeyK",
  "KeyA",
  "KeyR",
  "KeyD",
  "KeyE",
  "BracketLeft",
  "BracketRight",
]);

export const REVIEW_ARROW_KEY_CODES: ReadonlySet<string> = new Set([
  "ArrowDown",
  "ArrowUp",
]);

export const INTERACTIVE_CONTROL_SELECTOR =
  'button, a[href], summary, [role="button"], [role="tab"], [role="link"], [role="menuitem"]';

export const CHANGE_LIST_SELECTOR = '[data-testid="change-list-rows"]';

const EDITABLE_TAGS = new Set(["INPUT", "TEXTAREA", "SELECT"]);

export interface LegacyReviewKeyEventLike {
  code: string;
  key?: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  shiftKey?: boolean;
  isComposing?: boolean;
  keyCode?: number;
  target?: unknown;
}

export interface LegacyReviewKeyState {
  screen: string;
  modalOpen: boolean;
}

function asElementLike(target: unknown): {
  tagName?: unknown;
  isContentEditable?: unknown;
  closest?: (selector: string) => unknown;
  parentElement?: unknown;
} | null {
  if (!target || typeof target !== "object") return null;
  const candidate = target as {
    tagName?: unknown;
    isContentEditable?: unknown;
    closest?: (selector: string) => unknown;
    parentElement?: unknown;
  };
  if (typeof candidate.closest === "function" || typeof candidate.tagName === "string") {
    return candidate;
  }
  if (candidate.parentElement && typeof candidate.parentElement === "object") {
    return asElementLike(candidate.parentElement);
  }
  return candidate;
}

export function isImeComposing(
  event: Pick<LegacyReviewKeyEventLike, "isComposing" | "keyCode">,
): boolean {
  return Boolean(event.isComposing) || event.keyCode === 229;
}

export function isEditableTarget(target: unknown): boolean {
  const el = asElementLike(target);
  if (!el) return false;
  if (typeof el.tagName === "string" && EDITABLE_TAGS.has(el.tagName.toUpperCase())) {
    return true;
  }
  return el.isContentEditable === true;
}

export function isInteractiveControl(target: unknown): boolean {
  const el = asElementLike(target);
  if (!el || typeof el.closest !== "function") return false;
  return Boolean(el.closest(INTERACTIVE_CONTROL_SELECTOR));
}

export function isInsideChangeList(target: unknown): boolean {
  const el = asElementLike(target);
  if (!el || typeof el.closest !== "function") return false;
  return Boolean(el.closest(CHANGE_LIST_SELECTOR));
}

/**
 * Decides whether LegacyApp's global window keydown handler should intercept
 * a key event and dispatch `rigorloom:review-key`.
 */
export function shouldDispatchLegacyReviewKey(
  event: LegacyReviewKeyEventLike,
  state: LegacyReviewKeyState,
): boolean {
  if (isImeComposing(event)) return false;
  if (event.ctrlKey || event.metaKey || event.altKey) return false;
  if (state.screen !== "review" || state.modalOpen) return false;
  if (isEditableTarget(event.target)) return false;

  if (REVIEW_CHAR_KEY_CODES.has(event.code)) {
    return isInsideChangeList(event.target);
  }
  if (REVIEW_ARROW_KEY_CODES.has(event.code)) {
    return true;
  }
  if (event.code === "Enter") {
    return !isInteractiveControl(event.target);
  }
  return false;
}

/**
 * Defensive guard mirrored inside ReviewView's `rigorloom:review-key` listener.
 */
export function shouldHandleLegacyReviewKey(
  code: string,
  activeElement: unknown,
): boolean {
  if (isEditableTarget(activeElement)) return false;
  if (REVIEW_CHAR_KEY_CODES.has(code)) {
    return isInsideChangeList(activeElement);
  }
  if (REVIEW_ARROW_KEY_CODES.has(code)) {
    return true;
  }
  if (code === "Enter") {
    return !isInteractiveControl(activeElement);
  }
  return false;
}
