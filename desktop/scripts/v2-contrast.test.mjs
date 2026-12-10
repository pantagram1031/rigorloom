// WCAG 2.2 SC 1.4.11 (Non-text Contrast >= 3:1) and SC 1.4.3 (Text Contrast >= 4.5:1)
// regression suite for Rigorloom Desktop v2 across light, dark, and auto-dark themes.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC_DIR = path.resolve(HERE, "../src");

function readCss(relPath) {
  return fs.readFileSync(path.join(SRC_DIR, relPath), "utf8");
}

function stripComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

/**
 * Iterate top-level and single-level @media CSS rules as { media, selector, body }.
 */
function iterRules(css) {
  const cleaned = stripComments(css);
  const rules = [];
  let i = 0;
  const n = cleaned.length;

  function parseBlock(endIdx, media = null) {
    while (i < endIdx) {
      while (i < endIdx && /\s/.test(cleaned[i])) i += 1;
      if (i >= endIdx) break;
      const brace = cleaned.indexOf("{", i);
      if (brace === -1 || brace >= endIdx) break;
      const header = cleaned.slice(i, brace).trim();
      let depth = 1;
      let j = brace + 1;
      while (j < endIdx && depth > 0) {
        if (cleaned[j] === "{") depth += 1;
        else if (cleaned[j] === "}") depth -= 1;
        j += 1;
      }
      const blockEnd = j - 1;
      if (header.startsWith("@media")) {
        const innerMedia = header.slice("@media".length).trim();
        i = brace + 1;
        parseBlock(blockEnd, innerMedia);
        i = j;
      } else if (header.startsWith("@")) {
        i = j;
      } else {
        rules.push({ media, selector: header.replace(/\s+/g, " "), body: cleaned.slice(brace + 1, blockEnd) });
        i = j;
      }
    }
  }

  parseBlock(n, null);
  return rules;
}

function extractCustomProps(body) {
  const props = {};
  const re = /(--[a-zA-Z0-9_-]+)\s*:\s*([^;]+);/g;
  let m;
  while ((m = re.exec(body)) !== null) {
    props[m[1]] = m[2].trim();
  }
  return props;
}

function parseV2TokenMaps() {
  const baseTokensCss = readCss("tokens.css");
  const v2TokensCss = readCss("v2-tokens.css");

  const baseRoot = {};
  const baseLight = {};
  const baseDark = {};
  const baseAutoDark = {};

  for (const { media, selector, body } of iterRules(baseTokensCss)) {
    const decls = extractCustomProps(body);
    if (Object.keys(decls).length === 0) continue;
    if (media === null) {
      if (selector === ":root") Object.assign(baseRoot, decls);
      else if (selector === ':root, :root[data-theme="light"]' || selector === ':root[data-theme="light"]') {
        Object.assign(baseLight, decls);
      } else if (selector === ':root[data-theme="dark"]') {
        Object.assign(baseDark, decls);
      }
    } else if (media.includes("prefers-color-scheme: dark") && selector === ':root:not([data-theme="light"])') {
      Object.assign(baseAutoDark, decls);
    }
  }

  const v2Light = {};
  const v2Dark = {};
  const v2AutoDark = {};

  for (const { media, selector, body } of iterRules(v2TokensCss)) {
    const decls = extractCustomProps(body);
    if (Object.keys(decls).length === 0) continue;
    if (media === null) {
      if (selector === ':root[data-ui="v2"]') Object.assign(v2Light, decls);
      else if (selector === ':root[data-ui="v2"][data-theme="dark"]') Object.assign(v2Dark, decls);
    } else if (media.includes("prefers-color-scheme: dark") && selector === ':root[data-ui="v2"]:not([data-theme])') {
      Object.assign(v2AutoDark, decls);
    }
  }

  return {
    light: { ...baseRoot, ...baseLight, ...v2Light },
    dark: { ...baseRoot, ...baseLight, ...baseDark, ...v2Light, ...v2Dark },
    autoDark: { ...baseRoot, ...baseLight, ...baseAutoDark, ...v2Light, ...v2AutoDark },
    v2LightOnly: v2Light,
    v2DarkOnly: v2Dark,
    v2AutoDarkOnly: v2AutoDark,
  };
}

function resolveVar(name, tokenMap, seen = []) {
  assert.ok(!seen.includes(name), `CSS custom property cycle: ${[...seen, name].join(" -> ")}`);
  assert.ok(name in tokenMap, `Missing CSS custom property: ${name}`);
  return resolveValue(tokenMap[name], tokenMap, [...seen, name]);
}

