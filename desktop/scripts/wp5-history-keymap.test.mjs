// WP5 History pane helpers, keymap coverage, keymapChord guard, and canvas page/redo actions.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const DESKTOP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

const keysMod = await import("../src/shell/keys.ts");
const keymapMod = await import("../src/shell/keymap.ts");
const historyState = await import("../src/history/state.ts");
const { H } = await import("../src/i18n/v2/history.ts");
const { VOCABULARY } = await import("../src/i18n/vocabulary.ts");

const { SHELL_BINDINGS, RESERVED_CHORDS, keymapChord, bindKey } = keymapMod;
const { _resetForTest, conflicts, getBinding } = keysMod;

/**
 * Collect every shortcut id bound via `bindKey(...)` across the active shell,
 * canvas, panel, history, and palette modules.
 */
function collectBoundIdsFromSource() {
  const files = [
    "src/shell/bindings.ts",
    "src/shell/Palette.tsx",
    "src/canvas/register.ts",
    "src/panel/register.ts",
    "src/history/register.ts",
  ];
  const bound = new Set();
  for (const rel of files) {
    const src = readFileSync(path.join(DESKTOP_ROOT, rel), "utf8");
    // Direct bindKey("id", ...) or bind("id", ...) helper in canvas/register.ts
    for (const match of src.matchAll(/\b(?:bindKey|bind)\(\s*"([^"]+)"/g)) {
      bound.add(match[1]);
    }
    // Loop-generated shell.tab1..9 in shell/bindings.ts
    if (src.includes("`shell.tab${n}`")) {
      for (let n = 1; n <= 9; n += 1) bound.add(`shell.tab${n}`);
    }
    // PANES loop in shell/bindings.ts
    for (const match of src.matchAll(/\["[a-z]+",\s*"(shell\.pane\.[a-z]+)"\]/g)) {
      bound.add(match[1]);
    }
  }
  return bound;
}

test("every non-displayOnly entry in SHELL_BINDINGS has a registered runtime handler", () => {
  const boundIds = collectBoundIdsFromSource();
  const missing = [];
  for (const entry of SHELL_BINDINGS) {
    if (entry.displayOnly) continue;
    if (!boundIds.has(entry.id)) {
      missing.push(entry.id);
    }
  }
  assert.deepEqual(
    missing,
    [],
    `Unbound SHELL_BINDINGS entries: ${missing.join(", ")}`,
  );
});

test("unimplemented shortcuts live in RESERVED_CHORDS, not SHELL_BINDINGS", () => {
  const ids = new Set(SHELL_BINDINGS.map((b) => b.id));
  assert.equal(ids.has("history.exportPdf"), false);
  assert.equal(ids.has("canvas.goto"), false);
  assert.equal(ids.has("canvas.charShape"), false);

  for (const chord of ["Ctrl+P", "Alt+P", "Alt+G", "Alt+L"]) {
    assert.ok(RESERVED_CHORDS.includes(chord), `${chord} should be in RESERVED_CHORDS`);
  }
});

test("keymapChord returns undefined for unbound or unknown ids and returns keycaps when bound or displayOnly", () => {
  _resetForTest();
  // Unknown / removed ids always return undefined.
  assert.equal(keymapChord("history.exportPdf"), undefined);
  assert.equal(keymapChord("canvas.goto"), undefined);
  assert.equal(keymapChord("canvas.charShape"), undefined);
  assert.equal(keymapChord("nonexistent.action"), undefined);

  // Activate the runtime key registry (as the mounted shell does).
  const offShell = bindKey("shell.palette", () => {});

  // Declared non-displayOnly ids return undefined BEFORE bindKey registers a handler.
  assert.equal(getBinding("history.export"), null);
  assert.equal(keymapChord("history.export"), undefined);
  assert.equal(keymapChord("canvas.redo"), undefined);
  assert.equal(keymapChord("change.open"), undefined);

  // Display-only entries still return keycaps for tooltips.
  assert.deepEqual(keymapChord("composer.send"), ["Enter"]);
  assert.deepEqual(keymapChord("sheet.confirm"), ["Enter"]);

  // Once bound at runtime, keymapChord returns the chord's keycaps.
  const off = bindKey("history.export", () => {});
  assert.deepEqual(keymapChord("history.export"), ["Ctrl", "E"]);
  off();
  assert.equal(keymapChord("history.export"), undefined);
  offShell();
});

test("SHELL_BINDINGS has zero chord conflicts after WP5 sync", () => {
  _resetForTest();
  for (const entry of SHELL_BINDINGS) {
    bindKey(entry.id, () => {});
  }
  assert.deepEqual(conflicts(), []);
});

