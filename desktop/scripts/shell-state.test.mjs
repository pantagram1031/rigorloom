// WP2 shell state: tab arithmetic, the one-docked rule, breakpoints, and
// per-document chrome that never leaks between documents.
import assert from "node:assert/strict";
import test from "node:test";

const sh = await import("../src/shell/shellState.ts");
const store = await import("../src/store.ts");

const base = () => ({ ...sh.getShell(), tabs: [{ kind: "start", id: "start" }], activeTab: "start" });

test("the first document replaces the Start tab it was opened from", () => {
  const s = sh.withDocTab(base(), "A");
  assert.deepEqual(s.tabs.map((t) => t.id), ["doc:A"]);
  assert.equal(s.activeTab, "doc:A");
  const s2 = sh.withDocTab(s, "B");
  assert.deepEqual(s2.tabs.map((t) => t.id), ["doc:A", "doc:B"]);
  // Re-opening an open document activates it, never duplicates it.
  const s3 = sh.withDocTab(s2, "A");
  assert.deepEqual(s3.tabs.map((t) => t.id), ["doc:A", "doc:B"]);
  assert.equal(s3.activeTab, "doc:A");
});

test("an opening tab is replaced in place by its document", () => {
  let s = base();
  s = { ...s, tabs: [{ kind: "doc", id: "doc:A", sessionId: "A" }, { kind: "opening", id: "opening:1", name: "x.hwpx" }], activeTab: "opening:1" };
  const next = sh.withDocTab(s, "B", { replaceId: "opening:1" });
  assert.deepEqual(next.tabs.map((t) => t.id), ["doc:A", "doc:B"]);
});

test("a preview tab is reused by the next single click and pinned by a double-click", () => {
  let s = sh.withDocTab(base(), "A");
  s = sh.withDocTab(s, "P1", { preview: true });
  s = sh.withDocTab(s, "P2", { preview: true });
  assert.deepEqual(s.tabs.map((t) => t.id), ["doc:A", "doc:P2"]);
  s = sh.withTabPinned(s, "doc:P2");
  s = sh.withDocTab(s, "P3", { preview: true });
  assert.deepEqual(s.tabs.map((t) => t.id), ["doc:A", "doc:P2", "doc:P3"]);
});

test("closing the active tab activates its neighbour; closing the last leaves Start", () => {
  let s = sh.withDocTab(base(), "A");
  s = sh.withDocTab(s, "B");
  s = sh.withDocTab(s, "C");
  s = { ...s, activeTab: "doc:B" };
  s = sh.withTabClosed(s, "doc:B");
  assert.equal(s.activeTab, "doc:C");
  s = sh.withTabClosed(sh.withTabClosed(s, "doc:C"), "doc:A");
  assert.deepEqual(s.tabs.map((t) => t.id), ["start"]);
  assert.equal(s.activeTab, "start");
});

test("tab stepping wraps", () => {
  let s = sh.withDocTab(base(), "A");
  s = sh.withDocTab(s, "B");
  assert.equal(sh.withTabStep(s, 1).activeTab, "doc:A");
  assert.equal(sh.withTabStep(s, -1).activeTab, "doc:A");
});

test("breakpoints follow J1: 1360 both, 900 one, 600 overlay, below narrow", () => {
  assert.equal(sh.breakpointFor(1440), "wide");
  assert.equal(sh.breakpointFor(1360), "wide");
  assert.equal(sh.breakpointFor(1280), "medium");
  assert.equal(sh.breakpointFor(900), "medium");
  assert.equal(sh.breakpointFor(899), "overlay");
  assert.equal(sh.breakpointFor(390), "narrow");
  assert.deepEqual(sh.sideWidths("wide"), { left: 240, right: 360 });
  assert.deepEqual(sh.sideWidths("medium"), { left: 240, right: 340 });
});

