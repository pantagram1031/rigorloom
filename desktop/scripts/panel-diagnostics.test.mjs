import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC_DIR = path.resolve(HERE, "../src");

const { WP4 } = await import("../src/i18n/v2/wp4.ts");

async function loadTs(file, imports = {}) {
  const ts = (await import("typescript")).default;
  const nodeRequire = createRequire(import.meta.url);
  const { outputText } = ts.transpileModule(fs.readFileSync(path.join(SRC_DIR, file), "utf8"), {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
    },
    fileName: file,
  });
  const mod = { exports: {} };
  const requireImport = (id) => {
    if (Object.prototype.hasOwnProperty.call(imports, id)) return imports[id];
    return nodeRequire(id);
  };
  vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(mod.exports, requireImport, mod);
  return mod.exports;
}

function findElements(node, predicate, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) {
    for (const child of node) findElements(child, predicate, out);
    return out;
  }
  if (React.isValidElement(node)) {
    if (predicate(node)) out.push(node);
    const children = node.props?.children;
    if (children !== undefined) findElements(children, predicate, out);
  }
  return out;
}

function makeTurn(overrides = {}) {
  return {
    id: "turn-1",
    instruction: "Rewrite paragraph 3",
    at: "2026-12-24T05:00:00Z",
    phase: "failed",
    provider: "anthropic",
    events: [],
    payload: {
      ok: false,
      sessionId: "sess-1",
      turns: 1,
      finishReason: "error",
      closingText: null,
      plan: null,
      validation: null,
      approval: null,
      refusals: [],
      providerFault: null,
      turnBudgetExhausted: false,
      neverCompiled: [],
      events: { schema: "v1", count: 0, events: [] },
    },
    exitCode: 1,
    error: null,
    planId: null,
    ...overrides,
  };
}

test("ThreadPane renders providerFault, turn.error, fallback, cancelled, and wires Retry + Agent settings", async () => {
  const sent = [];
  const openedSettings = [];
  let workspaceState = {
    activeSessionId: "sess-1",
    turns: [],
    activeTurn: null,
  };

  const { ThreadPane, formatTurnDiagnostic, shouldShowSettingsAction } = await loadTs("panel/ThreadPane.tsx", {
    "../model/changes": { shortHash: (s) => s.slice(0, 8) },
    "../shell/bindings": { openSettings: (section) => openedSettings.push(section) },
    "../store": { useWorkspace: (sel) => sel(workspaceState) },
    "./actions": {
      setTab: () => {},
      sendRequest: async (text) => {
        sent.push(text);
        return true;
      },
    },
    "./bits": { PlanHash: () => null },
    "./i18n": {
      tp: WP4.t,
      clockTime: () => "10:00",
      revisionName: (r) => `Rev ${r}`,
    },
    "./state": {
      panelSlice: {
        use: (_sid, sel) => sel({ applied: null, returned: null }),
      },
    },
  });

  // 1. providerFault renders code + message, Retry and Settings actions, no generic fallback
  workspaceState = {
    activeSessionId: "sess-1",
    activeTurn: null,
    turns: [
      makeTurn({
        payload: {
          ...makeTurn().payload,
          providerFault: { code: "invalid_api_key", message: "API key rejected" },
        },
      }),
    ],
  };
  const faultHtml = renderToStaticMarkup(
    React.createElement(ThreadPane, { view: null, lang: "en", providerName: "Agent", connected: true }),
  );
  assert.match(faultHtml, /data-testid="thread-fault"[^>]*>invalid_api_key: API key rejected/);
  assert.doesNotMatch(faultHtml, /thread-failed-fallback/);
  assert.match(faultHtml, /data-testid="thread-retry"/);
  assert.match(faultHtml, /data-testid="thread-settings"/);

  // Verify Retry and Settings click handlers directly on the element tree
  const tree = ThreadPane({ view: null, lang: "en", providerName: "Agent", connected: true });
  const retryBtn = findElements(tree, (el) => el.props?.["data-testid"] === "thread-retry")[0];
  const settingsBtn = findElements(tree, (el) => el.props?.["data-testid"] === "thread-settings")[0];
  assert.ok(retryBtn && settingsBtn);
  retryBtn.props.onClick();
  settingsBtn.props.onClick();
  assert.deepEqual(sent, ["Rewrite paragraph 3"]);
  assert.deepEqual(openedSettings, ["settings:agent"]);

  // 2. turn.error renders code + message without fallback
  workspaceState = {
    activeSessionId: "sess-1",
    activeTurn: null,
    turns: [
      makeTurn({
        error: { code: "host_timeout", message: "Agent host timed out" },
      }),
    ],
  };
  const errHtml = renderToStaticMarkup(
    React.createElement(ThreadPane, { view: null, lang: "en", providerName: "Agent", connected: true }),
  );
  assert.match(errHtml, /data-testid="thread-error"[^>]*>host_timeout: Agent host timed out/);
  assert.doesNotMatch(errHtml, /thread-failed-fallback/);
  assert.match(errHtml, /data-testid="thread-settings"/);

  // 3. Fallback when neither providerFault nor turn.error has a message
  workspaceState = {
    activeSessionId: "sess-1",
    activeTurn: null,
    turns: [makeTurn()],
  };
  const fallbackHtml = renderToStaticMarkup(
    React.createElement(ThreadPane, { view: null, lang: "en", providerName: "Agent", connected: true }),
  );
  assert.match(fallbackHtml, /data-testid="thread-failed-fallback"[^>]*>Could not complete the request\./);
  assert.doesNotMatch(fallbackHtml, /data-testid="thread-settings"/);

  // 4. Cancelled turn shows wp4_thread_cancelled without error trace or recovery actions
  workspaceState = {
    activeSessionId: "sess-1",
    activeTurn: null,
    turns: [
      makeTurn({
        error: { code: "cancelled", message: "Stopped by operator" },
      }),
    ],
  };
  const cancelledHtml = renderToStaticMarkup(
    React.createElement(ThreadPane, { view: null, lang: "en", providerName: "Agent", connected: true }),
  );
  assert.match(cancelledHtml, /Request cancelled\./);
  assert.doesNotMatch(cancelledHtml, /Stopped by operator|thread-failure|thread-retry|thread-settings/);

  assert.equal(formatTurnDiagnostic({ code: "c", message: "m" }), "c: m");
  assert.equal(formatTurnDiagnostic({ code: "", message: "only msg" }), "only msg");
  assert.equal(shouldShowSettingsAction(makeTurn({ error: { code: "internal_bug", message: "oops" } }), true), false);
  assert.equal(shouldShowSettingsAction(makeTurn({ error: { code: "no_credential", message: "missing" } }), true), true);
});

