import { useEffect, useLayoutEffect, useRef, type RefObject } from "react";

import { isImeComposing } from "./attributes";

const useIsomorphicLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "area[href]",
  "button:not([disabled])",
  'input:not([disabled]):not([type="hidden"])',
  "select:not([disabled])",
  "textarea:not([disabled])",
  "iframe",
  "object",
  "embed",
  '[contenteditable]:not([contenteditable="false"])',
  '[tabindex]:not([tabindex="-1"])',
].join(", ");

/** Active modal trap stack so nested overlays only trap within the topmost dialog. */
const activeTrapStack: HTMLElement[] = [];

function isElementVisible(el: HTMLElement): boolean {
  if (el.hasAttribute("hidden") || el.closest("[hidden], [inert]") !== null) {
    return false;
  }
  if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") {
      return false;
    }
  }
  return true;
}

function isDisabledControl(el: HTMLElement): boolean {
  return (
    el.hasAttribute("disabled") ||
    ("disabled" in el && Boolean((el as HTMLButtonElement).disabled))
  );
}

/** Return focusable descendants of `container` in DOM order, skipping disabled or hidden nodes. */
export function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const nodes = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
  return nodes.filter((el) => !isDisabledControl(el) && isElementVisible(el));
}

function canFocusElement(el: HTMLElement | null | undefined): el is HTMLElement {
  if (!el || !el.isConnected || typeof el.focus !== "function") return false;
  if (isDisabledControl(el) || !isElementVisible(el)) return false;
  return true;
}

/**
 * Restore focus to `previous`, falling back to the active tab or `main.sh-center`
 * when the original trigger was removed from the DOM (e.g., closing a tab from Palette).
 */
export function restoreFocusWithFallback(
  previous: HTMLElement | null,
  doc: Document = document,
): HTMLElement | null {
  if (canFocusElement(previous)) {
    previous.focus();
    return previous;
  }
  const activeTab = doc.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
  if (canFocusElement(activeTab)) {
    activeTab.focus();
    return activeTab;
  }
  const mainCenter = doc.querySelector<HTMLElement>("main.sh-center");
  if (mainCenter && mainCenter.isConnected && typeof mainCenter.focus === "function") {
    if (!mainCenter.hasAttribute("tabindex")) {
      mainCenter.setAttribute("tabindex", "-1");
    }
    mainCenter.focus();
    return mainCenter;
  }
  return null;
}

/** Pure keydown handler for Tab wrapping inside a modal container (exported for unit tests). */
export function trapTabKeyDown(
  event: Pick<KeyboardEvent, "key" | "shiftKey" | "preventDefault"> & {
    isComposing?: boolean;
    keyCode?: number;
  },
  container: HTMLElement,
  doc: Document = document,
): boolean {
  if (isImeComposing(event) || event.key !== "Tab") return false;
  const items = getFocusableElements(container);
  if (items.length === 0) {
    event.preventDefault();
    container.focus();
    return true;
  }
  const first = items[0]!;
  const last = items[items.length - 1]!;
  const active = doc.activeElement as HTMLElement | null;

  if (!active || !container.contains(active)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
    return true;
  }
  if (event.shiftKey) {
    if (active === first || active === container) {
      event.preventDefault();
      last.focus();
      return true;
    }
  } else if (active === last) {
    event.preventDefault();
    first.focus();
    return true;
  }
  return false;
}

export interface UseModalFocusTrapOptions {
  /** Whether the modal focus trap is active. */
  active: boolean;
  /** Container element representing the modal dialog surface. */
  containerRef: RefObject<HTMLElement | null>;
  /** Optional ref to focus initially when the modal opens. */
  initialFocusRef?: RefObject<HTMLElement | null>;
  /** Optional resolver for initial focus when a ref is not convenient. */
  initialFocus?: () => HTMLElement | null;
}

/**
 * Shared modal focus trap (WCAG 2.2 SC 2.4.3 / G59):
 * - Captures `document.activeElement` before moving focus into the modal.
 * - Moves initial focus into the dialog.
 * - Traps `Tab` and `Shift+Tab` within dynamically queried focusable descendants.
 * - Restores focus to the prior trigger (with fallback) on close or unmount.
 */
export function useModalFocusTrap({
  active,
  containerRef,
  initialFocusRef,
  initialFocus,
}: UseModalFocusTrapOptions): void {
  const initialFocusResolverRef = useRef(initialFocus);
  initialFocusResolverRef.current = initialFocus;

  useIsomorphicLayoutEffect(() => {
    if (!active || typeof document === "undefined") return;
    const container = containerRef.current;
    if (!container) return;

    const previousFocus =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    activeTrapStack.push(container);

    const explicitTarget = initialFocusRef?.current ?? initialFocusResolverRef.current?.() ?? null;
    if (canFocusElement(explicitTarget) && container.contains(explicitTarget)) {
      explicitTarget.focus();
    } else {
      const focusables = getFocusableElements(container);
      if (focusables.length > 0) {
        focusables[0]!.focus();
      } else {
        if (!container.hasAttribute("tabindex")) {
          container.setAttribute("tabindex", "-1");
        }
        container.focus();
      }
    }

    const onKeyDown = (event: KeyboardEvent) => {
      if (activeTrapStack[activeTrapStack.length - 1] !== container) return;
      trapTabKeyDown(event, container, document);
    };

    document.addEventListener("keydown", onKeyDown, true);

    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      const stackIdx = activeTrapStack.lastIndexOf(container);
      if (stackIdx >= 0) activeTrapStack.splice(stackIdx, 1);

      const current = document.activeElement;
      const focusStillHereOrDropped =
        !current ||
        current === document.body ||
        current === document.documentElement ||
        container.contains(current);
      if (focusStillHereOrDropped) {
        restoreFocusWithFallback(previousFocus, document);
      }
    };
  }, [active, containerRef, initialFocusRef]);
}
