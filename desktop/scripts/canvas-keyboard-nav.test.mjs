import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";
import React from "react";
import ts from "typescript";

const require = createRequire(import.meta.url);
const DESKTOP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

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
    if (/(^|\/)belowLabel(?:\.ts)?$/.test(id)) return loadTsModule("src/model/belowLabel.ts");
    if (/(^|\/)runColors(?:\.ts)?$/.test(id)) return loadTsModule("src/model/runColors.ts");
    return require(id);
  };
  vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(
    module.exports,
    req,
    module,
  );
  return module.exports;
}

function loadNavModule() {
  const vocabulary = loadTsModule("src/i18n/vocabulary.ts");
  const wp3 = loadTsModule("src/i18n/v2/wp3.ts", {
    "../vocabulary": vocabulary,
    "../vocabulary.ts": vocabulary,
  });
  const attributes = loadTsModule("src/ui/attributes.ts");
  const nav = loadTsModule("src/canvas/useCanvasKeyboardNav.ts", {
    react: React,
    "../i18n/v2/wp3": wp3,
    "../ui/attributes": attributes,
  });
  return { nav, wp3, attributes };
}

test("roving tabindex selects first target by default and falls back when active target disappears", () => {
  const { nav } = loadNavModule();
  const targets = [
    { id: "cell:c:0:0:0", kind: "cell", selector: '[data-cell-key="c:0:0:0"]', table: 0, row: 0, col: 0, colSpan: 1 },
    { id: "cell:c:0:0:1", kind: "cell", selector: '[data-cell-key="c:0:0:1"]', table: 0, row: 0, col: 1, colSpan: 1 },
    { id: "para:p:4", kind: "para", selector: '[data-para-key="p:4"]', atPara: 4 },
  ];

  assert.equal(nav.resolveActiveCanvasTargetId(targets, null), "cell:c:0:0:0");
  assert.equal(nav.resolveActiveCanvasTargetId(targets, "cell:c:0:0:1"), "cell:c:0:0:1");
  // When active target is removed (e.g. view or page change), falls back cleanly to first target.
  assert.equal(nav.resolveActiveCanvasTargetId(targets, "mark:removed"), "cell:c:0:0:0");
  assert.equal(nav.resolveActiveCanvasTargetId([], "cell:c:0:0:0"), null);
});

test("2D grid navigation respects colSpan, skips spacers, and transitions across tables and paragraphs", () => {
  const { nav } = loadNavModule();
  const targets = [
    // Row 0: col 0 (span 1), col 1 (span 2)
    { id: "cell:c:0:0:0", kind: "cell", selector: '[data-cell-key="c:0:0:0"]', table: 0, row: 0, col: 0, colSpan: 1 },
    { id: "cell:c:0:0:1", kind: "cell", selector: '[data-cell-key="c:0:0:1"]', table: 0, row: 0, col: 1, colSpan: 2 },
    // Row 1: col 0 (span 1), col 1 (span 1), col 2 (span 1)
    { id: "cell:c:0:1:0", kind: "cell", selector: '[data-cell-key="c:0:1:0"]', table: 0, row: 1, col: 0, colSpan: 1 },
    { id: "cell:c:0:1:1", kind: "cell", selector: '[data-cell-key="c:0:1:1"]', table: 0, row: 1, col: 1, colSpan: 1 },
    { id: "cell:c:0:1:2", kind: "cell", selector: '[data-cell-key="c:0:1:2"]', table: 0, row: 1, col: 2, colSpan: 1 },
    // Loose paragraph and inline mark after table
    { id: "para:p:10", kind: "para", selector: '[data-para-key="p:10"]', atPara: 10 },
    { id: "mark:op-1", kind: "mark", selector: '[data-mark-item="op-1"]', changeId: "op-1" },
  ];

  // Horizontal within row
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:0:0", { key: "ArrowRight" }), "cell:c:0:0:1");
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:0:1", { key: "ArrowLeft" }), "cell:c:0:0:0");
  // End of row wraps to next row's first cell
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:0:1", { key: "ArrowRight" }), "cell:c:0:1:0");
  // Vertical respecting colSpan (col 2 in row 1 moves up to col 1 span 2 in row 0)
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:1:2", { key: "ArrowUp" }), "cell:c:0:0:1");
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:0:1", { key: "ArrowDown" }), "cell:c:0:1:1");
  // Past last row moves into loose paragraph
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:1:1", { key: "ArrowDown" }), "para:p:10");
  // Loose paragraph moves to inline mark and back to table
  assert.equal(nav.resolveNextCanvasTargetId(targets, "para:p:10", { key: "ArrowDown" }), "mark:op-1");
  assert.equal(nav.resolveNextCanvasTargetId(targets, "para:p:10", { key: "ArrowUp" }), "cell:c:0:1:2");
  // Row Home / End vs page Ctrl+Home / Ctrl+End
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:1:2", { key: "Home" }), "cell:c:0:1:0");
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:1:0", { key: "End" }), "cell:c:0:1:2");
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:1:1", { key: "Home", ctrlKey: true }), "cell:c:0:0:0");
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:0:0", { key: "End", ctrlKey: true }), "mark:op-1");
  // Alt+Arrow is ignored so review shortcuts can handle it
  assert.equal(nav.resolveNextCanvasTargetId(targets, "cell:c:0:0:0", { key: "ArrowDown", altKey: true }), null);
});

