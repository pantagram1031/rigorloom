import type { CSSProperties } from "react";
import type { CanvasChangeRef } from "../model/page";
import type { UiLanguage } from "../types";
import { ReviewIndicator, resolveReviewIndicatorState } from "../ui";

export function ReviewMark({ change, zoom, selected, language = "ko" }: {
  change: CanvasChangeRef;
  zoom: number;
  selected: boolean;
  language?: UiLanguage;
}) {
  const state = resolveReviewIndicatorState(change);
  return (
    <span
      className={`rl-review-mark rl-review-mark--${state}`}
      data-fact={change.isFactChanged || undefined}
      data-source={change.source}
      data-selected={selected || undefined}
      data-decision={change.decision}
      data-review-state={state}
      style={{ "--review-pixel": `${1 / zoom}px` } as CSSProperties}
      aria-hidden="true"
    >
      <ReviewIndicator
        state={state}
        variant="raster"
        language={language}
        decorative
      />
    </span>
  );
}
