// Regression tests for legacy v1 review shortcuts (WCAG 2.2 SC 2.1.1 & SC 2.1.4):
// - Enter passes through on interactive controls (button, a[href], summary, ARIA roles).
// - Unused Backspace and Delete are no longer intercepted.
// - Single-character review shortcuts only fire when focus is inside [data-testid="change-list-rows"].
// - Editable inputs, open modals, and Korean IME composition suppress review shortcuts.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const {
  CHANGE_LIST_SELECTOR,
  INTERACTIVE_CONTROL_SELECTOR,
  REVIEW_ARROW_KEY_CODES,
  REVIEW_CHAR_KEY_CODES,
  isEditableTarget,
  isImeComposing,
  isInsideChangeList,
  isInteractiveControl,
  shouldDispatchLegacyReviewKey,
  shouldHandleLegacyReviewKey,
} = await import("../src/shell/legacyReviewKeys.ts");

function makeElement({
  tagName = "DIV",
  isContentEditable = false,
  interactive = false,
  inChangeList = false,
} = {}) {
  return {
    tagName,
    isContentEditable,
    closest(selector) {
      if (selector === INTERACTIVE_CONTROL_SELECTOR) {
        return interactive ? this : null;
      }
      if (selector === CHANGE_LIST_SELECTOR) {
        return inChangeList ? this : null;
      }
      return null;
    },
  };
}

function makeEvent(code, opts = {}) {
  return {
    code,
    key: opts.key ?? "",
    ctrlKey: Boolean(opts.ctrlKey),
    metaKey: Boolean(opts.metaKey),
    altKey: Boolean(opts.altKey),
    shiftKey: Boolean(opts.shiftKey),
    isComposing: Boolean(opts.isComposing),
    keyCode: opts.keyCode ?? 0,
    target: opts.target ?? null,
  };
}

const REVIEW_STATE = { screen: "review", modalOpen: false };

test("Enter passes through on interactive controls so native activation works", () => {
  const interactiveControls = [
    makeElement({ tagName: "BUTTON", interactive: true }),
    makeElement({ tagName: "A", interactive: true }),
    makeElement({ tagName: "SUMMARY", interactive: true }),
    makeElement({ tagName: "DIV", interactive: true }), // role="button" / "tab" / "link" / "menuitem"
    makeElement({ tagName: "BUTTON", interactive: true, inChangeList: true }), // .change-row-summary
  ];

  for (const target of interactiveControls) {
    assert.equal(isInteractiveControl(target), true);
    assert.equal(
      shouldDispatchLegacyReviewKey(makeEvent("Enter", { target }), REVIEW_STATE),
      false,
    );
    assert.equal(shouldHandleLegacyReviewKey("Enter", target), false);
  }

  // Non-interactive targets (e.g. body or <ul data-testid="change-list-rows">) still allow Enter.
  const body = makeElement({ tagName: "BODY" });
  const listRoot = makeElement({ tagName: "UL", inChangeList: true });
  assert.equal(
    shouldDispatchLegacyReviewKey(makeEvent("Enter", { target: body }), REVIEW_STATE),
    true,
  );
  assert.equal(shouldHandleLegacyReviewKey("Enter", body), true);
  assert.equal(
    shouldDispatchLegacyReviewKey(makeEvent("Enter", { target: listRoot }), REVIEW_STATE),
    true,
  );
  assert.equal(shouldHandleLegacyReviewKey("Enter", listRoot), true);
});

test("Backspace and Delete are never intercepted or handled as review shortcuts", () => {
  const targets = [
    makeElement({ tagName: "BODY" }),
    makeElement({ tagName: "UL", inChangeList: true }),
    makeElement({ tagName: "BUTTON", interactive: true, inChangeList: true }),
  ];

  for (const code of ["Backspace", "Delete"]) {
    assert.equal(REVIEW_CHAR_KEY_CODES.has(code), false);
    assert.equal(REVIEW_ARROW_KEY_CODES.has(code), false);
    for (const target of targets) {
      assert.equal(
        shouldDispatchLegacyReviewKey(makeEvent(code, { target }), REVIEW_STATE),
        false,
      );
      assert.equal(shouldHandleLegacyReviewKey(code, target), false);
    }
  }
});

test("single-character review shortcuts fire only when focus is inside change-list-rows", () => {
  const charCodes = [
    "KeyJ",
    "KeyK",
    "KeyA",
    "KeyR",
    "KeyD",
    "KeyE",
    "BracketLeft",
    "BracketRight",
  ];
  assert.deepEqual([...REVIEW_CHAR_KEY_CODES], charCodes);

  const outsideTargets = [
    null,
    makeElement({ tagName: "BODY", inChangeList: false }),
    makeElement({ tagName: "BUTTON", interactive: true, inChangeList: false }),
    makeElement({ tagName: "SUMMARY", interactive: true, inChangeList: false }),
  ];

  const insideTargets = [
    makeElement({ tagName: "UL", inChangeList: true }),
    makeElement({ tagName: "BUTTON", interactive: true, inChangeList: true }),
  ];

  for (const code of charCodes) {
    for (const target of outsideTargets) {
      assert.equal(isInsideChangeList(target), false);
      assert.equal(
        shouldDispatchLegacyReviewKey(makeEvent(code, { target }), REVIEW_STATE),
        false,
      );
      assert.equal(shouldHandleLegacyReviewKey(code, target), false);
    }
    for (const target of insideTargets) {
      assert.equal(isInsideChangeList(target), true);
      assert.equal(
        shouldDispatchLegacyReviewKey(makeEvent(code, { target }), REVIEW_STATE),
        true,
      );
      assert.equal(shouldHandleLegacyReviewKey(code, target), true);
    }
  }
});

