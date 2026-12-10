// Static CSS floor contracts and ScrollMap spatial pointer behavior for WCAG 2.2 SC 2.5.8.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

const require = createRequire(import.meta.url);
const DESKTOP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function readSrc(relPath) {
  return readFileSync(path.join(DESKTOP_ROOT, "src", relPath), "utf8");
}

function loadTsModule(relPath, stubs = {}) {
  const fullPath = path.join(DESKTOP_ROOT, relPath);
  const source = readFileSync(fullPath, "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
    fileName: fullPath,
  });
  const module = { exports: {} };
  const req = (id) => {
    if (id in stubs) return stubs[id];
    const stripped = id.replace(/\.tsx?$/, "");
    if (stripped in stubs) return stubs[stripped];
    return require(id);
  };
  vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(
    module.exports,
    req,
    module,
  );
  return module.exports;
}

function extractRuleBlock(css, selectorPattern) {
  const match = css.match(new RegExp(`${selectorPattern}\\s*\\{([^}]*)\\}`, "m"));
  assert.ok(match, `Expected CSS rule matching ${selectorPattern}`);
  return match[1];
}

function parsePxToken(css, tokenName) {
  const match = css.match(new RegExp(`${tokenName}\\s*:\\s*(\\d+(?:\\.\\d+)?)px`));
  assert.ok(match, `Expected pixel token ${tokenName}`);
  return Number(match[1]);
}

function findElements(node, predicate, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) {
    for (const child of node) findElements(child, predicate, out);
    return out;
  }
  if (predicate(node)) out.push(node);
  if (node.props && node.props.children !== undefined) {
    findElements(node.props.children, predicate, out);
  }
  return out;
}

test("v2-tokens.css enforces 24px minimum tokens while preserving tokens.css baseline", () => {
  const v2Tokens = readSrc("v2-tokens.css");
  const baseTokens = readSrc("tokens.css");

  assert.ok(parsePxToken(v2Tokens, "--h-status") >= 24, "--h-status in v2-tokens.css must be >= 24px");
  assert.ok(parsePxToken(v2Tokens, "--row-tree") >= 24, "--row-tree in v2-tokens.css must be >= 24px");
  assert.equal(parsePxToken(v2Tokens, "--ctl-min"), 24, "--ctl-min in v2-tokens.css must be 24px");

  // Guardrail: baseline tokens.css values stay untouched.
  assert.equal(parsePxToken(baseTokens, "--h-status"), 24);
  assert.equal(parsePxToken(baseTokens, "--row-tree"), 28);
  assert.equal(parsePxToken(baseTokens, "--ctl-touch"), 44);
});

