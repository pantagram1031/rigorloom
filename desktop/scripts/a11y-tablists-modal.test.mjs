import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import vm from "node:vm";
import test from "node:test";
import { fileURLToPath } from "node:url";

const { isImeComposing, principleAttributes } = await import("../src/ui/attributes.ts");
const { S } = await import("../src/i18n/v2/shell.ts");

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC_DIR = path.resolve(HERE, "../src");

async function loadTsx(file, imports = {}) {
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
  const requireImport = (id) => imports[id] ?? nodeRequire(id);
  vm.runInThisContext(`(function(exports, require, module) {
${outputText}
})`)(mod.exports, requireImport, mod);
  return mod.exports;
}

function makeFakeEl({
  id = "",
  tag = "BUTTON",
  disabled = false,
  hidden = false,
  isConnected = true,
  attrs = {},
  children = [],
} = {}) {
  let focused = false;
  const attrMap = new Map(Object.entries(attrs));
  if (disabled) attrMap.set("disabled", "");
  if (hidden) attrMap.set("hidden", "");
  const el = {
    id,
    tagName: tag,
    disabled,
    isConnected,
    children,
    get focused() {
      return focused;
    },
    focus() {
      focused = true;
      if (el._ownerDoc) el._ownerDoc.activeElement = el;
    },
    hasAttribute(name) {
      return attrMap.has(name);
    },
    getAttribute(name) {
      return attrMap.get(name) ?? null;
    },
    setAttribute(name, val) {
      attrMap.set(name, String(val));
    },
    closest(sel) {
      if (sel.includes("[hidden]") && attrMap.has("hidden")) return el;
      if (sel.includes("[inert]") && attrMap.has("inert")) return el;
      return null;
    },
    contains(other) {
      return other === el || children.includes(other);
    },
    querySelectorAll() {
      return children;
    },
  };
  return el;
}

test("Tabs primitive supports orientation, idPrefix, panelId, and data-testid attributes", async () => {
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const tagMod = await loadTsx("ui/Tag.tsx", { "./attributes": { principleAttributes } });
  const { Tabs, tabElementId, tabPanelId } = await loadTsx("ui/Tabs.tsx", {
    "./Tag": tagMod,
    "./attributes": { isImeComposing, principleAttributes },
  });

  assert.equal(tabElementId("sh-settings", "settings:agent"), "sh-settings-tab-settings-agent");
  assert.equal(tabPanelId("sh-settings", "settings:agent"), "sh-settings-panel-settings-agent");
  assert.equal(tabPanelId("sh-settings", "general", "sh-settings-panel"), "sh-settings-panel");

  const html = renderToStaticMarkup(
    createElement(Tabs, {
      ariaLabel: "Settings sections",
      orientation: "vertical",
      idPrefix: "sh-settings",
      panelId: "sh-settings-panel",
      testId: "settings-tablist",
      value: "general",
      onChange: () => {},
      items: [
        { id: "general", label: "General", testId: "tab-general" },
        { id: "folders", label: "Folders", testId: "tab-folders" },
      ],
    }),
  );

  assert.match(html, /role="tablist"/);
  assert.match(html, /aria-label="Settings sections"/);
  assert.match(html, /aria-orientation="vertical"/);
  assert.match(html, /data-testid="settings-tablist"/);
  assert.match(html, /id="sh-settings-tab-general"[^>]*aria-selected="true"[^>]*aria-controls="sh-settings-panel"[^>]*tabindex="0"/);
  assert.match(html, /data-testid="tab-general"/);
  assert.match(html, /id="sh-settings-tab-folders"[^>]*aria-selected="false"[^>]*aria-controls="sh-settings-panel"[^>]*tabindex="-1"/);
  assert.match(html, /data-testid="tab-folders"/);
});

