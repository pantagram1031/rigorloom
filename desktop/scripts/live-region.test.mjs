import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import vm from "node:vm";
import test from "node:test";
import { fileURLToPath } from "node:url";

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const {
  announce,
  clearAnnouncements,
  getAnnouncerState,
  recordToastAnnouncement,
  subscribeAnnouncer,
} = await import("../src/ui/announcerStore.ts");

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC_DIR = path.resolve(HERE, "../src");

async function loadTsx(file, imports = {}) {
  const ts = (await import("typescript")).default;
  const nodeRequire = createRequire(import.meta.url);
  const { outputText } = ts.transpileModule(
    fs.readFileSync(path.join(SRC_DIR, file), "utf8"),
    {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        jsx: ts.JsxEmit.ReactJSX,
      },
      fileName: file,
    },
  );
  const mod = { exports: {} };
  const requireImport = (id) => {
    if (Object.prototype.hasOwnProperty.call(imports, id)) return imports[id];
    return nodeRequire(id);
  };
  vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(
    mod.exports,
    requireImport,
    mod,
  );
  return mod.exports;
}

/**
 * Minimal React hook harness for testing useState + useEffect lifecycle
 * (debouncing, cleanup, and IME suppression) without an external DOM library.
 */
function createHookHarness() {
  const states = [];
  const effects = [];
  let cursor = 0;

  const reactMock = {
    ...React,
    useState(initial) {
      const idx = cursor++;
      if (idx >= states.length) {
        states[idx] = typeof initial === "function" ? initial() : initial;
      }
      const setState = (next) => {
        states[idx] = typeof next === "function" ? next(states[idx]) : next;
      };
      return [states[idx], setState];
    },
    useEffect(fn, deps) {
      const idx = cursor++;
      const prev = effects[idx];
      const changed =
        !prev ||
        !deps ||
        !prev.deps ||
        deps.length !== prev.deps.length ||
        deps.some((d, i) => !Object.is(d, prev.deps[i]));
      if (changed) {
        effects[idx] = { fn, deps, cleanup: prev?.cleanup, pending: true };
      }
    },
  };

  function render(Component, props) {
    cursor = 0;
    const element = Component(props);
    for (const eff of effects) {
      if (eff && eff.pending) {
        eff.pending = false;
        if (typeof eff.cleanup === "function") eff.cleanup();
        eff.cleanup = eff.fn();
      }
    }
    return element;
  }

  function unmount() {
    for (const eff of effects) {
      if (eff && typeof eff.cleanup === "function") {
        eff.cleanup();
        eff.cleanup = undefined;
      }
    }
  }

  return { reactMock, render, unmount };
}

test("desktop/src/ui/index.ts exports LiveRegion and Announcer APIs", () => {
  const indexSrc = fs.readFileSync(path.join(SRC_DIR, "ui/index.ts"), "utf8");
  assert.match(indexSrc, /\bLiveRegion\b/);
  assert.match(indexSrc, /\bliveRegionAttributes\b/);
  assert.match(indexSrc, /\bAnnouncer\b/);
  assert.match(indexSrc, /\bannounce\b/);
  assert.match(indexSrc, /\bclearAnnouncements\b/);
  assert.match(indexSrc, /\brecordToastAnnouncement\b/);
});