test("Composer separates no_document from disconnected and maps all composerBlocker codes", async () => {
  const openedFiles = [];
  const openedSettings = [];
  let workspaceState = {
    activeSessionId: null,
    provider: {
      provider: "anthropic",
      scenario: "",
      router: { baseUrl: "", model: "gpt-4o", storeKey: "router-key" },
      anthropic: { model: "claude", storeKey: "anthropic-key" },
    },
    blocker: "no_document",
  };

  const { Composer, composerBlockerMessage } = await loadTs("panel/Composer.tsx", {
    react: { ...React, useRef: (v) => ({ current: v }) },
    "../shell/bindings": {
      openSettings: (section) => openedSettings.push(section),
      pickAndOpenFile: async () => openedFiles.push("pick"),
    },
    "../shell/keymap": { keymapChord: () => "" },
    "../shell/keys": { isComposingEvent: () => false },
    "../store": {
      composerBlocker: (s) => s.blocker,
      composerDraftAfterSend: () => "",
      composerDraftOf: () => ({ text: "" }),
      setComposerDraft: () => {},
      useComposerDraftText: () => "",
      useWorkspace: (sel) => sel(workspaceState),
    },
    "../ui/Button": { buttonTitle: (t) => t },
    "./actions": { cancelRequest: async () => true, clearContext: () => {}, sendRequest: async () => true },
    "./i18n": { tp: WP4.t },
    "./state": { panelSlice: { use: (_doc, sel) => sel({ context: null }) } },
  });

  // 1. no_document renders data-state="no_document" and Open file button wired to pickAndOpenFile
  const noDocHtml = renderToStaticMarkup(React.createElement(Composer, { lang: "en" }));
  assert.match(noDocHtml, /data-state="no_document"/);
  assert.match(noDocHtml, /No document open\./);
  assert.match(noDocHtml, /data-testid="composer-open-file"[^>]*>Open file</);
  assert.doesNotMatch(noDocHtml, /Agent not connected|data-state="disconnected"/);

  const noDocTree = Composer({ lang: "en" });
  const openBtn = findElements(noDocTree, (el) => el.props?.["data-testid"] === "composer-open-file")[0];
  assert.ok(openBtn);
  openBtn.props.onClick();
  assert.deepEqual(openedFiles, ["pick"]);

  // 2. Document open + no_credential -> wp4_composer_key_needed + settings:agent
  workspaceState = { ...workspaceState, activeSessionId: "sess-1", blocker: "no_credential" };
  const credHtml = renderToStaticMarkup(React.createElement(Composer, { lang: "en" }));
  assert.match(credHtml, /data-state="disconnected"/);
  assert.match(credHtml, /An API key is required to connect to Anthropic\./);
  assert.match(credHtml, /data-testid="composer-connect"/);

  const credTree = Composer({ lang: "en" });
  const connectBtn = findElements(credTree, (el) => el.props?.["data-testid"] === "composer-connect")[0];
  assert.ok(connectBtn);
  connectBtn.props.onClick();
  assert.deepEqual(openedSettings, ["settings:agent"]);

  // 3. Distinct localized guidance for every blocker code in both ko and en
  assert.equal(
    composerBlockerMessage("no_credential", workspaceState.provider, "ko"),
    "Anthropic 연결에 인증 키가 필요합니다.",
  );
  assert.equal(
    composerBlockerMessage(
      "no_credential",
      { ...workspaceState.provider, provider: "router" },
      "en",
    ),
    "An API key is required to connect to gpt-4o.",
  );
  assert.equal(
    composerBlockerMessage("no_credential_name", workspaceState.provider, "en"),
    WP4.t("wp4_composer_credential_name_needed", "en"),
  );
  assert.equal(
    composerBlockerMessage("no_base_url", workspaceState.provider, "en"),
    WP4.t("wp4_composer_base_url_needed", "en"),
  );
  assert.equal(
    composerBlockerMessage("no_host", workspaceState.provider, "en"),
    WP4.t("wp4_composer_host_unavailable", "en"),
  );
  assert.equal(
    composerBlockerMessage("agent_not_connected", workspaceState.provider, "en"),
    WP4.t("wp4_composer_disconnected", "en"),
  );
});

