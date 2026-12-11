import { t } from "../i18n/vocabulary";
import {
  CAPABILITY_ROWS,
  MOCK_SCENARIOS,
  PROVIDERS,
  capStateText,
  useAgentConnection,
} from "../model/useAgentConnection";
import { useWorkspace } from "../store";
import { Button } from "../ui/Button";

/**
 * The agent connection, as content for the v2 settings dialog's `에이전트`
 * section (`settings:agent` slot). The thread and the request box live in
 * the right panel; only the provider, key and probe remain here.
 */
export function AgentConnectionSettings() {
  const language = useWorkspace((s) => s.language);
  const {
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
    verdictVocab,
    ownershipVocab,
    applySettings,
    handleStoreCredential,
    handleForgetCredential,
    handleProbeProvider,
  } = useAgentConnection({ open: true });

  return (
    <div className="pn-agent" data-testid="settings">
      <section className="pn-agent-section">
        <h3 className="pn-agent-heading">{t("operator_provider_heading", language)}</h3>
        <div
          className="pn-agent-radios"
          role="radiogroup"
          aria-label={t("operator_provider_heading", language)}
        >
          {PROVIDERS.map((row) => {
            const checked = draft.provider === row.id;
            return (
              <button
                key={row.id}
                type="button"
                className="pn-agent-radio"
                role="radio"
                aria-checked={checked}
                data-accent={checked ? "" : undefined}
                data-testid={`provider-${row.id}`}
                onClick={() => void applySettings({ ...draft, provider: row.id })}
              >
                <span className="pn-agent-radio-label">{t(row.labelKey, language)}</span>
                <span className="pn-agent-radio-blurb">{t(row.blurbKey, language)}</span>
              </button>
            );
          })}
        </div>
      </section>

      {draft.provider === "mock" ? (
        <section className="pn-agent-section" data-testid="settings-mock">
          <h3 className="pn-agent-heading">{t("operator_scenario_heading", language)}</h3>
          <label className="pn-agent-field">
            <span>{t("operator_scenario_heading", language)}</span>
            <select
              data-testid="mock-scenario"
              value={draft.scenario}
              onChange={(e) =>
                void applySettings({ ...draft, scenario: e.target.value })
              }
            >
              {MOCK_SCENARIOS.map((row) => (
                <option key={row.id} value={row.id}>
                  {t(row.labelKey, language)}
                </option>
              ))}
            </select>
          </label>
          <p className="pn-agent-note">{t("operator_scenario_note", language)}</p>
        </section>
      ) : null}

      {draft.provider === "router" ? (
        <section className="pn-agent-section" data-testid="settings-router">
          <h3 className="pn-agent-heading">{t("operator_router_heading", language)}</h3>
          <label className="pn-agent-field">
            <span>{t("operator_field_base_url", language)}</span>
            <input
              type="text"
              data-testid="router-config"
              value={draft.router.baseUrl}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  router: { ...draft.router, baseUrl: e.target.value },
                })
              }
            />
          </label>
          <label className="pn-agent-field">
            <span>{t("operator_field_model", language)}</span>
            <input
              type="text"
              data-testid="router-role"
              value={draft.router.model}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  router: { ...draft.router, model: e.target.value },
                })
              }
            />
          </label>
          <label className="pn-agent-field">
            <span>{t("operator_field_store_key", language)}</span>
            <input
              type="text"
              data-testid="router-fallback"
              value={draft.router.storeKey}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  router: { ...draft.router, storeKey: e.target.value },
                })
              }
            />
          </label>
        </section>
      ) : null}

      {draft.provider === "anthropic" ? (
        <section className="pn-agent-section" data-testid="settings-anthropic">
          <h3 className="pn-agent-heading">{t("operator_anthropic_heading", language)}</h3>
          <label className="pn-agent-field">
            <span>{t("operator_field_model", language)}</span>
            <input
              type="text"
              data-testid="anthropic-model"
              placeholder={
                (profile?.model as string | undefined) ??
                t("operator_anthropic_model_placeholder", language)
              }
              value={draft.anthropic.model}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  anthropic: { ...draft.anthropic, model: e.target.value },
                })
              }
            />
          </label>
          <label className="pn-agent-field">
            <span>{t("operator_field_store_key", language)}</span>
            <input
              type="text"
              data-testid="anthropic-store-key"
              value={draft.anthropic.storeKey}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  anthropic: { ...draft.anthropic, storeKey: e.target.value },
                })
              }
            />
          </label>
          <p className="pn-agent-note">{t("operator_model_empty_note", language)}</p>
        </section>
      ) : null}

      <div className="pn-agent-actions">
        <Button
          variant="primary"
          data-testid="settings-save"
          onClick={() => void applySettings(draft)}
        >
          {t("operator_save_settings", language)}
        </Button>
        {dirty ? (
          <span className="pn-agent-note">{t("operator_settings_dirty", language)}</span>
        ) : null}
      </div>

      <section className="pn-agent-section" data-testid="settings-credential">
        <h3 className="pn-agent-heading">{t("operator_credential_heading", language)}</h3>
        <p className="pn-agent-note">{t("operator_credential_note", language)}</p>
        <p className="pn-agent-note" data-testid="credential-status">
          {`${t("operator_credential_status_label", language)}: `}
          {credential?.state === "present"
            ? t("operator_credential_stored", language, [
                credential.key,
                credential.bytes ?? 0,
              ])
            : t("operator_credential_absent", language, [
                storeKey ?? t("operator_credential_unnamed", language),
              ])}
        </p>

        <label className="pn-agent-field">
          <span>{t("operator_credential_paste_label", language)}</span>
          <input
            type="password"
            autoComplete="off"
            data-testid="credential-input"
            placeholder={t("operator_credential_placeholder", language)}
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
          />
        </label>

        <div className="pn-agent-actions">
          <Button
            variant="outline"
            data-testid="credential-store"
            disabled={!storeKey || secret.trim().length === 0}
            onClick={() => void handleStoreCredential()}
          >
            {t("operator_credential_store_btn", language)}
          </Button>
          <Button
            variant="outline"
            data-testid="credential-forget"
            disabled={!storeKey || credential?.state !== "present"}
            onClick={() => void handleForgetCredential()}
          >
            {t("operator_credential_forget_btn", language)}
          </Button>
        </div>
      </section>

      <section className="pn-agent-section">
        <h3 className="pn-agent-heading">{t("operator_probe_heading", language)}</h3>
        <div className="pn-agent-actions">
          <Button
            variant="outline"
            data-testid="probe-provider"
            disabled={probePhase === "starting"}
            onClick={() => void handleProbeProvider()}
          >
            {probePhase === "starting"
              ? t("operator_probe_busy", language)
              : t("operator_probe_btn", language)}
          </Button>
          <span className="pn-agent-note">{t("operator_probe_note", language)}</span>
        </div>

        {probeError ? (
          <div className="pn-agent-error" data-testid="probe-error">
            <p>{`${probeError.code}: ${probeError.message}`}</p>
          </div>
        ) : null}

        {profile ? (
          <div className="pn-agent-caps-wrap" data-testid="capability-table">
            <p className="pn-agent-note">
              {profile.model
                ? `${t("operator_cap_model_prefix", language, [profile.model])} · `
                : ""}
              {ownershipVocab ? t(ownershipVocab, language) : profile.authOwnership}
            </p>
            <p className="pn-agent-note" data-testid="credential-verdict">
              {`${t("operator_cap_verdict_label", language)}: ${t(verdictVocab, language)}`}
            </p>
            <table className="pn-agent-caps">
              <thead>
                <tr>
                  <th>{t("operator_cap_th_capability", language)}</th>
                  <th>{t("operator_cap_th_supported", language)}</th>
                  <th>{t("operator_cap_th_reason", language)}</th>
                  <th>{t("operator_cap_th_source", language)}</th>
                </tr>
              </thead>
              <tbody>
                {CAPABILITY_ROWS.map(([name, labelKey]) => {
                  const row = profile.capabilities[name];
                  return (
                    <tr key={name} data-testid={`cap-${name}`}>
                      <th>{t(labelKey, language)}</th>
                      <td>{capStateText(row?.state ?? "unknown", language)}</td>
                      <td className="pn-agent-cap-note">{row?.reason ?? "-"}</td>
                      <td className="pn-agent-cap-note pn-agent-mono">{row?.declaredBy ?? "-"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>

      <section className="pn-agent-section" data-testid="settings-config">
        <h3 className="pn-agent-heading">{t("operator_config_heading", language)}</h3>
        <p className="pn-agent-note">{t("operator_config_note", language)}</p>
        {config ? (
          <>
            <p className="pn-agent-note pn-agent-mono">{config.path}</p>
            <pre className="pn-agent-pre">{JSON.stringify(config.body, null, 2)}</pre>
          </>
        ) : (
          <p className="pn-agent-empty">{t("operator_config_empty", language)}</p>
        )}
      </section>
    </div>
  );
}