test("LiveRegion maps status, alert, and log roles and stays mounted when empty", async () => {
  const { LiveRegion, liveRegionAttributes } = await loadTsx("ui/LiveRegion.tsx");

  assert.deepEqual(liveRegionAttributes("status"), {
    role: "status",
    "aria-live": "polite",
    "aria-atomic": "true",
  });
  assert.deepEqual(liveRegionAttributes("alert"), {
    role: "alert",
    "aria-live": "assertive",
    "aria-atomic": "true",
  });
  assert.deepEqual(liveRegionAttributes("log"), {
    role: "log",
    "aria-live": "polite",
    "aria-atomic": "false",
    "aria-relevant": "additions text",
  });
  assert.equal(liveRegionAttributes("status", { muted: true })["aria-live"], "off");
  assert.equal(liveRegionAttributes("status", { muted: true }).role, "status");

  const emptyStatus = renderToStaticMarkup(
    React.createElement(LiveRegion, { mode: "status", "data-testid": "empty-status" }),
  );
  assert.equal(
    emptyStatus,
    '<div data-testid="empty-status" role="status" aria-live="polite" aria-atomic="true"></div>',
  );

  const alertHtml = renderToStaticMarkup(
    React.createElement(LiveRegion, { as: "p", mode: "alert", className: "err" }, "Failed"),
  );
  assert.match(alertHtml, /^<p[^>]*role="alert"[^>]*aria-live="assertive"[^>]*aria-atomic="true"[^>]*class="err">Failed<\/p>$/);

  const logHtml = renderToStaticMarkup(
    React.createElement(LiveRegion, { as: "ol", mode: "log", className: "rp-thread" }),
  );
  assert.match(logHtml, /^<ol[^>]*role="log"[^>]*aria-live="polite"[^>]*aria-atomic="false"[^>]*aria-relevant="additions text"[^>]*class="rp-thread"><\/ol>$/);

  const hiddenHtml = renderToStaticMarkup(
    React.createElement(LiveRegion, { mode: "status", visuallyHidden: true, message: "3 of 5" }),
  );
  assert.match(hiddenHtml, /class="rl-sr-only"/);
  assert.match(hiddenHtml, />3 of 5<\/div>/);
});

test("LiveRegion debounces rapid message updates and suppresses updates during IME composition", async () => {
  const harness = createHookHarness();
  const { LiveRegion } = await loadTsx("ui/LiveRegion.tsx", {
    react: harness.reactMock,
  });

  // 1. Rapid keystrokes should not announce immediately; only final settled value announces.
  let el = harness.render(LiveRegion, {
    mode: "status",
    message: "1 / 12",
    debounceMs: 40,
    composing: false,
  });
  assert.equal(el.props.children, "");

  await new Promise((r) => setTimeout(r, 15));
  el = harness.render(LiveRegion, {
    mode: "status",
    message: "1 / 4",
    debounceMs: 40,
    composing: false,
  });
  assert.equal(el.props.children, "");

  await new Promise((r) => setTimeout(r, 15));
  el = harness.render(LiveRegion, {
    mode: "status",
    message: "No matches for xyz",
    debounceMs: 40,
    composing: false,
  });
  assert.equal(el.props.children, "");

  await new Promise((r) => setTimeout(r, 60));
  el = harness.render(LiveRegion, {
    mode: "status",
    message: "No matches for xyz",
    debounceMs: 40,
    composing: false,
  });
  assert.equal(el.props.children, "No matches for xyz");

  // 2. Updates during IME composition are suppressed until composition ends.
  el = harness.render(LiveRegion, {
    mode: "status",
    message: "1 / 2",
    debounceMs: 40,
    composing: true,
  });
  await new Promise((r) => setTimeout(r, 60));
  el = harness.render(LiveRegion, {
    mode: "status",
    message: "1 / 2",
    debounceMs: 40,
    composing: true,
  });
  assert.equal(el.props.children, "No matches for xyz");

  // End composition -> settles after debounce window.
  el = harness.render(LiveRegion, {
    mode: "status",
    message: "1 / 2",
    debounceMs: 40,
    composing: false,
  });
  assert.equal(el.props.children, "No matches for xyz");
  await new Promise((r) => setTimeout(r, 60));
  el = harness.render(LiveRegion, {
    mode: "status",
    message: "1 / 2",
    debounceMs: 40,
    composing: false,
  });
  assert.equal(el.props.children, "1 / 2");

  harness.unmount();
});

