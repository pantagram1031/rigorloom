// WP5 History pane: revision ordering, delete_guides invertibility,
// base fallback resolution, safe hash truncation, slot order precedence,
// and i18n/v2/history table contracts.
import assert from "node:assert/strict";
import test from "node:test";

const {
  buildHistoryRevisions,
  defaultComparePair,
  safeShortId,
  SOURCE_RUN_ID,
} = await import("../src/history/model.ts");
const { H } = await import("../src/i18n/v2/history.ts");
const { VOCABULARY } = await import("../src/i18n/vocabulary.ts");
const slots = await import("../src/shell/slots.ts");

test("buildHistoryRevisions sorts chronologically, reverses for display, and detects delete_guides", () => {
  const candidates = [
    {
      runId: "run_002",
      createdUtc: "2026-12-11T09:42:00Z",
      opKinds: ["fill_cell", "delete_guides"],
      base: { runId: "run_001", sha256: "a".repeat(64) },
      sha256: "b".repeat(64),
    },
    {
      runId: "run_001",
      createdUtc: "2026-12-11T09:10:00Z",
      opKinds: ["fill_cell"],
      base: null,
      sha256: "a".repeat(64),
    },
    {
      runId: "run_003",
      createdUtc: "2026-12-11T10:15:00Z",
      opKinds: ["set_run", "fill_cell"],
      base: { runId: "run_002", sha256: "b".repeat(64) },
      sha256: "c".repeat(64),
    },
  ];
  const receipts = {
    run_001: {
      runId: "run_001",
      steps: [{ opId: "op1", kind: "fill_cell", subcommand: "fill", exitCode: 0 }],
    },
    run_003: {
      runId: "run_003",
      steps: [
        { opId: "op1", kind: "set_run", subcommand: "set", exitCode: 0 },
        { opId: "op2", kind: "fill_cell", subcommand: "fill", exitCode: 0 },
      ],
    },
  };
  const receiptFailures = { run_002: "candidate_hash_mismatch" };

  const { chronological, display } = buildHistoryRevisions(
    candidates,
    receipts,
    receiptFailures,
  );

  assert.deepEqual(
    chronological.map((r) => [r.revNum, r.runId]),
    [
      [1, "run_001"],
      [2, "run_002"],
      [3, "run_003"],
    ],
  );
  assert.deepEqual(
    display.map((r) => r.revNum),
    [3, 2, 1],
  );

  const [rev1, rev2, rev3] = chronological;
  assert.equal(rev1.isInvertible, true);
  assert.equal(rev1.baseRunId, null);
  assert.equal(rev1.baseRevNum, null);
  assert.equal(rev1.receiptCheck, "verified");

  assert.equal(rev2.isInvertible, false);
  assert.equal(rev2.deleteGuideCount, 1);
  assert.equal(rev2.baseRunId, "run_001");
  assert.equal(rev2.baseRevNum, 1);
  assert.equal(rev2.receiptCheck, "failed");

  assert.equal(rev3.isInvertible, true);
  assert.equal(rev3.changeCount, 2);
  assert.equal(rev3.baseRunId, "run_002");
  assert.equal(rev3.baseRevNum, 2);
  assert.equal(rev3.receiptCheck, "verified");
});

test("defaultComparePair selects prior revision or Original cleanly", () => {
  const { chronological } = buildHistoryRevisions(
    [
      { runId: "run_a", createdUtc: "2026-12-11T09:00:00Z", opKinds: ["fill_cell"] },
      { runId: "run_b", createdUtc: "2026-12-11T10:00:00Z", opKinds: ["fill_cell"] },
    ],
    {},
    {},
  );

  assert.deepEqual(defaultComparePair(chronological, "run_b"), {
    baseRunId: "run_a",
    targetRunId: "run_b",
  });
  assert.deepEqual(defaultComparePair(chronological, "run_a"), {
    baseRunId: SOURCE_RUN_ID,
    targetRunId: "run_a",
  });
  assert.deepEqual(defaultComparePair([], null), {
    baseRunId: SOURCE_RUN_ID,
    targetRunId: "",
  });
});

test("safeShortId truncates long hex digests below 13 hex characters", () => {
  const fullSha = "7b4e91d0a123456789abcdef0123456789abcdef0123456789abcdef01234567";
  const shortened = safeShortId(fullSha);
  assert.equal(shortened.length, 12);
  assert.doesNotMatch(shortened, /[0-9a-f]{13,}/i);
  assert.equal(safeShortId("run_9f82c1a4"), "run_9f82c1a4");
  assert.equal(safeShortId(null), "—");
});

test("pane:history slot order 100 supersedes order 1000 placeholder", () => {
  slots._resetSlotsForTest();
  const Placeholder = () => null;
  const FullHistory = () => null;
  slots.registerSlot("pane:history", Placeholder, { order: 1000, owner: "editor" });
  slots.registerSlot("pane:history", FullHistory, { order: 100, owner: "history" });
  const entries = slots.slotEntries("pane:history");
  assert.equal(entries.length, 1);
  assert.equal(entries[0].component, FullHistory);
  assert.equal(entries[0].owner, "history");
});

test("i18n/v2/history table has ko/en parity, matching placeholders, and zero vocabulary clashes", () => {
  const ph = (s) => [...s.matchAll(/\{[^}]+\}/g)].map((m) => m[0]).sort().join();
  for (const [key, entry] of Object.entries(H.table)) {
    assert.ok(entry.ko && entry.en, key);
    assert.equal(ph(entry.ko), ph(entry.en), `${key} placeholders`);
    assert.ok(!(key in VOCABULARY), `${key} clashes with vocabulary.ts`);
  }
});
