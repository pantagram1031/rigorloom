import { useEffect, useState } from "react";

import {
  forgetCredential,
  loadProviderSettings,
  probeProvider,
  saveProviderSettings,
  storeCredential,
} from "../actions";
import { t, type VocabularyKey } from "../i18n/vocabulary";
import * as rt from "../runtime";
import { activeStoreKey, useWorkspace } from "../store";
import type {
  ProviderId,
  ProviderProfile,
  ProviderSettings,
  UiLanguage,
} from "../types";

export const PROVIDERS: ReadonlyArray<{
  id: ProviderId;
  labelKey: VocabularyKey;
  blurbKey: VocabularyKey;
}> = [
  {
    id: "mock",
    labelKey: "operator_provider_mock_label",
    blurbKey: "operator_provider_mock_blurb",
  },
  {
    id: "router",
    labelKey: "operator_provider_router_label",
    blurbKey: "operator_provider_router_blurb",
  },
  {
    id: "anthropic",
    labelKey: "operator_provider_anthropic_label",
    blurbKey: "operator_provider_anthropic_blurb",
  },
];

export const MOCK_SCENARIOS: ReadonlyArray<{ id: string; labelKey: VocabularyKey }> = [
  { id: "propose-one", labelKey: "operator_scenario_propose_one" },
  { id: "propose-invalid", labelKey: "operator_scenario_propose_invalid" },
  { id: "propose-then-wait", labelKey: "operator_scenario_propose_wait" },
  { id: "escalate", labelKey: "operator_scenario_escalate" },
];

export const CAPABILITY_ROWS: ReadonlyArray<[string, VocabularyKey]> = [
  ["text", "operator_cap_text"],
  ["structuredToolUse", "operator_cap_tools"],
  ["streaming", "operator_cap_streaming"],
  ["structuredOutput", "operator_cap_structured"],
  ["modelDiscovery", "operator_cap_models"],
  ["resumableThread", "operator_cap_thread"],
  ["vision", "operator_cap_vision"],
];

export const OWNERSHIP_KEYS: Record<string, VocabularyKey> = {
  none: "operator_own_none",
  env_reference: "operator_own_env",
  os_store_reference: "operator_own_os",
  provider_managed: "operator_own_managed",
};

export const CRED_VERDICT_KEYS: Record<string, VocabularyKey> = {
  configured: "operator_cred_configured",
  missing: "operator_cred_missing",
  not_required: "operator_cred_not_required",
  unsupported: "operator_cred_unsupported",
};

export function capStateText(state: string, language: UiLanguage): string {
  if (state === "yes") return t("operator_state_yes", language);
  if (state === "no") return t("operator_state_no", language);
  return t("operator_state_unknown", language);
}

export function credentialVerdict(profile: ProviderProfile): string {
  const row = profile.notes?.credential as { state?: string } | undefined;
  return row?.state ?? "missing";
}

export interface AgentConfigPreview {
  path: string;
  body: unknown;
}

export function useAgentConnection({ open }: { open: boolean }) {
  const saved = useWorkspace((s) => s.provider);
  const profile = useWorkspace((s) => s.providerProfile);
  const probePhase = useWorkspace((s) => s.probePhase);
  const probeError = useWorkspace((s) => s.probeError);
  const credential = useWorkspace((s) => s.credential);

  const [draft, setDraft] = useState<ProviderSettings>(saved);
  const [secret, setSecret] = useState("");
  const [config, setConfig] = useState<AgentConfigPreview | null>(null);

  useEffect(() => {
    if (!open) return;
    void loadProviderSettings();
    setSecret("");
  }, [open]);

  useEffect(() => {
    setDraft(saved);
  }, [saved]);

  useEffect(() => {
    if (!open || draft.provider === "mock") {
      setConfig(null);
      return;
    }
    let cancelled = false;
    void rt
      .agentHostReadConfig(draft.provider)
      .then((row) => {
        if (!cancelled) {
          setConfig(row.exists ? { path: row.path, body: row.config } : null);
        }
      })
      .catch(() => {
        if (!cancelled) setConfig(null);
      });
    return () => {
      cancelled = true;
    };
  }, [open, draft.provider, credential?.state, saved]);

  const storeKey = activeStoreKey(draft);
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved);

  async function applySettings(next: ProviderSettings) {
    setDraft(next);
    await saveProviderSettings(next);
  }

  async function handleStoreCredential() {
    const trimmed = secret.trim();
    if (!trimmed) return;
    await saveProviderSettings(draft);
    const ok = await storeCredential(trimmed);
    if (ok) setSecret("");
  }

  async function handleForgetCredential() {
    await forgetCredential();
  }

  async function handleProbeProvider() {
    await probeProvider();
  }

  const verdictKey = profile ? credentialVerdict(profile) : "missing";
  const verdictVocab = CRED_VERDICT_KEYS[verdictKey] ?? "operator_cred_missing";
  const ownershipVocab = profile
    ? OWNERSHIP_KEYS[profile.authOwnership]
    : undefined;

  return {
    saved,
    profile,
    probePhase,
    probeError,
    credential,
    draft,
    setDraft,
    secret,
    setSecret,
    config,
    storeKey,
    dirty,
    verdictKey,
    verdictVocab,
    ownershipVocab,
    applySettings,
    handleStoreCredential,
    handleForgetCredential,
    handleProbeProvider,
  };
}