test("Announcer mounts persistent polite/assertive regions, re-announces repeats, and deduplicates with Toast", async () => {
  clearAnnouncements();
  const { LiveRegion } = await loadTsx("ui/LiveRegion.tsx");
  const { Announcer } = await loadTsx("ui/Announcer.tsx", {
    "./announcerStore": {
      announce,
      clearAnnouncements,
      getAnnouncerState,
      recordToastAnnouncement,
      subscribeAnnouncer,
    },
    "./LiveRegion": { LiveRegion },
  });

  const emptyHtml = renderToStaticMarkup(React.createElement(Announcer));
  assert.match(emptyHtml, /data-testid="announcer"/);
  assert.match(emptyHtml, /data-testid="announcer-polite"[^>]*role="status"[^>]*aria-live="polite"/);
  assert.match(emptyHtml, /data-testid="announcer-assertive"[^>]*role="alert"[^>]*aria-live="assertive"/);

  // First Ctrl+S announcement
  assert.equal(announce("Saved", { politeness: "polite" }), true);
  const firstText = getAnnouncerState().polite.text;
  assert.equal(firstText, "Saved");

  // Second identical Ctrl+S announcement mutates DOM text via ZWSP to force re-speech
  assert.equal(announce("Saved", { politeness: "polite" }), true);
  const secondText = getAnnouncerState().polite.text;
  assert.notEqual(secondText, firstText);
  assert.equal(secondText.replace(/\u200B/g, ""), "Saved");

  // Assertive announcement
  assert.equal(announce("Check failed", { politeness: "assertive" }), true);
  const rendered = renderToStaticMarkup(React.createElement(Announcer));
  assert.match(rendered, /Check failed/);

  // Deduplication with Toast: matching text within window is skipped
  recordToastAnnouncement("Revision 1 created");
  assert.equal(announce("Revision 1 created", { politeness: "polite" }), false);

  clearAnnouncements();
});

test("Toast keeps its live-region container mounted when toast is null and omits data-testid=toast", async () => {
  const { LiveRegion } = await loadTsx("ui/LiveRegion.tsx");
  let currentToast = null;
  const { Toast } = await loadTsx("components/Toast.tsx", {
    "../store": {
      useWorkspace: (sel) => sel({ toast: currentToast }),
    },
    "../ui": {
      LiveRegion,
      recordToastAnnouncement,
    },
  });

  const emptyHtml = renderToStaticMarkup(React.createElement(Toast));
  assert.match(emptyHtml, /data-testid="toast-live-region"[^>]*role="status"[^>]*aria-live="polite"/);
  assert.doesNotMatch(emptyHtml, /data-testid="toast"/);

  currentToast = { text: "120%", at: Date.now() };
  const visibleHtml = renderToStaticMarkup(React.createElement(Toast));
  assert.match(visibleHtml, /data-testid="toast-live-region"[^>]*role="status"[^>]*aria-live="polite"/);
  assert.match(visibleHtml, /<div class="toast" data-testid="toast">120%<\/div>/);

  // LegacyApp (v1) passes persistent={false} to preserve exact PR #403 DOM/styles
  const legacyVisibleHtml = renderToStaticMarkup(React.createElement(Toast, { persistent: false }));
  assert.equal(
    legacyVisibleHtml,
    '<div class="toast" role="status" aria-live="polite" data-testid="toast">120%</div>',
  );
  currentToast = null;
  const legacyEmptyHtml = renderToStaticMarkup(React.createElement(Toast, { persistent: false }));
  assert.equal(legacyEmptyHtml, "");
});

