import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { Tag } from "./Tag";
import { isImeComposing, principleAttributes } from "./attributes";

export type TabOrientation = "horizontal" | "vertical";

export interface RovingTabItem<T extends string = string> {
  id: T;
  disabled?: boolean;
}

export interface TabItem<T extends string = string> extends RovingTabItem<T> {
  label: ReactNode;
  count?: number;
  countTone?: "accent" | "attn" | "neutral";
  testId?: string;
}

export interface TabsProps<T extends string = string> {
  items: readonly TabItem<T>[];
  value: T;
  onChange: (next: T) => void;
  ariaLabel: string;
  orientation?: TabOrientation;
  idPrefix?: string;
  panelId?: string;
  testId?: string;
  className?: string;
}

export interface UseRovingTablistOptions<T extends string = string> {
  items: readonly RovingTabItem<T>[];
  value: T;
  onChange: (next: T) => void;
  orientation?: TabOrientation;
  idPrefix?: string;
  panelId?: string;
  /**
   * When true (default), arrow/Home/End keys activate the focused tab immediately.
   * When false, arrow/Home/End move focus only and Enter/Space activate the focused tab.
   */
  activateOnFocus?: boolean;
}

function sanitizeIdPart(raw: string): string {
  return raw.replace(/[^a-zA-Z0-9_-]/g, "-");
}

export function tabElementId(idPrefix: string | undefined, id: string): string | undefined {
  return idPrefix ? `${idPrefix}-tab-${sanitizeIdPart(id)}` : undefined;
}

export function tabPanelId(
  idPrefix: string | undefined,
  id: string,
  explicitPanelId?: string,
): string | undefined {
  if (explicitPanelId) return explicitPanelId;
  return idPrefix ? `${idPrefix}-panel-${sanitizeIdPart(id)}` : undefined;
}

/**
 * Shared roving-tabindex hook for horizontal and vertical `role="tablist"` widgets
 * (WCAG 2.2 SC 2.1.1 / G202, SC 4.1.2 / ARIA14 & ARIA16).
 */
