import { wp3t } from "../i18n/v2/wp3";
import type { CanvasChangeRef } from "../model/page";
import type { UiLanguage } from "../types";

export interface ScrollMapTick {
  item: CanvasChangeRef;
  topPct: number;
}

export interface ScrollMapProps {
  ticks: readonly ScrollMapTick[];
  selectedChangeId: string | null;
  thumbTopPct: number;
  thumbHeightPct: number;
  language: UiLanguage;
  onSelect: (itemId: string) => void;
}

export function nearestScrollMapTick(
  ticks: readonly ScrollMapTick[],
  offsetPct: number,
): ScrollMapTick | null {
  if (ticks.length === 0) return null;
  let nearest = ticks[0];
  let bestDistance = Math.abs(Math.max(1, Math.min(98, nearest.topPct)) - offsetPct);
  for (let i = 1; i < ticks.length; i += 1) {
    const candidate = ticks[i];
    const distance = Math.abs(Math.max(1, Math.min(98, candidate.topPct)) - offsetPct);
    if (distance < bestDistance) {
      nearest = candidate;
      bestDistance = distance;
    }
  }
  return nearest;
}

export function ScrollMap({
  ticks,
  selectedChangeId,
  thumbTopPct,
  thumbHeightPct,
  language,
  onSelect,
}: ScrollMapProps) {
  if (ticks.length === 0) return null;

  return (
    <div
      className="rl-scrollmap"
      data-testid="scroll-map"
      aria-label={wp3t("scrollmap_aria_label", language)}
      onClick={(e) => {
        e.stopPropagation();
        const rect = e.currentTarget.getBoundingClientRect();
        if (rect.height <= 0) return;
        const offsetPct = Math.max(0, Math.min(100, ((e.clientY - rect.top) / rect.height) * 100));
        const nearest = nearestScrollMapTick(ticks, offsetPct);
        if (nearest) onSelect(nearest.item.id);
      }}
    >
      <div
        className="rl-scrollmap-thumb"
        style={{
          top: `${Math.max(0, Math.min(95, thumbTopPct))}%`,
          height: `${Math.max(8, Math.min(100, thumbHeightPct))}%`,
        }}
        aria-hidden="true"
      />
      {ticks.map(({ item, topPct }) => {
        const isSelected = item.id === selectedChangeId;
        const kind = item.isFactChanged
          ? "fact"
          : item.isStale || item.source === "test"
            ? "attn"
            : item.decision === "pending"
              ? "pending"
              : "decided";

        return (
          <span
            key={item.id}
            aria-hidden="true"
            className={`rl-scrollmap-tick rl-scrollmap-tick--${kind}${
              isSelected ? " rl-scrollmap-tick--selected" : ""
            }`}
            style={{ top: `${Math.max(1, Math.min(98, topPct))}%` }}
            data-testid={`scrollmap-tick-${item.n}`}
            data-fact={kind === "fact" ? "true" : undefined}
            data-source={kind === "pending" ? "agent" : undefined}
          />
        );
      })}
    </div>
  );
}