test("below 1360 only one side docks: opening the left hides the right and the reverse", () => {
  const both = { leftOpen: true, rightOpen: true };
  assert.deepEqual(sh.dockedSides("wide", { ...both, lastOpened: "left" }, true), { left: true, right: true });
  // 1280 default: right panel docked, left closed.
  assert.deepEqual(sh.dockedSides("medium", { ...both, lastOpened: "right" }, true), { left: false, right: true });
  assert.deepEqual(sh.dockedSides("medium", { ...both, lastOpened: "left" }, true), { left: true, right: false });
  assert.deepEqual(sh.dockedSides("medium", { leftOpen: false, rightOpen: true, lastOpened: "left" }, true), { left: false, right: true });
  // No document: no right panel.
  assert.deepEqual(sh.dockedSides("wide", { ...both, lastOpened: "right" }, false), { left: true, right: false });
  assert.deepEqual(sh.dockedSides("narrow", { ...both, lastOpened: "right" }, true), { left: false, right: false });
});

test("per-document chrome: document B never shows document A's pane or panel tab", () => {
  sh.docLayout.patch("A", { leftPane: "find", rightTab: "changes", landed: true });
  assert.deepEqual(sh.docLayout.get("B"), { leftPane: "outline", rightTab: "agent", landed: false });
  assert.equal(sh.docLayout.get("A").leftPane, "find");
  store.dropDoc("A");
});

test("a document's queued changes never count on another document's tab", async () => {
  const { pendingCount } = await import("../src/shell/counts.ts");
  const s = store.getState();
  const withDraft = { ...s, draft: { ...s.draft, sessionId: "A", ops: [{ opId: "1" }, { opId: "2" }] } };
  assert.equal(pendingCount(withDraft, "A"), 2);
  assert.equal(pendingCount(withDraft, "B"), 0);
  // Trust parks other documents' queues per session; each reads its own.
  const parked = { ...withDraft, parkedDrafts: { B: { ops: [{ opId: "x" }] } } };
  assert.equal(pendingCount(parked, "B"), 1);
  assert.equal(pendingCount(parked, "C"), 0);
});

