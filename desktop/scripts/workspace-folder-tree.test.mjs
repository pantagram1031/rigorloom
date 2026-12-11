// Workspace folder browser: Tauri/HTTP RPC, Open Folder validation, startup
// docFolder restore, and collapsible folder tree state transitions.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import ts from "typescript";

const sh = await import("../src/shell/shellState.ts");
const store = await import("../src/store.ts");
const tree = await import("../src/shell/workspaceTree.ts");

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

test("rpc.ts dispatches setDocFolder, listWorkspace, and resolveWorkspaceFile to Tauri invoke", async () => {
  const calls = [];
  const rpc = loadTs("../src/shell/rpc.ts", {
    "@tauri-apps/api/core": {
      invoke: async (cmd, args) => {
        calls.push({ cmd, args });
        if (cmd === "workspace_set_doc_folder") {
          if (args.path === "/") {
            throw { code: "invalid_doc_folder", message: "a filesystem or drive root cannot be the document folder" };
          }
          return { ok: true, docFolder: "/home/user/Docs" };
        }
        if (cmd === "workspace_list") {
          return {
            ok: true,
            rootName: "Docs",
            path: args.path ?? "",
            entries: [
              { name: "forms", relPath: "forms", kind: "dir" },
              { name: "plan.hwpx", relPath: "plan.hwpx", kind: "file" },
            ],
          };
        }
        if (cmd === "workspace_resolve") {
          return { ok: true, path: "/home/user/Docs/forms/a.hwpx" };
        }
        throw new Error(`unexpected cmd ${cmd}`);
      },
    },
    "../runtime": {
      isTauri: () => true,
      tokenHeaders: (extra = {}) => extra,
    },
  });

  const refused = await rpc.setDocFolder("/");
  assert.equal(refused.ok, false);
  assert.equal(refused.error.code, "invalid_doc_folder");
  assert.match(refused.error.message, /root/);

  const accepted = await rpc.setDocFolder("/home/user/Docs");
  assert.deepEqual(accepted, { ok: true, docFolder: "/home/user/Docs" });

  const listed = await rpc.listWorkspace("forms");
  assert.deepEqual(listed, {
    root: "Docs",
    path: "forms",
    entries: [
      { name: "forms", path: "forms", kind: "dir" },
      { name: "plan.hwpx", path: "plan.hwpx", kind: "file" },
    ],
    truncated: undefined,
  });

  const resolved = await rpc.resolveWorkspaceFile("forms/a.hwpx");
  assert.equal(resolved, "/home/user/Docs/forms/a.hwpx");

  assert.deepEqual(
    calls.map((c) => c.cmd),
    ["workspace_set_doc_folder", "workspace_set_doc_folder", "workspace_list", "workspace_resolve"],
  );
});

test("rpc.ts setDocFolder uses POST /api/doc-folder in browser mode", async () => {
  const prevFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url, init) => {
    requests.push({ url, init });
    return {
      ok: true,
      json: async () => ({ ok: true, docFolder: "/srv/docs" }),
    };
  };
  try {
    const rpc = loadTs("../src/shell/rpc.ts", {
      "@tauri-apps/api/core": {
        invoke: async () => {
          throw new Error("should not invoke in browser");
        },
      },
      "../runtime": {
        isTauri: () => false,
        tokenHeaders: (extra = {}) => ({ "X-Rigorloom-Token": "tok", ...extra }),
      },
    });
    const res = await rpc.setDocFolder("/srv/docs");
    assert.deepEqual(res, { ok: true, docFolder: "/srv/docs" });
    assert.equal(requests.length, 1);
    assert.equal(requests[0].url, "/api/doc-folder");
    assert.equal(requests[0].init.method, "POST");
  } finally {
    globalThis.fetch = prevFetch;
  }
});

