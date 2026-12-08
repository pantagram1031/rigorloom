import { useSyncExternalStore } from "react";

import {
  getAnnouncerState,
  subscribeAnnouncer,
} from "./announcerStore";
import { LiveRegion } from "./LiveRegion";

export {
  announce,
  clearAnnouncements,
  getAnnouncerState,
  recordToastAnnouncement,
  subscribeAnnouncer,
  type AnnounceOptions,
  type AnnouncerChannelState,
  type AnnouncerPoliteness,
  type AnnouncerState,
} from "./announcerStore";

/**
 * Persistent off-screen announcer region mounted at the application shell root.
 * Exposes pre-mounted polite (`role="status"`) and assertive (`role="alert"`)
 * live regions for non-visual or pulse-only feedback (e.g. Ctrl+S).
 */
export function Announcer() {
  const snap = useSyncExternalStore(
    subscribeAnnouncer,
    getAnnouncerState,
    getAnnouncerState,
  );

  return (
    <div className="rl-announcer" data-testid="announcer">
      <LiveRegion mode="status" visuallyHidden data-testid="announcer-polite">
        {snap.polite.text}
      </LiveRegion>
      <LiveRegion mode="alert" visuallyHidden data-testid="announcer-assertive">
        {snap.assertive.text}
      </LiveRegion>
    </div>
  );
}