test("trapTabKeyDown wraps Tab and Shift+Tab, respects IME, and skips disabled/hidden items", async () => {
  const { getFocusableElements, trapTabKeyDown } = await loadTsx("ui/focusTrap.ts", {
    "./attributes": { isImeComposing },
  });

  const doc = { activeElement: null };
  const first = makeFakeEl({ id: "first" });
  const disabledBtn = makeFakeEl({ id: "disabled", disabled: true });
  const hiddenBtn = makeFakeEl({ id: "hidden", hidden: true });
  const last = makeFakeEl({ id: "last" });
  const container = makeFakeEl({
    id: "dialog",
    tag: "DIV",
    children: [first, disabledBtn, hiddenBtn, last],
  });
  for (const el of [first, disabledBtn, hiddenBtn, last, container]) el._ownerDoc = doc;

  assert.deepEqual(
    getFocusableElements(container).map((el) => el.id),
    ["first", "last"],
  );

  const mkEvent = (opts = {}) => {
    let prevented = false;
    return {
      key: opts.key ?? "Tab",
      shiftKey: Boolean(opts.shiftKey),
      isComposing: Boolean(opts.isComposing),
      keyCode: opts.keyCode ?? 0,
      preventDefault() {
        prevented = true;
      },
      get prevented() {
        return prevented;
      },
    };
  };

  // Tab on last wraps to first
  doc.activeElement = last;
  const e1 = mkEvent();
  assert.equal(trapTabKeyDown(e1, container, doc), true);
  assert.equal(e1.prevented, true);
  assert.equal(doc.activeElement, first);

  // Shift+Tab on first wraps to last
  doc.activeElement = first;
  const e2 = mkEvent({ shiftKey: true });
  assert.equal(trapTabKeyDown(e2, container, doc), true);
  assert.equal(e2.prevented, true);
  assert.equal(doc.activeElement, last);

  // IME composing is ignored
  doc.activeElement = last;
  const e3 = mkEvent({ isComposing: true });
  assert.equal(trapTabKeyDown(e3, container, doc), false);
  assert.equal(e3.prevented, false);

  // Focus outside container is pulled back in
  const outside = makeFakeEl({ id: "outside" });
  doc.activeElement = outside;
  const e4 = mkEvent();
  assert.equal(trapTabKeyDown(e4, container, doc), true);
  assert.equal(doc.activeElement, first);
});

test("restoreFocusWithFallback restores trigger when connected and falls back to active tab or main.sh-center", async () => {
  const { restoreFocusWithFallback } = await loadTsx("ui/focusTrap.ts", {
    "./attributes": { isImeComposing },
  });

  const trigger = makeFakeEl({ id: "trigger", isConnected: true });
  const activeTab = makeFakeEl({ id: "active-tab", isConnected: true });
  const mainCenter = makeFakeEl({ id: "main-center", tag: "MAIN", isConnected: true });

  const makeDoc = (map) => {
    const d = {
      activeElement: null,
      querySelector(sel) {
        return map[sel] ?? null;
      },
    };
    for (const el of [trigger, activeTab, mainCenter]) el._ownerDoc = d;
    return d;
  };

  // Connected trigger wins
  const d1 = makeDoc({ '[role="tab"][aria-selected="true"]': activeTab, "main.sh-center": mainCenter });
  assert.equal(restoreFocusWithFallback(trigger, d1), trigger);
  assert.equal(d1.activeElement, trigger);

  // Detached trigger falls back to active tab
  const detached = makeFakeEl({ id: "detached", isConnected: false });
  const d2 = makeDoc({ '[role="tab"][aria-selected="true"]': activeTab, "main.sh-center": mainCenter });
  assert.equal(restoreFocusWithFallback(detached, d2), activeTab);
  assert.equal(d2.activeElement, activeTab);

  // Detached trigger + no active tab falls back to main.sh-center
  const d3 = makeDoc({ "main.sh-center": mainCenter });
  assert.equal(restoreFocusWithFallback(detached, d3), mainCenter);
  assert.equal(d3.activeElement, mainCenter);
  assert.equal(mainCenter.getAttribute("tabindex"), "-1");
});

test("Sheet uses dialog semantics only for placement='dialog' and keeps docked placements non-modal", async () => {
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const wp1bMod = await import("../src/i18n/v2/wp1b.ts");
  const keymapMod = await import("../src/shell/keymap.ts");
  const buttonMod = await loadTsx("ui/Button.tsx", { "./attributes": { principleAttributes } });
  const focusTrapMod = await loadTsx("ui/focusTrap.ts", { "./attributes": { isImeComposing } });
  const { Sheet } = await loadTsx("ui/Sheet.tsx", {
    "../i18n/v2/wp1b": wp1bMod,
    "../shell/keymap": keymapMod,
    "./attributes": { isImeComposing, principleAttributes },
    "./Button": buttonMod,
    "./focusTrap": focusTrapMod,
    "./icons": { Icon: () => null },
  });

  const dialogHtml = renderToStaticMarkup(
    createElement(Sheet, { open: true, placement: "dialog", title: "Modal title", onClose: () => {} }, "Body"),
  );
  assert.match(dialogHtml, /role="dialog"/);
  assert.match(dialogHtml, /aria-modal="true"/);
  assert.match(dialogHtml, /tabindex="-1"/);

  const rightHtml = renderToStaticMarkup(
    createElement(Sheet, { open: true, placement: "right", title: "Docked title", onClose: () => {} }, "Body"),
  );
  assert.match(rightHtml, /role="region"/);
  assert.doesNotMatch(rightHtml, /aria-modal/);
});

