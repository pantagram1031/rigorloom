/**
 * Pure state and plain-language formatting helpers for v2 Agent and Developer
 * settings. Kept React-free so headless Node tests can exercise it directly.
 */
import { errorCodeMessage, type UiLanguage, type VocabularyKey } from "../i18n/vocabulary.ts";
import type { ProviderId, ProviderProfile, ProviderSettings, RuntimeError } from "../types.ts";
import { tp, type Wp4Key } from "./i18n.ts";

export type RealProviderId = "anthropic" | "router";

export const REAL_PROVIDERS: ReadonlyArray<{ id: RealProviderId; labelKey: Wp4Key }> = [
  { id: "anthropic", labelKey: "wp4_agent_provider_anthropic" },
  { id: "router", labelKey: "wp4_agent_provider_router" },
];

export const DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-5";
export const DEFAULT_ROUTER_URL_PLACEHOLDER = "https://";

export const DEV_MOCK_SCENARIOS: ReadonlyArray<{ id: string; labelKey: Wp4Key }> = [
  { id: "propose-one", labelKey: "wp4_dev_scenario_propose_one" },
  { id: "propose-invalid", labelKey: "wp4_dev_scenario_propose_invalid" },
  { id: "propose-then-wait", labelKey: "wp4_dev_scenario_propose_wait" },
  { id: "escalate", labelKey: "wp4_dev_scenario_escalate" },
];

export const DEV_CAPABILITY_ROWS: ReadonlyArray<[string, VocabularyKey]> = [
  ["text", "operator_cap_text"],
  ["structuredToolUse", "operator_cap_tools"],
  ["streaming", "operator_cap_streaming"],
  ["structuredOutput", "operator_cap_structured"],
  ["modelDiscovery", "operator_cap_models"],
  ["resumableThread", "operator_cap_thread"],
  ["vision", "operator_cap_vision"],
];

/** Map any saved provider (including dev `mock`) to a consumer real provider. */
export function selectedRealProvider(provider: ProviderId): RealProviderId {
  return provider === "router" ? "router" : "anthropic";
}

/** Store key name for a real provider, falling back to the default key name. */
export function realProviderStoreKey(settings: ProviderSettings, provider: RealProviderId): string {
  const raw = provider === "router" ? settings.router.storeKey : settings.anthropic.storeKey;
  const trimmed = raw.trim();
  if (trimmed) return trimmed;
  return provider === "router" ? "RIGORLOOM_ROUTER" : "RIGORLOOM_ANTHROPIC";
}

/** Read the adapter's credential verdict note without exposing raw payload fields. */
export function credentialVerdict(profile: ProviderProfile): string {
  const row = profile.notes?.credential as { state?: string } | undefined;
  return row?.state ?? "missing";
}

/** Plain-language credential presence line (never exposes byte counts or key names). */
export function describeCredentialStatus(present: boolean, lang: UiLanguage): string {
  return tp(present ? "wp4_agent_key_saved" : "wp4_agent_key_absent", lang);
}

export interface ConnectionStatusLine {
  text: string;
  isError: boolean;
}

/**
 * Single plain-language connection status line for the consumer Agent tab.
 * Never exposes raw `probeError.code:` prefixes, byte counts, or mock profiles.
 */
export function describeConnectionStatus(args: {
  probePhase: "idle" | "starting" | "ready" | "failed";
  probeError: RuntimeError | null;
  profile: ProviderProfile | null;
  activeProvider: RealProviderId;
  savedProvider: ProviderId;
  credPresent: boolean;
  lang: UiLanguage;
}): ConnectionStatusLine {
  const { probePhase, probeError, profile, activeProvider, savedProvider, credPresent, lang } = args;
  const matchesActive = savedProvider === activeProvider;

  if (probePhase === "starting" && matchesActive) {
    return { text: tp("wp4_agent_probing", lang), isError: false };
  }

  if (probeError && matchesActive) {
    return { text: errorCodeMessage(probeError.code, lang), isError: true };
  }

  if (profile && matchesActive && profile.providerId !== "mock") {
    const verdict = credentialVerdict(profile);
    if (verdict === "configured" || verdict === "not_required") {
      const model = typeof profile.model === "string" ? profile.model.trim() : "";
      const text = model
        ? tp("wp4_agent_status_ready_model", lang, [model])
        : tp("wp4_agent_status_ready", lang);
      return { text, isError: false };
    }
    if (verdict === "missing") {
      return { text: tp("wp4_agent_status_key_missing", lang), isError: false };
    }
    return { text: tp("wp4_agent_status_unsupported", lang), isError: true };
  }

  return {
    text: tp(credPresent ? "wp4_agent_status_idle_saved" : "wp4_agent_status_idle_absent", lang),
    isError: false,
  };
}
