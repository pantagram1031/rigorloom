/**
 * WP5 registration: replaces the editor placeholder `pane:history` at default
 * order (100 < 1000), mounts the docked bottom `CompareTray` in `canvasBottom`,
 * and binds `history.export` (`Ctrl+E`, `Alt+V`).
 */
import { exportApplied } from "../actions";
import { H } from "../i18n/v2/history";
import { errorCodeMessage } from "../i18n/vocabulary";
import { registerCommand } from "../shell/commands";
import { bindKey } from "../shell/keymap";
import { overlayOpen } from "../shell/keys";
import { activeTabSessionId, getShell } from "../shell/shellState";
import { registerSlot } from "../shell/slots";
import { getState, headCandidate, showToast } from "../store";
import { CompareTray } from "./CompareTray";
import { HistoryPane } from "./HistoryPane";

let cleanup: (() => void) | null = null;

function currentExportRunId(): string | null {
  const sid = activeTabSessionId();
  if (!sid) return null;
  const state = getState();
  if (state.activeSessionId !== sid) return null;
  return state.applied?.sessionId === sid
    ? state.applied.runId
    : headCandidate(state)?.runId ?? null;
}

function canExportCurrent(): boolean {
  const shell = getShell();
  if (
    shell.paletteOpen ||
    shell.settingsOpen ||
    shell.appMenuOpen ||
    shell.tabListOpen ||
    shell.narrowDrawerOpen ||
    overlayOpen()
  ) {
    return false;
  }
  return currentExportRunId() !== null;
}

async function exportCurrentRevision(): Promise<boolean> {
  const runId = currentExportRunId();
  if (!runId) return false;
  if (await exportApplied(undefined, runId)) return true;
  const { exportError, language } = getState();
  if (exportError) showToast(errorCodeMessage(exportError.code, language), 3200);
  return false;
}

export function registerHistoryModule(): () => void {
  if (cleanup) return cleanup;
  const owner = { owner: "history" };
  const offs = [
    registerSlot("pane:history", HistoryPane, owner),
    registerSlot("canvasBottom", CompareTray, owner),
    bindKey("history.export", () => {
      void exportCurrentRevision();
    }, { when: canExportCurrent }),
    registerCommand({
      id: "history.export",
      title: (lang) => H.t("wp5_cmd_export_current", lang),
      group: "file",
      keyId: "history.export",
      when: () => currentExportRunId() !== null,
      run: () => {
        void exportCurrentRevision();
      },
    }),
  ];

  cleanup = () => {
    for (const off of offs.reverse()) off();
    cleanup = null;
  };
  return cleanup;
}

export function unregisterHistoryModule(): void {
  cleanup?.();
}

registerHistoryModule();