test("shell.css enforces 24px floors on .sh-tree-row and .sh-tab-close while keeping 44px touch overrides", () => {
  const shellCss = readSrc("shell/shell.css");

  const treeRow = extractRuleBlock(shellCss, "\\.sh-tree-row");
  assert.match(treeRow, /min-height:\s*var\(--row-tree\b/);
  assert.doesNotMatch(treeRow, /(?:^|[;\s])height:\s*var\(--row-tree\b/);

  const tabClose = extractRuleBlock(shellCss, "\\.sh-tab-close");
  assert.match(tabClose, /min-width:\s*var\(--ctl-min\b/);
  assert.match(tabClose, /min-height:\s*var\(--ctl-min\b/);
  assert.doesNotMatch(tabClose, /\b(?:width|height):\s*20px\b/);

  assert.match(
    shellCss,
    /@media\s*\(max-width:\s*599px\)\s*\{[\s\S]*?\.sh-dialog\s*\{[^}]*--row-tree:\s*var\(--ctl-touch\)/,
  );

  const drawer = extractRuleBlock(shellCss, "\\.sh-drawer");
  assert.match(drawer, /--row-tree:\s*var\(--ctl-touch\)/);
});

test("panes.css enforces var(--row-tree) min-height on outline and blank rows", () => {
  const panesCss = readSrc("panes/panes.css");
  const compactRows = extractRuleBlock(panesCss, ":is\\(\\.rl-blank-btn,\\s*\\.rl-outline-btn\\)");
  assert.match(compactRows, /min-height:\s*var\(--row-tree\)/);
});

test("canvas.css enforces --ctl-min floors on zoom and mark toolbar buttons and makes scrollmap ticks non-interactive", () => {
  const canvasCss = readSrc("canvas/canvas.css");

  const markBtn = extractRuleBlock(canvasCss, "\\.rl-mark-btn");
  assert.match(markBtn, /min-height:\s*var\(--ctl-min\b/);
  assert.doesNotMatch(markBtn, /(?:^|[;\s])height:\s*20px\b/);

  const zoomBtns = extractRuleBlock(canvasCss, "\\.rl-zoom-btn,\\s*\\.rl-zoom-pct");
  assert.match(zoomBtns, /min-width:\s*var\(--ctl-min\b/);
  assert.match(zoomBtns, /min-height:\s*var\(--ctl-min\b/);
  assert.doesNotMatch(zoomBtns, /(?:^|[;\s])height:\s*20px\b/);

  const scrollMap = extractRuleBlock(canvasCss, "\\.rl-scrollmap");
  assert.match(scrollMap, /cursor:\s*pointer/);

  const scrollTick = extractRuleBlock(canvasCss, "\\.rl-scrollmap-tick");
  assert.match(scrollTick, /pointer-events:\s*none/);
  assert.doesNotMatch(scrollTick, /cursor:\s*pointer/);
});

test("panel.css enforces --row-tree and --ctl-min floors on row heads, row actions, and narrow thread rows", () => {
  const panelCss = readSrc("panel/panel.css");

  const rowHead = extractRuleBlock(panelCss, "\\.rp-row-head");
  assert.match(rowHead, /min-height:\s*var\(--row-tree\)/);

  const rowActionsBtn = extractRuleBlock(panelCss, "\\.rp-row-actions\\s+\\.rp-btn");
  assert.match(rowActionsBtn, /min-height:\s*var\(--ctl-min\b/);
  assert.doesNotMatch(rowActionsBtn, /(?:^|[;\s])height:\s*20px\b/);

  assert.doesNotMatch(panelCss, /\.rp-thread-row\s*\{\s*height:\s*20px\s*;?\s*\}/);
  assert.match(panelCss, /\.rp-thread-row\s*\{[^}]*min-height:\s*var\(--ctl-min\b/);
});

test("ScrollMap renders zero button ticks and selects the nearest change on track click", () => {
  const vocabulary = loadTsModule("src/i18n/vocabulary.ts");
  const wp3 = loadTsModule("src/i18n/v2/wp3.ts", {
    "../vocabulary": vocabulary,
    "../vocabulary.ts": vocabulary,
  });
  const { ScrollMap, nearestScrollMapTick } = loadTsModule("src/canvas/ScrollMap.tsx", {
    "../i18n/v2/wp3": wp3,
  });

  const ticks = [
    {
      topPct: 12,
      item: {
        id: "chg-1",
        n: 1,
        isFactChanged: false,
        isStale: false,
        source: "agent",
        decision: "pending",
      },
    },
    {
      topPct: 48,
      item: {
        id: "chg-2",
        n: 2,
        isFactChanged: true,
        isStale: false,
        source: "agent",
        decision: "pending",
      },
    },
    {
      topPct: 86,
      item: {
        id: "chg-3",
        n: 3,
        isFactChanged: false,
        isStale: false,
        source: "user",
        decision: "accepted",
      },
    },
  ];

  assert.equal(nearestScrollMapTick([], 50), null);
  assert.equal(nearestScrollMapTick(ticks, 5)?.item.id, "chg-1");
  assert.equal(nearestScrollMapTick(ticks, 42)?.item.id, "chg-2");
  assert.equal(nearestScrollMapTick(ticks, 95)?.item.id, "chg-3");

  const selected = [];
  const tree = ScrollMap({
    ticks,
    selectedChangeId: "chg-2",
    thumbTopPct: 10,
    thumbHeightPct: 25,
    language: "en",
    onSelect: (id) => selected.push(id),
  });

  const buttons = findElements(tree, (el) => el.type === "button");
  assert.equal(buttons.length, 0, "ScrollMap must render zero <button> ticks");

  const visualTicks = findElements(
    tree,
    (el) => typeof el.props?.["data-testid"] === "string" && el.props["data-testid"].startsWith("scrollmap-tick-"),
  );
  assert.equal(visualTicks.length, 3);
  for (const tick of visualTicks) {
    assert.equal(tick.props["aria-hidden"], "true");
  }

  let stopped = false;
  const makeEvent = (clientY) => ({
    clientY,
    stopPropagation() {
      stopped = true;
    },
    currentTarget: {
      getBoundingClientRect: () => ({ top: 100, height: 200 }),
    },
  });

  tree.props.onClick(makeEvent(120)); // 10% -> chg-1 (12%)
  tree.props.onClick(makeEvent(200)); // 50% -> chg-2 (48%)
  tree.props.onClick(makeEvent(280)); // 90% -> chg-3 (86%)

  assert.equal(stopped, true);
  assert.deepEqual(selected, ["chg-1", "chg-2", "chg-3"]);
});