test("narrowSheetExpanded defaults to false and resets on sheet close or tab switch", async () => {
  const { readFileSync } = await import("node:fs");
  const vm = await import("node:vm");
  const ts = (await import("typescript")).default;

  function loadTs(relUrl, stubs) {
    const source = readFileSync(new URL(relUrl, import.meta.url), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        esModuleInterop: true,
      },
    });
    const mod = { exports: {} };
    const req = (id) => {
      if (id in stubs) return stubs[id];
      throw new Error(`Unexpected import ${id} in ${relUrl}`);
    };
    vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(mod.exports, req, mod);
    return mod.exports;
  }

  sh._resetShellForTest();
  assert.equal(sh.getShell().narrowSheetExpanded, false);

  const keys = await import("../src/shell/keys.ts");
  const keymap = await import("../src/shell/keymap.ts");
  const commands = await import("../src/shell/commands.ts");
  const names = await import("../src/shell/names.ts");

  const tabsMod = loadTs("../src/shell/tabs.ts", {
    "../actions": {
      loadCorpusFiles: () => {},
      openPath: async () => null,
      openUploadedFile: async () => null,
      rememberRecent: () => {},
      selectSession: async () => {},
    },
    "../runtime": {
      savePrefs: async () => {},
      loadPrefs: async () => ({}),
    },
    "../store": store,
    "../workspace/openHelpers": {
      findSessionByPath: () => null,
      pathBasename: (p) => p,
    },
    "./names": names,
    "./shellState": sh,
  });

  const bindings = loadTs("../src/shell/bindings.ts", {
    "../actions": {
      closeTopmostOverlay: () => false,
      toggleFullscreen: async () => {},
      toggleTheme: async () => {},
      setLanguage: async () => {},
    },
    "../i18n/v2/shell": { S: { t: (k) => k } },
    "../runtime": { isTauri: () => false, savePrefs: async () => {} },
    "../store": store,
    "./commands": commands,
    "./keys": keys,
    "./keymap": keymap,
    "./open": { pickAndOpenFile: async () => {}, pickFolder: async () => {} },
    "./shellState": sh,
    "./tabs": tabsMod,
  });

  // Close path via toggleRight at narrow breakpoint resets narrowSheetExpanded.
  sh.setShell({
    breakpoint: "narrow",
    tabs: [
      { kind: "doc", id: "doc:A", sessionId: "A" },
      { kind: "doc", id: "doc:B", sessionId: "B" },
    ],
    activeTab: "doc:A",
    rightOpen: true,
    narrowSheetExpanded: true,
  });
  assert.equal(sh.getShell().narrowSheetExpanded, true);
  bindings.toggleRight();
  assert.equal(sh.getShell().rightOpen, false);
  assert.equal(sh.getShell().narrowSheetExpanded, false);
  bindings.toggleRight();
  assert.equal(sh.getShell().rightOpen, true);
  assert.equal(sh.getShell().narrowSheetExpanded, false);

  // Direct close path via setShell({ rightOpen: false }) also resets it.
  sh.setShell({ narrowSheetExpanded: true });
  assert.equal(sh.getShell().narrowSheetExpanded, true);
  sh.setShell({ rightOpen: false });
  assert.equal(sh.getShell().narrowSheetExpanded, false);

  // Pure tab transitions reset narrowSheetExpanded when switching tabs.
  const expandedState = {
    ...sh.getShell(),
    rightOpen: true,
    narrowSheetExpanded: true,
    tabs: [
      { kind: "doc", id: "doc:A", sessionId: "A" },
      { kind: "doc", id: "doc:B", sessionId: "B" },
    ],
    activeTab: "doc:A",
  };
  assert.equal(sh.withDocTab(expandedState, "B").narrowSheetExpanded, false);
  assert.equal(sh.withTabStep(expandedState, 1).narrowSheetExpanded, false);
  assert.equal(sh.withStartTab(expandedState).narrowSheetExpanded, false);
  assert.equal(sh.withTabClosed(expandedState, "doc:A").narrowSheetExpanded, false);

  // Imperative tab switches via tabs.ts (activateTab, stepTab, openStartTab, closeTab) reset it.
  sh.setShell(expandedState);
  tabsMod.activateTab("doc:B");
  assert.equal(sh.getShell().activeTab, "doc:B");
  assert.equal(sh.getShell().narrowSheetExpanded, false);

  sh.setShell({ narrowSheetExpanded: true });
  tabsMod.stepTab(-1);
  assert.equal(sh.getShell().activeTab, "doc:A");
  assert.equal(sh.getShell().narrowSheetExpanded, false);

  sh.setShell({ narrowSheetExpanded: true });
  tabsMod.openStartTab();
  assert.equal(sh.getShell().activeTab, "start");
  assert.equal(sh.getShell().narrowSheetExpanded, false);

  // Escape when expanded and focused inside the sheet or on the handle collapses to compact.
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  const doc = {
    activeElement: {
      closest: (sel) => sel.includes("#sh-narrow-sheet") || sel.includes("narrow-sheet-handle"),
    },
    querySelector: () => null,
  };
  globalThis.document = doc;
  const off = bindings.installShellBindings();
  try {
    sh.setShell({
      breakpoint: "narrow",
      tabs: [{ kind: "doc", id: "doc:A", sessionId: "A" }],
      activeTab: "doc:A",
      rightOpen: true,
      narrowSheetExpanded: true,
    });
    assert.equal(keys.dispatch({ code: "Escape" }), true);
    assert.equal(sh.getShell().narrowSheetExpanded, false);
    assert.equal(sh.getShell().rightOpen, true);

    // When focus is outside the sheet, Escape does not collapse it.
    sh.setShell({ narrowSheetExpanded: true });
    doc.activeElement = { closest: () => null };
    assert.equal(keys.dispatch({ code: "Escape" }), false);
    assert.equal(sh.getShell().narrowSheetExpanded, true);

    // When drawer is open, Escape closes the drawer first and leaves narrowSheetExpanded.
    doc.activeElement = {
      closest: (sel) => sel.includes("#sh-narrow-sheet") || sel.includes("narrow-sheet-handle"),
    };
    sh.setShell({ narrowDrawerOpen: true, narrowSheetExpanded: true });
    assert.equal(keys.dispatch({ code: "Escape" }), true);
    assert.equal(sh.getShell().narrowDrawerOpen, false);
    assert.equal(sh.getShell().narrowSheetExpanded, true);
  } finally {
    off();
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }

  sh._resetShellForTest();
});