test("ARIA label builders compose localized labels for cells, paragraphs, and inline marks", () => {
  const { nav } = loadNavModule();

  const cellKo = nav.buildCellAriaLabel({
    label: "제목",
    location: "1쪽 · 표 1 2행 1열",
    textPreview: "2026년 사업 계획",
  });
  assert.equal(cellKo, "제목 · 1쪽 · 표 1 2행 1열 · 2026년 사업 계획");

  // Deduplicates when preview equals label
  const cellDup = nav.buildCellAriaLabel({
    label: "제목",
    location: "표 1 1행 1열",
    textPreview: "제목",
  });
  assert.equal(cellDup, "제목 · 표 1 1행 1열");

  const paraEn = nav.buildParagraphAriaLabel({
    atPara: 2,
    textPreview: "Body paragraph text",
    language: "en",
  });
  assert.equal(paraEn, "Paragraph 3 · Body paragraph text");

  const markKo = nav.buildMarkAriaLabel({
    change: { n: 2, before: "이전", after: "이후", decision: "pending" },
    state: "pending",
    language: "ko",
  });
  assert.equal(markKo, "변경 2 · 검토 대기 · 이후");

  const markRejEn = nav.buildMarkAriaLabel({
    change: { n: 4, before: "Original", after: "Proposed", decision: "rejected" },
    state: "rejected",
    language: "en",
  });
  assert.equal(markRejEn, "Change 4 · Excluded · Original");
});

