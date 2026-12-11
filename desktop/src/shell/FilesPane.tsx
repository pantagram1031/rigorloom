/**
 * 파일 pane: 열린 문서, the 문서 폴더 tree (when the workspace listing is
 * served), and 예시 양식. A single click opens an italic preview tab that the
 * next click reuses; double-click or Enter pins it (J1 §3 IA).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { S } from "../i18n/v2/shell";
import * as rt from "../runtime";
import { showToast, useWorkspace } from "../store";
import type { UiLanguage } from "../i18n/vocabulary";
import type { SlotProps } from "./slots";
import { corpusFormDisplayInfo, filterCorpusEntries, isHwpBackendAvailable } from "../workspace/openHelpers";
import { docTitle } from "./docInfo";
import { isOpenable, openSample, pickFolder } from "./open";
import { FileName, Icon } from "./parts";
import { listWorkspace, resolveWorkspaceFile, type WorkspaceEntry, type WorkspaceListing } from "./rpc";
import { getShell, useShell } from "./shellState";
import { activateTab, openDocumentPath, pinTab } from "./tabs";
import { TID } from "./testids";
import {
  createEmptyTreeState,
  filterTreeEntries,
  finishTreeDirLoad,
  MAX_TREE_DEPTH,
  toggleTreeDir,
  type WorkspaceTreeState,
} from "./workspaceTree";

/** Open a 문서 폴더 file by the absolute path the bridge or Rust backend resolved for it. */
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
  const [tree, setTree] = useState<WorkspaceTreeState>(() => createEmptyTreeState());
  const treeRef = useRef<WorkspaceTreeState>(tree);
  treeRef.current = tree;
  const [refreshKey, setRefreshKey] = useState(0);
  const genRef = useRef(0);
  const tauri = rt.isTauri();

  useEffect(() => {
    const gen = (genRef.current += 1);
    let live = true;
    const empty = createEmptyTreeState();
    treeRef.current = empty;
    setTree(empty);
    void listWorkspace("").then((l) => {
      if (live && genRef.current === gen) {
        setListing(l);
      }
    });
    return () => {
      live = false;
    };
  }, [docFolder, refreshKey]);

  const handleToggleDir = useCallback((relPath: string, depth: number) => {
    const { next, shouldLoad } = toggleTreeDir(treeRef.current, relPath, depth);
    treeRef.current = next;
    setTree(next);
    if (!shouldLoad) return;
    const gen = genRef.current;
    void listWorkspace(relPath).then((sub) => {
      if (genRef.current !== gen) return;
      const entries = sub ? filterTreeEntries(sub.entries, isOpenable) : null;
      setTree((prev) => {
        const updated = finishTreeDirLoad(prev, relPath, entries);
        treeRef.current = updated;
        return updated;
      });
    });
  }, []);

  const rootEntries = useMemo(
    () => (listing ? filterTreeEntries(listing.entries, isOpenable) : []),
    [listing],
  );

  const docs = tabs.filter((t) => t.kind === "doc");

  function renderTreeNodes(entries: readonly WorkspaceEntry[], depth: number) {
    return entries.map((e) => {
      const indentPx = 12 + depth * 14;
      if (e.kind === "dir") {
        const isExpanded = tree.expanded.has(e.path);
        const isLoading = tree.loadingDirs.has(e.path);
        const children = tree.childrenByPath[e.path];
        const canRecurse = depth < MAX_TREE_DEPTH;
        return (
          <li key={e.path} role="treeitem" aria-expanded={isExpanded}>
            <button
              type="button"
              className="sh-tree-row"
              data-kind="dir"
              data-path={e.path}
              data-expanded={isExpanded ? "true" : undefined}
              style={{ paddingLeft: `${indentPx}px` }}
              onClick={() => handleToggleDir(e.path, depth)}
            >
              <span className="sh-tree-chevron" aria-hidden="true">
                <Icon name={isExpanded ? "chevronDown" : "chevronRight"} size={12} />
              </span>
              <FileName name={e.name} />
            </button>
            {isExpanded && canRecurse ? (
              isLoading ? (
                <p className="sh-tree-empty" style={{ paddingLeft: `${indentPx + 18}px` }}>
                  {S.t("shell_files_loading", lang)}
                </p>
              ) : children && children.length > 0 ? (
                <ul className="sh-tree" role="group">
                  {renderTreeNodes(children, depth + 1)}
                </ul>
              ) : children ? (
                <p className="sh-tree-empty" style={{ paddingLeft: `${indentPx + 18}px` }}>
                  {S.t("shell_files_empty", lang)}
                </p>
              ) : null
            ) : null}
          </li>
        );
      }
      return (
        <li key={e.path} role="treeitem">
          <button
            type="button"
            className="sh-tree-row"
            data-kind="file"
            data-path={e.path}
            style={{ paddingLeft: `${indentPx}px` }}
            onClick={() => void openWorkspaceFile(e.path, e.name, lang)}
            onDoubleClick={() => pinTab(getShell().activeTab)}
          >
            <span className="sh-tree-spacer" aria-hidden="true" />
            <FileName name={e.name} />
          </button>
        </li>
      );
    });
  }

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
            <h3 className="sh-tree-head" title={docFolder ?? listing.root}>
              {S.t("shell_files_doc_folder", lang)}
            </h3>
            <div className="sh-tree-actions">
              {tauri ? (
                <button
                  type="button"
                  className="sh-tree-action"
                  aria-label={S.t("shell_files_change_folder", lang)}
                  title={S.t("shell_files_change_folder", lang)}
                  data-testid="files-change-folder"
                  onClick={() => void pickFolder()}
                >
                  <Icon name="folder" size={14} />
                </button>
              ) : null}
              <button
                type="button"
                className="sh-tree-action"
                aria-label={S.t("shell_files_refresh", lang)}
                title={S.t("shell_files_refresh", lang)}
                data-testid="files-refresh"
                onClick={() => setRefreshKey((k) => k + 1)}
              >
                <Icon name="refresh" size={14} />
              </button>
            </div>
          </div>
          {rootEntries.length === 0 ? (
            <p className="sh-tree-empty">{S.t("shell_files_empty", lang)}</p>
          ) : (
            <ul className="sh-tree" role="tree" data-testid="files-doc-tree">
              {renderTreeNodes(rootEntries, 0)}
            </ul>
          )}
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
