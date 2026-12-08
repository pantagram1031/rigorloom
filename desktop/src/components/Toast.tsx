/**
 * A transient confirmation, for changes that are visible everywhere and so
 * need no permanent chrome — the UI zoom level being the only current caller.
 */
import { useEffect } from "react";

import { useWorkspace } from "../store";
import { LiveRegion, recordToastAnnouncement } from "../ui";

export function Toast() {
  const toast = useWorkspace((s) => s.toast);
  useEffect(() => {
    if (toast?.text) {
      recordToastAnnouncement(toast.text, toast.at);
    }
  }, [toast?.text, toast?.at]);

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
