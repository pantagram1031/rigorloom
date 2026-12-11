import type { HTMLAttributes } from "react";

import { wp3t, type Wp3VocabKey } from "../i18n/v2/wp3";
import type { UiLanguage } from "../i18n/vocabulary";
import { principleAttributes, type DataSource } from "./attributes";
import { Icon, type IconName } from "./icons";

export type ReviewIndicatorState =
  | "fact"
  | "attn"
  | "stale"
  | "test"
  | "pending"
  | "accepted"
  | "rejected"
  | "decided";

export type ReviewIndicatorVariant = "outline" | "inline" | "raster" | "scrollmap";

export type ReviewIndicatorPattern =
  | "double"
  | "dashed"
  | "hatched"
  | "solid"
  | "dotted"
  | "hollow";

export interface ReviewIndicatorMeta {
  readonly state: ReviewIndicatorState;
  readonly icon: IconName;
  readonly pattern: ReviewIndicatorPattern;
  readonly labelKey: Wp3VocabKey;
  readonly fact?: boolean;
  readonly accent?: boolean;
}

export const REVIEW_INDICATOR_STATES = [
  "fact",
  "attn",
  "stale",
  "test",
  "pending",
  "accepted",
  "rejected",
  "decided",
] as const;

export const REVIEW_INDICATOR_META: Readonly<Record<ReviewIndicatorState, ReviewIndicatorMeta>> = {
  fact: {
    state: "fact",
    icon: "reviewFact",
    pattern: "double",
    labelKey: "mark_fact_changed",
    fact: true,
  },
  attn: {
    state: "attn",
    icon: "reviewAttn",
    pattern: "dashed",
    labelKey: "review_state_attn",
  },
  stale: {
    state: "stale",
    icon: "reviewStale",
    pattern: "dashed",
    labelKey: "review_state_stale",
  },
  test: {
    state: "test",
    icon: "reviewTest",
    pattern: "hatched",
    labelKey: "mark_source_test",
  },
  pending: {
    state: "pending",
    icon: "reviewPending",
    pattern: "solid",
    labelKey: "review_state_pending",
    accent: true,
  },
  accepted: {
    state: "accepted",
    icon: "check",
    pattern: "dotted",
    labelKey: "review_state_accepted",
  },
  rejected: {
    state: "rejected",
    icon: "reviewRejected",
    pattern: "dotted",
    labelKey: "review_state_rejected",
  },
  decided: {
    state: "decided",
    icon: "reviewDecided",
    pattern: "hollow",
    labelKey: "review_state_decided",
  },
};

export function getReviewIndicatorMeta(state: ReviewIndicatorState): ReviewIndicatorMeta {
  return REVIEW_INDICATOR_META[state];
}

export function getReviewIndicatorLabel(
  state: ReviewIndicatorState,
  language: UiLanguage = "ko",
): string {
  return wp3t(REVIEW_INDICATOR_META[state].labelKey, language);
}

export function formatReviewChangeAria(
  changeNumber: number | string,
  state: ReviewIndicatorState,
  language: UiLanguage = "ko",
): string {
  return wp3t("review_change_state_aria", language, [
    changeNumber,
    getReviewIndicatorLabel(state, language),
  ]);
}

export interface ReviewStateLike {
  readonly isFactChanged?: boolean;
  readonly isStale?: boolean;
  readonly source?: DataSource | string;
  readonly decision?: "pending" | "accepted" | "rejected" | string;
}

export function resolveReviewIndicatorState(change: ReviewStateLike): ReviewIndicatorState {
  if (change.isFactChanged) return "fact";
  if (change.isStale) return "stale";
  if (change.source === "test") return "test";
  if (change.decision === "rejected") return "rejected";
  if (change.decision === "accepted") return "accepted";
  return "pending";
}

export interface ReviewIndicatorProps extends HTMLAttributes<HTMLSpanElement> {
  state: ReviewIndicatorState;
  variant: ReviewIndicatorVariant;
  language?: UiLanguage;
  /** Override the default localized state label. */
  label?: string;
  /** Render visually decorative icon (aria-hidden) when parent exposes accessible text. */
  decorative?: boolean;
  /** Optional explicit provenance attribute (`agent` | `user` | `test` | `revert`). */
  source?: DataSource;
  /** Explicit icon pixel size override. */
  size?: number;
}

const DEFAULT_SIZES: Readonly<Record<ReviewIndicatorVariant, number>> = {
  outline: 12,
  inline: 11,
  raster: 12,
  scrollmap: 10,
};

function renderScrollmapGlyph(state: ReviewIndicatorState) {
  if (state === "fact") {
    return (
      <svg
        width={10}
        height={14}
        viewBox="0 0 10 14"
        fill="currentColor"
        className="rl-review-indicator-silhouette"
        aria-hidden="true"
      >
        <path d="M2 0H8V4L10 7L8 10V14H2V10L0 7L2 4Z" />
      </svg>
    );
  }
  return <span className={`rl-review-indicator-bar rl-review-indicator-bar--${state}`} aria-hidden="true" />;
}

export function ReviewIndicator({
  state,
  variant,
  language = "ko",
  label,
  decorative = false,
  source,
  size,
  className = "",
  title,
  ...rest
}: ReviewIndicatorProps) {
  const meta = REVIEW_INDICATOR_META[state];
  const resolvedLabel = label ?? getReviewIndicatorLabel(state, language);
  const iconSize = size ?? DEFAULT_SIZES[variant];

  const classes = [
    "rl-review-indicator",
    `rl-review-indicator--${variant}`,
    `rl-review-indicator--${state}`,
    className,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <span
      className={classes}
      data-review-state={state}
      data-review-pattern={meta.pattern}
      title={title ?? (decorative ? undefined : resolvedLabel)}
      aria-hidden={decorative ? true : undefined}
      {...principleAttributes({
        fact: meta.fact,
        accent: meta.accent && variant === "outline",
        source,
      })}
      {...rest}
    >
      {variant === "scrollmap" ? (
        renderScrollmapGlyph(state)
      ) : (
        <Icon
          name={meta.icon}
          size={iconSize}
          label={decorative ? undefined : resolvedLabel}
          className="rl-review-indicator-icon"
        />
      )}
    </span>
  );
}