test("ThreadPane exposes role=log on conversation list and role=alert on failed/cancelled turn notices", async () => {
  const { LiveRegion } = await loadTsx("ui/LiveRegion.tsx");
  const sampleTurns = [
    {
      id: "t1",
      at: "2026-01-01T00:00:00Z",
      instruction: "Fix dates",
      provider: "anthropic",
      phase: "failed",
      error: { code: "cancelled", message: "cancelled" },
      events: [],
      payload: { sessionId: "s1" },
    },
  ];
  const { ThreadPane } = await loadTsx("panel/ThreadPane.tsx", {
    "../model/changes": { shortHash: (s) => s },
    "../store": {
      useWorkspace: (sel) =>
        sel({ activeSessionId: "s1", turns: sampleTurns, activeTurn: null }),
    },
    "../ui": { LiveRegion },
    "./actions": { setTab: () => {} },
    "./bits": { PlanHash: () => null },
    "./i18n": {
      clockTime: () => "10:00",
      revisionName: (r) => `Rev ${r}`,
      tp: (k) => k,
    },
    "./state": {
      panelSlice: { use: (_sid, sel) => sel({ applied: null, returned: null }) },
    },
  });

  const html = renderToStaticMarkup(
    React.createElement(ThreadPane, {
      view: null,
      lang: "en",
      providerName: "Agent",
      connected: true,
    }),
  );
  assert.match(html, /<ol[^>]*role="log"[^>]*aria-live="polite"[^>]*aria-atomic="false"[^>]*aria-relevant="additions text"[^>]*class="rp-thread"/);
  assert.match(html, /<p[^>]*role="alert"[^>]*aria-live="assertive"[^>]*class="rp-msg-text rp-msg-text--attn">wp4_thread_cancelled<\/p>/);
});

test("ChecksPane pre-mounts live regions for guard-running, style-ready, and style-failed states", async () => {
  const { LiveRegion } = await loadTsx("ui/LiveRegion.tsx");
  let styleState = { phase: "idle", findings: [] };
  const { ChecksPane } = await loadTsx("panel/ChecksPane.tsx", {
    "../model/changes": {
      isChangedFact: () => false,
      needsLook: () => false,
    },
    "../shell/keymap": { keymapChord: () => "" },
    "../store": { useWorkspace: (sel) => sel({ activeSessionId: "s1" }) },
    "../ui/Button": { buttonTitle: (t) => t },
    "../ui": { LiveRegion },
    "./actions": { runStyleCheck: () => {}, select: () => {}, setTab: () => {} },
    "./i18n": { tp: (k, _l, args) => (args ? `${k}:${args.join(",")}` : k) },
    "./state": { panelSlice: { use: (_sid, sel) => sel({ style: styleState }) } },
  });

  // Idle state: all 3 live containers stay mounted (visually hidden)
  const idleHtml = renderToStaticMarkup(
    React.createElement(ChecksPane, { view: null, lang: "en", guardState: "idle" }),
  );
  assert.match(idleHtml, /data-testid="checks-guard-status"[^>]*role="status"[^>]*aria-live="polite"[^>]*class="rl-sr-only"><\/p>/);
  assert.match(idleHtml, /data-testid="checks-style-status"[^>]*role="status"[^>]*aria-live="polite"[^>]*class="rl-sr-only"><\/span>/);
  assert.match(idleHtml, /data-testid="checks-style-error"[^>]*role="alert"[^>]*aria-live="assertive"[^>]*class="rl-sr-only"><\/span>/);

  // Guard running + style ready
  styleState = { phase: "ready", findings: [{ rule: "r1", message: "m", excerpt: "e" }] };
  const readyHtml = renderToStaticMarkup(
    React.createElement(ChecksPane, { view: null, lang: "en", guardState: "running" }),
  );
  assert.match(readyHtml, /data-testid="checks-guard-status"[^>]*role="status"[^>]*class="rp-pane-status">wp4_checks_guard_running<\/p>/);
  assert.match(readyHtml, /data-testid="checks-style-status"[^>]*role="status"[^>]*class="rp-pane-status">wp4_checks_style_result:1<\/span>/);

  // Style failed
  styleState = { phase: "failed", findings: [] };
  const failedHtml = renderToStaticMarkup(
    React.createElement(ChecksPane, { view: null, lang: "en", guardState: "ready" }),
  );
  assert.match(failedHtml, /data-testid="checks-style-error"[^>]*role="alert"[^>]*aria-live="assertive"[^>]*class="rp-pane-status rp-attn">wp4_checks_style_failed<\/span>/);
});