test("EngineEditOverlay.beginParagraphByAtPara opens SeatEditor for first p{atPara} line box without hitTest", async () => {
  const state = {
    activeSessionId: "sess-1",
    language: "ko",
    inlineEdit: null,
    selection: null,
    editIntentGeneration: 0,
    sessions: [{ sessionId: "sess-1", source: { sha256: "rev-1" } }],
    candidates: { "sess-1": [] },
    draft: { ops: [] },
    texts: { "sess-1": [] },
  };
  const storeStub = {
    activeHeadTexts: () => [],
    activeSession: (s) => s.sessions[0],
    getState: () => state,
    headCandidate: () => null,
    queuedCellOpAt: () => null,
    queuedRunOpAt: () => null,
    setState: (patch) => Object.assign(state, patch),
    useWorkspace: (sel) => sel(state),
  };

  let hookState = [];
  let idx = 0;
  const fakeReact = {
    useState(init) {
      const i = idx++;
      if (!(i in hookState)) hookState[i] = typeof init === "function" ? init() : init;
      return [hookState[i], (v) => { hookState[i] = typeof v === "function" ? v(hookState[i]) : v; }];
    },
    useRef(init) {
      const i = idx++;
      if (!(i in hookState)) hookState[i] = { current: init };
      return hookState[i];
    },
    useEffect() {},
  };

  const runMap = loadTsModule("src/run_map.ts");
  const revision = loadTsModule("src/revision.ts", { "./run_map": runMap });
  const enginePage = loadTsModule("src/model/enginePage.ts");
  const overlayMod = loadTsModule("src/canvas/EngineEditOverlay.tsx", {
    react: fakeReact,
    "../actions": { cancelEdit: () => { state.inlineEdit = null; }, setInlineEditMultiline: () => {} },
    "../model/enginePage": enginePage,
    "../model/page": {
      cellCharShape: () => ({ face: null, sizePt: 10 }),
      formatCellAddress: (t, r, c) => `t${t}/r${r}/c${c}`,
      resolvePageFontCategory: () => "serif",
    },
    "../run_map": runMap,
    "../revision": revision,
    "../runtime": {
      readRegion: async (_sid, targets) => ({
        subject: { sha256: "rev-1", runId: null },
        regions: [{ at_para: targets[0].atPara, text: "First line text", runs: [{ index: 0, text: "First line text" }] }],
      }),
    },
    "../store": storeStub,
    "./actions": {
      commitCellEditV2: async () => ({ committed: true }),
      commitEngineRunEdit: async () => {},
      notifyParagraphNotEditable: () => {},
    },
    "./SeatEditor": { SeatEditor: () => null },
  });

  const geometry = {
    page: 1,
    rev: "rev-1",
    boxes: [
      { kind: "para", at: "p5", rect: [10, 20, 200, 14] },
      { kind: "line", at: "p5#L0", text: "First line text", rect: [10, 20, 200, 14], xs: [10, 20] },
      { kind: "line", at: "p5#L1", text: "Second line", rect: [10, 36, 150, 14], xs: [10, 20] },
    ],
  };

  idx = 0;
  const overlay = overlayMod.useEngineEditOverlay({
    sessionId: "sess-1",
    geometry,
    editable: true,
    isNarrow: false,
    settled: true,
    displayedEdits: [],
    inspect: { summary: {} },
    hit: null,
    onCycleCell: () => {},
  });

  // Unknown paragraph returns false
  assert.equal(await overlay.beginParagraphByAtPara(99), false);
  // Existing paragraph opens inline run editor without pointer hitTest
  assert.equal(await overlay.beginParagraphByAtPara(5), true);
  assert.deepEqual(state.selection, { kind: "paragraph", atPara: 5 });
  assert.equal(state.inlineEdit?.kind, "run");
  assert.equal(state.inlineEdit?.atPara, 5);
  assert.equal(state.inlineEdit?.spanIndex, 0);
});

