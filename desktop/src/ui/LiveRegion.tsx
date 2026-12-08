import {
  useEffect,
  useState,
  type HTMLAttributes,
  type ReactNode,
} from "react";

/**
 * Shared accessible live-region primitive (WCAG 2.2 SC 4.1.3).
 *
 * - `status`: `role="status"`, `aria-live="polite"`, `aria-atomic="true"` (ARIA22)
 * - `alert`:  `role="alert"`, `aria-live="assertive"`, `aria-atomic="true"` (ARIA19)
 * - `log`:    `role="log"`, `aria-live="polite"`, `aria-atomic="false"`,
 *             `aria-relevant="additions text"` (ARIA23)
 *
 * Always renders its container element in the DOM so assistive technologies
 * (NVDA, JAWS, VoiceOver) observe subsequent text updates reliably.
 */

export type LiveRegionMode = "status" | "alert" | "log";
export type LiveRegionElement = "div" | "span" | "p" | "ol" | "ul";

export interface LiveRegionProps
  extends Omit<HTMLAttributes<HTMLElement>, "role" | "aria-live" | "aria-atomic" | "aria-relevant"> {
  /** Semantic live-region mode. Defaults to `"status"`. */
  mode?: LiveRegionMode;
  /** Underlying HTML element tag. Defaults to `"div"`. */
  as?: LiveRegionElement;
  /**
   * Optional string message mode. When provided, supports `debounceMs` and
   * `composing` (IME suppression) so rapid updates do not flood speech output.
   */
  message?: string | null;
  /** Delay in milliseconds before updating announced `message`. Defaults to 0. */
  debounceMs?: number;
  /** Suppress updates to `message` while IME composition is active. */
  composing?: boolean;
  /** Override `aria-atomic`. Defaults to `true` for status/alert, `false` for log. */
  atomic?: boolean;
  /** Override `aria-relevant`. Defaults to `"additions text"` for log. */
  relevant?: "additions" | "additions text" | "all" | "removals" | "text";
  /**
   * When true, sets `aria-live="off"` while preserving `role` to prevent
   * duplicate speech when another live region (e.g. Toast) speaks the same text.
   */
  muted?: boolean;
  /** Visually hide the container while keeping it accessible to screen readers. */
  visuallyHidden?: boolean;
  children?: ReactNode;
}

export function liveRegionAttributes(
  mode: LiveRegionMode = "status",
  options: {
    atomic?: boolean;
    relevant?: LiveRegionProps["relevant"];
    muted?: boolean;
  } = {},
): {
  role: LiveRegionMode;
  "aria-live": "polite" | "assertive" | "off";
  "aria-atomic": "true" | "false";
  "aria-relevant"?: LiveRegionProps["relevant"];
} {
  const defaultLive = mode === "alert" ? "assertive" : "polite";
  const defaultAtomic = mode !== "log";
  const attrs: {
    role: LiveRegionMode;
    "aria-live": "polite" | "assertive" | "off";
    "aria-atomic": "true" | "false";
    "aria-relevant"?: LiveRegionProps["relevant"];
  } = {
    role: mode,
    "aria-live": options.muted ? "off" : defaultLive,
    "aria-atomic": (options.atomic ?? defaultAtomic) ? "true" : "false",
  };
  const relevant = options.relevant ?? (mode === "log" ? "additions text" : undefined);
  if (relevant) {
    attrs["aria-relevant"] = relevant;
  }
  return attrs;
}

export function LiveRegion({
  mode = "status",
  as = "div",
  message,
  debounceMs = 0,
  composing = false,
  atomic,
  relevant,
  muted = false,
  visuallyHidden = false,
  className,
  children,
  ...rest
}: LiveRegionProps) {
  const usesMessage = message !== undefined;
  const normalizedMessage = message ?? "";
  const [settledMessage, setSettledMessage] = useState<string>(() =>
    usesMessage && (debounceMs > 0 || composing) ? "" : normalizedMessage,
  );

  useEffect(() => {
    if (!usesMessage) return;
    if (composing) return;
    if (debounceMs <= 0) {
      setSettledMessage(normalizedMessage);
      return;
    }
    const timer = setTimeout(() => {
      setSettledMessage(normalizedMessage);
    }, debounceMs);
    return () => {
      clearTimeout(timer);
    };
  }, [usesMessage, normalizedMessage, debounceMs, composing]);

  const content = usesMessage
    ? debounceMs <= 0 && !composing
      ? normalizedMessage
      : settledMessage
    : children;

  const classes = [visuallyHidden ? "rl-sr-only" : "", className ?? ""]
    .filter(Boolean)
    .join(" ");

  const Tag = as;
  const attrs = liveRegionAttributes(mode, { atomic, relevant, muted });

  return (
    <Tag
      {...(rest as HTMLAttributes<HTMLElement>)}
      {...attrs}
      className={classes || undefined}
    >
      {content}
    </Tag>
  );
}