test("panel/actions runStyleCheck preserves code+message and navigateToStyleFinding scrolls to atPara", async () => {
  const scrollCalls = [];
  const sliceState = new Map();
  const panelSlice = {
    get: (d) => sliceState.get(d) ?? { style: { phase: "idle", findings: [], error: null } },
    set: (d, patch) => {
      const prev = panelSlice.get(d);
      const next = typeof patch === "function" ? patch(prev) : patch;
      sliceState.set(d, { ...prev, ...next });
    },
  };

  let styleCheckImpl = async () => {
    throw { code: "style_unavailable", message: "Only HWPX and text files support style checks." };
  };

  const actions = await loadTs("panel/actions.ts", {
    "../actions": {},
    "../model/changes": {},
    "../canvas/controller": {
      canvas: { select: () => {} },
      getCanvasSlice: () => ({ selectedChangeId: null }),
      recordCanvasDecisions: () => {},
      restoreCanvasDecision: () => null,
      scrollCanvasToTarget: (opts) => scrollCalls.push(opts),
      setCanvasSlice: () => {},
    },
    "../shell/bindings": { showRightTab: () => {} },
    "../shell/shellState": { docLayout: { get: () => ({ rightTab: "checks" }), patch: () => {} } },
    "../store": {
      getState: () => ({ activeSessionId: "sess-1", language: "en" }),
      headCandidate: () => ({ runId: "run-1" }),
      showToast: () => {},
      subscribeWorkspace: () => () => {},
    },
    "../workspace/externalPlan": { markExternalPlanDismissed: () => {} },
    "../workspace/reviewSummary": { activeApprovalBinding: () => null },
    "../workspace/trust": { captureConfirmation: () => null },
    "../workspace/sheetConfirmation": { clearSheetConfirmation: () => {}, prepareSheetConfirmation: () => {} },
    "./i18n": { tp: WP4.t },
    "./rpc": {
      resolveReturn: async () => ({}),
      styleCheck: (...args) => styleCheckImpl(...args),
    },
    "./state": {
      latestView: () => null,
      panelSlice,
      subscribeLatestView: () => () => {},
    },
  });

  // 1. Failed styleCheck preserves both code and message
  await actions.runStyleCheck();
  assert.deepEqual(panelSlice.get("sess-1").style, {
    phase: "failed",
    findings: [],
    error: { code: "style_unavailable", message: "Only HWPX and text files support style checks." },
  });

  // 2. Successful styleCheck preserves severity and suggest
  styleCheckImpl = async () => ({
    ok: true,
    docType: "gongmun",
    findings: [
      {
        rule: "r1",
        severity: "error",
        message: "Passive phrase",
        suggest: "Use active voice",
        excerpt: "진행합니다",
        at: "p4",
      },
    ],
  });
  await actions.runStyleCheck();
  assert.equal(panelSlice.get("sess-1").style.phase, "ready");
  assert.equal(panelSlice.get("sess-1").style.findings[0].severity, "error");
  assert.equal(panelSlice.get("sess-1").style.findings[0].suggest, "Use active voice");

  // 3. Paragraph parsing and navigation
  assert.equal(actions.parseStyleParaIndex("p0"), 0);
  assert.equal(actions.parseStyleParaIndex("p4"), 4);
  assert.equal(actions.parseStyleParaIndex(null), null);
  assert.equal(actions.parseStyleParaIndex("t0/r1/c0"), null);

  assert.equal(actions.navigateToStyleFinding("p4"), true);
  assert.equal(actions.navigateToStyleFinding(null), false);
  assert.deepEqual(scrollCalls, [{ atPara: 4 }]);
});