test("open.ts pickFolder refuses invalid folder with toast and reveals Files pane on valid folder", async () => {
  sh._resetShellForTest();
  sh.setShell({ docFolder: null, leftOpen: false });

  let dialogChoice = "/";
  const toasts = [];
  const shownPanes = [];

  const openMod = loadTs("../src/shell/open.ts", {
    "@tauri-apps/plugin-dialog": {
      open: async () => dialogChoice,
    },
    "../runtime": {
      isTauri: () => true,
      savePrefs: async () => {
        throw new Error("should not call raw savePrefs for docFolder");
      },
    },
    "../store": {
      getState: () => ({ language: "en" }),
      showToast: (msg) => toasts.push(msg),
    },
    "../workspace/openHelpers": {
      corpusFormDisplayInfo: () => ({ title: "" }),
    },
    "../i18n/v2/shell": { S: { t: (k) => k } },
    "./rpc": {
      setDocFolder: async (p) =>
        p === "/"
          ? { ok: false, error: { code: "invalid_doc_folder", message: "root refused" } }
          : { ok: true, docFolder: "/home/alice/Docs" },
    },
    "./shellState": sh,
    "./tabs": {
      openDocumentPath: async () => null,
      openDocumentUpload: async () => null,
    },
    "./bindings": {
      showLeftPane: (pane, opts) => shownPanes.push({ pane, opts }),
    },
  });

  // 1) Refused folder: toast shown, docFolder stays null, left pane not opened.
  await openMod.pickFolder();
  assert.equal(sh.getShell().docFolder, null);
  assert.equal(sh.getShell().leftOpen, false);
  assert.deepEqual(toasts, ["root refused"]);
  assert.deepEqual(shownPanes, []);

  // 2) Valid folder: docFolder updated, left pane opened with toggle: false.
  dialogChoice = "/home/alice/Docs";
  await openMod.pickFolder();
  assert.equal(sh.getShell().docFolder, "/home/alice/Docs");
  assert.equal(sh.getShell().leftOpen, true);
  assert.deepEqual(shownPanes, [{ pane: "files", opts: { toggle: false } }]);
});

test("tabs.ts restoreTabs restores saved docFolder on startup", async () => {
  sh._resetShellForTest();
  sh.setShell({ docFolder: null });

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
      loadPrefs: async () => ({ docFolder: "/home/alice/ProjectDocs" }),
    },
    "../store": store,
    "../workspace/openHelpers": {
      findSessionByPath: () => null,
      pathBasename: (p) => p,
    },
    "./names": names,
    "./shellState": sh,
  });

  await tabsMod.restoreTabs();
  assert.equal(sh.getShell().docFolder, "/home/alice/ProjectDocs");
});

test("workspaceTree handles lazy expansion, collapse, caching, filtering, and MAX_TREE_DEPTH", () => {
  const openable = (name) => /\.(hwpx|hwp|docx|md)$/i.test(name);
  const filtered = tree.filterTreeEntries(
    [
      { name: "forms", path: "forms", kind: "dir" },
      { name: "notes.txt", path: "notes.txt", kind: "file" },
      { name: "report.hwpx", path: "report.hwpx", kind: "file" },
      { name: "README.MD", path: "README.MD", kind: "file" },
    ],
    openable,
  );
  assert.deepEqual(
    filtered.map((e) => e.name),
    ["forms", "report.hwpx", "README.MD"],
  );

  // First click expands and requests lazy load.
  let state = tree.createEmptyTreeState();
  const r1 = tree.toggleTreeDir(state, "forms", 0);
  assert.equal(r1.shouldLoad, true);
  assert.equal(r1.next.expanded.has("forms"), true);
  assert.equal(r1.next.loadingDirs.has("forms"), true);

  // Finishing load caches children and clears loading flag.
  state = tree.finishTreeDirLoad(r1.next, "forms", [
    { name: "2026", path: "forms/2026", kind: "dir" },
    { name: "draft.hwpx", path: "forms/draft.hwpx", kind: "file" },
  ]);
  assert.equal(state.loadingDirs.has("forms"), false);
  assert.equal(state.childrenByPath["forms"].length, 2);

  // Collapsing does not reload.
  const r2 = tree.toggleTreeDir(state, "forms", 0);
  assert.equal(r2.shouldLoad, false);
  assert.equal(r2.next.expanded.has("forms"), false);

  // Re-expanding cached directory does not trigger a duplicate fetch.
  const r3 = tree.toggleTreeDir(r2.next, "forms", 0);
  assert.equal(r3.shouldLoad, false);
  assert.equal(r3.next.expanded.has("forms"), true);

  // Depth at MAX_TREE_DEPTH caps recursion and refuses further lazy loads.
  const rDeep = tree.toggleTreeDir(state, "d12", tree.MAX_TREE_DEPTH);
  assert.equal(rDeep.shouldLoad, false);
});
