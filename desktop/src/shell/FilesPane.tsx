/**
 * 파일 pane: 열린 문서, the 문서 폴더 tree (when the workspace listing is
 * served), and 예시 양식. A single click opens an italic preview tab that the
 * next click reuses; double-click or Enter pins it (J1 §3 IA).
 */
import { useEffect, useMemo, useState } from "react";

import { S } from "../i18n/v2/shell";
import { showToast, useWorkspace } from "../store";
import type { UiLanguage } from "../i18n/vocabulary";
import type { SlotProps } from "./slots";
import { corpusFormDisplayInfo, filterCorpusEntries, isHwpBackendAvailable } from "../workspace/openHelpers";
import { docTitle } from "./docInfo";
import { isOpenable, openSample } from "./open";
import { FileName, Icon } from "./parts";
import { listWorkspace, resolveWorkspaceFile, type WorkspaceListing } from "./rpc";
import { getShell, useShell } from "./shellState";
import { activateTab, openDocumentPath, pinTab } from "./tabs";
import { TID } from "./testids";

/** Compute the parent relative path for a `/`-separated workspace path. */
export function parentWorkspacePath(relPath: string): string {
  const clean = relPath.replace(/\/+$/, "");
  const idx = clean.lastIndexOf("/");
  return idx >= 0 ? clean.slice(0, idx) : "";
}

/** Open a 문서 폴더 file by the absolute path the bridge resolved for it. */
async function openWorkspaceFile(relPath: string, name: string, lang: UiLanguage): Promise<void> {
  const path = await resolveWorkspaceFile(relPath);
  if (path === null) {
    // Gone, moved out of the folder, or no longer a document.
    showToast(`${name} · ${S.t("shell_tab_failed", lang)}`, 2400);
    return;
  }
  await openDocumentPath(path, { name, preview: true });
}

export function FilesPane(_props: SlotProps) {
  const lang = useWorkspace((s) => s.language);
  const tabs = useShell((s) => s.tabs);
  const active = useShell((s) => s.activeTab);
  const docFolder = useShell((s) => s.docFolder);
  const corpus = useWorkspace((s) => s.corpusFiles);
  const capabilities = useWorkspace((s) => s.capabilities);
  const workspace = useWorkspace((s) => s);
  const samples = useMemo(() => filterCorpusEntries(corpus, isHwpBackendAvailable(capabilities)), [corpus, capabilities]);
  const [listing, setListing] = useState<WorkspaceListing | null>(null);
  const [currentPath, setCurrentPath] = useState("");
  const [refreshNonce, setRefreshNonce] = useState(0);

  useEffect(() => {
    setCurrentPath("");
  }, [docFolder]);

  useEffect(() => {
    let live = true;
    void listWorkspace(currentPath).then(async (l) => {
      if (!live) return;
      if (l === null && currentPath !== "") {
        const rootListing = await listWorkspace("");
        if (!live) return;
        setCurrentPath("");
        setListing(rootListing);
        return;
      }
      setListing(l);
    });
    return () => {
      live = false;
    };
  }, [docFolder, currentPath, refreshNonce]);

  const docs = tabs.filter((t) => t.kind === "doc");
  const visibleEntries = useMemo(
    () => (listing ? listing.entries.filter((e) => e.kind === "dir" || isOpenable(e.name)) : []),
    [listing],
  );
  const breadcrumb = listing?.path ? listing.path.split("/").filter(Boolean).join(" / ") : "";

  return (
    <div className="sh-files" data-testid={TID.filesPane}>
      <h3 className="sh-tree-head">{S.t("shell_files_open_docs", lang)}</h3>
      <ul className="sh-tree" role="tree">
        {docs.map((t) =>
          t.kind === "doc" ? (
            <li key={t.id} role="treeitem" aria-selected={t.id === active}>
              <button type="button" className="sh-tree-row" data-selected={t.id === active || undefined} onClick={() => activateTab(t.id)}>
                <FileName name={docTitle(workspace, t.sessionId)} />
              </button>
            </li>
          ) : null,
        )}
      </ul>

      {listing ? (
        <>
          <div className="sh-tree-head-row">
            <h3 className="sh-tree-head" title={listing.root}>{S.t("shell_files_doc_folder", lang)}</h3>
            <button
              type="button"
              className="sh-tree-refresh"
              data-testid="files-refresh"
              aria-label={S.t("shell_files_refresh", lang)}
              title={S.t("shell_files_refresh", lang)}
              onClick={() => setRefreshNonce((n) => n + 1)}
            >
              <Icon name="refresh" size={14} />
            </button>
          </div>
          {breadcrumb ? (
            <div className="sh-tree-crumb sh-mono" data-testid="files-breadcrumb" title={breadcrumb}>
              <Icon name="folder" size={13} />
              <span className="sh-tree-crumb-text">{breadcrumb}</span>
            </div>
          ) : null}
          <ul className="sh-tree" role="tree" data-testid="files-folder-tree">
            {listing.path ? (
              <li key="..parent" role="treeitem">
                <button
                  type="button"
                  className="sh-tree-row sh-tree-row--parent"
                  data-kind="parent"
                  data-testid="files-parent"
                  onClick={() => setCurrentPath(parentWorkspacePath(listing.path))}
                >
                  <Icon name="folderUp" size={14} />
                  <span className="sh-fname">.. ({S.t("shell_files_parent", lang)})</span>
                </button>
              </li>
            ) : null}
            {visibleEntries.map((e) => (
              <li key={e.path} role="treeitem">
                <button
                  type="button"
                  className="sh-tree-row"
                  data-kind={e.kind}
                  data-path={e.path}
                  onClick={() => {
                    if (e.kind === "dir") {
                      setCurrentPath(e.path);
                    } else {
                      void openWorkspaceFile(e.path, e.name, lang);
                    }
                  }}
                  onDoubleClick={() => {
                    if (e.kind === "file") pinTab(getShell().activeTab);
                  }}
                >
                  {e.kind === "dir" ? (
                    <>
                      <span className="sh-tree-row-main">
                        <Icon name="folder" size={14} />
                        <FileName name={e.name} />
                      </span>
                      <span className="sh-tree-row-chev">
                        <Icon name="chevronRight" size={13} />
                      </span>
                    </>
                  ) : (
                    <FileName name={e.name} />
                  )}
                </button>
              </li>
            ))}
          </ul>
          {visibleEntries.length === 0 ? (
            <p className="sh-tree-empty">{S.t("shell_files_empty", lang)}</p>
          ) : null}
        </>
      ) : null}

      <h3 className="sh-tree-head">{S.t("shell_files_samples", lang)}</h3>
      <ul className="sh-tree" role="tree">
        {samples.map((entry) => {
          const info = corpusFormDisplayInfo(entry, lang);
          return (
            <li key={entry.path} role="treeitem">
              <button type="button" className="sh-tree-row" onClick={() => void openSample(entry)} title={info.filename}>
                <span className="sh-fname">{info.title}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