test("arrow navigation keys remain active on review screen outside editable inputs", () => {
  const body = makeElement({ tagName: "BODY", inChangeList: false });
  const rowBtn = makeElement({ tagName: "BUTTON", interactive: true, inChangeList: true });

  for (const code of ["ArrowDown", "ArrowUp"]) {
    assert.equal(
      shouldDispatchLegacyReviewKey(makeEvent(code, { target: body }), REVIEW_STATE),
      true,
    );
    assert.equal(
      shouldDispatchLegacyReviewKey(makeEvent(code, { target: rowBtn }), REVIEW_STATE),
      true,
    );
    assert.equal(shouldHandleLegacyReviewKey(code, body), true);
    assert.equal(shouldHandleLegacyReviewKey(code, rowBtn), true);
  }
});

test("editable inputs, open modals, non-review screens, modifiers, and Korean IME suppress shortcuts", () => {
  const editableTargets = [
    makeElement({ tagName: "INPUT", inChangeList: true }),
    makeElement({ tagName: "TEXTAREA", inChangeList: true }),
    makeElement({ tagName: "SELECT", inChangeList: true }),
    makeElement({ tagName: "DIV", isContentEditable: true, inChangeList: true }),
  ];

  for (const target of editableTargets) {
    assert.equal(isEditableTarget(target), true);
    for (const code of ["KeyJ", "KeyE", "ArrowDown", "Enter"]) {
      assert.equal(
        shouldDispatchLegacyReviewKey(makeEvent(code, { target }), REVIEW_STATE),
        false,
      );
      assert.equal(shouldHandleLegacyReviewKey(code, target), false);
    }
  }

  const rowBtn = makeElement({ tagName: "BUTTON", interactive: true, inChangeList: true });

  // Open modal suppresses dispatch.
  for (const code of ["KeyJ", "ArrowDown", "Enter"]) {
    assert.equal(
      shouldDispatchLegacyReviewKey(makeEvent(code, { target: rowBtn }), {
        screen: "review",
        modalOpen: true,
      }),
      false,
    );
  }

  // Non-review screens suppress dispatch.
  for (const screen of ["open", "fill", "history", "settings"]) {
    assert.equal(
      shouldDispatchLegacyReviewKey(makeEvent("KeyJ", { target: rowBtn }), {
        screen,
        modalOpen: false,
      }),
      false,
    );
  }

  // Modifier keys suppress unmodified review shortcuts.
  for (const mod of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }]) {
    assert.equal(
      shouldDispatchLegacyReviewKey(makeEvent("KeyJ", { target: rowBtn, ...mod }), REVIEW_STATE),
      false,
    );
  }

  // Korean IME composition (isComposing or keyCode === 229) suppresses shortcuts.
  assert.equal(isImeComposing({ isComposing: true, keyCode: 0 }), true);
  assert.equal(isImeComposing({ isComposing: false, keyCode: 229 }), true);
  for (const code of ["KeyJ", "KeyA", "ArrowDown", "Enter"]) {
    assert.equal(
      shouldDispatchLegacyReviewKey(
        makeEvent(code, { target: rowBtn, isComposing: true, key: "Process" }),
        REVIEW_STATE,
      ),
      false,
    );
    assert.equal(
      shouldDispatchLegacyReviewKey(
        makeEvent(code, { target: rowBtn, keyCode: 229, key: "Process" }),
        REVIEW_STATE,
      ),
      false,
    );
  }
});

test("LegacyApp, ReviewView, and ChangeList wire the scoped guards and list focus retention", () => {
  const legacyAppSrc = readFileSync(
    new URL("../src/shell/LegacyApp.tsx", import.meta.url),
    "utf8",
  );
  const reviewViewSrc = readFileSync(
    new URL("../src/views/ReviewView.tsx", import.meta.url),
    "utf8",
  );
  const changeListSrc = readFileSync(
    new URL("../src/components/ChangeList.tsx", import.meta.url),
    "utf8",
  );

  assert.match(legacyAppSrc, /shouldDispatchLegacyReviewKey/);
  assert.doesNotMatch(legacyAppSrc, /"Backspace"/);
  assert.doesNotMatch(legacyAppSrc, /"Delete"/);
  assert.match(reviewViewSrc, /shouldHandleLegacyReviewKey/);
  assert.match(reviewViewSrc, /focusRowNonce/);
  assert.match(changeListSrc, /data-testid="change-list-rows"/);
  assert.match(changeListSrc, /tabIndex=\{-1\}/);
  assert.match(changeListSrc, /\.change-row-summary/);
});