test("ChangesPane keeps interactive buttons outside live regions and deduplicates AppliedFooter with apply_done_toast", async () => {
  const { LiveRegion } = await loadTsx("ui/LiveRegion.tsx");
  let mockToast = null;
  const { ChangesPane, AppliedFooter } = await loadTsx("panel/ChangesPane.tsx", {
    "../canvas/controller": { useCanvasSlice: () => ({ selectedChangeId: null }) },
    "../shell/keymap": { keymapChord: () => "" },
    "../shell/keys": { isComposingEvent: () => false },
    "../i18n/vocabulary": { errorCodeMessage: (c) => c },
    "../model/changes": {
      canDecide: () => true,
      filterChanges: (items) => items,
      gateState: () => ({
        canApprove: false,
        block: { kind: "hard", count: 2 },
        counts: { facts: 0, remaining: 0, hard: 2 },
      }),
      tallyBySource: () => ({ all: 0, agent: 0, user: 0, fact: 0, pending: 0 }),
    },
    "../actions": { exportApplied: () => {} },
    "../store": {
      useWorkspace: (sel) => sel({ activeSessionId: "s1", toast: mockToast }),
    },
    "./actions": {
      closeReturn: () => {},
      openApproval: () => {},
      openReturn: () => {},
      proposeAgainOnHead: () => {},
      returnProposal: () => {},
      setFilter: () => {},
      setTab: () => {},
    },
    "../ui/ApprovalBox": { ApprovalBox: () => null },
    "../ui/Button": { buttonTitle: (t) => t },
    "../ui": { LiveRegion },
    "./bits": {
      Parts: ({ text }) => text,
      PlanHash: () => null,
      proposerLine: () => "",
      sourceLabel: () => "",
    },
    "./ChangeItemRow": { ChangeItemRow: () => null },
    "./i18n": {
      clockTime: () => "10:00",
      revisionName: (r) => `Rev ${r}`,
      tp: (k, _l, args) => (args ? `${k}:${args.join(",")}` : k),
    },
    "./state": {
      panelSlice: {
        use: (_sid, sel) =>
          sel({
            filter: "all",
            confirmPhase: "idle",
            pulse: 0,
            returnOpen: false,
            applied: null,
            returned: null,
          }),
      },
    },
  });

  // GateFooter inside ChangesPane: hard-check button sits outside gate-reason-live
  const gateHtml = renderToStaticMarkup(
    React.createElement(ChangesPane, {
      view: {
        id: "v1",
        items: [],
        stale: false,
        base: { revision: 1, sha256: "abc" },
        provenance: {},
      },
      lang: "en",
      guardState: "ready",
      connected: true,
    }),
  );
  assert.match(
    gateHtml,
    /<span[^>]*data-testid="gate-reason-live"[^>]*role="status"[^>]*aria-live="polite"[^>]*>wp4_gate_hard:2<\/span><button/,
  );

  // AppliedFooter without matching toast: live region is polite, export button is outside
  const applied = {
    revision: 2,
    runId: "r2",
    planHash: "h2",
    atUtc: "2026-01-01T00:00:00Z",
    checked: true,
    facts: 0,
    attn: 0,
    sources: [],
  };
  const appliedHtml = renderToStaticMarkup(
    React.createElement(AppliedFooter, { applied, lang: "en" }),
  );
  assert.match(
    appliedHtml,
    /<span[^>]*data-testid="applied-status-live"[^>]*role="status"[^>]*aria-live="polite"[^>]*>wp4_applied_status:2<\/span><span class="rp-sep" aria-hidden="true">·<\/span><button[^>]*data-testid="applied-export"/,
  );

  // AppliedFooter when matching toast is active: aria-live="off" prevents duplicate speech
  mockToast = { text: "wp4_applied_status:2", at: Date.now() };
  const dedupedHtml = renderToStaticMarkup(
    React.createElement(AppliedFooter, { applied, lang: "en" }),
  );
  assert.match(
    dedupedHtml,
    /<span[^>]*data-testid="applied-status-live"[^>]*role="status"[^>]*aria-live="off"[^>]*>wp4_applied_status:2<\/span>/,
  );
});

