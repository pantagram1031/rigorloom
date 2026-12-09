// Headless behavioral tests for unified recovery actions, Tauri folder IPC,
// and persisted docFolder hydration.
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
    return require(id);
  };
  vm.runInThisContext(`(function(exports, require, module) {\n${outputText}\n})`)(
    module.exports,
    req,
    module,
  );
  return module.exports;
}

test("canvas.css removes pointer-events: none from .rl-redraw-notice and styles retry button", () => {
  const css = readFileSync(path.join(DESKTOP_ROOT, "src/canvas/canvas.css"), "utf8");
  const noticeBlock = css.match(/\.rl-redraw-notice\s*\{[^}]*\}/)?.[0] ?? "";
  assert.ok(noticeBlock.length > 0, ".rl-redraw-notice rule must exist");
  assert.equal(
    /pointer-events\s*:\s*none/.test(noticeBlock),
    false,
    ".rl-redraw-notice must allow pointer events so Retry is clickable",
  );
  assert.ok(css.includes(".rl-redraw-retry"), ".rl-redraw-retry styles must exist");
});

test("usePageRaster exposes failureReason and retry callback", () => {
  const src = readFileSync(path.join(DESKTOP_ROOT, "src/canvas/usePageRaster.ts"), "utf8");
  assert.ok(src.includes('export type RasterFailureReason = "timeout" | "render_error"'));
  assert.ok(src.includes('reason: "timeout"'));
  assert.ok(src.includes('reason: "render_error"'));
  assert.ok(src.includes("failureReason:"));
  assert.ok(src.includes("retry,"));
});

test("CanvasPane renders interactive Retry button and timeout reason", () => {
  const src = readFileSync(path.join(DESKTOP_ROOT, "src/canvas/CanvasPane.tsx"), "utf8");
  assert.ok(src.includes('data-testid="page-render-retry"'));
  assert.ok(src.includes("pageRaster.retry"));
  assert.ok(src.includes('pageRaster.failureReason === "timeout"'));
});

test("FailedCanvas uses errorCodeMessage before shell_doc_failed fallback and renders Retry", () => {
  const src = readFileSync(path.join(DESKTOP_ROOT, "src/shell/Shell.tsx"), "utf8");
  assert.ok(src.includes('data-testid="doc-failed-message"'));
  assert.ok(src.includes('testId="doc-failed-retry"'));
  assert.ok(src.includes("openDocumentPath(tab.path, { name: tab.name, replaceTabId: tab.id })"));
  assert.ok(src.includes("hasKnownMessage ? known : S.t(\"shell_doc_failed\", lang)"));
});

test("StartTab renders Check again capability re-poll button", () => {
  const src = readFileSync(path.join(DESKTOP_ROOT, "src/shell/StartTab.tsx"), "utf8");
  assert.ok(src.includes('data-testid="start-engine-recheck"'));
  assert.ok(src.includes("recheckEngineCapabilities"));
  assert.ok(src.includes("rigorloom doctor"));
});

test("FilesPane parentWorkspacePath computes parent relative paths", () => {
  const src = readFileSync(path.join(DESKTOP_ROOT, "src/shell/FilesPane.tsx"), "utf8");
  assert.equal(/disabled=\{e\.kind === "dir"\}/.test(src), false, "directory rows must be clickable");
  assert.ok(src.includes('data-testid="files-refresh"'));
  assert.ok(src.includes('data-testid="files-parent"'));
  assert.ok(src.includes('data-testid="files-breadcrumb"'));
  assert.ok(src.includes("useShell((s) => s.docFolder)"));

  const fnMatch = src.match(/export function parentWorkspacePath[\s\S]*?\n\}/);
  assert.ok(fnMatch, "parentWorkspacePath helper must be exported");
  const parentWorkspacePath = new Function(
    `${fnMatch[0].replace("export function", "function").replace(": string", "").replace("): string", ")")}\nreturn parentWorkspacePath;`,
  )();
  assert.equal(parentWorkspacePath("Reports/Q4"), "Reports");
  assert.equal(parentWorkspacePath("Reports/Q4/"), "Reports");
  assert.equal(parentWorkspacePath("Reports"), "");
  assert.equal(parentWorkspacePath(""), "");
});

test("rpc.ts invokes Tauri workspace_list and workspace_resolve when isTauri() is true", async () => {
  const calls = [];
  const rpcMod = loadTsModule("src/shell/rpc.ts", {
    "../runtime": {
      isTauri: () => true,
      tokenHeaders: () => ({}),
    },
    "@tauri-apps/api/core": {
      invoke: async (cmd, args) => {
        calls.push({ cmd, args });
        if (cmd === "workspace_list") {
          return {
            ok: true,
            rootName: "Documents",
            path: args.path ?? "",
            entries: [
              { name: "Drafts", relPath: "Drafts", kind: "dir" },
              { name: "budget.hwpx", relPath: "budget.hwpx", kind: "file" },
            ],
          };
        }
        if (cmd === "workspace_resolve") {
          return { ok: true, path: `/Users/demo/Documents/${args.path}` };
        }
        throw new Error(`unexpected command: ${cmd}`);
      },
    },
  });

  const listing = await rpcMod.listWorkspace("Reports");
  assert.deepEqual(listing, {
    root: "Documents",
    path: "Reports",
    entries: [
      { name: "Drafts", path: "Drafts", kind: "dir" },
      { name: "budget.hwpx", path: "budget.hwpx", kind: "file" },
    ],
  });

  const resolved = await rpcMod.resolveWorkspaceFile("Reports/budget.hwpx");
  assert.equal(resolved, "/Users/demo/Documents/Reports/budget.hwpx");
  assert.deepEqual(calls, [
    { cmd: "workspace_list", args: { path: "Reports" } },
    { cmd: "workspace_resolve", args: { path: "Reports/budget.hwpx" } },
  ]);
});

test("restoreTabs hydrates persisted docFolder from preferences", async () => {
  const store = loadTsModule("src/store.ts", { react: React });
  const shellState = loadTsModule("src/shell/shellState.ts", {
    react: React,
    "../store.ts": store,
  });
  const tabsMod = loadTsModule("src/shell/tabs.ts", {
    "../actions": {
      loadCorpusFiles: async () => {},
      openPath: async () => null,
      openUploadedFile: async () => null,
      rememberRecent: () => {},
      selectSession: async () => {},
    },
    "../runtime": {
      loadPrefs: async () => ({ docFolder: "/Users/demo/Documents", shellTabs: [] }),
      savePrefs: async () => ({}),
    },
    "../store": store,
    "../workspace/openHelpers": {
      findSessionByPath: () => null,
      pathBasename: (p) => p.split("/").pop() ?? p,
    },
    "./names": { plainName: (s) => s },
    "./shellState": shellState,
  });

  shellState.setShell({ docFolder: null });
  await tabsMod.restoreTabs();
  assert.equal(shellState.getShell().docFolder, "/Users/demo/Documents");
});