function resolveValue(raw, tokenMap, seen = []) {
  let out = raw;
  let guard = 0;
  while (out.includes("var(")) {
    guard += 1;
    assert.ok(guard < 32, `Excessive var() nesting in: ${raw}`);
    out = out.replace(/var\(\s*(--[a-zA-Z0-9_-]+)\s*(?:,\s*([^)]+))?\)/g, (_, ref, fallback) => {
      if (ref in tokenMap) return resolveVar(ref, tokenMap, seen);
      if (fallback !== undefined) return resolveValue(fallback.trim(), tokenMap, seen);
      assert.fail(`Unresolved CSS custom property: ${ref}`);
    });
  }
  return out.trim();
}

function parseColor(value) {
  const v = value.trim();
  if (v.toLowerCase() === "transparent") return { r: 0, g: 0, b: 0, a: 0 };

  if (v.startsWith("#")) {
    const h = v.slice(1);
    if (h.length === 3) {
      return {
        r: parseInt(h[0] + h[0], 16),
        g: parseInt(h[1] + h[1], 16),
        b: parseInt(h[2] + h[2], 16),
        a: 1,
      };
    }
    if (h.length === 6) {
      return {
        r: parseInt(h.slice(0, 2), 16),
        g: parseInt(h.slice(2, 4), 16),
        b: parseInt(h.slice(4, 6), 16),
        a: 1,
      };
    }
  }

  // rgb(r g b / a%) or rgb(r, g, b) or rgba(r, g, b, a)
  const rgbMatch = v.match(
    /^rgba?\(\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*(?:[,/]\s*([\d.]+%?))?\s*\)$/i,
  );
  if (rgbMatch) {
    let a = 1;
    if (rgbMatch[4] !== undefined) {
      a = rgbMatch[4].endsWith("%") ? parseFloat(rgbMatch[4]) / 100 : parseFloat(rgbMatch[4]);
    }
    return {
      r: parseFloat(rgbMatch[1]),
      g: parseFloat(rgbMatch[2]),
      b: parseFloat(rgbMatch[3]),
      a,
    };
  }

  // color-mix(in srgb, <color> <pct>%, transparent)
  const mixTransparent = v.match(/^color-mix\(\s*in\s+srgb\s*,\s*(.+?)\s+([\d.]+)%\s*,\s*transparent\s*\)$/i);
  if (mixTransparent) {
    const base = parseColor(mixTransparent[1]);
    const pct = parseFloat(mixTransparent[2]) / 100;
    return { r: base.r, g: base.g, b: base.b, a: base.a * pct };
  }

  assert.fail(`Unsupported color syntax: ${value}`);
}

function compositeOver(fg, bg) {
  const a = fg.a;
  return {
    r: fg.r * a + bg.r * (1 - a),
    g: fg.g * a + bg.g * (1 - a),
    b: fg.b * a + bg.b * (1 - a),
    a: 1,
  };
}