export function useRovingTablist<T extends string = string>({
  items,
  value,
  onChange,
  orientation = "horizontal",
  idPrefix,
  panelId: explicitPanelId,
  activateOnFocus = true,
}: UseRovingTablistOptions<T>) {
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const [focusedId, setFocusedId] = useState<T>(value);

  refs.current.length = items.length;

  useEffect(() => {
    setFocusedId(value);
  }, [value]);

  const enabledIndices = items
    .map((item, idx) => (item.disabled ? -1 : idx))
    .filter((idx) => idx >= 0);

  const effectiveFocusedId =
    activateOnFocus
      ? value
      : items.some((item) => item.id === focusedId && !item.disabled)
        ? focusedId
        : value;

  const hasMatchingFocusable = items.some(
    (item) => item.id === effectiveFocusedId && !item.disabled,
  );
  const fallbackFocusId = !hasMatchingFocusable && enabledIndices.length > 0
    ? items[enabledIndices[0]!]!.id
    : effectiveFocusedId;

  const moveFocus = useCallback(
    (nextIdx: number) => {
      const item = items[nextIdx];
      if (!item || item.disabled) return;
      setFocusedId(item.id);
      refs.current[nextIdx]?.focus();
      if (activateOnFocus) {
        onChange(item.id);
      }
    },
    [items, activateOnFocus, onChange],
  );

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLButtonElement>, currentIdx: number) => {
      if (isImeComposing(event) || enabledIndices.length === 0) return;
      const pos = enabledIndices.indexOf(currentIdx);
      if (pos === -1) return;

      const nextKey = orientation === "vertical" ? "ArrowDown" : "ArrowRight";
      const prevKey = orientation === "vertical" ? "ArrowUp" : "ArrowLeft";

      if (event.key === nextKey) {
        event.preventDefault();
        moveFocus(enabledIndices[(pos + 1) % enabledIndices.length]!);
      } else if (event.key === prevKey) {
        event.preventDefault();
        moveFocus(enabledIndices[(pos - 1 + enabledIndices.length) % enabledIndices.length]!);
      } else if (event.key === "Home") {
        event.preventDefault();
        moveFocus(enabledIndices[0]!);
      } else if (event.key === "End") {
        event.preventDefault();
        moveFocus(enabledIndices[enabledIndices.length - 1]!);
      } else if (!activateOnFocus && (event.key === "Enter" || event.key === " ")) {
        const item = items[currentIdx];
        if (!item || item.disabled) return;
        event.preventDefault();
        onChange(item.id);
      }
    },
    [enabledIndices, orientation, moveFocus, activateOnFocus, items, onChange],
  );

  const focusTabByIndex = useCallback((idx: number) => {
    const item = items[idx];
    if (!item || item.disabled) return;
    setFocusedId(item.id);
    refs.current[idx]?.focus();
  }, [items]);

  const resetFocusToActive = useCallback(() => {
    setFocusedId(value);
  }, [value]);

  const getTablistProps = useCallback(
    (ariaLabel: string) => ({
      role: "tablist" as const,
      "aria-label": ariaLabel,
      "aria-orientation": orientation,
    }),
    [orientation],
  );

  const getTabProps = useCallback(
    (id: T, idx: number, disabled?: boolean) => {
      const selected = id === value;
      const isRovingTarget = !disabled && id === fallbackFocusId;
      return {
        id: tabElementId(idPrefix, id),
        ref: (el: HTMLButtonElement | null) => {
          refs.current[idx] = el;
        },
        role: "tab" as const,
        "aria-selected": selected,
        "aria-controls": tabPanelId(idPrefix, id, explicitPanelId),
        disabled,
        tabIndex: isRovingTarget ? 0 : -1,
        onFocus: () => {
          if (!disabled) setFocusedId(id);
        },
        onClick: () => {
          if (!disabled) {
            setFocusedId(id);
            onChange(id);
          }
        },
        onKeyDown: (e: KeyboardEvent<HTMLButtonElement>) => handleKeyDown(e, idx),
      };
    },
    [value, fallbackFocusId, idPrefix, explicitPanelId, onChange, handleKeyDown],
  );

  const getPanelProps = useCallback(
    (id: T = value) => ({
      id: tabPanelId(idPrefix, id, explicitPanelId),
      role: "tabpanel" as const,
      "aria-labelledby": tabElementId(idPrefix, id),
    }),
    [value, idPrefix, explicitPanelId],
  );

  return {
    focusedId: fallbackFocusId,
    setFocusedId,
    focusTabByIndex,
    resetFocusToActive,
    getTablistProps,
    getTabProps,
    getPanelProps,
  };
}

/**
 * Text tab strip (32 px `--h-tabrow`, 2 px `--ink` active underline, no track, no shadow).
 * Used for the 5 left panes (`파일 · 개요 · 빈칸 · 찾기 · 기록`) and 3 right panel panes
 * (`변경 · 에이전트 · 점검`), per J1 §1 Defects 4 and 15.
 */
export function Tabs<T extends string = string>({
  items,
  value,
  onChange,
  ariaLabel,
  orientation = "horizontal",
  idPrefix,
  panelId,
  testId,
  className = "",
}: TabsProps<T>) {
  const { getTablistProps, getTabProps } = useRovingTablist({
    items,
    value,
    onChange,
    orientation,
    idPrefix,
    panelId,
  });

  return (
    <div
      {...getTablistProps(ariaLabel)}
      data-testid={testId}
      className={`rl-tabs ${className}`.trim()}
      {...principleAttributes({ docked: true })}
    >
      {items.map((item, idx) => {
        const selected = item.id === value;
        const showCount = item.count !== undefined && item.count > 0;
        const countTone = item.countTone ?? "neutral";
        const tabProps = getTabProps(item.id, idx, item.disabled);
        return (
          <button
            key={item.id}
            type="button"
            data-testid={item.testId}
            className={`rl-tab${selected ? " rl-tab--active" : ""}`}
            {...tabProps}
          >
            <span className="rl-tab-label">{item.label}</span>
            {showCount ? (
              <Tag
                tone={countTone === "accent" ? "agent" : countTone === "attn" ? "attn" : "neutral"}
                accentCount={countTone === "accent"}
                numeric
              >
                {item.count}
              </Tag>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