test("dismissNarrowDrawer closes the drawer only on narrow viewports when open", () => {
  sh._resetShellForTest();
  for (const bp of ["wide", "medium", "overlay"]) {
    sh.setShell({ breakpoint: bp, narrowDrawerOpen: true });
    assert.equal(sh.dismissNarrowDrawer(), false);
    assert.equal(sh.getShell().narrowDrawerOpen, true);
  }

  sh.setShell({ breakpoint: "narrow", narrowDrawerOpen: false });
  assert.equal(sh.dismissNarrowDrawer(), false);
  assert.equal(sh.getShell().narrowDrawerOpen, false);

  sh.setShell({ breakpoint: "narrow", narrowDrawerOpen: true });
  assert.equal(sh.dismissNarrowDrawer(), true);
  assert.equal(sh.getShell().narrowDrawerOpen, false);
  assert.equal(sh.dismissNarrowDrawer(), false);

  sh._resetShellForTest();
});

test("NarrowFooter renders page controls, zoom controls, and role=status notices for doc and non-doc tabs", async () => {
  const { readFileSync } = await import("node:fs");
  const vm = await import("node:vm");
  const React = (await import("react")).default;
  const ts = (await import("typescript")).default;
  const wp3 = await import("../src/i18n/v2/wp3.ts");
  const { S } = await import("../src/i18n/v2/shell.ts");

  function loadTsx(relUrl, stubs) {
    const source = readFileSync(new URL(relUrl, import.meta.url), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        jsx: ts.JsxEmit.ReactJSX,
        esModuleInterop: true,
      },
    });
    const mod = { exports: {} };
    const req = (id) => {
      if (id in stubs) return stubs[id];
      if (id === "react/jsx-runtime") return { jsx: React.createElement, jsxs: React.createElement, Fragment: React.Fragment };
      throw new Error(`Unexpected import ${id} in ${relUrl}`);
    };
    vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(mod.exports, req, mod);
    return mod.exports;
  }

  function collectNodes(node, acc = []) {
    if (!node || typeof node !== "object") return acc;
    if (Array.isArray(node)) {
      for (const child of node) collectNodes(child, acc);
      return acc;
    }
    if (node.props) {
      acc.push(node);
      collectNodes(node.props.children, acc);
    }
    return acc;
  }

  sh._resetShellForTest();
  let sliceState = {
    page: 1,
    pageCount: 3,
    zoom: 1,
    effectiveZoomPct: 100,
    statusNotice: null,
  };
  let lastZoomDelta = 0;
  let fitWidthCalls = 0;

  const shForRender = {
    ...sh,
    useShell: (sel) => sel(sh.getShell()),
  };

  const { NarrowFooter } = loadTsx("../src/shell/NarrowShell.tsx", {
    react: React,
    "../brand": { Mark: () => null },
    "../canvas/actions": {
      fitCanvasWidth: () => { fitWidthCalls += 1; },
      stepCanvasZoom: (d) => { lastZoomDelta = d; sliceState = { ...sliceState, zoom: sliceState.zoom + d, effectiveZoomPct: Math.round((sliceState.zoom + d) * 100) }; },
      stepCanvasPage: (delta) => {
        const next = Math.max(1, Math.min(sliceState.pageCount, sliceState.page + delta));
        sliceState = { ...sliceState, page: next };
        return next;
      },
    },
    "../canvas/controller": {
      useCanvasSlice: () => sliceState,
      setCanvasSlice: (patch) => { sliceState = { ...sliceState, ...patch }; },
    },
    "../i18n/v2/shell": { S },
    "../i18n/v2/wp3": wp3,
    "../store": { useWorkspace: (sel) => sel(store.getState()) },
    "./bindings": { openSettings: () => {}, toggleRight: () => {} },
    "./docInfo": { docTitle: () => "", pendingCount: () => 0 },
    "./parts": { Icon: () => null },
    "./shellState": shForRender,
    "./Shell": { FailedCanvas: () => null, OpeningCanvas: () => null, Strip: () => null },
    "./Slot": { Slot: () => null },
    "./StartTab": { StartTab: () => null },
    "./tabs": { activateTab: () => {}, closeTab: () => {}, openStartTab: () => {} },
    "./testids": { paneTabTid: (id) => `pane-tab-${id}`, TID: {} },
  });

  // 1) Non-doc tab with no notice renders nothing.
  assert.equal(NarrowFooter({ sessionId: null, lang: "ko" }), null);

  // 2) Non-doc tab with shell.statusNotice renders role="status" banner without pager/zoom.
  const finishEditMsg = S.t("shell_status_finish_edit_first", "ko");
  sh.setShell({ statusNotice: finishEditMsg });
  const startNoticeNodes = collectNodes(NarrowFooter({ sessionId: null, lang: "ko" }));
  const noticeEl = startNoticeNodes.find((n) => n.props.role === "status");
  assert.ok(noticeEl);
  assert.equal(noticeEl.props["data-testid"], "status-canvas-notice");
  assert.ok(collectNodes(noticeEl).some((n) => n.props.children === finishEditMsg));
  assert.equal(startNoticeNodes.find((n) => n.props["data-testid"] === "status-zoom"), undefined);

  // Dismissing the notice clears shell.statusNotice.
  const dismissBtn = collectNodes(noticeEl).find((n) => n.type === "button");
  assert.ok(dismissBtn);
  dismissBtn.props.onClick();
  assert.equal(sh.getShell().statusNotice, null);

  // 3) Multi-page document tab renders page controls (clamped at boundaries) and zoom controls.
  sliceState = { page: 1, pageCount: 3, zoom: 1, effectiveZoomPct: 100, statusNotice: wp3.wp3t("para_not_editable_status", "ko") };
  const docNodes1 = collectNodes(NarrowFooter({ sessionId: "sess-1", lang: "ko" }));
  const prevBtn1 = docNodes1.find((n) => n.props["data-testid"] === "page-prev");
  const nextBtn1 = docNodes1.find((n) => n.props["data-testid"] === "page-next");
  const pagePos1 = docNodes1.find((n) => n.props["data-testid"] === "status-page-pos");
  const zoomOutBtn = docNodes1.find((n) => n.props["data-testid"] === "zoom-out");
  const zoomResetBtn = docNodes1.find((n) => n.props["data-testid"] === "zoom-fit-reset");
  const zoomInBtn = docNodes1.find((n) => n.props["data-testid"] === "zoom-in");
  const docNotice = docNodes1.find((n) => n.props.role === "status");

  assert.ok(prevBtn1 && nextBtn1 && pagePos1 && zoomOutBtn && zoomResetBtn && zoomInBtn && docNotice);
  assert.equal(prevBtn1.props.disabled, true);
  assert.equal(nextBtn1.props.disabled, false);
  assert.equal(pagePos1.props.children, "1 / 3쪽");

  nextBtn1.props.onClick();
  assert.equal(sliceState.page, 2);
  zoomInBtn.props.onClick();
  assert.equal(lastZoomDelta, 0.1);
  zoomResetBtn.props.onClick();
  assert.equal(fitWidthCalls, 1);

  // At last page, next button is disabled and prev button is enabled.
  sliceState = { ...sliceState, page: 3, pageCount: 3 };
  const docNodes3 = collectNodes(NarrowFooter({ sessionId: "sess-1", lang: "ko" }));
  assert.equal(docNodes3.find((n) => n.props["data-testid"] === "page-prev").props.disabled, false);
  assert.equal(docNodes3.find((n) => n.props["data-testid"] === "page-next").props.disabled, true);

  // Single-page document omits pager but keeps zoom controls.
  sliceState = { ...sliceState, page: 1, pageCount: 1, statusNotice: null };
  const singlePageNodes = collectNodes(NarrowFooter({ sessionId: "sess-1", lang: "ko" }));
  assert.equal(singlePageNodes.find((n) => n.props["data-testid"] === "narrow-pager"), undefined);
  assert.ok(singlePageNodes.find((n) => n.props["data-testid"] === "status-zoom"));

  sh._resetShellForTest();
});