test("Palette combobox has programmatic aria-label and shell.css shows unclipped inset focus ring", async () => {
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");
  const focusTrapMod = await loadTsx("ui/focusTrap.ts", { "./attributes": { isImeComposing } });
  const testidsMod = await import("../src/shell/testids.ts");

  const { Palette } = await loadTsx("shell/Palette.tsx", {
    "../i18n/v2/shell": { S },
    "../store": {
      getState: () => ({ language: "ko", sessions: [] }),
      useWorkspace: (sel) => sel({ language: "ko", corpusFiles: [], sessions: [] }),
    },
    "../ui/focusTrap": focusTrapMod,
    "../workspace/openHelpers": { corpusFormDisplayInfo: () => ({ title: "", filename: "", sourceLabel: "" }) },
    "./bindings": { closePalette: () => {} },
    "./commands": {
      commandTitle: () => "",
      matchScore: () => 0,
      runCommand: () => {},
      useCommandsVersion: () => 0,
      visibleCommands: () => [],
    },
    "./docInfo": { docTitle: () => "" },
    "./keymap": { bindKey: () => () => {} },
    "./open": { openSample: async () => {} },
    "./parts": { ChordHint: () => null, KeyHint: () => null },
    "./shellState": {
      getShell: () => ({ paletteOpen: true, tabs: [], paletteQuery: "" }),
      setShell: () => {},
      useShell: (sel) => sel({ paletteOpen: true, tabs: [], paletteQuery: "" }),
    },
    "./tabs": { activateTab: () => {} },
    "./testids": testidsMod,
  });

  const html = renderToStaticMarkup(createElement(Palette));
  assert.match(html, /role="combobox"/);
  assert.match(html, new RegExp(`aria-label="${S.t("shell_palette_label", "ko")}"`));

  const css = fs.readFileSync(path.join(SRC_DIR, "shell/shell.css"), "utf8");
  const inputRule = css.match(/\.sh-palette-input\s*\{([^}]+)\}/)?.[1] ?? "";
  assert.ok(inputRule, "Expected .sh-palette-input rule in shell.css");
  assert.doesNotMatch(inputRule, /outline:\s*none/, ".sh-palette-input must not suppress focus outline");
  const inputFocusRule = css.match(/\.sh-palette-input:focus-visible\s*\{([^}]+)\}/)?.[1] ?? "";
  assert.match(inputFocusRule, /outline:\s*var\(--focus-width,\s*2px\)\s+solid\s+var\(--focus\)/);
  assert.match(inputFocusRule, /outline-offset:\s*-2px/);
  assert.match(css, /\.sh-tab:focus-within\s+\.sh-tab-close/);
});

test("Shell, NarrowShell, RightPanel, DocumentStrip, and SettingsDialog adopt shared primitives with no nested tab buttons", () => {
  const shellSrc = fs.readFileSync(path.join(SRC_DIR, "shell/Shell.tsx"), "utf8");
  const narrowSrc = fs.readFileSync(path.join(SRC_DIR, "shell/NarrowShell.tsx"), "utf8");
  const rightPanelSrc = fs.readFileSync(path.join(SRC_DIR, "panel/RightPanel.tsx"), "utf8");
  const stripSrc = fs.readFileSync(path.join(SRC_DIR, "canvas/DocumentStrip.tsx"), "utf8");
  const canvasSrc = fs.readFileSync(path.join(SRC_DIR, "canvas/CanvasPane.tsx"), "utf8");
  const settingsSrc = fs.readFileSync(path.join(SRC_DIR, "shell/SettingsDialog.tsx"), "utf8");
  const paletteSrc = fs.readFileSync(path.join(SRC_DIR, "shell/Palette.tsx"), "utf8");

  for (const [name, src] of [
    ["Shell.tsx", shellSrc],
    ["NarrowShell.tsx", narrowSrc],
    ["RightPanel.tsx", rightPanelSrc],
    ["DocumentStrip.tsx", stripSrc],
    ["SettingsDialog.tsx", settingsSrc],
  ]) {
    assert.match(src, /useRovingTablist/, `${name} must use useRovingTablist`);
    assert.match(src, /getTablistProps/, `${name} must wire getTablistProps`);
    assert.match(src, /getTabProps/, `${name} must wire getTabProps`);
  }

  // TabItem renders wrapper with sibling role="tab" button and sibling .sh-tab-close button
  assert.match(shellSrc, /className="sh-tab-btn"[\s\S]*?data-kind=\{tab\.kind\}[\s\S]*?data-tab-id=\{tab\.id\}[\s\S]*?\{\.\.\.tabProps\}/);
  assert.match(shellSrc, /tabIndex=\{active \|\| focused \? 0 : -1\}/);
  assert.match(shellSrc, /id="sh-doc-tabpanel"/);
  assert.match(canvasSrc, /id="canvas-view-panel"/);

  // SettingsDialog removed its local Tab trap and uses useModalFocusTrap + vertical orientation
  // while still focusing the active nav tab when section changes on an already-open dialog.
  assert.match(settingsSrc, /useModalFocusTrap/);
  assert.match(settingsSrc, /orientation:\s*"vertical"/);
  assert.match(settingsSrc, /\[section\]/);
  assert.doesNotMatch(settingsSrc, /if \(e\.key !== "Tab"\) return;/);

  // Palette uses useModalFocusTrap
  assert.match(paletteSrc, /useModalFocusTrap/);
});
