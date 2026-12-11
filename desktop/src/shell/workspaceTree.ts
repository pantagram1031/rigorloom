/**
 * Pure state transitions for the collapsible 문서 폴더 tree in `FilesPane`.
 *
 * Caps recursion depth (`MAX_TREE_DEPTH = 12`) and entry counts
 * (`MAX_LIST_ENTRIES = 1000`) to match `runtime/scripts/rt_workspace.py` and
 * `desktop/src-tauri/src/workspace.rs`.
 */
import type { WorkspaceEntry } from "./rpc";

export const MAX_TREE_DEPTH = 12;
export const MAX_LIST_ENTRIES = 1000;

export interface WorkspaceTreeState {
  expanded: ReadonlySet<string>;
  childrenByPath: Readonly<Record<string, WorkspaceEntry[]>>;
  loadingDirs: ReadonlySet<string>;
}

export function createEmptyTreeState(): WorkspaceTreeState {
  return {
    expanded: new Set<string>(),
    childrenByPath: {},
    loadingDirs: new Set<string>(),
  };
}

/** Filter a directory listing to directories and openable files, capped at `MAX_LIST_ENTRIES`. */
export function filterTreeEntries(
  entries: readonly WorkspaceEntry[],
  isOpenableFile: (name: string) => boolean,
): WorkspaceEntry[] {
  const out: WorkspaceEntry[] = [];
  for (const e of entries) {
    if (out.length >= MAX_LIST_ENTRIES) break;
    if (e.kind === "dir" || isOpenableFile(e.name)) {
      out.push(e);
    }
  }
  return out;
}

/**
 * Toggle a directory node open or closed. Returns the updated tree state and
 * whether the caller should lazily fetch children for `relPath`.
 */
export function toggleTreeDir(
  state: WorkspaceTreeState,
  relPath: string,
  depth: number,
): { next: WorkspaceTreeState; shouldLoad: boolean } {
  const expanded = new Set(state.expanded);
  if (expanded.has(relPath)) {
    expanded.delete(relPath);
    return {
      next: { ...state, expanded },
      shouldLoad: false,
    };
  }
  expanded.add(relPath);
  const canLoad = depth < MAX_TREE_DEPTH;
  const alreadyLoaded = Object.prototype.hasOwnProperty.call(state.childrenByPath, relPath);
  const alreadyLoading = state.loadingDirs.has(relPath);
  if (canLoad && !alreadyLoaded && !alreadyLoading) {
    const loadingDirs = new Set(state.loadingDirs);
    loadingDirs.add(relPath);
    return {
      next: { ...state, expanded, loadingDirs },
      shouldLoad: true,
    };
  }
  return {
    next: { ...state, expanded },
    shouldLoad: false,
  };
}

/** Record the resolved children for a directory (clearing its loading flag). */
export function finishTreeDirLoad(
  state: WorkspaceTreeState,
  relPath: string,
  entries: WorkspaceEntry[] | null,
): WorkspaceTreeState {
  const loadingDirs = new Set(state.loadingDirs);
  loadingDirs.delete(relPath);
  if (entries === null) {
    return { ...state, loadingDirs };
  }
  return {
    ...state,
    loadingDirs,
    childrenByPath: {
      ...state.childrenByPath,
      [relPath]: entries,
    },
  };
}
