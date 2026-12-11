/**
 * Native v2 Agent settings section (`settings:agent` slot).
 *
 * Uses only v2 tokens and shell primitives (.sh-settings-rows, Segmented,
 * .sh-input, Btn). Real providers only (anthropic, router); mock scenarios,
 * capability tables, and raw config JSON live in the dev-only Developer tab.
 */
import { useEffect, useId, useState } from "react";

import {
  forgetCredential,
  loadProviderSettings,
  probeProvider,
  saveProviderSettings,
  storeCredential,
} from "../actions";
import * as rt from "../runtime";
import { Btn, Segmented } from "../shell/parts";
import { useWorkspace } from "../store";
import type { CredentialStatus, ProviderSettings } from "../types";
import {
  DEFAULT_ANTHROPIC_MODEL,
  DEFAULT_ROUTER_URL_PLACEHOLDER,
  REAL_PROVIDERS,
  describeConnectionStatus,
  describeCredentialStatus,
  realProviderStoreKey,
  selectedRealProvider,
  type RealProviderId,
} from "./agentSettingsModel";
import { tp } from "./i18n";

export function AgentSettingsSection() {
  const language = useWorkspace((s) => s.language);
  const saved = useWorkspace((s) => s.provider);
  const profile = useWorkspace((s) => s.providerProfile);
  const probePhase = useWorkspace((s) => s.probePhase);
  const probeError = useWorkspace((s) => s.probeError);
  const storeCred = useWorkspace((s) => s.credential);

  const [draft, setDraft] = useState<ProviderSettings>(saved);
  const [activeProvider, setActiveProvider] = useState<RealProviderId>(() =>
    selectedRealProvider(saved.provider),
  );
  const [fallbackCred, setFallbackCred] = useState<CredentialStatus | null>(null);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);

  const baseUrlId = useId();
  const modelId = useId();
  const keyId = useId();

  useEffect(() => {
    void loadProviderSettings();
    setSecret("");
  }, []);

  useEffect(() => {
    setDraft(saved);
    if (saved.provider === "anthropic" || saved.provider === "router") {
      setActiveProvider(saved.provider);
    }
  }, [saved]);

  // When the saved provider is still `mock` (dev default), look up the real
  // provider's credential status directly without mutating saved prefs on mount.
  const storeKey = realProviderStoreKey(draft, activeProvider);
  useEffect(() => {
    if (saved.provider === activeProvider) {
      setFallbackCred(null);
      return;
    }
    let cancelled = false;
    void rt
      .credentialStatus(storeKey)
      .then((res) => {
        if (!cancelled) setFallbackCred(res);
      })
      .catch(() => {
        if (!cancelled) setFallbackCred(null);
      });
    return () => {
      cancelled = true;
    };
  }, [saved.provider, activeProvider, storeKey]);

  const effectiveCred = saved.provider === activeProvider ? storeCred : fallbackCred;
  const credPresent = effectiveCred?.state === "present";

  function withActiveProvider(next: ProviderSettings, provider: RealProviderId = activeProvider): ProviderSettings {
    if (provider === "router") {
      return {
        ...next,
        provider: "router",
        router: {
          ...next.router,
          storeKey: realProviderStoreKey(next, "router"),
        },
      };
    }
    return {
      ...next,
      provider: "anthropic",
      anthropic: {
        ...next.anthropic,
        storeKey: realProviderStoreKey(next, "anthropic"),
      },
    };
  }

  async function commitDraft(next: ProviderSettings, provider: RealProviderId = activeProvider) {
    const prepared = withActiveProvider(next, provider);
    setDraft(prepared);
    await saveProviderSettings(prepared);
  }

  async function handleProviderChange(nextProvider: RealProviderId) {
    setActiveProvider(nextProvider);
    setSecret("");
    await commitDraft(draft, nextProvider);
  }

  async function handleFieldBlur() {
    const prepared = withActiveProvider(draft, activeProvider);
    if (JSON.stringify(prepared) !== JSON.stringify(saved)) {
      await saveProviderSettings(prepared);
    }
  }

  async function handleStoreCredential() {
    const trimmed = secret.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    try {
      await commitDraft(draft, activeProvider);
      const ok = await storeCredential(trimmed);
      if (ok) setSecret("");
    } finally {
      setBusy(false);
    }
  }

  async function handleForgetCredential() {
    if (!credPresent || busy) return;
    setBusy(true);
    try {
      await commitDraft(draft, activeProvider);
      await forgetCredential();
    } finally {
      setBusy(false);
    }
  }

  async function handleProbe() {
    if (probePhase === "starting" || busy) return;
    setBusy(true);
    try {
      const prepared = withActiveProvider(draft, activeProvider);
      if (JSON.stringify(prepared) !== JSON.stringify(saved)) {
        await saveProviderSettings(prepared);
      }
      await probeProvider();
    } finally {
      setBusy(false);
    }
  }

  const modelValue =
    activeProvider === "router" ? draft.router.model : draft.anthropic.model;
  const modelPlaceholder =
    activeProvider === "anthropic"
      ? (saved.provider === "anthropic" && profile?.model) || DEFAULT_ANTHROPIC_MODEL
      : "";

  const statusLine = describeConnectionStatus({
    probePhase,
    probeError,
    profile,
    activeProvider,
    savedProvider: saved.provider,
    credPresent,
    lang: language,
  });

  return (
    <div className="sh-settings-rows rp-agent-settings" data-testid="agent-settings">
      <div className="sh-settings-row rp-agent-row">
        <span className="sh-settings-label">{tp("wp4_agent_provider", language)}</span>
        <Segmented
          value={activeProvider}
          label={tp("wp4_agent_provider", language)}
          testId="agent-provider"
          options={REAL_PROVIDERS.map((p) => ({
            value: p.id,
            label: tp(p.labelKey, language),
          }))}
          onChange={(v) => void handleProviderChange(v)}
        />
      </div>

      {activeProvider === "router" ? (
        <div className="sh-settings-row rp-agent-row">
          <label className="sh-settings-label" htmlFor={baseUrlId}>
            {tp("wp4_agent_base_url", language)}
          </label>
          <input
            id={baseUrlId}
            type="text"
            className="sh-input rp-agent-field-input"
            data-testid="agent-router-url"
            placeholder={DEFAULT_ROUTER_URL_PLACEHOLDER}
            value={draft.router.baseUrl}
            onChange={(e) =>
              setDraft({
                ...draft,
                router: { ...draft.router, baseUrl: e.target.value },
              })
            }
            onBlur={() => void handleFieldBlur()}
            onKeyDown={(e) => {
              if (e.key === "Enter") void handleFieldBlur();
            }}
          />
        </div>
      ) : null}

      <div className="sh-settings-row rp-agent-row">
        <div className="rp-agent-label-col">
          <label className="sh-settings-label" htmlFor={modelId}>
            {tp("wp4_agent_model", language)}
          </label>
          <span className="sh-settings-note">{tp("wp4_agent_model_note", language)}</span>
        </div>
        <input
          id={modelId}
          type="text"
          className="sh-input rp-agent-field-input"
          data-testid="agent-model"
          placeholder={modelPlaceholder}
          value={modelValue}
          onChange={(e) => {
            const value = e.target.value;
            if (activeProvider === "router") {
              setDraft({ ...draft, router: { ...draft.router, model: value } });
            } else {
              setDraft({ ...draft, anthropic: { ...draft.anthropic, model: value } });
            }
          }}
          onBlur={() => void handleFieldBlur()}
          onKeyDown={(e) => {
            if (e.key === "Enter") void handleFieldBlur();
          }}
        />
      </div>

      <div className="sh-settings-row sh-settings-row--stack">
        <div className="sh-settings-row-head">
          <label className="sh-settings-label" htmlFor={keyId}>
            {tp("wp4_agent_key", language)}
          </label>
          <span className="sh-settings-note" data-testid="agent-credential-status">
            {describeCredentialStatus(credPresent, language)}
          </span>
        </div>
        <div className="sh-settings-inline">
          <input
            id={keyId}
            type="password"
            autoComplete="off"
            className="sh-input"
            data-testid="agent-credential-input"
            placeholder={tp(
              credPresent ? "wp4_agent_key_replace_placeholder" : "wp4_agent_key_placeholder",
              language,
            )}
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void handleStoreCredential();
            }}
          />
          <Btn
            variant="outline"
            testId="agent-credential-store"
            disabled={busy || secret.trim().length === 0}
            onClick={() => void handleStoreCredential()}
          >
            {tp("wp4_agent_key_save", language)}
          </Btn>
          <Btn
            variant="quiet"
            testId="agent-credential-forget"
            disabled={busy || !credPresent}
            onClick={() => void handleForgetCredential()}
          >
            {tp("wp4_agent_key_clear", language)}
          </Btn>
        </div>
      </div>

      <div className="sh-settings-row sh-settings-row--stack rp-agent-row-last">
        <div className="sh-settings-row-head">
          <span className="sh-settings-label">{tp("wp4_agent_status", language)}</span>
          <Btn
            variant="outline"
            testId="agent-probe-btn"
            disabled={probePhase === "starting" || busy}
            onClick={() => void handleProbe()}
          >
            {probePhase === "starting"
              ? tp("wp4_agent_probing", language)
              : tp("wp4_agent_probe", language)}
          </Btn>
        </div>
        <span
          className={statusLine.isError ? "sh-settings-error" : "sh-settings-note"}
          role={statusLine.isError ? "alert" : "status"}
          data-testid="agent-connection-status"
        >
          {statusLine.text}
        </span>
      </div>
    </div>
  );
}