test("history/state: chronological numbering, invertibility, compare pairing, and historical receipt summary", () => {
  const candidates = [
    { runId: "run-2", createdUtc: "2026-12-11T11:05:00Z", opKinds: ["delete_guides"], base: { runId: "run-1", sha256: "aaa" } },
    { runId: "run-1", createdUtc: "2026-12-10T16:40:00Z", opKinds: ["fill_cell"], base: null },
    { runId: "run-3", createdUtc: "2026-12-11T14:22:00Z", opKinds: ["fill_cell", "replace_at_cell"], base: { runId: "run-2", sha256: "bbb" } },
  ];
  const receipts = {
    "run-1": {
      runId: "run-1",
      createdUtc: "2026-12-10T16:40:00Z",
      proposer: "rigorloom-desktop",
      steps: [{ opId: "op1", kind: "fill_cell", subcommand: "fill", exitCode: 0 }],
      approval: { resolvedUtc: "2026-12-10T16:40:05Z", approver: "user" },
      checks: { required: ["guard"], ranAll: true, acceptance: true, reason: null, checks: [{ checker: "guard", state: "ran", ok: true }], note: "" },
    },
    "run-2": {
      runId: "run-2",
      createdUtc: "2026-12-11T11:05:00Z",
      proposer: "agent",
      steps: [{ opId: "op2", kind: "delete_guides", subcommand: "delete_guides", exitCode: 0 }],
      approval: { resolvedUtc: "2026-12-11T11:05:10Z", approver: "user" },
      checks: { required: ["guard"], ranAll: true, acceptance: true, reason: null, checks: [{ checker: "guard", state: "ran", ok: true }], note: "" },
    },
  };

  const revs = historyState.buildChronologicalRevisions(candidates, receipts);
  assert.deepEqual(revs.map((r) => [r.revNum, r.runId]), [
    [1, "run-1"],
    [2, "run-2"],
    [3, "run-3"],
  ]);

  // Invertibility: delete_guides is non-invertible, fill_cell is invertible.
  assert.equal(historyState.isRevisionInvertible(revs[0].candidate, revs[0].receipt), true);
  assert.equal(historyState.isRevisionInvertible(revs[1].candidate, revs[1].receipt), false);
  assert.equal(historyState.nonInvertibleCount(revs[1].candidate, revs[1].receipt), 1);
  assert.equal(historyState.isRevisionInvertible(revs[2].candidate, revs[2].receipt), true);

  // Prior revision & default compare pairing.
  assert.equal(historyState.priorRevisionFor(revs, revs[0]), null);
  assert.equal(historyState.priorRevisionFor(revs, revs[1])?.runId, "run-1");
  assert.deepEqual(historyState.defaultComparePair(revs, "run-1"), {
    baseRunId: historyState.SOURCE_SENTINEL,
    targetRunId: "run-1",
  });
  assert.deepEqual(historyState.defaultComparePair(revs, "run-3"), {
    baseRunId: "run-2",
    targetRunId: "run-3",
  });
  assert.deepEqual(historyState.defaultComparePair(revs, historyState.SOURCE_SENTINEL), {
    baseRunId: historyState.SOURCE_SENTINEL,
    targetRunId: "run-3",
  });

  // Historical receipt approval summary works for disk-loaded receipts without sessionApplied.
  const summary1 = historyState.summarizeReceiptApproval(revs[0].candidate, revs[0].receipt);
  assert.equal(summary1.sourceKey, "user");
  assert.equal(summary1.opCount, 1);
  assert.equal(summary1.checked, true);
  assert.equal(summary1.acceptance, true);
  assert.equal(summary1.approvedUtc, "2026-12-10T16:40:05Z");

  const summary2 = historyState.summarizeReceiptApproval(revs[1].candidate, revs[1].receipt);
  assert.equal(summary2.sourceKey, "agent");
  assert.equal(summary2.opCount, 1);
});

test("i18n/v2/history: ko/en parity, no Latin in Korean, no forbidden words, no vocabulary collision", () => {
  const particle = /\}(이|가|을|를|은|는|과|와|의|에|로|으로|이나|나|도|만)(?![가-힣])/;
  for (const [key, entry] of Object.entries(H.table)) {
    assert.ok(entry.ko && entry.en, key);
    assert.equal(key in VOCABULARY, false, `${key} collides with vocabulary.ts`);
    assert.doesNotMatch(entry.ko, /[A-Za-z]/, `${key}: ${entry.ko}`);
    assert.doesNotMatch(entry.ko, particle, `${key}: ${entry.ko}`);
    assert.doesNotMatch(entry.ko, /!/, key);
    assert.equal(entry.ko.includes("결재"), false, `${key} must not contain 결재`);
    const ph = (s) => [...s.matchAll(/\{[^}]+\}/g)].map((m) => m[0]).sort().join();
    assert.equal(ph(entry.ko), ph(entry.en), `${key} placeholders`);
  }
});