test("ChecksPane renders backend style errors, severity, suggest, clickable button.rp-check-row, and static null-at rows", async () => {
  const navigated = [];
  let styleState = {
    phase: "failed",
    findings: [],
    error: { code: "style_unavailable", message: "Document contains no Korean paragraphs." },
  };

  const { ChecksPane } = await loadTs("panel/ChecksPane.tsx", {
    "../model/changes": { isChangedFact: () => false, needsLook: () => false },
    "../shell/keymap": { keymapChord: () => "" },
    "../store": { useWorkspace: (sel) => sel({ activeSessionId: "sess-1" }) },
    "../ui/Button": { buttonTitle: (t) => t },
    "./actions": {
      runStyleCheck: async () => {},
      select: () => {},
      setTab: () => {},
      parseStyleParaIndex: (at) => {
        const m = typeof at === "string" ? /^p(\d+)$/.exec(at) : null;
        return m ? Number(m[1]) : null;
      },
      navigateToStyleFinding: (at) => {
        navigated.push(at);
        return true;
      },
    },
    "./i18n": { tp: WP4.t },
    "./state": {
      panelSlice: {
        use: (_doc, sel) => sel({ style: styleState }),
      },
    },
  });

  // 1. Failed style check shows backend explanation alongside failure status
  const failHtml = renderToStaticMarkup(React.createElement(ChecksPane, { view: null, lang: "en", guardState: "idle" }));
  assert.match(failHtml, /The style check could not run\./);
  assert.match(failHtml, /data-testid="style-error-detail"[^>]*>Document contains no Korean paragraphs\./);

  // 2. Style findings render clickable button.rp-check-row when at="p4" and static li when at=null
  styleState = {
    phase: "ready",
    error: null,
    findings: [
      {
        rule: "ko-01",
        severity: "error",
        message: "Avoid bureaucratic filler",
        suggest: "Rewrite directly",
        excerpt: "진행합니다",
        at: "p4",
      },
      {
        rule: "ko-02",
        severity: "notice",
        message: "Long sentence",
        suggest: "Split into two sentences",
        excerpt: "매우 긴 문장",
        at: null,
      },
    ],
  };

  const readyHtml = renderToStaticMarkup(React.createElement(ChecksPane, { view: null, lang: "en", guardState: "idle" }));
  assert.match(readyHtml, /<button[^>]*class="rp-check-row rp-style-row"[^>]*data-testid="style-finding-0"[^>]*data-at="p4"/);
  assert.match(readyHtml, /data-severity="error"[^>]*>Error</);
  assert.match(readyHtml, /Rewrite directly/);
  assert.match(readyHtml, /<li class="rp-style-row" data-testid="style-finding-1">/);
  assert.doesNotMatch(readyHtml, /<button[^>]*data-testid="style-finding-1"/);
  assert.match(readyHtml, /data-severity="notice"[^>]*>Notice</);
  assert.match(readyHtml, /Split into two sentences/);

  // Korean localization for severity labels
  const koHtml = renderToStaticMarkup(React.createElement(ChecksPane, { view: null, lang: "ko", guardState: "idle" }));
  assert.match(koHtml, /data-severity="error"[^>]*>오류</);
  assert.match(koHtml, /data-severity="notice"[^>]*>참고</);

  // Click handler on finding 0 navigates to "p4"
  const tree = ChecksPane({ view: null, lang: "en", guardState: "idle" });
  const findingBtn = findElements(tree, (el) => el.type === "button" && el.props?.["data-testid"] === "style-finding-0")[0];
  assert.ok(findingBtn);
  findingBtn.props.onClick();
  assert.deepEqual(navigated, ["p4"]);
});