test("register.ts editSelection opens paragraph edits and guards grid cell ArrowDown/ArrowUp without blocking J/K/Y/N/U/E", () => {
  const store = loadTsModule("src/store.ts", { react: React });
  store.setState({
    activeSessionId: "sess-1",
    language: "ko",
    selection: { kind: "paragraph", atPara: 7 },
    sessions: [{ sessionId: "sess-1", source: { sha256: "rev-1" } }],
    inspects: {},
    texts: {},
    candidates: {},
    draft: { ops: [] },
  });
  const vocabulary = loadTsModule("src/i18n/vocabulary.ts");
  const wp3 = loadTsModule("src/i18n/v2/wp3.ts", { "../vocabulary": vocabulary, "../vocabulary.ts": vocabulary });
  const changeModel = loadTsModule("src/model/changes.ts");
  const controller = loadTsModule("src/canvas/controller.ts", { "../store": store, "../model/changes": changeModel });
  const keys = loadTsModule("src/shell/keys.ts", { react: React });
  const keymap = loadTsModule("src/shell/keymap.ts", { "./keys.ts": keys });
  const slots = loadTsModule("src/shell/slots.ts", { react: React });
  const shell = loadTsModule("src/shell/shellState.ts", { react: React, "../store.ts": store });
  const commands = loadTsModule("src/shell/commands.ts", { react: React });

  shell.setShell({ tabs: [{ id: "doc:sess-1", kind: "doc", sessionId: "sess-1", title: "Doc" }], activeTab: "doc:sess-1" });
  controller.setCanvasSlice({ view: "marks", selectedChangeId: "chg-1" }, "sess-1");
  controller.publishCanvasContext([{ id: "chg-1", n: 1, cellKey: "c:0:0:0", before: "a", after: "b", decision: "pending" }], null);

  let stepCalls = 0;
  let decideCalls = [];
  let launchedPara = null;
  controller.registerParagraphEditLauncher((atPara) => {
    launchedPara = atPara;
    return true;
  });

  const noop = () => null;
  const reg = loadTsModule("src/canvas/register.ts", {
    "../i18n/v2/wp3": wp3,
    "../panes/BlanksPane": { BlanksPane: noop },
    "../panes/FindPane": { FindPane: noop },
    "../panes/OutlinePane": { OutlinePane: noop },
    "../shell/bindings": { showLeftPane: noop },
    "../shell/commands": commands,
    "../shell/keymap": keymap,
    "../shell/keys": keys,
    "../shell/shellState": shell,
    "../shell/slots": slots,
    "./actions": {
      beginCellEditV2: () => true,
      cycleCanvasView: noop,
      decideCanvasItem: (id, d) => decideCalls.push([id, d]),
      fitCanvasPage: noop,
      fitCanvasWidth: noop,
      notifyParagraphNotEditable: noop,
      stepCanvasChange: (dir) => { stepCalls += dir; },
      stepCanvasZoom: noop,
      undoCanvasDecision: noop,
    },
    "./controller": controller,
    "./CanvasPane": { CanvasPane: noop, CanvasStatusLeft: noop, CanvasStatusRight: noop },
    "./DocumentStrip": { DocumentStrip: noop, DocumentStripStart: noop },
  });

  // F2 / E triggers paragraph edit when selection.kind === "paragraph"
  assert.equal(keys.runKeyAction("canvas.edit"), true);
  assert.equal(launchedPara, 7);

  // Plain ArrowDown on a gridcell does NOT trigger canvas.nextChange
  const gridCellTarget = {
    tagName: "TD",
    closest: (sel) => (sel.includes("gridcell") ? {} : null),
  };
  assert.equal(keys.dispatch({ code: "ArrowDown", key: "ArrowDown", target: gridCellTarget }), false);
  assert.equal(stepCalls, 0);

  // Alt+ArrowDown and J/Y still work in review mode even when a gridcell holds focus
  assert.equal(keys.dispatch({ code: "ArrowDown", key: "ArrowDown", altKey: true, target: gridCellTarget }), true);
  assert.equal(stepCalls, 1);
  assert.equal(keys.dispatch({ code: "KeyJ", key: "j", target: gridCellTarget }), true);
  assert.equal(stepCalls, 2);
  assert.equal(keys.dispatch({ code: "KeyY", key: "y", target: gridCellTarget }), true);
  assert.deepEqual(decideCalls, [["chg-1", "accepted"]]);

  reg.unregisterCanvasModule();
  controller.registerParagraphEditLauncher(null);
});

