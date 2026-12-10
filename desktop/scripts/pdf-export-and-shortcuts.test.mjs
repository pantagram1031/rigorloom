import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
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

function makeKeyEvent(code, opts = {}) {
  let prevented = false;
  return {
    code,
    key: opts.key ?? "",
    ctrlKey: Boolean(opts.ctrl),
    altKey: Boolean(opts.alt),
    shiftKey: Boolean(opts.shift),
    metaKey: Boolean(opts.meta),
    isComposing: Boolean(opts.composing),
    keyCode: opts.keyCode ?? 0,
    target: opts.target ?? null,
    preventDefault() {
      prevented = true;
    },
    get prevented() {
      return prevented;
    },
  };
}

test("all six shortcuts bind and dispatch cleanly with bounds clamping and Ctrl+P print interception", () => {
  const store = loadTsModule("src/store.ts", { react: React });
  store.setState({ activeSessionId: "sess-1", language: "en" });

  const vocabulary = loadTsModule("src/i18n/vocabulary.ts");
  const wp3 = loadTsModule("src/i18n/v2/wp3.ts", {
    "../vocabulary": vocabulary,
    "../vocabulary.ts": vocabulary,
  });
  const changeModel = loadTsModule("src/model/changes.ts");
  const controller = loadTsModule("src/canvas/controller.ts", {
    react: React,
    "../store": store,
    "../model/changes": changeModel,
  });
  const actions = loadTsModule("src/canvas/actions.ts", {
    "../actions": {},
    "../i18n/v2/wp3": wp3,
    "../run_map": loadTsModule("src/run_map.ts"),
    "../runtime": { readRegion: async () => ({ subject: null, regions: [] }) },
    "../store": store,
    "../workspace/fieldLabels": {},
    "./controller": controller,
  });

  const keys = loadTsModule("src/shell/keys.ts", { react: React });
  const keymap = loadTsModule("src/shell/keymap.ts", { "./keys.ts": keys });
  const slots = loadTsModule("src/shell/slots.ts", { react: React });
  const shell = loadTsModule("src/shell/shellState.ts", { react: React, "../store.ts": store });
  const commands = loadTsModule("src/shell/commands.ts", { react: React });
  const shellI18n = loadTsModule("src/i18n/v2/shell.ts", {
    "./index.ts": loadTsModule("src/i18n/v2/index.ts", { "../vocabulary.ts": vocabulary }),
  });

  const exportCalls = [];
  const bindings = loadTsModule("src/shell/bindings.ts", {
    "../actions": {
      closeTopmostOverlay: () => false,
      exportCurrentByShortcut: (fmt) => {
        exportCalls.push(fmt);
        return Promise.resolve(true);
      },
      toggleFullscreen: () => Promise.resolve(false),
      toggleTheme: () => Promise.resolve(),
      setLanguage: () => Promise.resolve(),
    },
    "../i18n/v2/shell": shellI18n,
    "../runtime": { isTauri: () => false, savePrefs: () => Promise.resolve() },
    "../store": store,
    "./commands": commands,
    "./keymap": keymap,
    "./keys": keys,
    "./open": { pickAndOpenFile: () => Promise.resolve(), pickFolder: () => Promise.resolve() },
    "./shellState": shell,
    "./tabs": {
      activateTabIndex: () => {},
      closeTab: () => {},
      openStartTab: () => {},
      stepTab: () => {},
    },
  });

  const prevWindow = globalThis.window;
  globalThis.window = {
    addEventListener: () => {},
    removeEventListener: () => {},
  };

  try {
    keys._resetForTest();
    shell.setShell({
      tabs: [{ id: "tab-1", kind: "doc", sessionId: "sess-1", name: "doc.hwpx" }],
      activeTab: "tab-1",
      paletteOpen: false,
      settingsOpen: false,
      appMenuOpen: false,
      tabListOpen: false,
      narrowDrawerOpen: false,
    });

    const offShell = bindings.installShellBindings();
    const noop = () => null;
    const registerMod = loadTsModule("src/canvas/register.ts", {
      "../i18n/v2/wp3": wp3,
      "../panes/BlanksPane": { BlanksPane: noop },
      "../panes/FindPane": { FindPane: noop },
      "../panes/OutlinePane": { OutlinePane: noop },
      "../shell/bindings": bindings,
      "../shell/commands": commands,
      "../shell/keymap": keymap,
      "../shell/keys": keys,
      "../shell/shellState": shell,
      "../shell/slots": slots,
      "./actions": actions,
      "./controller": controller,
      "./CanvasPane": { CanvasPane: noop, CanvasStatusLeft: noop, CanvasStatusRight: noop },
      "./DocumentStrip": { DocumentStrip: noop, DocumentStripStart: noop },
    });

    // Verify all six keymap IDs are registered
    for (const id of [
      "canvas.nextPage",
      "canvas.prevPage",
      "canvas.goto",
      "canvas.charShape",
      "history.export",
      "history.exportPdf",
    ]) {
      assert.ok(keys.getBinding(id), `expected ${id} to be bound`);
    }

    // 1 & 2: Alt+PageDown / Alt+PageUp step page within 1..pageCount
    controller.setCanvasSlice({ page: 1, pageCount: 3 });
    assert.equal(keys.dispatch(makeKeyEvent("PageDown", { alt: true })), true);
    assert.equal(controller.getCanvasSlice().page, 2);
    assert.equal(keys.dispatch(makeKeyEvent("PageDown", { alt: true })), true);
    assert.equal(controller.getCanvasSlice().page, 3);
    // Clamped at pageCount
    assert.equal(keys.dispatch(makeKeyEvent("PageDown", { alt: true })), true);
    assert.equal(controller.getCanvasSlice().page, 3);
    assert.equal(keys.dispatch(makeKeyEvent("PageUp", { alt: true })), true);
    assert.equal(controller.getCanvasSlice().page, 2);
    assert.equal(keys.dispatch(makeKeyEvent("PageUp", { alt: true })), true);
    assert.equal(controller.getCanvasSlice().page, 1);
    // Clamped at 1
    assert.equal(keys.dispatch(makeKeyEvent("PageUp", { alt: true })), true);
    assert.equal(controller.getCanvasSlice().page, 1);

    // 3: Alt+G toggles goto popover and closes charShape popover
    assert.equal(controller.getCanvasSlice().gotoOpen, false);
    assert.equal(keys.dispatch(makeKeyEvent("KeyG", { alt: true })), true);
    assert.equal(controller.getCanvasSlice().gotoOpen, true);
    assert.equal(controller.getCanvasSlice().charShapeOpen, false);

    // 4: Alt+L toggles charShape popover and closes goto popover
    assert.equal(keys.dispatch(makeKeyEvent("KeyL", { alt: true })), true);
    assert.equal(controller.getCanvasSlice().charShapeOpen, true);
    assert.equal(controller.getCanvasSlice().gotoOpen, false);

    // jumpCanvasPage jumps cleanly and closes popover
    actions.toggleGotoPopover(true);
    assert.equal(actions.jumpCanvasPage(3), 3);
    assert.equal(controller.getCanvasSlice().page, 3);
    assert.equal(controller.getCanvasSlice().gotoOpen, false);

    // 5: Ctrl+E and Alt+V trigger HWPX export
    const evCtrlE = makeKeyEvent("KeyE", { ctrl: true });
    assert.equal(keys.dispatch(evCtrlE), true);
    assert.equal(evCtrlE.prevented, true);
    const evAltV = makeKeyEvent("KeyV", { alt: true });
    assert.equal(keys.dispatch(evAltV), true);
    assert.equal(evAltV.prevented, true);

    // 6: Ctrl+P and Alt+P trigger PDF export and intercept browser print dialog
    const evCtrlP = makeKeyEvent("KeyP", { ctrl: true });
    assert.equal(keys.dispatch(evCtrlP), true);
    assert.equal(evCtrlP.prevented, true);
    const evAltP = makeKeyEvent("KeyP", { alt: true });
    assert.equal(keys.dispatch(evAltP), true);
    assert.equal(evAltP.prevented, true);

    assert.deepEqual(exportCalls, ["hwpx", "hwpx", "pdf", "pdf"]);

    registerMod.unregisterCanvasModule();
    offShell();
  } finally {
    if (prevWindow === undefined) delete globalThis.window;
    else globalThis.window = prevWindow;
  }
});