test("Shell StatusBar uses LiveRegion for notice, agent, and engine and announces savedPulse", async () => {
  clearAnnouncements();
  const { LiveRegion } = await loadTsx("ui/LiveRegion.tsx");
  const announced = [];
  let shellState = {
    docFolder: null,
    savedPulse: 0,
    statusNotice: "Engine offline",
    activeTab: "start",
    tabs: [{ kind: "start", id: "start" }],
  };
  const { StatusBar } = await loadTsx("shell/Shell.tsx", {
    "@tauri-apps/api/window": { getCurrentWindow: () => ({}) },
    "../brand": { Mark: () => null },
    "./keys": { useKeyHint: () => "" },
    "../i18n/vocabulary": { errorCodeMessage: (c) => c },
    "../i18n/v2/shell": { S: { t: (k) => k } },
    "../runtime": { isTauri: () => false },
    "../store": {
      getState: () => ({ language: "en" }),
      useWorkspace: (sel) => sel({ language: "en" }),
    },
    "../ui": {
      LiveRegion,
      announce: (text, opts) => {
        announced.push({ text, opts });
        return true;
      },
    },
    "./bindings": {
      installShellBindings: () => () => {},
      openPalette: () => {},
      showRightTab: () => {},
      toggleLeft: () => {},
      toggleRight: () => {},
    },
    "./AppMenu": { AppMenu: () => null },
    "./docInfo": {
      docTitle: () => "",
      engineLabel: () => "Engine ready",
      engineState: () => "ready",
      agentStatus: () => ({ text: "Agent ready", attn: false }),
      pendingCount: () => 0,
    },
    "./NarrowShell": { NarrowShell: () => null },
    "./open": { pickAndOpenFile: () => {} },
    "./Palette": { Palette: () => null },
    "./parts": { Btn: () => null, FileName: () => null, Icon: () => null },
    "./SettingsDialog": { SettingsDialog: () => null },
    "./shellState": {
      activeTab: (s) => s.tabs[0],
      breakpointFor: () => "wide",
      docLayout: { use: () => "agent" },
      dockedSides: () => ({ left: true, right: true }),
      LEFT_PANES: [],
      sideWidths: () => ({ left: 260, right: 320 }),
      useShell: (sel) => sel(shellState),
      getShell: () => shellState,
      setShell: () => {},
    },
    "./Slot": { Slot: () => null },
    "./StartTab": { StartTab: () => null },
    "./tabs": { activateTab: () => {}, closeTab: () => {}, openStartTab: () => {} },
    "./testids": {
      TID: { statusbar: "statusbar", dropOutline: "drop-outline" },
      statusTid: (k) => `status-${k}`,
    },
    "./shell.css": {},
  });

  // Start tab: notice and engine have role="status"
  const startHtml = renderToStaticMarkup(
    React.createElement(StatusBar, { sessionId: null, rightDocked: false }),
  );
  assert.match(
    startHtml,
    /<span[^>]*data-testid="status-notice"[^>]*role="status"[^>]*aria-live="polite"[^>]*>Engine offline<\/span>/,
  );
  assert.match(
    startHtml,
    /<span[^>]*data-testid="status-engine"[^>]*role="status"[^>]*aria-live="polite"[^>]*>Engine ready<\/span>/,
  );

  // Doc tab with right pane undocked: agent status also has role="status"
  shellState = {
    ...shellState,
    tabs: [{ kind: "doc", id: "d1", sessionId: "s1" }],
    activeTab: "d1",
  };
  const docHtml = renderToStaticMarkup(
    React.createElement(StatusBar, { sessionId: "s1", rightDocked: false }),
  );
  assert.match(
    docHtml,
    /<span[^>]*data-testid="status-agent"[^>]*role="status"[^>]*aria-live="polite"[^>]*>Agent ready<\/span>/,
  );
  assert.match(docHtml, /data-testid="status-saved"/);

  // Verify savedPulse effect calls announce with localized shell_status_saved
  const shellSrc = fs.readFileSync(path.join(SRC_DIR, "shell/Shell.tsx"), "utf8");
  assert.match(shellSrc, /announce\(S\.t\("shell_status_saved", getState\(\)\.language\), \{ politeness: "polite" \}\)/);
});

