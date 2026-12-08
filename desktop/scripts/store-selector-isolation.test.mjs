import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const require = createRequire(import.meta.url);
const DESKTOP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SRC_ROOT = path.join(DESKTOP_ROOT, "src");

function walkTsFiles(dir) {
  const out = [];
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      out.push(...walkTsFiles(full));
    } else if (full.endsWith(".ts") || full.endsWith(".tsx")) {
      out.push(full);
    }
  }
  return out;
}

function loadTsModule(relPath, stubs = {}, extraFooter = "") {
  const fullPath = path.join(DESKTOP_ROOT, relPath);
  const source = `${readFileSync(fullPath, "utf8")}\n${extraFooter}`;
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
    if (id.endsWith(".css")) return {};
    return require(id);
  };
  vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`, {
    filename: fullPath,
  })(module.exports, req, module);
  return module.exports;
}

/**
 * Tracks React 18 useSyncExternalStore subscriptions registered during a
 * component render and counts how many times any subscribed snapshot changes
 * under Object.is when external stores emit updates.
 */
function createSubscriptionTracker() {
  const subs = [];
  let rerenders = 0;

  const trackedReact = {
    ...React,
    useLayoutEffect: React.useEffect,
    useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot) {
      let current = getSnapshot();
      const unsub = subscribe(() => {
        const next = getSnapshot();
        if (!Object.is(current, next)) {
          current = next;
          rerenders += 1;
        }
      });
      subs.push(unsub);
      return getServerSnapshot ? current : current;
    },
  };

  return {
    react: trackedReact,
    get rerenders() {
      return rerenders;
    },
    resetCount() {
      rerenders = 0;
    },
    cleanup() {
      while (subs.length > 0) {
        subs.pop()?.();
      }
    },
  };
}

function createPopulatedStore(reactMod) {
  const store = loadTsModule("src/store.ts", { react: reactMod });
  const corpus = JSON.parse(
    readFileSync(path.join(DESKTOP_ROOT, "src/fixtures/corpus.json"), "utf8"),
  );
  store.setState({
    phase: "ready",
    activeSessionId: "sess-1",
    language: "ko",
    screen: "fill",
    sessions: [
      {
        sessionId: "sess-1",
        source: corpus.source,
        openedUtc: "2026-01-01T00:00:00Z",
      },
    ],
    openedPaths: { "sess-1": "/tmp/sample.hwpx" },
    corpusFiles: [],
    inspects: { "sess-1": corpus.inspect },
    texts: { "sess-1": corpus.regions },
    candidates: {
      "sess-1": [
        {
          runId: "run-1",
          createdUtc: "2026-01-01T00:00:01Z",
          outputPath: "/tmp/out.hwpx",
        },
      ],
    },
    applied: { sessionId: "sess-1", runId: "run-1" },
    eventSubscription: "sub-1",
    events: [],
    turns: [
      {
        id: "turn-1",
        sessionId: "sess-1",
        prompt: "hello",
        status: "starting",
        events: [],
        createdUtc: "2026-01-01T00:00:00Z",
      },
    ],
  });
  return { store, corpus };
}

function runBackgroundMutations(store) {
  store.showToast("background toast", 50);
  store.pushActivity([
    { id: "act-1", at: Date.now(), kind: "info", label: "background activity" },
  ]);
  store.pushEvents([
    {
      subscriptionId: "sub-1",
      sessionId: "sess-1",
      event: { seq: 1, kind: "heartbeat", ts: "2026-01-01T00:00:02Z" },
    },
  ]);
  store.pushHostEvents([
    {
      turnId: "turn-1",
      event: { seq: 1, kind: "token", ts: "2026-01-01T00:00:02Z" },
    },
  ]);
  store.patchTurn("turn-1", { status: "running" });
}

test("static check: zero whole-store identity selectors exist in desktop/src", () => {
  const wholeStorePattern = /\buseWorkspace\s*\(\s*\(?\s*([A-Za-z_$][\w$]*)\s*\)?\s*=>\s*\1\s*\)/g;
  const violations = [];
  for (const file of walkTsFiles(SRC_ROOT)) {
    const content = readFileSync(file, "utf8");
    const lines = content.split(/\r?\n/);
    for (let i = 0; i < lines.length; i += 1) {
      if (wholeStorePattern.test(lines[i])) {
        violations.push(`${path.relative(DESKTOP_ROOT, file)}:${i + 1}: ${lines[i].trim()}`);
      }
      wholeStorePattern.lastIndex = 0;
    }
  }
  assert.deepEqual(
    violations,
    [],
    `Found whole-store identity selector(s):\n${violations.join("\n")}`,
  );
});

test("both PageSheet implementations are wrapped in React.memo", () => {
  const vocabulary = loadTsModule("src/i18n/vocabulary.ts");
  const componentsPageSheet = loadTsModule("src/components/PageSheet.tsx", {
    react: React,
    "../actions": {},
    "../i18n/vocabulary": vocabulary,
    "../store": { useWorkspace: () => null },
    "./SeatEditor": { SeatEditor: () => null },
  });
  assert.equal(
    componentsPageSheet.PageSheet.$$typeof,
    Symbol.for("react.memo"),
    "desktop/src/components/PageSheet.tsx must export a React.memo component",
  );

  const canvasPageSheet = loadTsModule("src/canvas/PageSheet.tsx", {
    react: React,
    "../actions": {},
    "../i18n/v2/wp3": { wp3t: (k) => k },
    "../model/enginePage": { rectPt: () => ({ left: 0, top: 0, width: 0, height: 0 }) },
    "../model/runColors.ts": { editorRunsForInitial: () => [] },
    "../model/page": {},
    "../store": { cellKey: () => "", useWorkspace: () => null },
    "../workspace/fieldLabels": { deriveBlankCellLabel: () => null },
    "./actions": {},
    "./EngineEditOverlay": { useEngineEditOverlay: () => ({ overlay: null, open: () => {} }) },
    "./PageGuides": { PageCropMarks: () => null },
    "./ReviewMark": { ReviewMark: () => null },
    "./SeatEditor": { SeatEditor: () => null },
  });
  assert.equal(
    canvasPageSheet.PageSheet.$$typeof,
    Symbol.for("react.memo"),
    "desktop/src/canvas/PageSheet.tsx must export a React.memo component",
  );
});

test("background store mutations trigger zero re-renders in FillView, TopBar, ChangeList, FilesPane, Drawer, TabListMenu, and PageSheet", () => {
  const vocabulary = loadTsModule("src/i18n/vocabulary.ts");
  const v2Shell = { S: { t: (k) => k } };
  const openHelpers = loadTsModule("src/workspace/openHelpers.ts", {
    "../i18n/vocabulary": vocabulary,
    "../i18n/vocabulary.ts": vocabulary,
    "./titles.ts": {
      buildDocumentTitleParts: (name) => ({ displayName: name, stem: name, ext: "" }),
      displayNameForSession: (s) => s.source.name,
      resolveSampleFormTitle: () => null,
      corpusDisplayInfo: () => ({ title: "", subtitle: "", badge: "" }),
    },
    "./titles": {
      buildDocumentTitleParts: (name) => ({ displayName: name, stem: name, ext: "" }),
      displayNameForSession: (s) => s.source.name,
      resolveSampleFormTitle: () => null,
      corpusDisplayInfo: () => ({ title: "", subtitle: "", badge: "" }),
    },
  });
  const docInfo = loadTsModule("src/shell/docInfo.ts", {
    "../workspace/openHelpers.ts": openHelpers,
    "../workspace/openHelpers": openHelpers,
    "../i18n/v2/shell.ts": v2Shell,
    "../i18n/v2/shell": v2Shell,
    "./names.ts": { plainName: (s) => s },
    "./names": { plainName: (s) => s },
    "./counts.ts": { pendingCount: () => 0 },
    "./counts": { pendingCount: () => 0 },
  });
  const revisionNumberFor = (state, sessionId, runId) => {
    if (!sessionId || !runId) return null;
    const rows = (state.candidates[sessionId] ?? []).filter((c) => Boolean(c.runId));
    const idx = rows.findIndex((c) => c.runId === runId);
    return idx >= 0 ? idx + 1 : 1;
  };
  const noop = () => {};

  // Helper to verify one component: 0 re-renders on background mutations, >0 on subscribed mutation.
  function verifyComponent(name, renderFn, triggerSubscribedMutation) {
    const tracker = createSubscriptionTracker();
    try {
      const { store, corpus } = createPopulatedStore(tracker.react);
      const html = renderFn(tracker.react, store, corpus);
      assert.ok(typeof html === "string" && html.length > 0, `${name} should render HTML`);

      tracker.resetCount();
      runBackgroundMutations(store);
      assert.equal(
        tracker.rerenders,
        0,
        `${name} re-rendered ${tracker.rerenders} time(s) on unrelated background store mutations`,
      );

      triggerSubscribedMutation(store);
      assert.ok(
        tracker.rerenders > 0,
        `${name} positive control failed: subscribed mutation should trigger a re-render`,
      );
    } finally {
      tracker.cleanup();
    }
  }

  // 1. FillView
  verifyComponent(
    "FillView",
    (trackedReact, store) => {
      const { FillView } = loadTsModule("src/views/FillView.tsx", {
        react: trackedReact,
        "../actions": {
          addQueueOp: noop,
          beginEdit: noop,
          beginStaticCellEdit: noop,
          cancelEdit: noop,
          commitEdit: noop,
          navigateScreen: noop,
          redoQueuedOp: noop,
          reproposeDraft: noop,
          revisionNumberFor,
          seatAt: () => null,
          seatText: () => "",
          setInlineEditMultiline: noop,
          undoQueuedOp: noop,
        },
        "../components/DetailDisclosure": { DetailDisclosure: () => null },
        "../components/PageSheet": { PageSheet: () => React.createElement("div", null, "sheet") },
        "../i18n/vocabulary": vocabulary,
        "../store": store,
        "../workspace/trust": { filledBlankCount: () => 0, sheetSubjectLabel: () => "subject" },
        "../workspace/externalPlan": { buildRegionTextMap: () => ({}) },
        "../workspace/fieldLabels": { deriveCellFieldLabel: () => "field" },
        "../workspace/guardHelper": { buildIndexedChanges: () => [] },
      });
      return renderToStaticMarkup(React.createElement(FillView));
    },
    (store) => store.setState({ language: "en" }),
  );

  // 2. TopBar
  verifyComponent(
    "TopBar",
    (trackedReact, store) => {
      const { TopBar } = loadTsModule("src/components/TopBar.tsx", {
        react: trackedReact,
        "../actions": {
          exportApplied: noop,
          loadGeometry: noop,
          navigateScreen: noop,
          openCommandPalette: noop,
          renderCurrentPage: noop,
          restartRuntime: noop,
          revisionNumberFor,
          togglePrintView: noop,
        },
        "../i18n/vocabulary": vocabulary,
        "../store": store,
        "../workspace/openHelpers": openHelpers,
        "./Logo": { Logo: () => React.createElement("span", null, "logo") },
      });
      return renderToStaticMarkup(React.createElement(TopBar));
    },
    (store) => store.setState({ language: "en" }),
  );

  // 3. ChangeList
  verifyComponent(
    "ChangeList",
    (trackedReact, store) => {
      const { ChangeList } = loadTsModule("src/components/ChangeList.tsx", {
        react: trackedReact,
        "../actions": {
          approveAndApplyDraft: noop,
          beginEdit: noop,
          commitEdit: noop,
          dismissReapprovalPrompt: noop,
          exportApplied: noop,
          loadGeometry: noop,
          navigateScreen: noop,
          openApprovalDialog: noop,
          openApplyRecovery: noop,
          openOperatorModal: noop,
          redoQueuedOp: noop,
          renderCurrentPage: noop,
          reproposeDraft: noop,
          revisionNumberFor,
          setReturnPopoverOpen: noop,
          togglePrintView: noop,
          undoQueuedOp: noop,
          validateDraft: noop,
        },
        "../i18n/vocabulary": vocabulary,
        "../store": store,
        "../workspace/guardHelper": {
          guardWarningLines: () => [],
          guardWarningSummary: () => ({ totalWarnings: 0, hardCount: 0, lines: [] }),
        },
        "../workspace/trust": {
          approveBlockedReason: () => null,
          behindHeadFinding: () => null,
          behindHeadMessage: () => "",
          guardWarningCount: () => 0,
          isSupersededApproval: () => false,
        },
        "./ChangeRow": { ChangeRow: () => null },
        "./DetailDisclosure": { DetailDisclosure: () => null },
      });
      return renderToStaticMarkup(
        React.createElement(ChangeList, {
          sessionId: "sess-1",
          changes: [],
          guardSummary: {
            key: "",
            status: "idle",
            rowAudits: {},
            changedFactOpIds: [],
            paragraphsByOp: {},
            unattributedFailing: [],
          },
          selectedChangeId: null,
          expandedChangeId: null,
          focusEditNonce: 0,
          language: "ko",
          onSelectChange: noop,
          onToggleExpand: noop,
          onJumpNextChangedFact: noop,
          onConfirmReturn: async () => {},
        }),
      );
    },
    (store) => store.setState({ applied: { sessionId: "sess-1", runId: "run-2" } }),
  );

  // 4. FilesPane
  verifyComponent(
    "FilesPane",
    (trackedReact, store) => {
      const shellStateStub = {
        getShell: () => ({ activeTab: "doc:sess-1", tabs: [{ id: "doc:sess-1", kind: "doc", sessionId: "sess-1" }] }),
        useShell: (sel) =>
          sel({
            activeTab: "doc:sess-1",
            tabs: [{ id: "doc:sess-1", kind: "doc", sessionId: "sess-1" }],
          }),
      };
      const { FilesPane } = loadTsModule("src/shell/FilesPane.tsx", {
        react: trackedReact,
        "../i18n/v2/shell": v2Shell,
        "../store": store,
        "../workspace/openHelpers": openHelpers,
        "./docInfo": docInfo,
        "./open": { isOpenable: () => true, openSample: noop },
        "./parts": { FileName: ({ name }) => React.createElement("span", null, name) },
        "./rpc": { listWorkspace: async () => null, resolveWorkspaceFile: async () => null },
        "./shellState": shellStateStub,
        "./tabs": { activateTab: noop, openDocumentPath: noop, pinTab: noop },
        "./testids": { TID: { filesPane: "files-pane" } },
      });
      return renderToStaticMarkup(React.createElement(FilesPane, { sessionId: "sess-1" }));
    },
    (store) => store.setState({ language: "en" }),
  );

  // 5. Drawer (from NarrowShell.tsx)
  verifyComponent(
    "Drawer",
    (trackedReact, store) => {
      const shellStateStub = {
        docLayout: { use: (_sid, sel) => sel({ leftPane: "files" }) },
        LEFT_PANES: ["files"],
        setShell: noop,
        getShell: () => ({ activeTab: "doc:sess-1", tabs: [{ id: "doc:sess-1", kind: "doc", sessionId: "sess-1" }] }),
        useShell: (sel) =>
          sel({
            activeTab: "doc:sess-1",
            tabs: [{ id: "doc:sess-1", kind: "doc", sessionId: "sess-1" }],
            narrowDrawerOpen: true,
          }),
      };
      const { Drawer } = loadTsModule(
        "src/shell/NarrowShell.tsx",
        {
          react: trackedReact,
          "../brand": { Mark: () => null },
          "../i18n/v2/shell": v2Shell,
          "../store": store,
          "./bindings": { openSettings: noop, toggleRight: noop },
          "./docInfo": docInfo,
          "./parts": { Icon: () => React.createElement("span", null, "x") },
          "./shellState": shellStateStub,
          "./Shell": { FailedCanvas: () => null, OpeningCanvas: () => null, Strip: () => null },
          "./Slot": { Slot: () => null },
          "./StartTab": { StartTab: () => null },
          "./tabs": { activateTab: noop, closeTab: noop, openStartTab: noop },
          "./testids": { paneTabTid: (p) => p, TID: {} },
        },
        "export { Drawer };",
      );
      return renderToStaticMarkup(React.createElement(Drawer, { sessionId: "sess-1" }));
    },
    (store) => store.setState({ language: "en" }),
  );

  // 6. TabListMenu (from Shell.tsx)
  verifyComponent(
    "TabListMenu",
    (trackedReact, store) => {
      const shellStateStub = {
        docLayout: { use: (_sid, sel) => sel({ leftPane: "files", rightOpen: true }) },
        getShell: () => ({ activeTab: "doc:sess-1", tabs: [{ id: "doc:sess-1", kind: "doc", sessionId: "sess-1" }] }),
        setShell: noop,
        useShell: (sel) =>
          sel({
            activeTab: "doc:sess-1",
            tabs: [{ id: "doc:sess-1", kind: "doc", sessionId: "sess-1" }],
          }),
      };
      const { TabListMenu } = loadTsModule(
        "src/shell/Shell.tsx",
        {
          react: trackedReact,
          "@tauri-apps/api/window": { getCurrentWindow: () => ({}) },
          "../brand": { Mark: () => null },
          "../i18n/vocabulary": vocabulary,
          "../i18n/v2/shell": v2Shell,
          "../runtime": {},
          "../store": store,
          "./AppMenu": { AppMenu: () => null },
          "./bindings": {},
          "./docInfo": docInfo,
          "./keys": { useKeyHint: () => [] },
          "./NarrowShell": { NarrowShell: () => null },
          "./open": {},
          "./Palette": { Palette: () => null },
          "./parts": { Btn: () => null, FileName: () => null, Icon: () => null },
          "./SettingsDialog": { SettingsDialog: () => null },
          "./shellState": shellStateStub,
          "./Slot": { Slot: () => null, useSlotsVersion: () => 0 },
          "./StartTab": { StartTab: () => null },
          "./tabs": { activateTab: noop, closeTab: noop, installTabSync: noop, openStartTab: noop, pinTab: noop, restoreTabs: noop },
          "./testids": { paneTabTid: () => "", statusTid: () => "", tabCloseTid: () => "", TID: {} },
        },
        "export { TabListMenu };",
      );
      return renderToStaticMarkup(React.createElement(TabListMenu));
    },
    (store) => store.setState({ language: "en" }),
  );

  // 7. components/PageSheet
  verifyComponent(
    "components/PageSheet",
    (trackedReact, store, corpus) => {
      const { PageSheet } = loadTsModule("src/components/PageSheet.tsx", {
        react: trackedReact,
        "../actions": {
          beginEdit: noop,
          beginStaticCellEdit: noop,
          cancelEdit: noop,
          commitEdit: noop,
          loadGeometry: noop,
          renderCurrentPage: noop,
          setInlineEditMultiline: noop,
          togglePrintView: noop,
          toggleShowOriginal: noop,
        },
        "../i18n/vocabulary": vocabulary,
        "../store": store,
        "./SeatEditor": { SeatEditor: () => null },
      });
      return renderToStaticMarkup(
        React.createElement(PageSheet, {
          sessionId: "sess-1",
          inspect: corpus.inspect,
          texts: corpus.regions,
          textMap: {},
          changes: [],
          rowAudits: {},
          selectedChangeId: null,
          language: "ko",
          onSelectChange: noop,
        }),
      );
    },
    (store) => store.setState({ zoom: 1.5 }),
  );

  // 8. canvas/PageSheet
  verifyComponent(
    "canvas/PageSheet",
    (trackedReact, store, corpus) => {
      const belowLabel = loadTsModule("src/model/belowLabel.ts");
      const wp3FormTokens = loadTsModule("src/i18n/v2/wp3FormTokens.ts");
      const fieldLabelsStub = {
        collapseFormGuideLabel: (s) => s,
        deriveBlankCellLabel: () => null,
        deriveCellFieldLabel: () => "field",
        graphCellAt: () => null,
        isPlaceholderSlot: () => false,
        labelFromCellText: (s) => s,
        disambiguateBlankLabels: (m) => m,
        extractFormInstructionContext: () => ({}),
        truncateLabel: (s) => s,
      };
      const modelPage = loadTsModule("src/model/page.ts", {
        "../i18n/v2/wp3": { wp3t: (k) => k },
        "../i18n/v2/wp3.ts": { wp3t: (k) => k },
        "../i18n/v2/wp3FormTokens": wp3FormTokens,
        "../i18n/v2/wp3FormTokens.ts": wp3FormTokens,
        "../workspace/fieldLabels": fieldLabelsStub,
        "../workspace/fieldLabels.ts": fieldLabelsStub,
        "./belowLabel.ts": belowLabel,
        "./belowLabel": belowLabel,
      });
      const runColors = loadTsModule("src/model/runColors.ts");
      const { PageSheet } = loadTsModule("src/canvas/PageSheet.tsx", {
        react: trackedReact,
        "../actions": { cancelEdit: noop, setInlineEditMultiline: noop },
        "../i18n/v2/wp3": { wp3t: (k) => k },
        "../model/enginePage": { rectPt: () => ({ left: 0, top: 0, width: 0, height: 0 }) },
        "../model/runColors.ts": runColors,
        "../model/page": modelPage,
        "../store": store,
        "../workspace/fieldLabels": { deriveBlankCellLabel: () => null },
        "./actions": {
          beginCellEditV2: noop,
          commitCellEditV2: noop,
          findTextPattern: () => null,
          notifyParagraphNotEditable: noop,
          setCanvasZoom: noop,
          stepCanvasZoom: noop,
          toggleNarrowReadZoom: noop,
        },
        "./EngineEditOverlay": {
          useEngineEditOverlay: () => ({ overlay: null, open: noop, isActive: false }),
        },
        "./PageGuides": { PageCropMarks: () => null },
        "./ReviewMark": { ReviewMark: () => null },
        "./SeatEditor": { SeatEditor: () => null },
      });
      return renderToStaticMarkup(
        React.createElement(PageSheet, {
          sessionId: "sess-1",
          inspect: corpus.inspect,
          texts: corpus.regions,
          textMap: {},
          changes: [],
          selectedChangeId: null,
          selectedSeatKey: null,
          hoveredSeatKey: null,
          view: "clean",
          pageFit: "width",
          zoom: 1,
          narrowReadZoom: false,
          pageSource: undefined,
          page: 1,
          engineGeometry: null,
          engineEditable: false,
          previewSettled: true,
          previewRects: [],
          displayedEdits: [],
          language: "ko",
          scrollContainerRef: { current: null },
          scrollRequestNonce: 0,
          scrollRequestOrigin: "user",
          onSelectChange: noop,
          onSelectSeat: noop,
          onMeasurementsChange: noop,
        }),
      );
    },
    (store) =>
      store.setState({
        inlineEdit: { kind: "cell", table: 0, row: 0, col: 0, before: "", multiline: false },
      }),
  );
});

test("FillView and ReviewView pass referentially stable props to PageSheet across unrelated re-renders", () => {
  const vocabulary = loadTsModule("src/i18n/vocabulary.ts");
  const noop = () => {};

  // Minimal hook runner to execute a component twice with preserved useMemo/useCallback/useState/useRef state.
  function createStatefulReact(baseStore) {
    let hooks = [];
    let cursor = 0;

    function depsEqual(a, b) {
      if (!a || !b || a.length !== b.length) return false;
      for (let i = 0; i < a.length; i += 1) {
        if (!Object.is(a[i], b[i])) return false;
      }
      return true;
    }

    const hookReact = {
      ...React,
      useSyncExternalStore(_sub, getSnap) {
        return getSnap();
      },
      useState(init) {
        const idx = cursor++;
        if (!(idx in hooks)) {
          hooks[idx] = typeof init === "function" ? init() : init;
        }
        return [hooks[idx], (v) => { hooks[idx] = typeof v === "function" ? v(hooks[idx]) : v; }];
      },
      useRef(init) {
        const idx = cursor++;
        if (!(idx in hooks)) {
          hooks[idx] = { current: init };
        }
        return hooks[idx];
      },
      useMemo(factory, deps) {
        const idx = cursor++;
        const prev = hooks[idx];
        if (prev && depsEqual(prev.deps, deps)) {
          return prev.value;
        }
        const value = factory();
        hooks[idx] = { value, deps };
        return value;
      },
      useCallback(fn, deps) {
        return hookReact.useMemo(() => fn, deps);
      },
      useEffect() {},
      useLayoutEffect() {},
    };

    return {
      react: hookReact,
      render(Component) {
        cursor = 0;
        return Component({});
      },
      reset() {
        hooks = [];
        cursor = 0;
      },
      store: baseStore,
    };
  }

  // Helper to locate <PageSheet ...> element props inside a React element tree.
  function findPropsFor(el, targetType) {
    if (!el || typeof el !== "object") return null;
    if (el.type === targetType) return el.props;
    const children = el.props?.children;
    if (Array.isArray(children)) {
      for (const child of children) {
        const found = findPropsFor(child, targetType);
        if (found) return found;
      }
    } else if (children) {
      return findPropsFor(children, targetType);
    }
    return null;
  }

  // FillView prop stability
  {
    const runner = createStatefulReact(null);
    const { store, corpus } = createPopulatedStore(runner.react);
    store.setState({
      headTexts: { "sess-1": { runId: "run-1", regions: corpus.regions } },
      showOriginal: false,
    });
    const PageSheetStub = () => null;
    const { FillView } = loadTsModule("src/views/FillView.tsx", {
      react: runner.react,
      "../actions": {
        addQueueOp: noop,
        beginEdit: noop,
        beginStaticCellEdit: noop,
        cancelEdit: noop,
        commitEdit: noop,
        navigateScreen: noop,
        redoQueuedOp: noop,
        reproposeDraft: noop,
        revisionNumberFor: () => 1,
        seatAt: () => null,
        seatText: () => "",
        setInlineEditMultiline: noop,
        undoQueuedOp: noop,
      },
      "../components/DetailDisclosure": { DetailDisclosure: () => null },
      "../components/PageSheet": { PageSheet: PageSheetStub },
      "../i18n/vocabulary": vocabulary,
      "../store": store,
      "../workspace/trust": { filledBlankCount: () => 0, sheetSubjectLabel: () => "subject" },
      "../workspace/externalPlan": { buildRegionTextMap: () => ({}) },
      "../workspace/fieldLabels": { deriveCellFieldLabel: () => "field" },
      "../workspace/guardHelper": { buildIndexedChanges: () => [] },
    });

    const props1 = findPropsFor(runner.render(FillView), PageSheetStub);
    const props2 = findPropsFor(runner.render(FillView), PageSheetStub);
    assert.ok(props1 && props2, "FillView should render PageSheet");
    assert.equal(props1.onSelectChange, props2.onSelectChange, "FillView onSelectChange must be referentially stable");
    assert.equal(props1.onCycleBlank, props2.onCycleBlank, "FillView onCycleBlank must be referentially stable");
    assert.equal(
      props1.onAdvanceBlankAfterEnter,
      props2.onAdvanceBlankAfterEnter,
      "FillView onAdvanceBlankAfterEnter must be referentially stable",
    );
    assert.equal(props1.originalToggle, props2.originalToggle, "FillView originalToggle must be referentially stable");
  }

  // ReviewView prop stability
  {
    const runner = createStatefulReact(null);
    const { store, corpus } = createPopulatedStore(runner.react);
    store.setState({
      headTexts: { "sess-1": { runId: "run-1", regions: corpus.regions } },
      showOriginal: false,
    });
    const PageSheetStub = () => null;
    const { ReviewView } = loadTsModule("src/views/ReviewView.tsx", {
      react: runner.react,
      "../actions": {
        adoptExternalPlan: noop,
        attachExternalApproval: noop,
        navigateScreen: noop,
        openApprovalDialog: noop,
        openOperatorModal: noop,
        renderCurrentPage: noop,
        returnDraft: noop,
        revisionNumberFor: () => 1,
        sendInstruction: noop,
        setExpandedChangeId: noop,
        setMobileReviewPane: noop,
        setReturnPopoverOpen: noop,
        setSelectedChangeId: noop,
      },
      "../components/ChangeList": { ChangeList: () => null },
      "../components/PageSheet": { PageSheet: PageSheetStub },
      "../i18n/vocabulary": vocabulary,
      "../store": store,
      "../workspace/trust": { sheetSubjectLabel: () => "subject" },
      "../workspace/externalPlan": {
        buildRegionTextMap: () => ({}),
        findAdoptableExternalPlan: () => null,
        findPendingExternalApproval: () => null,
        markExternalPlanDismissed: noop,
      },
      "../workspace/guardHelper": {
        buildIndexedChanges: () => [],
        emptyReviewGuardSummary: () => ({
          key: "",
          status: "idle",
          rowAudits: {},
          changedFactOpIds: [],
          paragraphsByOp: {},
          unattributedFailing: [],
        }),
        getReviewGuardKey: () => "",
        getReviewGuardSummary: () => ({
          key: "",
          status: "idle",
          rowAudits: {},
          changedFactOpIds: [],
          paragraphsByOp: {},
          unattributedFailing: [],
        }),
        runAuthoritativeGuardDiff: async () => {},
        setReviewGuardSummary: noop,
        useReviewGuardSummary: () => ({
          key: "",
          status: "idle",
          rowAudits: {},
          changedFactOpIds: [],
          paragraphsByOp: {},
          unattributedFailing: [],
        }),
      },
    });

    const props1 = findPropsFor(runner.render(ReviewView), PageSheetStub);
    const props2 = findPropsFor(runner.render(ReviewView), PageSheetStub);
    assert.ok(props1 && props2, "ReviewView should render PageSheet");
    assert.equal(props1.originalToggle, props2.originalToggle, "ReviewView originalToggle must be referentially stable");
    assert.equal(props1.onSelectChange, props2.onSelectChange, "ReviewView onSelectChange must be referentially stable");
  }
});
