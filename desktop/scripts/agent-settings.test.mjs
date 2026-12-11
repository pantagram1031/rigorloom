// Native v2 Agent settings model & dev-only Developer tab contract tests.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const {
  DEV_MOCK_SCENARIOS,
  REAL_PROVIDERS,
  describeConnectionStatus,
  describeCredentialStatus,
  realProviderStoreKey,
  selectedRealProvider,
} = await import("../src/panel/agentSettingsModel.ts");

test("consumer Agent settings offer only real providers (anthropic, router)", () => {
  const ids = REAL_PROVIDERS.map((p) => p.id);
  assert.deepEqual(ids, ["anthropic", "router"]);
  assert.equal(ids.includes("mock"), false);
  assert.equal(selectedRealProvider("mock"), "anthropic");
  assert.equal(selectedRealProvider("anthropic"), "anthropic");
  assert.equal(selectedRealProvider("router"), "router");
});

test("developer settings retain all four mock scenarios", () => {
  assert.deepEqual(
    DEV_MOCK_SCENARIOS.map((s) => s.id),
    ["propose-one", "propose-invalid", "propose-then-wait", "escalate"],
  );
});

test("credential status line is plain language with no byte counts or key names", () => {
  for (const lang of ["ko", "en"]) {
    const saved = describeCredentialStatus(true, lang);
    const absent = describeCredentialStatus(false, lang);
    assert.ok(saved.length > 0 && absent.length > 0);
    assert.notEqual(saved, absent);
    assert.doesNotMatch(saved, /\d+\s*bytes|RIGORLOOM_/i);
    assert.doesNotMatch(absent, /\d+\s*bytes|RIGORLOOM_/i);
  }
});

test("connection status omits raw probeError.code prefixes and ignores mock profiles", () => {
  const errLine = describeConnectionStatus({
    probePhase: "failed",
    probeError: { code: "agent_host_unavailable", message: "raw technical trace" },
    profile: null,
    activeProvider: "anthropic",
    savedProvider: "anthropic",
    credPresent: true,
    lang: "ko",
  });
  assert.equal(errLine.isError, true);
  assert.equal(errLine.text.includes("agent_host_unavailable"), false);
  assert.equal(errLine.text.includes("raw technical trace"), false);

  const mockIgnored = describeConnectionStatus({
    probePhase: "ready",
    probeError: null,
    profile: {
      providerId: "mock",
      model: "mock-1",
      authOwnership: "none",
      capabilities: {},
      notes: { credential: { state: "not_required" } },
    },
    activeProvider: "anthropic",
    savedProvider: "mock",
    credPresent: false,
    lang: "en",
  });
  assert.equal(mockIgnored.isError, false);
  assert.equal(mockIgnored.text.includes("mock-1"), false);

  const readyLine = describeConnectionStatus({
    probePhase: "ready",
    probeError: null,
    profile: {
      providerId: "anthropic",
      model: "claude-sonnet-4-5",
      authOwnership: "os_store_reference",
      capabilities: {},
      notes: { credential: { state: "configured" } },
    },
    activeProvider: "anthropic",
    savedProvider: "anthropic",
    credPresent: true,
    lang: "ko",
  });
  assert.equal(readyLine.isError, false);
  assert.equal(readyLine.text, "연결 준비됨 · claude-sonnet-4-5");
});

test("realProviderStoreKey falls back to default OS store key names", () => {
  const empty = {
    provider: "anthropic",
    scenario: "propose-one",
    router: { baseUrl: "", model: "", storeKey: "   " },
    anthropic: { model: "", storeKey: "" },
  };
  assert.equal(realProviderStoreKey(empty, "anthropic"), "RIGORLOOM_ANTHROPIC");
  assert.equal(realProviderStoreKey(empty, "router"), "RIGORLOOM_ROUTER");
});

test("register.ts guards settings:developer with import.meta.env.DEV and App.tsx omits ApprovalDialog", () => {
  const srcDir = path.resolve(import.meta.dirname, "../src");
  const registerSrc = fs.readFileSync(path.join(srcDir, "panel/register.ts"), "utf8");
  assert.match(registerSrc, /registerSlot\("settings:agent",\s*AgentSettingsSection/);
  assert.match(registerSrc, /if\s*\(import\.meta\.env\.DEV\)\s*\{[\s\S]*registerSlot\("settings:developer",\s*DeveloperSettingsSection/);
  assert.equal(registerSrc.includes("AgentConnectionSettings"), false);

  const appSrc = fs.readFileSync(path.join(srcDir, "App.tsx"), "utf8");
  assert.equal(appSrc.includes("ApprovalDialog"), false);

  const legacySrc = fs.readFileSync(path.join(srcDir, "shell/LegacyApp.tsx"), "utf8");
  assert.match(legacySrc, /<ApprovalDialog\s*\/>/);
});