test("SeatEditor restores focus on unmount after Enter, Escape, and blur-to-body, but not on Tab cycle or blur-to-control", () => {
  const cleanups = [];
  let hookState = [];
  let idx = 0;
  const fakeReact = {
    useState(init) {
      const i = idx++;
      if (!(i in hookState)) hookState[i] = typeof init === "function" ? init() : init;
      return [hookState[i], (v) => { hookState[i] = typeof v === "function" ? v(hookState[i]) : v; }];
    },
    useRef(init) {
      const i = idx++;
      if (!(i in hookState)) hookState[i] = { current: init };
      return hookState[i];
    },
    useEffect(fn, deps) {
      if (Array.isArray(deps) && deps.length === 0) {
        const ret = fn();
        if (typeof ret === "function") cleanups.push(ret);
      }
    },
  };

  const vocabulary = loadTsModule("src/i18n/vocabulary.ts");
  const wp3 = loadTsModule("src/i18n/v2/wp3.ts", { "../vocabulary": vocabulary, "../vocabulary.ts": vocabulary });
  const { SeatEditor } = loadTsModule("src/canvas/SeatEditor.tsx", {
    react: fakeReact,
    "../i18n/v2/wp3": wp3,
    "../store": { setState: () => {}, useWorkspace: (sel) => sel({ language: "ko" }) },
  });

  const prevWindow = globalThis.window;
  globalThis.window = { clearTimeout: () => {}, setTimeout: () => 1 };
  try {
    const runScenario = (trigger) => {
      hookState = [];
      cleanups.length = 0;
      idx = 0;
      let restored = 0;
      const el = SeatEditor({
        value: "hello",
        onCommit: () => {},
        onCancel: () => {},
        onCycleBlank: () => true,
        onRestoreFocus: () => { restored += 1; return true; },
      });
      trigger(el);
      for (const fn of cleanups) fn();
      return restored;
    };

    const keyEv = (key) => ({
      key,
      nativeEvent: { isComposing: false },
      preventDefault: () => {},
      stopPropagation: () => {},
    });

    assert.equal(runScenario((el) => el.props.onKeyDown(keyEv("Enter"))), 1);
    assert.equal(runScenario((el) => el.props.onKeyDown(keyEv("Escape"))), 1);
    assert.equal(runScenario((el) => el.props.onBlur({ relatedTarget: null })), 1);
    assert.equal(runScenario((el) => el.props.onBlur({ relatedTarget: { tagName: "BUTTON" } })), 0);
    assert.equal(runScenario((el) => el.props.onKeyDown(keyEv("Tab"))), 0);
  } finally {
    globalThis.window = prevWindow;
  }
});

test("static accessibility contract: v2 PageSheet, legacy v1 PageSheet, and canvas.css expose required ARIA and focus-visible rules", () => {
  const v2PageSheet = readFileSync(path.join(DESKTOP_ROOT, "src/canvas/PageSheet.tsx"), "utf8");
  const v1PageSheet = readFileSync(path.join(DESKTOP_ROOT, "src/components/PageSheet.tsx"), "utf8");
  const canvasCss = readFileSync(path.join(DESKTOP_ROOT, "src/canvas/canvas.css"), "utf8");

  assert.match(v2PageSheet, /role="grid"/);
  assert.match(v2PageSheet, /role=\{isSpacerCell \? "presentation" : "gridcell"\}/);
  assert.match(v2PageSheet, /role="button"/);
  assert.match(v2PageSheet, /aria-pressed=\{isSelected\}/);
  assert.match(v2PageSheet, /isImeComposing/);
  assert.match(v2PageSheet, /beginParagraphByAtPara/);

  assert.match(v1PageSheet, /role="grid"/);
  assert.match(v1PageSheet, /role=\{isSpacerCell \? "presentation" : "gridcell"\}/);
  assert.match(v1PageSheet, /isImeComposing/);
  assert.match(v1PageSheet, /useCanvasKeyboardNav/);

  assert.doesNotMatch(canvasCss, /\.rl-paper\[data-raster\]\s+\.rl-mark\s*\{[^}]*outline:\s*0/);
  assert.match(canvasCss, /\.rl-cell--typable:focus-visible/);
  assert.match(canvasCss, /\.rl-para:focus-visible/);
  assert.match(canvasCss, /\.rl-paper\[data-raster\]\s+\.rl-mark:focus-visible/);
  assert.match(canvasCss, /var\(--focus-width\)/);
  assert.match(canvasCss, /var\(--focus-paper\)/);
  assert.match(canvasCss, /var\(--focus-offset\)/);
});
