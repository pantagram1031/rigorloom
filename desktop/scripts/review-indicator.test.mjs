import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import vm from "node:vm";
import test from "node:test";
import { fileURLToPath } from "node:url";
import React, { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC_DIR = path.resolve(HERE, "../src");
const nodeRequire = createRequire(import.meta.url);

function loadTsx(relPath, imports = {}) {
  const fullPath = path.join(SRC_DIR, relPath);
  const { outputText } = ts.transpileModule(fs.readFileSync(fullPath, "utf8"), {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
    fileName: fullPath,
  });
  const mod = { exports: {} };
  const requireImport = (id) => (id in imports ? imports[id] : nodeRequire(id));
  vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(
    mod.exports,
    requireImport,
    mod,
  );
  return mod.exports;
}

const attributes = loadTsx("ui/attributes.ts");
const icons = loadTsx("ui/icons.tsx");
const wp3 = loadTsx("i18n/v2/wp3.ts");
const reviewIndicatorMod = loadTsx("ui/ReviewIndicator.tsx", {
  "../i18n/v2/wp3": wp3,
  "./attributes": attributes,
  "./icons": icons,
});
const {
  REVIEW_INDICATOR_META,
  REVIEW_INDICATOR_STATES,
  ReviewIndicator,
  formatReviewChangeAria,
  getReviewIndicatorLabel,
  getReviewIndicatorMeta,
  resolveReviewIndicatorState,
} = reviewIndicatorMod;

const uiBarrel = {
  ...reviewIndicatorMod,
  ...icons,
  ...attributes,
};

test("ReviewIndicator maps all 8 review states to unique icons, patterns, and bilingual wp3 labels", () => {
  const expectedStates = [
    "fact",
    "attn",
    "stale",
    "test",
    "pending",
    "accepted",
    "rejected",
    "decided",
  ];
  assert.deepEqual([...REVIEW_INDICATOR_STATES], expectedStates);

  const iconNames = new Set();
  for (const state of expectedStates) {
    const meta = getReviewIndicatorMeta(state);
    assert.equal(meta.state, state);
    assert.ok(icons.ICON_NAMES.includes(meta.icon), `Unknown icon ${meta.icon} for ${state}`);
    iconNames.add(meta.icon);
    assert.ok(meta.pattern.length > 0);
    const ko = getReviewIndicatorLabel(state, "ko");
    const en = getReviewIndicatorLabel(state, "en");
    assert.ok(ko.trim().length > 0, `Missing ko label for ${state}`);
    assert.ok(en.trim().length > 0, `Missing en label for ${state}`);
    assert.equal(/[A-Za-z]/.test(ko), false, `Latin chars in ko label for ${state}: ${ko}`);
  }
  assert.equal(iconNames.size, expectedStates.length, "Every review state must have a unique icon");
  assert.equal(formatReviewChangeAria(3, "fact", "en"), "Change 3, Changed fact");
  assert.equal(formatReviewChangeAria(3, "fact", "ko"), "변경 3, 바뀐 사실");
  assert.equal(formatReviewChangeAria(4, "attn", "en"), "Change 4, Needs review");
  assert.equal(formatReviewChangeAria(4, "attn", "ko"), "변경 4, 확인 필요");
});

test("resolveReviewIndicatorState prioritizes fact > stale > test > rejected > accepted > pending", () => {
  assert.equal(resolveReviewIndicatorState({ isFactChanged: true, isStale: true, decision: "accepted" }), "fact");
  assert.equal(resolveReviewIndicatorState({ isFactChanged: false, isStale: true, source: "test" }), "stale");
  assert.equal(resolveReviewIndicatorState({ isFactChanged: false, isStale: false, source: "test" }), "test");
  assert.equal(resolveReviewIndicatorState({ decision: "rejected" }), "rejected");
  assert.equal(resolveReviewIndicatorState({ decision: "accepted" }), "accepted");
  assert.equal(resolveReviewIndicatorState({ decision: "pending" }), "pending");
});

test("ReviewIndicator renders distinct variants with proper data-fact/data-accent scoping", () => {
  const factHtml = renderToStaticMarkup(
    createElement(ReviewIndicator, { state: "fact", variant: "outline", language: "en" }),
  );
  assert.match(factHtml, /data-fact=""/);
  assert.match(factHtml, /data-review-state="fact"/);
  assert.match(factHtml, /data-review-pattern="double"/);
  assert.match(factHtml, /data-icon="reviewFact"/);
  assert.match(factHtml, /aria-label="Changed fact"/);

  const attnHtml = renderToStaticMarkup(
    createElement(ReviewIndicator, { state: "attn", variant: "outline", language: "en" }),
  );
  assert.doesNotMatch(attnHtml, /data-fact=/);
  assert.match(attnHtml, /data-icon="reviewAttn"/);
  assert.match(attnHtml, /aria-label="Needs review"/);

  const scrollFactHtml = renderToStaticMarkup(
    createElement(ReviewIndicator, { state: "fact", variant: "scrollmap", language: "en", decorative: true }),
  );
  assert.match(scrollFactHtml, /<svg[^>]*rl-review-indicator-silhouette/);

  const scrollDecidedHtml = renderToStaticMarkup(
    createElement(ReviewIndicator, { state: "decided", variant: "scrollmap", language: "en", decorative: true }),
  );
  assert.match(scrollDecidedHtml, /rl-review-indicator-bar--decided/);
});

test("ReviewMark renders corner glyph and preserves data-fact, data-selected, data-decision, and data-source", () => {
  const { ReviewMark } = loadTsx("canvas/ReviewMark.tsx", {
    "../ui": uiBarrel,
  });

  const factHtml = renderToStaticMarkup(
    createElement(ReviewMark, {
      change: {
        id: "op-1",
        n: 2,
        isFactChanged: true,
        isStale: false,
        source: "agent",
        decision: "pending",
      },
      zoom: 1,
      selected: true,
      language: "en",
    }),
  );
  assert.match(factHtml, /class="rl-review-mark rl-review-mark--fact"/);
  assert.match(factHtml, /data-fact="true"/);
  assert.match(factHtml, /data-selected="true"/);
  assert.match(factHtml, /data-decision="pending"/);
  assert.match(factHtml, /data-source="agent"/);
  assert.match(factHtml, /data-review-state="fact"/);
  assert.match(factHtml, /rl-review-indicator--raster/);
  assert.match(factHtml, /data-icon="reviewFact"/);

  const rejectedHtml = renderToStaticMarkup(
    createElement(ReviewMark, {
      change: {
        id: "op-2",
        n: 5,
        isFactChanged: false,
        isStale: false,
        source: "agent",
        decision: "rejected",
      },
      zoom: 1,
      selected: false,
      language: "en",
    }),
  );
  assert.match(rejectedHtml, /data-decision="rejected"/);
  assert.match(rejectedHtml, /data-icon="reviewRejected"/);
});

test("ScrollMap renders distinct tick silhouettes and state-aware localized aria-label", () => {
  const { ScrollMap } = loadTsx("canvas/ScrollMap.tsx", {
    "../i18n/v2/wp3": wp3,
    "../ui": uiBarrel,
  });

  const ticks = [
    {
      topPct: 15,
      item: { id: "c1", n: 1, isFactChanged: false, isStale: false, source: "agent", decision: "accepted" },
    },
    {
      topPct: 35,
      item: { id: "c2", n: 2, isFactChanged: true, isStale: false, source: "agent", decision: "pending" },
    },
    {
      topPct: 55,
      item: { id: "c3", n: 3, isFactChanged: false, isStale: false, source: "agent", decision: "pending" },
    },
    {
      topPct: 75,
      item: { id: "c4", n: 4, isFactChanged: false, isStale: true, source: "agent", decision: "pending" },
    },
  ];

  const enHtml = renderToStaticMarkup(
    createElement(ScrollMap, {
      ticks,
      selectedChangeId: "c2",
      thumbTopPct: 10,
      thumbHeightPct: 30,
      language: "en",
      onSelect: () => {},
    }),
  );

  assert.match(enHtml, /data-testid="scrollmap-tick-1"[^>]*aria-label="Change 1, Decided"/);
  assert.match(enHtml, /data-testid="scrollmap-tick-2"[^>]*data-fact="true"[^>]*aria-label="Change 2, Changed fact"/);
  assert.match(enHtml, /data-testid="scrollmap-tick-3"[^>]*data-source="agent"[^>]*aria-label="Change 3, Pending"/);
  assert.match(enHtml, /data-testid="scrollmap-tick-4"[^>]*aria-label="Change 4, Needs review"/);
  assert.match(enHtml, /rl-review-indicator-silhouette/);
  assert.match(enHtml, /rl-review-indicator-bar--attn/);
  assert.match(enHtml, /rl-review-indicator-bar--pending/);
  assert.match(enHtml, /rl-review-indicator-bar--decided/);

  const koHtml = renderToStaticMarkup(
    createElement(ScrollMap, {
      ticks,
      selectedChangeId: "c2",
      thumbTopPct: 10,
      thumbHeightPct: 30,
      language: "ko",
      onSelect: () => {},
    }),
  );
  assert.match(koHtml, /aria-label="변경 2, 바뀐 사실"/);
  assert.match(koHtml, /aria-label="변경 4, 확인 필요"/);
});

test("OutlinePane renders distinct icons for fact/warning, non-color range glyphs, and accessible status text", () => {
  const sampleNodes = [
    {
      id: "sec-1",
      title: "1. Project Overview",
      depth: 1,
      page: 1,
      kind: "heading",
      itemIds: ["c1"],
      markRange: "1",
      hasFact: false,
      hasWarning: false,
      allDecided: true,
    },
    {
      id: "sec-2",
      title: "2. Budget & Funding",
      depth: 1,
      page: 1,
      kind: "heading",
      itemIds: ["c2", "c3"],
      markRange: "2–3",
      hasFact: true,
      hasWarning: true,
      allDecided: false,
    },
  ];

  const { OutlinePane } = loadTsx("panes/OutlinePane.tsx", {
    react: React,
    "../i18n/v2/wp3": wp3,
    "../ui": uiBarrel,
    "../model/page": { extractDocumentOutline: () => sampleNodes },
    "../store": {
      activeInspect: (s) => s.inspect,
      activeSession: (s) => s.session,
      activeDisplayText: (s) => s.texts,
      useWorkspace: (sel) =>
        sel({
          session: { sessionId: "s1" },
          inspect: { graph: { tables: [], paragraphs: [] } },
          texts: [],
          language: "en",
        }),
    },
    "../workspace/externalPlan": { buildRegionTextMap: () => ({}) },
    "../canvas/changes": { useCanvasChanges: () => [] },
    "../canvas/controller": {
      canvas: { select: () => {} },
      scrollCanvasToTarget: () => {},
      setCanvasSlice: () => {},
      useCanvasSlice: () => ({ selectedChangeId: "c2", selectedSeatKey: null }),
    },
    "./panes.css": {},
  });

  const html = renderToStaticMarkup(createElement(OutlinePane));
  assert.doesNotMatch(html, /rl-outline-dot/);
  assert.match(html, /data-icon="reviewFact"/);
  assert.match(html, /data-icon="reviewAttn"/);
  assert.match(html, /data-icon="reviewDecided"/);
  assert.match(html, /data-icon="reviewPending"/);
  assert.match(html, /class="rl-sr-only">[^<]*Changed fact, Needs review, Changes 2–3, Pending/);
  assert.match(html, /class="rl-sr-only">[^<]*Changes 1, Decided/);
});

test("panes.css, canvas.css, and ui.css contain zero raw hex color literals", () => {
  const hexRe = /#[0-9a-fA-F]{3,8}\b/;
  for (const rel of ["ui/ui.css", "panes/panes.css", "canvas/canvas.css"]) {
    const raw = fs.readFileSync(path.join(SRC_DIR, rel), "utf8");
    const stripped = raw.replace(/\/\*[\s\S]*?\*\//g, "");
    assert.equal(hexRe.test(stripped), false, `Unexpected hex literal in ${rel}`);
  }
});
