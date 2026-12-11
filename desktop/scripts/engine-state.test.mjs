import assert from "node:assert/strict";
import test from "node:test";

const { engineLabel, engineState } = await import("../src/shell/docInfo.ts");
const { errorCodeMessage, VOCABULARY } = await import("../src/i18n/vocabulary.ts");
const { getState } = await import("../src/store.ts");

function stateWith(patch) {
  return { ...getState(), ...patch };
}

const MISSING_CODES = [
  "runtime_not_found",
  "runtime_missing",
  "engine_missing",
  "engine_not_found",
  "sidecar_not_found",
  "spawn_failed",
  "python_not_found",
  "sidecar_spawn_failed",
];

const NON_MISSING_STARTUP_CODES = [
  "sidecar_down",
  "timeout",
  "http_error",
  "invalid_json",
  "rpc_error",
  "shell_error",
];

test("engineState returns 'missing' for every MISSING_CODES fatal error", () => {
  for (const code of MISSING_CODES) {
    const s = stateWith({ phase: "failed", fatal: { code, message: `${code} detail` } });
    assert.equal(engineState(s), "missing", `expected missing for ${code}`);
  }
});

test("engineState returns 'failed' for non-missing startup error codes", () => {
  for (const code of NON_MISSING_STARTUP_CODES) {
    const s = stateWith({ phase: "failed", fatal: { code, message: `${code} detail` } });
    assert.equal(engineState(s), "failed", `expected failed for ${code}`);
  }
});

test("engineState returns 'failed' when phase is 'failed' and fatal is null", () => {
  const s = stateWith({ phase: "failed", fatal: null });
  assert.equal(engineState(s), "failed");
});

test("engineState classifies starting, idle, stopped, and ready phases", () => {
  assert.equal(engineState(stateWith({ phase: "starting", fatal: null })), "checking");
  assert.equal(engineState(stateWith({ phase: "idle", fatal: null })), "checking");
  assert.equal(
    engineState(stateWith({ phase: "ready", fatal: null, status: { running: false } })),
    "stopped",
  );
  assert.equal(
    engineState(stateWith({ phase: "ready", fatal: null, status: { running: true } })),
    "ready",
  );
  assert.equal(
    engineState(stateWith({ phase: "ready", fatal: null, status: null })),
    "ready",
  );
});

test("engineLabel returns localized labels for all engine states in en and ko", () => {
  assert.equal(engineLabel("ready", "en"), "Engine ready");
  assert.equal(engineLabel("ready", "ko"), "엔진 준비됨");
  assert.equal(engineLabel("checking", "en"), "Checking engine");
  assert.equal(engineLabel("checking", "ko"), "엔진 확인 중");
  assert.equal(engineLabel("missing", "en"), "Engine missing");
  assert.equal(engineLabel("missing", "ko"), "엔진 없음");
  assert.equal(engineLabel("stopped", "en"), "Engine stopped");
  assert.equal(engineLabel("stopped", "ko"), "엔진 멈춤");
  assert.equal(engineLabel("failed", "en"), "Engine error");
  assert.equal(engineLabel("failed", "ko"), "엔진 오류");
});

test("errorCodeMessage maps non-missing startup error codes to localized connection messages", () => {
  const expectedEn = "There is a problem with the workspace connection. See details for the cause.";
  const expectedKo = "작업 공간 연결에 문제가 있습니다. 자세히에서 원인을 확인할 수 있습니다.";
  for (const code of NON_MISSING_STARTUP_CODES) {
    assert.equal(errorCodeMessage(code, "en"), expectedEn, `en message for ${code}`);
    assert.equal(errorCodeMessage(code, "ko"), expectedKo, `ko message for ${code}`);
    assert.notEqual(errorCodeMessage(code, "en"), VOCABULARY.fallback_unknown_error.en);
    assert.notEqual(errorCodeMessage(code, "ko"), VOCABULARY.fallback_unknown_error.ko);
  }
});
