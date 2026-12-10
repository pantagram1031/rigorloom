import { useEffect, useRef, type RefObject } from "react";

const FOCUSABLE_SELECTOR = [
  "button:not([disabled])",
  "[href]",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(", ");

export function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((el) => {
    if (el.hasAttribute("hidden") || el.getAttribute("aria-hidden") === "true") return false;
    if (el.closest("[hidden]")) return false;
    if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
      const style = window.getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden") return false;
    }
    return true;
  });
}

export interface UseDialogFocusOptions {
  /** Whether the dialog surface is currently open. Defaults to true. */
  open?: boolean;
  /** Trap Tab / Shift+Tab within the container while open. Defaults to false. */
  trapFocus?: boolean;
  /**
   * Initial focus target on open:
   * - `"container"` focuses `containerRef.current` directly
   * - a callback or element focuses that element (falling back to first focusable or container)
   * - omitted focuses the first focusable descendant (falling back to container)
   */
  initialFocus?: "container" | HTMLElement | null | (() => HTMLElement | null);
  /** Restore focus to the opening trigger when the dialog closes. Defaults to true. */
  restoreFocus?: boolean;
  /**
   * Optional fallback target resolver used when the captured opener is no longer connected
   * (for example, when a parent pane unmounts while the dialog is open and remounts on close).
   */
  returnFocusTo?: () => HTMLElement | null;
}

/**
 * Shared dialog focus management hook (WCAG 2.2 G59 / F85):
 * captures the opening trigger, places initial focus, optionally traps Tab / Shift+Tab,
 * and restores focus to the trigger when the dialog closes or unmounts.
 */
export function useDialogFocus(
  containerRef: RefObject<HTMLElement | null>,
  options: UseDialogFocusOptions = {},
): void {
  const { open = true, trapFocus = false, initialFocus, restoreFocus = true, returnFocusTo } = options;
  const initialFocusRef = useRef(initialFocus);
  initialFocusRef.current = initialFocus;
  const returnFocusToRef = useRef(returnFocusTo);
  returnFocusToRef.current = returnFocusTo;

  useEffect(() => {
    if (!open) return;
    const container = containerRef.current;
    if (!container) return;

    const opener = typeof document !== "undefined" && document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;

    const requested = initialFocusRef.current;
    let target: HTMLElement | null = null;
    if (requested === "container") {
      target = container;
    } else if (typeof requested === "function") {
      target = requested();
    } else if (requested) {
      target = requested;
    }
    if (!target) {
      target = getFocusableElements(container)[0] ?? container;
    }
    target.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (!trapFocus || event.key !== "Tab") return;
      const focusables = getFocusableElements(container);
      if (focusables.length === 0) {
        event.preventDefault();
        container.focus();
        return;
      }
      const first = focusables[0]!;
      const last = focusables[focusables.length - 1]!;
      const active = document.activeElement;
      if (event.shiftKey) {
        if (active === first || !container.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last || !container.contains(active)) {
        event.preventDefault();
        first.focus();
      }
    };

    if (trapFocus) {
      container.addEventListener("keydown", onKeyDown);
    }

    return () => {
      if (trapFocus) {
        container.removeEventListener("keydown", onKeyDown);
      }
      if (!restoreFocus) return;
      if (opener && opener !== document.body && opener.isConnected) {
        opener.focus();
        return;
      }
      const fallback = returnFocusToRef.current?.();
      if (fallback && fallback.isConnected) {
        fallback.focus();
      }
    };
  }, [containerRef, open, trapFocus, restoreFocus]);
}