test("FindPane mounts debounced IME-aware LiveRegion for match counts and zero-match states", async () => {
  const { LiveRegion } = await loadTsx("ui/LiveRegion.tsx");
  let findQuery = "";
  const inspectFixture = {
    graph: {
      tables: [],
      paragraphs: [
        { at_para: 0, text: "Alpha beta gamma" },
        { at_para: 1, text: "Alpha delta" },
      ],
    },
  };
  const { FindPane, FIND_LIVE_DEBOUNCE_MS } = await loadTsx("panes/FindPane.tsx", {
    "../i18n/v2/wp3": {
      wp3t: (k, _l, args) => (args ? `${k}:${args.join("/")}` : k),
    },
    "../model/page": {
      formatCellAddress: () => "c:0:0:0",
      formatParaAddress: (p) => `p:${p}`,
      formatSeatLocation: () => "loc",
      legacyCellKey: () => "0:0:0",
    },
    "../store": {
      activeInspect: (s) => s.inspect,
      activeSession: (s) => s.session,
      activeDisplayText: (s) => s.texts,
      useWorkspace: (sel) =>
        sel({
          inspect: inspectFixture,
          session: { sessionId: "s1" },
          texts: [],
          language: "en",
        }),
    },
    "../workspace/externalPlan": { buildRegionTextMap: () => ({}) },
    "../workspace/fieldLabels": { deriveBlankCellLabel: () => null },
    "../canvas/changes": { useCanvasChanges: () => [] },
    "../canvas/actions": {
      findTextPattern: (q) => new RegExp(q, "gi"),
      replaceAllFindMatches: () => {},
      replaceFindMatch: () => {},
    },
    "../canvas/controller": {
      usePublishedKnownPages: () => new Map(),
      scrollCanvasToTarget: () => {},
      setCanvasSlice: () => {},
      useCanvasSlice: () => ({
        findQuery,
        replaceQuery: "",
        activeFindIndex: 0,
        findRequest: null,
      }),
      usePublishedPageSource: () => null,
    },
    "../ui": { LiveRegion },
    "./panes.css": {},
  });

  assert.ok(FIND_LIVE_DEBOUNCE_MS >= 150, "FindPane live debounce should prevent speech flooding");

  // Empty query: live region is still pre-mounted
  const emptyHtml = renderToStaticMarkup(React.createElement(FindPane));
  assert.match(
    emptyHtml,
    /<span[^>]*data-testid="find-live-status"[^>]*role="status"[^>]*aria-live="polite"[^>]*class="rl-sr-only"><\/span>/,
  );

  // Zero-match query: visual empty state and pre-mounted live region both present
  findQuery = "nonexistent";
  const noMatchHtml = renderToStaticMarkup(React.createElement(FindPane));
  assert.match(noMatchHtml, /data-testid="find-empty">find_no_matches:nonexistent<\/div>/);
  assert.match(noMatchHtml, /data-testid="find-live-status"[^>]*role="status"[^>]*aria-live="polite"/);
});
