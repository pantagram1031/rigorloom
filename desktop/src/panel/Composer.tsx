import { useRef, type KeyboardEvent } from "react";

import { openSettings, pickAndOpenFile } from "../shell/bindings";
import { keymapChord } from "../shell/keymap";
import { isComposingEvent } from "../shell/keys";
import type { UiLanguage } from "../i18n/vocabulary";
import { composerBlocker, composerDraftAfterSend, composerDraftOf, setComposerDraft, useComposerDraftText, useWorkspace } from "../store";
import type { ProviderSettings } from "../types";
import { buttonTitle } from "../ui/Button";
import { cancelRequest, clearContext, sendRequest } from "./actions";
import { tp } from "./i18n";
import { panelSlice } from "./state";

export type ComposerMode = "ready" | "test" | "disconnected" | "working" | "no_document";

/** The composer's state from the store's blocker and provider. */
export function composerMode(blocker: string | null, provider: string, hasDocument: boolean): ComposerMode {
  if (!hasDocument || blocker === "no_document") return "no_document";
  if (blocker === "busy") return "working";
  if (blocker !== null) return "disconnected";
  return provider === "mock" ? "test" : "ready";
}

/** Localized guidance for each disconnected `composerBlocker` code. */
export function composerBlockerMessage(
  blocker: string | null,
  provider: ProviderSettings,
  lang: UiLanguage,
): string {
  switch (blocker) {
    case "no_credential": {
      const name =
        provider.provider === "anthropic"
          ? "Anthropic"
          : provider.router?.model?.trim() || tp("wp4_thread_agent", lang);
      return tp("wp4_composer_key_needed", lang, [name]);
    }
    case "no_credential_name":
      return tp("wp4_composer_credential_name_needed", lang);
    case "no_base_url":
      return tp("wp4_composer_base_url_needed", lang);
    case "no_host":
      return tp("wp4_composer_host_unavailable", lang);
    case "agent_not_connected":
    default:
      return tp("wp4_composer_disconnected", lang);
  }
}

export function Composer({ lang }: { lang: UiLanguage }) {
  const doc = useWorkspace((s) => s.activeSessionId);
  const blocker = useWorkspace(composerBlocker);
  const providerSettings = useWorkspace((s) => s.provider);
  const text = useComposerDraftText();
  const context = panelSlice.use(doc, (s) => s.context);
  const mode = composerMode(blocker, providerSettings.provider, Boolean(doc));
  const ref = useRef<HTMLTextAreaElement | null>(null);

  if (mode === "no_document") {
    return (
      <div className="rp-composer rp-composer--off" data-testid="composer" data-state="no_document">
        <span className="rp-composer-off">{tp("wp4_composer_no_document", lang)}</span>
        <button type="button" className="rp-link" onClick={() => void pickAndOpenFile()} data-testid="composer-open-file">
          {tp("wp4_composer_open_file", lang)}
        </button>
      </div>
    );
  }

  if (mode === "disconnected") {
    return (
      <div className="rp-composer rp-composer--off" data-testid="composer" data-state="disconnected">
        <span className="rp-composer-off">{composerBlockerMessage(blocker, providerSettings, lang)}</span>
        <button type="button" className="rp-link" onClick={() => openSettings("settings:agent")} data-testid="composer-connect">
          {tp("wp4_composer_connect", lang)}
        </button>
      </div>
    );
  }

  const send = async () => {
    const value = text.trim();
    if (!value || mode === "working") return;
    // The draft belongs to the document it was typed for, even if the person
    // switches tabs while the send is in flight.
    const at = doc;
    setComposerDraft("", at);
    const ok = await sendRequest(value);
    if (!ok) setComposerDraft(composerDraftAfterSend(composerDraftOf(at).text, value, false), at);
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (isComposingEvent(e.nativeEvent)) return;
    if (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey) {
      e.stopPropagation();
      e.preventDefault();
      void send();
    } else if (e.key === "Escape") {
      e.stopPropagation();
      e.preventDefault();
      if (mode === "working") void cancelRequest();
      else ref.current?.blur();
    }
  };

  return (
    <div className="rp-composer" data-testid="composer" data-state={mode}>
      {mode === "working" ? <div className="rp-composer-line" aria-hidden="true" /> : null}
      <div className="rp-composer-top">
        {mode === "test" ? <span className="rp-tag rp-tag--test" data-source="test">{tp("wp4_source_test", lang)}</span> : null}
        {context ? (
          <span className="rp-chip" data-testid="composer-context">
            {context}
            <button type="button" className="rp-chip-x" aria-label={tp("wp4_composer_context_remove", lang)} onClick={() => clearContext()}>
              ×
            </button>
          </span>
        ) : null}
      </div>
      <textarea
        ref={ref}
        className="rp-composer-input"
        rows={2}
        value={text}
        placeholder={mode === "test" ? tp("wp4_composer_placeholder_test", lang) : tp("wp4_composer_placeholder", lang)}
        aria-label={tp("wp4_composer_aria", lang)}
        onChange={(e) => setComposerDraft(e.target.value)}
        onKeyDown={onKey}
        data-testid="composer-input"
        title={buttonTitle(tp("wp4_composer_aria", lang), keymapChord("composer.focus"))}
      />
      <div className="rp-composer-actions">
        {mode === "working" ? (
          <button
            type="button"
            className="rp-btn"
            onClick={() => void cancelRequest()}
            data-testid="composer-cancel"
            title={buttonTitle(tp("wp4_composer_cancel", lang), keymapChord("shell.escape"))}
          >
            {tp("wp4_composer_cancel", lang)}
          </button>
        ) : (
          <button
            type="button"
            className="rp-btn"
            onClick={() => void send()}
            disabled={!text.trim()}
            data-testid="composer-send"
            title={buttonTitle(tp("wp4_composer_send", lang), keymapChord("composer.send"))}
          >
            {tp("wp4_composer_send", lang)}
          </button>
        )}
      </div>
    </div>
  );
}
