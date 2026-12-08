/**
 * A transient confirmation, for changes that are visible everywhere and so
 * need no permanent chrome — the UI zoom level being the only current caller.
 */
import { useEffect } from "react";

import { useWorkspace } from "../store";
import { LiveRegion, recordToastAnnouncement } from "../ui";

export interface ToastProps {
  /**
   * Keep the `role="status"` live container permanently mounted (WCAG 4.1.3 /
   * ARIA22). Pass `false` only in the frozen v1 `LegacyApp` shell, whose DOM
   * and computed grid rows must match `tests/fixtures/v1_main_ui_dist/`.
   */
  persistent?: boolean;
}

export function Toast({ persistent = true }: ToastProps = {}) {
  const toast = useWorkspace((s) => s.toast);
  useEffect(() => {
    if (toast?.text) {
      recordToastAnnouncement(toast.text, toast.at);
    }
  }, [toast?.text, toast?.at]);

  if (!persistent) {
    if (!toast) return null;
    return (
      <div className="toast" role="status" aria-live="polite" data-testid="toast">
        {toast.text}
      </div>
    );
  }

  return (
    <LiveRegion mode="status" className="rl-toast-live" data-testid="toast-live-region">
      {toast ? (
        <div className="toast" data-testid="toast">
          {toast.text}
        </div>
      ) : null}
    </LiveRegion>
  );
}
