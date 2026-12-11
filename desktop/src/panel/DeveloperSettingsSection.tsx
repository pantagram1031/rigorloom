/**
 * Dev-only Developer settings section (`settings:developer` slot, guarded by
 * `import.meta.env.DEV` in `panel/register.ts`).
 *
 * Isolates mock provider controls, mock scenarios, capability diagnostics, and
 * raw host config JSON out of the consumer Agent tab while staying on v2 tokens.
 */
import { useEffect, useId, useState } from "react";

import { loadProviderSettings, probeProvider, saveProviderSettings } from "../actions";
import { t, type UiLanguage, type VocabularyKey } from "../i18n/vocabulary";
import * as rt from "../runtime";
import { Btn } from "../shell/parts";
import { useWorkspace } from "../store";
import {
  DEV_CAPABILITY_ROWS,
  DEV_MOCK_SCENARIOS,
  credentialVerdict,
} from "./agentSettingsModel";
import { tp } from "./i18n";

const OWNERSHIP_KEYS: Record<string, VocabularyKey> = {
  none: "operator_own_none",
  env_reference: "operator_own_env",
  os_store_reference: "operator_own_os",
  provider_managed: "operator_own_managed",
};

const CRED_VERDICT_KEYS: Record<string, VocabularyKey> = {
  configured: "operator_cred_configured",
  missing: "operator_cred_missing",
  not_required: "operator_cred_not_required",
  unsupported: "operator_cred_unsupported",
};

function capStateText(state: string, language: UiLanguage): string {
  if (state === "yes") return t("operator_state_yes", language);
  if (state === "no") return t("operator_state_no", language);
  return t("operator_state_unknown", language);
}

export function DeveloperSettingsSection() {
  const language = useWorkspace((s) => s.language);
  const saved = useWorkspace((s) => s.provider);
  const profile = useWorkspace((s) => s.providerProfile);
  const probePhase = useWorkspace((s) => s.probePhase);
  const probeError = useWorkspace((s) => s.probeError);
  const credential = useWorkspace((s) => s.credential);

  const [config, setConfig] = useState<{ path: string; body: unknown } | null>(null);
  const scenarioId = useId();

  useEffect(() => {
    void loadProviderSettings();
  }, []);

  useEffect(() => {
    if (saved.provider === "mock") {
      setConfig(null);
      return;
    }
    let cancelled = false;
    void rt
      .agentHostReadConfig(saved.provider)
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
  }, [saved.provider, credential?.state, saved]);

  const isMock = saved.provider === "mock";
  const verdictKey = profile ? credentialVerdict(profile) : "missing";
  const verdictVocab = CRED_VERDICT_KEYS[verdictKey] ?? "operator_cred_missing";
  const ownershipVocab = profile ? OWNERSHIP_KEYS[profile.authOwnership] : undefined;

  return (
    <div className="sh-settings-rows rp-dev-settings" data-testid="developer-settings">
      <div className="sh-settings-row rp-agent-row">
        <div className="rp-agent-label-col">
          <span className="sh-settings-label">{tp("wp4_dev_provider", language)}</span>
          <span className="sh-settings-note">{tp("wp4_dev_provider_mock", language)}</span>
        </div>
        <Btn
          variant={isMock ? "primary" : "outline"}
          testId="provider-mock"
          disabled={isMock}
          onClick={() => void saveProviderSettings({ ...saved, provider: "mock" })}
        >
          {tp(isMock ? "wp4_dev_provider_active" : "wp4_dev_provider_use_mock", language)}
        </Btn>
      </div>

      <div className="sh-settings-row rp-agent-row">
        <label className="sh-settings-label" htmlFor={scenarioId}>
          {tp("wp4_dev_scenario", language)}
        </label>
        <select
          id={scenarioId}
          className="sh-input rp-agent-field-input"
          data-testid="mock-scenario"
          value={saved.scenario}
          onChange={(e) =>
            void saveProviderSettings({ ...saved, provider: "mock", scenario: e.target.value })
          }
        >
          {DEV_MOCK_SCENARIOS.map((row) => (
            <option key={row.id} value={row.id}>
              {tp(row.labelKey, language)}
            </option>
          ))}
        </select>
      </div>

      <div className="sh-settings-row sh-settings-row--stack">
        <div className="sh-settings-row-head">
          <span className="sh-settings-label">{tp("wp4_dev_capabilities", language)}</span>
          <Btn
            variant="outline"
            testId="dev-probe-provider"
            disabled={probePhase === "starting"}
            onClick={() => void probeProvider()}
          >
            {probePhase === "starting"
              ? tp("wp4_agent_probing", language)
              : tp("wp4_dev_cap_run", language)}
          </Btn>
        </div>

        {probeError ? (
          <span className="sh-settings-error" role="alert" data-testid="probe-error">
            {`${probeError.code}: ${probeError.message}`}
          </span>
        ) : null}

        {profile ? (
          <div className="rp-dev-caps-wrap" data-testid="capability-table">
            <span className="sh-settings-note">
              {profile.model ? `${profile.model} · ` : ""}
              {ownershipVocab ? t(ownershipVocab, language) : profile.authOwnership}
              {` · ${t(verdictVocab, language)}`}
            </span>
            <table className="rp-dev-caps">
              <thead>
                <tr>
                  <th>{t("operator_cap_th_capability", language)}</th>
                  <th>{t("operator_cap_th_supported", language)}</th>
                  <th>{t("operator_cap_th_reason", language)}</th>
                  <th>{t("operator_cap_th_source", language)}</th>
                </tr>
              </thead>
              <tbody>
                {DEV_CAPABILITY_ROWS.map(([name, labelKey]) => {
                  const row = profile.capabilities[name];
                  return (
                    <tr key={name} data-testid={`cap-${name}`}>
                      <th>{t(labelKey, language)}</th>
                      <td>{capStateText(row?.state ?? "unknown", language)}</td>
                      <td>{row?.reason ?? "-"}</td>
                      <td className="sh-mono">{row?.declaredBy ?? "-"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <span className="sh-settings-note">{tp("wp4_dev_cap_empty", language)}</span>
        )}
      </div>

      <div className="sh-settings-row sh-settings-row--stack rp-agent-row-last" data-testid="settings-config">
        <span className="sh-settings-label">{tp("wp4_dev_config", language)}</span>
        {config ? (
          <>
            <span className="sh-mono sh-path">{config.path}</span>
            <pre className="rp-dev-pre">{JSON.stringify(config.body, null, 2)}</pre>
          </>
        ) : (
          <span className="sh-settings-note">{tp("wp4_dev_config_empty", language)}</span>
        )}
      </div>
    </div>
  );
}