test("canvas.nextPage and canvas.prevPage bind Alt+PageDown/Alt+PageUp and command palette entries", async () => {
  const { readFileSync } = await import("node:fs");
  const vm = await import("node:vm");
  const ts = (await import("typescript")).default;
  const keys = await import("../src/shell/keys.ts");
  const keymap = await import("../src/shell/keymap.ts");
  const commands = await import("../src/shell/commands.ts");
  const slots = await import("../src/shell/slots.ts");
  const wp3 = await import("../src/i18n/v2/wp3.ts");

  function loadTs(relUrl, stubs) {
    const source = readFileSync(new URL(relUrl, import.meta.url), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        esModuleInterop: true,
      },
    });
    const mod = { exports: {} };
    const req = (id) => {
      if (id in stubs) return stubs[id];
      throw new Error(`Unexpected import ${id} in ${relUrl}`);
    };
    vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(mod.exports, req, mod);
    return mod.exports;
  }

  sh._resetShellForTest();
  keys._resetForTest();
  commands._resetCommandsForTest();
  slots._resetSlotsForTest();

  let slice = { page: 1, pageCount: 3, view: "marks", selectedChangeId: null, selectedSeatKey: null };
  const controllerStub = {
    getCanvasSlice: () => slice,
    getPublishedChanges: () => [],
    setCanvasSlice: (patch) => {
      slice = typeof patch === "function" ? patch(slice) : { ...slice, ...patch };
    },
  };
  const stepCanvasPage = (delta) => {
    const next = Math.max(1, Math.min(slice.pageCount, slice.page + delta));
    slice = { ...slice, page: next };
    return next;
  };
  const noop = () => null;

  const reg = loadTs("../src/canvas/register.ts", {
    "../i18n/v2/wp3": wp3,
    "../panes/BlanksPane": { BlanksPane: noop },
    "../panes/FindPane": { FindPane: noop },
    "../panes/OutlinePane": { OutlinePane: noop },
    "../shell/bindings": { showLeftPane: noop },
    "../shell/commands": commands,
    "../shell/keymap": keymap,
    "../shell/keys": keys,
    "../shell/shellState": sh,
    "../shell/slots": slots,
    "./actions": {
      beginCellEditV2: () => false,
      cycleCanvasView: noop,
      decideCanvasItem: noop,
      fitCanvasPage: noop,
      fitCanvasWidth: noop,
      stepCanvasChange: noop,
      stepCanvasPage,
      stepCanvasZoom: noop,
      undoCanvasDecision: () => false,
    },
    "./CanvasPane": { CanvasPane: noop, CanvasStatusLeft: noop, CanvasStatusRight: noop },
    "./controller": controllerStub,
    "./DocumentStrip": { DocumentStrip: noop, DocumentStripStart: noop },
  });

  try {
    sh.setShell({
      tabs: [{ kind: "doc", id: "doc:A", sessionId: "A" }],
      activeTab: "doc:A",
      narrowDrawerOpen: false,
    });

    // Alt+PageDown steps forward and clamps at pageCount (3).
    assert.equal(keys.dispatch({ code: "PageDown", altKey: true }), true);
    assert.equal(slice.page, 2);
    assert.equal(keys.dispatch({ code: "PageDown", altKey: true }), true);
    assert.equal(slice.page, 3);
    assert.equal(keys.dispatch({ code: "PageDown", altKey: true }), true);
    assert.equal(slice.page, 3);

    // Alt+PageUp steps backward and clamps at 1.
    assert.equal(keys.dispatch({ code: "PageUp", altKey: true }), true);
    assert.equal(slice.page, 2);
    assert.equal(keys.dispatch({ code: "PageUp", altKey: true }), true);
    assert.equal(slice.page, 1);
    assert.equal(keys.dispatch({ code: "PageUp", altKey: true }), true);
    assert.equal(slice.page, 1);

    // Command palette entries exist with localized labels and step pages.
    const available = commands.visibleCommands();
    const nextCmd = available.find((c) => c.id === "canvas.nextPage");
    const prevCmd = available.find((c) => c.id === "canvas.prevPage");
    assert.ok(nextCmd && prevCmd);
    assert.equal(nextCmd.title("ko"), "다음 쪽");
    assert.equal(nextCmd.title("en"), "Next page");
    assert.equal(prevCmd.title("ko"), "이전 쪽");
    assert.equal(prevCmd.title("en"), "Previous page");

    nextCmd.run();
    assert.equal(slice.page, 2);
    prevCmd.run();
    assert.equal(slice.page, 1);
  } finally {
    reg.unregisterCanvasModule();
    sh._resetShellForTest();
    keys._resetForTest();
    commands._resetCommandsForTest();
    slots._resetSlotsForTest();
  }
});


