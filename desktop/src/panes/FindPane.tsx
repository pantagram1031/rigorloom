import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  type KeyboardEvent,
} from "react";

import { wp3t } from "../i18n/v2/wp3";
import {
  formatCellAddress,
  formatParaAddress,
  formatSeatLocation,
  legacyCellKey,
  type CanvasChangeRef,
} from "../model/page";
import {
  activeInspect,
  activeSession,
  activeDisplayText,
  useWorkspace,
} from "../store";
import { buildRegionTextMap } from "../workspace/externalPlan";
import { deriveBlankCellLabel } from "../workspace/fieldLabels";
import { useCanvasChanges } from "../canvas/changes";
import {
  collectTextMatches,
  compileFindPattern,
  replaceAllFindMatches,
  replaceFindMatch,
  type FindMatchItem,
} from "../canvas/actions";
import {
  DEFAULT_FIND_OPTIONS,
  usePublishedKnownPages,
  scrollCanvasToTarget,
  setCanvasSlice,
  useCanvasSlice,
  usePublishedPageSource,
  type FindOptions,
} from "../canvas/controller";
import "./panes.css";

export function FindPane() {
  const session = useWorkspace(activeSession);
  const inspect = useWorkspace(activeInspect);
  const texts = useWorkspace(activeDisplayText);
  const language = useWorkspace((s) => s.language);
  const slice = useCanvasSlice(session?.sessionId);
  const pageSource = usePublishedPageSource();
  const knownPagesMap = usePublishedKnownPages();

  const findInputRef = useRef<HTMLInputElement | null>(null);
  const replaceInputRef = useRef<HTMLInputElement | null>(null);
  const composingRef = useRef(false);

  const textMap = useMemo(() => buildRegionTextMap(texts), [texts]);

  const changes = useCanvasChanges(session?.sessionId ?? null, textMap);

  const findOptions: FindOptions = slice.findOptions ?? DEFAULT_FIND_OPTIONS;

  const cellEffectiveChanges = useMemo(() => {
    const map = new Map<string, CanvasChangeRef>();
    for (const ch of changes) {
      if (!ch.cellKey || ch.decision === "rejected") continue;
      if (ch.opKind === "fill_cell" || ch.opKind === "replace_at_cell") {
        map.set(ch.cellKey, ch);
      }
    }
    return map;
  }, [changes]);

  const paraEffectiveChanges = useMemo(() => {
    const map = new Map<string, CanvasChangeRef>();
    for (const ch of changes) {
      if (ch.atPara === undefined || ch.decision === "rejected") continue;
      if (ch.opKind === "set_run") {
        map.set(`p:${ch.atPara}#${ch.run ?? 0}`, ch);
      }
    }
    return map;
  }, [changes]);

  const compiledPattern = useMemo(
    () => compileFindPattern(slice.findQuery, findOptions),
    [slice.findQuery, findOptions],
  );
  const regexError = compiledPattern.error;

  const matches = useMemo<FindMatchItem[]>(() => {
    const pattern = compiledPattern.pattern;
    if (!inspect || !pattern) return [];
    const out: FindMatchItem[] = [];

    const knownPages =
      pageSource?.kind === "engine" ? knownPagesMap : null;

    for (const tbl of inspect.graph.tables) {
      const sorted = [...tbl.cells]
        .filter((c) => c.classification !== "spacer")
        .sort((a, b) => a.addr.row - b.addr.row || a.addr.col - b.addr.col);
      for (const cell of sorted) {
        const key = legacyCellKey(tbl.index, cell.addr.row, cell.addr.col);
        const effectiveChange = cellEffectiveChanges.get(key);
        const text =
          effectiveChange?.after ??
          textMap[key]?.text ??
          cell.textPreview ??
          "";
        const spans = collectTextMatches(text, pattern);
        if (spans.length === 0) continue;
        const baseLabel =
          deriveBlankCellLabel(
            inspect,
            textMap,
            tbl.index,
            cell.addr.row,
            cell.addr.col,
            language,
          ) ??
          formatSeatLocation(
            null,
            tbl.index,
            cell.addr.row,
            cell.addr.col,
            language,
          );
        const cellAddr = formatCellAddress(tbl.index, cell.addr.row, cell.addr.col);
        const cellPage = knownPages?.get(key) ?? knownPages?.get(cellAddr) ?? null;
        const locationLabel = formatSeatLocation(
          cellPage,
          tbl.index,
          cell.addr.row,
          cell.addr.col,
          language,
        );
        for (let i = 0; i < spans.length; i += 1) {
          const span = spans[i];
          const label =
            spans.length > 1 ? `${baseLabel} (${i + 1}/${spans.length})` : baseLabel;
          out.push({
            id: `${key}@${span.index}`,
            targetType: "cell",
            cellKey: key,
            table: tbl.index,
            row: cell.addr.row,
            col: cell.addr.col,
            label,
            locationLabel,
            text,
            matchStart: span.index,
            matchEnd: span.index + span.length,
          });
        }
      }
    }

    for (const para of inspect.graph.paragraphs) {
      const pKey = `p:${para.at_para}`;
      const effectiveChange = paraEffectiveChanges.get(`${pKey}#0`);
      const text = effectiveChange?.after ?? textMap[pKey]?.text ?? para.text ?? "";
      if (!text.trim()) continue;
      const spans = collectTextMatches(text, pattern);
      if (spans.length === 0) continue;
      const paraAddr = formatParaAddress(para.at_para);
      const paraPage = knownPages?.get(pKey) ?? knownPages?.get(paraAddr) ?? null;
      const baseLabel = text.slice(0, 24);
      const locationLabel =
        paraPage !== null ? wp3t("outline_page_header", language, [paraPage]) : "";
      for (let i = 0; i < spans.length; i += 1) {
        const span = spans[i];
        const label =
          spans.length > 1 ? `${baseLabel} (${i + 1}/${spans.length})` : baseLabel;
        out.push({
          id: `${pKey}@${span.index}`,
          targetType: "para",
          atPara: para.at_para,
          run: 0,
          label,
          locationLabel,
          text,
          matchStart: span.index,
          matchEnd: span.index + span.length,
        });
      }
    }

    return out;
  }, [
    inspect,
    compiledPattern.pattern,
    cellEffectiveChanges,
    paraEffectiveChanges,
    textMap,
    language,
    pageSource,
    knownPagesMap,
  ]);

  const safeIndex =
    matches.length === 0
      ? 0
      : Math.max(0, Math.min(slice.activeFindIndex, matches.length - 1));
  const activeMatch = matches[safeIndex] ?? null;

  useEffect(() => {
    const nextKey =
      activeMatch?.cellKey ??
      (activeMatch?.atPara !== undefined ? `p:${activeMatch.atPara}` : null);
    const nextOffset = activeMatch ? activeMatch.matchStart : null;
    setCanvasSlice((prev) => {
      if (
        prev.activeFindCellKey === nextKey &&
        prev.activeFindIndex === safeIndex &&
        prev.activeFindOffset === nextOffset
      ) {
        return prev;
      }
      return {
        ...prev,
        activeFindIndex: safeIndex,
        activeFindCellKey: nextKey,
        activeFindOffset: nextOffset,
      };
    });
  }, [activeMatch, safeIndex]);

  const stepMatch = useCallback((delta: -1 | 1) => {
    if (matches.length === 0) return;
    const next = (safeIndex + delta + matches.length) % matches.length;
    const target = matches[next];
    const nextKey =
      target.cellKey ?? (target.atPara !== undefined ? `p:${target.atPara}` : null);
    setCanvasSlice({
      activeFindIndex: next,
      activeFindCellKey: nextKey,
      activeFindOffset: target.matchStart,
    });
    scrollCanvasToTarget({
      cellKey: target.cellKey ?? null,
      atPara: target.atPara ?? null,
    });
  }, [matches, safeIndex]);

  useEffect(() => {
    const request = slice.findRequest;
    if (request === null) return;
    if (typeof request === "number") {
      stepMatch(request);
    } else {
      const input = request === "replace" && slice.findQuery.trim()
        ? replaceInputRef.current : findInputRef.current;
      input?.focus();
      input?.select();
    }
    setCanvasSlice({ findRequest: null }, session?.sessionId);
  }, [slice.findRequest, slice.findQuery, stepMatch, session?.sessionId]);

  const selectMatchAt = (index: number) => {
    const target = matches[index];
    if (!target) return;
    const nextKey =
      target.cellKey ?? (target.atPara !== undefined ? `p:${target.atPara}` : null);
    setCanvasSlice({
      activeFindIndex: index,
      activeFindCellKey: nextKey,
      activeFindOffset: target.matchStart,
      selectedSeatKey: target.cellKey ?? null,
    });
    scrollCanvasToTarget({
      cellKey: target.cellKey ?? null,
      atPara: target.atPara ?? null,
    });
  };

  const toggleFindOption = (optionKey: keyof FindOptions) => {
    setCanvasSlice((prev) => {
      const current = prev.findOptions ?? DEFAULT_FIND_OPTIONS;
      return {
        ...prev,
        findOptions: {
          ...current,
          [optionKey]: !current[optionKey],
        },
        activeFindIndex: 0,
      };
    });
  };

  const handleFindKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.nativeEvent.isComposing || e.keyCode === 229 || composingRef.current) {
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      stepMatch(e.shiftKey ? -1 : 1);
    }
  };

  const handleReplaceKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.nativeEvent.isComposing || e.keyCode === 229 || composingRef.current) {
      return;
    }
    if (e.key === "Enter" && activeMatch && !regexError) {
      e.preventDefault();
      void replaceFindMatch(
        activeMatch,
        slice.findQuery,
        slice.replaceQuery,
        findOptions,
      );
    }
  };

  const trimmedQuery = slice.findQuery.trim();

  return (
    <section
      className="rl-pane rl-pane--find"
      data-testid="pane-find"
      data-docked="true"
      aria-label={wp3t("pane_find_title", language)}
    >
      <div className="rl-find-form">
        <div className="rl-find-input-row">
          <input
            ref={findInputRef}
            type="text"
            className="rl-find-input"
            data-testid="find-query-input"
            value={slice.findQuery}
            placeholder={wp3t("find_input_placeholder", language)}
            aria-label={wp3t("find_input_placeholder", language)}
            aria-invalid={regexError ? "true" : undefined}
            onCompositionStart={() => {
              composingRef.current = true;
            }}
            onCompositionEnd={() => {
              composingRef.current = false;
            }}
            onChange={(e) =>
              setCanvasSlice({ findQuery: e.target.value, activeFindIndex: 0 })
            }
            onKeyDown={handleFindKeyDown}
          />
          <div
            className="rl-find-options"
            role="group"
            aria-label={wp3t("find_options_label", language)}
          >
            <button
              type="button"
              className={`rl-find-opt-btn${
                findOptions.matchCase ? " rl-find-opt-btn--active" : ""
              }`}
              data-testid="find-opt-case"
              aria-pressed={findOptions.matchCase}
              aria-label={wp3t("find_opt_match_case", language)}
              title={wp3t("find_opt_match_case", language)}
              onClick={() => toggleFindOption("matchCase")}
            >
              Aa
            </button>
            <button
              type="button"
              className={`rl-find-opt-btn${
                findOptions.wholeWord ? " rl-find-opt-btn--active" : ""
              }`}
              data-testid="find-opt-word"
              aria-pressed={findOptions.wholeWord}
              aria-label={wp3t("find_opt_whole_word", language)}
              title={wp3t("find_opt_whole_word", language)}
              onClick={() => toggleFindOption("wholeWord")}
            >
              W
            </button>
            <button
              type="button"
              className={`rl-find-opt-btn${
                findOptions.useRegex ? " rl-find-opt-btn--active" : ""
              }`}
              data-testid="find-opt-regex"
              aria-pressed={findOptions.useRegex}
              aria-label={wp3t("find_opt_regex", language)}
              title={wp3t("find_opt_regex", language)}
              onClick={() => toggleFindOption("useRegex")}
            >
              .*
            </button>
          </div>
          {regexError ? (
            <div
              className="rl-find-error"
              data-testid="find-regex-error"
              role="alert"
            >
              {wp3t("find_invalid_regex", language)}
            </div>
          ) : null}
        </div>

        <div className="rl-find-nav-row">
          <span className="rl-find-count rl-num" data-testid="find-match-count">
            {trimmedQuery.length === 0
              ? wp3t("find_match_pos", language, [0, 0])
              : matches.length > 0
                ? wp3t("find_match_pos", language, [safeIndex + 1, matches.length])
                : wp3t("find_match_pos", language, [0, 0])}
          </span>
          <div className="rl-find-nav-btns">
            <button
              type="button"
              className="rl-pane-btn"
              data-testid="find-prev-btn"
              disabled={matches.length === 0}
              onClick={() => stepMatch(-1)}
            >
              {wp3t("find_prev", language)}
            </button>
            <button
              type="button"
              className="rl-pane-btn"
              data-testid="find-next-btn"
              disabled={matches.length === 0}
              onClick={() => stepMatch(1)}
            >
              {wp3t("find_next", language)}
            </button>
          </div>
        </div>

        <div className="rl-find-replace-box">
          <input
            ref={replaceInputRef}
            type="text"
            className="rl-find-input"
            data-testid="find-replace-input"
            value={slice.replaceQuery}
            placeholder={wp3t("replace_input_placeholder", language)}
            aria-label={wp3t("replace_input_placeholder", language)}
            onCompositionStart={() => {
              composingRef.current = true;
            }}
            onCompositionEnd={() => {
              composingRef.current = false;
            }}
            onChange={(e) => setCanvasSlice({ replaceQuery: e.target.value })}
            onKeyDown={handleReplaceKeyDown}
          />
          <div className="rl-find-replace-btns">
            <button
              type="button"
              className="rl-pane-btn"
              data-testid="replace-one-btn"
              disabled={!activeMatch || !trimmedQuery || regexError !== null}
              onClick={() => {
                if (!activeMatch || regexError !== null) return;
                void replaceFindMatch(
                  activeMatch,
                  slice.findQuery,
                  slice.replaceQuery,
                  findOptions,
                );
              }}
            >
              {wp3t("replace_one", language)}
            </button>
            <button
              type="button"
              className="rl-pane-btn"
              data-testid="replace-all-btn"
              disabled={matches.length === 0 || !trimmedQuery || regexError !== null}
              onClick={() => {
                if (regexError !== null) return;
                void replaceAllFindMatches(
                  matches,
                  slice.findQuery,
                  slice.replaceQuery,
                  findOptions,
                );
              }}
            >
              {wp3t("replace_all", language)}
            </button>
          </div>
        </div>
      </div>

      {trimmedQuery.length > 0 && regexError === null && matches.length === 0 ? (
        <div className="rl-pane-empty" data-testid="find-empty">
          {wp3t("find_no_matches", language, [trimmedQuery])}
        </div>
      ) : matches.length > 0 ? (
        <ul className="rl-find-results rl-pane-scroll" role="list">
          {matches.map((m, idx) => {
            const isActive = idx === safeIndex;
            return (
              <li key={m.id} className="rl-find-row">
                <button
                  type="button"
                  className={`rl-find-hit-btn${
                    isActive ? " rl-find-hit-btn--active" : ""
                  }`}
                  data-testid={`find-match-${idx}`}
                  data-active={isActive ? "true" : undefined}
                  onClick={() => selectMatchAt(idx)}
                >
                  <span className="rl-find-hit-label">{m.label}</span>
                  <span className="rl-find-hit-snippet">
                    {m.text.replace(/\s+/g, " ").trim()}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}