function relativeLuminance({ r, g, b }) {
  const channel = (c) => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrastRatio(fgColor, bgColor) {
  const opaqueBg = bgColor.a < 1 ? compositeOver(bgColor, { r: 255, g: 255, b: 255, a: 1 }) : bgColor;
  const opaqueFg = fgColor.a < 1 ? compositeOver(fgColor, opaqueBg) : fgColor;
  const l1 = relativeLuminance(opaqueFg);
  const l2 = relativeLuminance(opaqueBg);
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

function tokenColor(name, tokenMap) {
  return parseColor(resolveVar(name, tokenMap));
}

function findRuleBody(css, selector) {
  const matches = iterRules(css).filter((r) => r.selector === selector);
  assert.ok(matches.length > 0, `Expected rule for selector ${selector}`);
  return matches.map((r) => r.body).join("\n");
}

test("v2-tokens.css keeps explicit dark and prefers-color-scheme: dark in lockstep and preserves unthemed paper marks", () => {
  const { v2DarkOnly, v2AutoDarkOnly } = parseV2TokenMaps();
  assert.deepEqual(
    v2AutoDarkOnly,
    v2DarkOnly,
    "@media (prefers-color-scheme: dark) :root[data-ui=\"v2\"]:not([data-theme]) must match :root[data-ui=\"v2\"][data-theme=\"dark\"]",
  );
  for (const forbidden of ["--mark-insert", "--mark-fact"]) {
    assert.equal(
      forbidden in v2DarkOnly,
      false,
      `${forbidden} must not be overridden in dark theme because it renders on unthemed white --paper`,
    );
  }
});

test("WCAG 2.2 SC 1.4.11: --line-control meets >= 3.0:1 across all v2 interactive surfaces in light, dark, and auto-dark themes", () => {
  const maps = parseV2TokenMaps();
  const surfaces = ["--chrome", "--panel", "--field", "--raised"];
  for (const theme of ["light", "dark", "autoDark"]) {
    const tmap = maps[theme];
    const fg = tokenColor("--line-control", tmap);
    for (const surf of surfaces) {
      const bg = tokenColor(surf, tmap);
      const ratio = contrastRatio(fg, bg);
      assert.ok(
        ratio >= 3.0,
        `${theme}: --line-control on ${surf} is ${ratio.toFixed(2)}:1 (expected >= 3.0:1)`,
      );
    }
  }
});

test("WCAG 2.2 SC 1.4.11: all scrollmap tick tokens meet >= 3.0:1 on --chrome while paper marks remain dark on #FFFFFF", () => {
  const maps = parseV2TokenMaps();
  const ticks = ["--scrollmap-pending", "--scrollmap-decided", "--attn-line", "--scrollmap-fact"];
  for (const theme of ["light", "dark", "autoDark"]) {
    const tmap = maps[theme];
    const chrome = tokenColor("--chrome", tmap);
    for (const tick of ticks) {
      const fg = tokenColor(tick, tmap);
      const ratio = contrastRatio(fg, chrome);
      assert.ok(
        ratio >= 3.0,
        `${theme}: ${tick} on --chrome is ${ratio.toFixed(2)}:1 (expected >= 3.0:1)`,
      );
    }

    const paper = tokenColor("--paper", tmap);
    assert.deepEqual(paper, { r: 255, g: 255, b: 255, a: 1 });
    for (const mark of ["--mark-insert", "--mark-fact"]) {
      const ratio = contrastRatio(tokenColor(mark, tmap), paper);
      assert.ok(
        ratio >= 4.5,
        `${theme}: paper mark ${mark} on --paper is ${ratio.toFixed(2)}:1 (expected >= 4.5:1)`,
      );
    }
  }
});

test("WCAG 2.2 SC 1.4.3: mirrored seat placeholder and selected command palette subtitle meet >= 4.5:1", () => {
  const maps = parseV2TokenMaps();
  for (const theme of ["light", "dark", "autoDark"]) {
    const tmap = maps[theme];
    const paper = tokenColor("--paper", tmap);
    const veil = tokenColor("--paper-veil", tmap);
    const veiledPaper = compositeOver(veil, paper);
    const placeholder = tokenColor("--paper-placeholder", tmap);

    const placeholderOnPaper = contrastRatio(placeholder, paper);
    assert.ok(
      placeholderOnPaper >= 4.5,
      `${theme}: --paper-placeholder on --paper is ${placeholderOnPaper.toFixed(2)}:1 (expected >= 4.5:1)`,
    );

    const placeholderOnVeiled = contrastRatio(placeholder, veiledPaper);
    assert.ok(
      placeholderOnVeiled >= 4.5,
      `${theme}: --paper-placeholder on veiled --paper is ${placeholderOnVeiled.toFixed(2)}:1 (expected >= 4.5:1)`,
    );

    const raised = tokenColor("--raised", tmap);
    const selectedOverRaised = compositeOver(tokenColor("--selected", tmap), raised);

    for (const textTok of ["--text-2", "--text-3"]) {
      const ratio = contrastRatio(tokenColor(textTok, tmap), selectedOverRaised);
      assert.ok(
        ratio >= 4.5,
        `${theme}: ${textTok} on --selected over --raised is ${ratio.toFixed(2)}:1 (expected >= 4.5:1)`,
      );
    }
  }
});

test("WCAG 2.2 SC 1.4.11: --focus indicator meets >= 3.0:1 on all interactive surfaces", () => {
  const maps = parseV2TokenMaps();
  for (const theme of ["light", "dark", "autoDark"]) {
    const tmap = maps[theme];
    const focus = tokenColor("--focus", tmap);
    for (const surf of ["--chrome", "--panel", "--field", "--raised"]) {
      const ratio = contrastRatio(focus, tokenColor(surf, tmap));
      assert.ok(
        ratio >= 3.0,
        `${theme}: --focus on ${surf} is ${ratio.toFixed(2)}:1 (expected >= 3.0:1)`,
      );
    }
  }
});

test("stylesheets bind interactive controls, scrollmap ticks, mirrored placeholders, and palette subtitles to semantic contrast tokens", () => {
  const tokensCss = readCss("tokens.css");
  const uiCss = readCss("ui/ui.css");
  const shellCss = readCss("shell/shell.css");
  const canvasCss = readCss("canvas/canvas.css");
  const panelCss = readCss("panel/panel.css");
  const panesCss = readCss("panes/panes.css");

  assert.match(tokensCss, /--border-control:\s*1px solid var\(--line-control\);/);
  assert.match(tokensCss, /--paper-placeholder:\s*color-mix\(in srgb,\s*var\(--paper-ink\)\s*62%,\s*transparent\);/);

  const controlChecks = [
    ["ui.css .rl-btn", findRuleBody(uiCss, ".rl-btn")],
    ["shell.css .sh-btn--outline", findRuleBody(shellCss, ".sh-btn--outline")],
    ["shell.css .sh-start-row", findRuleBody(shellCss, ".sh-start-row")],
    ["shell.css .sh-seg", findRuleBody(shellCss, ".sh-seg")],
    ['shell.css .sh-seg-item[aria-checked="true"]', findRuleBody(shellCss, '.sh-seg-item[aria-checked="true"]')],
    ["shell.css .sh-narrow-sheet-grip", findRuleBody(shellCss, ".sh-narrow-sheet-grip")],
    ["canvas.css .rl-strip-export", findRuleBody(canvasCss, ".rl-strip-export")],
    ["canvas.css .rl-narrow-seat-btn", findRuleBody(canvasCss, ".rl-narrow-seat-btn")],
    ["canvas.css .rl-font-action", findRuleBody(canvasCss, ".rl-font-dismiss, .rl-font-action")],
    ["panel.css .rp-btn", findRuleBody(panelCss, ".rp-btn")],
    ["panes.css .rl-pane-btn", findRuleBody(panesCss, ".rl-pane-btn")],
  ];

  for (const [label, body] of controlChecks) {
    assert.match(
      body,
      /var\(--(?:border-control|line-control)\)/,
      `${label} must use --border-control or --line-control`,
    );
    assert.doesNotMatch(
      body,
      /var\(--(?:line|line-strong|border-strong-line)\)/,
      `${label} must not use passive --line or --line-strong`,
    );
  }

  // Scrollmap ticks use chrome-scoped tokens and no sub-1.0 opacity dimming.
  const tickBase = findRuleBody(canvasCss, ".rl-scrollmap-tick");
  const tickDecided = findRuleBody(canvasCss, ".rl-scrollmap-tick--decided");
  const tickAttn = findRuleBody(canvasCss, ".rl-scrollmap-tick--attn");
  const tickFact = findRuleBody(canvasCss, ".rl-scrollmap-tick--fact");

  assert.match(tickBase, /background:\s*var\(--scrollmap-pending/);
  assert.match(tickDecided, /background:\s*var\(--scrollmap-decided/);
  assert.match(tickAttn, /background:\s*var\(--attn-line\)/);
  assert.match(tickFact, /background:\s*var\(--scrollmap-fact/);

  for (const [name, body] of [
    [".rl-scrollmap-tick", tickBase],
    [".rl-scrollmap-tick--decided", tickDecided],
    [".rl-scrollmap-tick--attn", tickAttn],
    [".rl-scrollmap-tick--fact", tickFact],
  ]) {
    assert.doesNotMatch(body, /\bopacity\s*:\s*0?\.\d+/, `${name} must not dim with sub-1.0 opacity`);
  }

  // Mirrored seat placeholder uses --paper-placeholder.
  assert.match(
    findRuleBody(canvasCss, ".rl-seat-input--mirrored::placeholder"),
    /color:\s*var\(--paper-placeholder\)/,
  );

  // Selected palette subtitle promotes to --text-2.
  assert.match(
    findRuleBody(shellCss, ".sh-palette-row[data-cursor] .sh-palette-sub"),
    /color:\s*var\(--text-2\)/,
  );

  // Focus ring rules preserved.
  assert.match(findRuleBody(tokensCss, ":focus-visible"), /outline:\s*var\(--focus-width\)\s+solid\s+var\(--focus\)/);
  assert.match(uiCss, /\.rl-btn:focus-visible[\s\S]*?outline:\s*var\(--focus-width\)\s+solid\s+var\(--focus\)/);
});