test("exportAppliedPdf handles browser download and engine-unavailable toast", async () => {
  const { stripTypeScriptTypes } = await import("node:module");
  const { errorCodeMessage, t } = await import("../src/i18n/vocabulary.ts");
  const actionsSrc = readFileSync(path.join(DESKTOP_ROOT, "src/actions.ts"), "utf8");
  const start = actionsSrc.indexOf("export async function exportAppliedPdf(");
  const end = actionsSrc.indexOf("export async function exportCurrentByShortcut(", start);
  assert.ok(start >= 0 && end > start, "could not slice exportAppliedPdf from src/actions.ts");
  const body = stripTypeScriptTypes(actionsSrc.slice(start, end).replaceAll("export ", ""));

  const pdfBytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x34]);
  const digestBuf = await globalThis.crypto.subtle.digest("SHA-256", pdfBytes);
  const pdfSha = Array.from(new Uint8Array(digestBuf))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");

  let state = {
    activeSessionId: "sess-1",
    language: "en",
    sessions: [
      {
        sessionId: "sess-1",
        openedUtc: "2026-09-14T00:00:00Z",
        source: { name: "report.hwpx", sha256: "0".repeat(64), bytes: 100, documentKind: "hwpx" },
      },
    ],
    applied: {
      sessionId: "sess-1",
      runId: "run-1",
      candidate: { path: "artifact.hwpx", sha256: "a".repeat(64), bytes: 120 },
    },
    exportPhase: "idle",
    exportError: null,
    exportResult: null,
  };
  const toasts = [];
  const calls = [];
  let nextError = null;
  const nextResult = {
    path: "/tmp/exports/sess-1-run-1.pdf",
    sha256: pdfSha,
    bytes: pdfBytes.byteLength,
    sourceSha256: "a".repeat(64),
    receiptPath: "/tmp/exports/sess-1-run-1.pdf.receipt.json",
    downloadUrl: "/api/export-download?token=t&name=sess-1-run-1.pdf",
    lossy: [],
  };

  const exportAppliedPdf = vm.runInNewContext(`(function () {\n${body}\nreturn exportAppliedPdf;\n})()`, {
    getState: () => state,
    setState: (patch) => { state = { ...state, ...patch }; },
    headCandidate: () => null,
    candidateRefFor: async () => null,
    saveFileDialog: async () => null,
    showToast: (msg, ms) => { toasts.push({ msg, ms }); },
    t,
    errorCodeMessage,
    sha256Hex: async () => pdfSha,
    rt: {
      isTauri: () => false,
      appendTokenQuery: (u) => u,
      tokenHeaders: () => ({}),
      asRuntimeError: (e) => e,
      exportPdfCandidate: async (sid, runId, candPath, dest) => {
        calls.push({ sid, runId, candPath, dest });
        if (nextError) throw nextError;
        return nextResult;
      },
    },
  });

  // Success path
  const ok = await exportAppliedPdf();
  assert.equal(ok, true);
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0], {
    sid: "sess-1",
    runId: "run-1",
    candPath: "artifact.hwpx",
    dest: null,
  });
  assert.equal(state.exportPhase, "ready");
  assert.match(toasts.at(-1)?.msg ?? "", /PDF/i);

  // Error path: missing engine shows clear toast explaining how to retry or export HWPX
  nextError = { code: "pdf_engine_unavailable", message: "engine offline" };
  const failed = await exportAppliedPdf();
  assert.equal(failed, false);
  assert.equal(state.exportPhase, "failed");
  assert.equal(state.exportError?.code, "pdf_engine_unavailable");
  assert.match(toasts.at(-1)?.msg ?? "", /HWPX/i);
});
