/**
 * Shell calls that are not in `runtime.ts` (frozen after trust).
 *
 * The 문서 폴더 listing is served by `rt_workspace.register_routes` (WPS) at
 * `GET /api/workspace/list?path=<relative>`; until that module lands the route
 * answers 404 and the 파일 pane leaves the section out rather than guessing.
 */
import * as rt from "../runtime";

export interface WorkspaceEntry {
  name: string;
  /** Path relative to the listing root, `/`-separated. */
  path: string;
  kind: "dir" | "file";
}

export interface WorkspaceListing {
  root: string;
  path: string;
  entries: WorkspaceEntry[];
}

type RawWorkspaceEntry = { name?: unknown; path?: unknown; relPath?: unknown; kind?: unknown };
type RawWorkspaceList = { ok?: boolean; root?: unknown; rootName?: unknown; path?: unknown; entries?: RawWorkspaceEntry[] };

function parseWorkspaceListing(body: RawWorkspaceList | null | undefined, fallbackPath: string): WorkspaceListing | null {
  if (!body || body.ok === false || !Array.isArray(body.entries)) return null;
  const entries: WorkspaceEntry[] = [];
  for (const e of body.entries) {
    const rel = typeof e?.path === "string" ? e.path : typeof e?.relPath === "string" ? e.relPath : null;
    if (!e || typeof e.name !== "string" || rel === null || (e.kind !== "dir" && e.kind !== "file")) continue;
    entries.push({ name: e.name, path: rel, kind: e.kind });
  }
  return {
    root: String(body.root ?? body.rootName ?? ""),
    path: String(body.path ?? fallbackPath),
    entries,
  };
}

export async function listWorkspace(path = ""): Promise<WorkspaceListing | null> {
  if (rt.isTauri()) {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const body = await invoke<RawWorkspaceList>("workspace_list", { path: path || null });
      return parseWorkspaceListing(body, path);
    } catch {
      return null;
    }
  }
  try {
    const url = `/api/workspace/list${path ? `?path=${encodeURIComponent(path)}` : ""}`;
    const res = await fetch(url, { headers: rt.tokenHeaders() });
    if (!res.ok) return null;
    // rt_workspace (WPS) answers `rootName` and per-entry `relPath`.
    const body = (await res.json()) as RawWorkspaceList;
    return parseWorkspaceListing(body, path);
  } catch {
    return null;
  }
}

/**
 * The absolute path of a file in the 문서 폴더, from the bridge or Tauri IPC.
 *
 * The listing names files relative to the folder; the 파일 pane never joins
 * that onto a folder name itself (finding 3: `rootName` is only the folder's
 * bare name, so the joined path was relative and opened whatever the runtime's
 * working directory held under that name). `/api/workspace/resolve` (and
 * Tauri's `workspace_resolve`) walks the path inside the folder with the same
 * confinement as every workspace route and answers its absolute path, or nothing.
 */
export async function resolveWorkspaceFile(relPath: string): Promise<string | null> {
  if (rt.isTauri()) {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const body = await invoke<{ ok?: boolean; path?: unknown }>("workspace_resolve", { path: relPath });
      return body?.ok !== false && typeof body?.path === "string" && body.path ? body.path : null;
    } catch {
      return null;
    }
  }
  try {
    const res = await fetch("/api/workspace/resolve", {
      method: "POST",
      headers: rt.tokenHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ path: relPath }),
    });
    if (!res.ok) return null;
    const body = (await res.json()) as { ok?: boolean; path?: unknown };
    return body.ok !== false && typeof body.path === "string" && body.path ? body.path : null;
  } catch {
    return null;
  }
}
