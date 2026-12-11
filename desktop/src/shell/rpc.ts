/**
 * Shell calls that are not in `runtime.ts` (frozen after trust).
 *
 * The 문서 폴더 listing is served by `rt_workspace.register_routes` (WPS) at
 * `GET /api/workspace/list?path=<relative>` in browser mode, and by the native
 * Rust Tauri commands (`workspace_set_doc_folder`, `workspace_list`,
 * `workspace_resolve` in `src-tauri/src/workspace.rs`) in desktop mode.
 */
import { invoke } from "@tauri-apps/api/core";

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
  truncated?: boolean;
}

export type SetDocFolderResult =
  | { ok: true; docFolder: string | null }
  | { ok: false; error: { code: string; message: string } };

type RawListing = {
  ok?: boolean;
  root?: unknown;
  rootName?: unknown;
  path?: unknown;
  entries?: Array<{ name?: unknown; path?: unknown; relPath?: unknown; kind?: unknown }>;
  truncated?: unknown;
};

function parseListingBody(body: RawListing | null | undefined, requestedPath: string): WorkspaceListing | null {
  if (!body || body.ok === false || !Array.isArray(body.entries)) return null;
  const entries: WorkspaceEntry[] = [];
  for (const e of body.entries) {
    const rel = typeof e?.path === "string" ? e.path : typeof e?.relPath === "string" ? e.relPath : null;
    if (!e || typeof e.name !== "string" || rel === null || (e.kind !== "dir" && e.kind !== "file")) continue;
    entries.push({ name: e.name, path: rel, kind: e.kind });
  }
  return {
    root: String(body.root ?? body.rootName ?? ""),
    path: String(body.path ?? requestedPath),
    entries,
    truncated: body.truncated === true ? true : undefined,
  };
}

function parseRpcError(err: unknown): { code: string; message: string } {
  if (err && typeof err === "object") {
    const rec = err as { code?: unknown; message?: unknown; error?: { code?: unknown; message?: unknown } };
    if (rec.error && typeof rec.error === "object") {
      return {
        code: typeof rec.error.code === "string" ? rec.error.code : "invalid_doc_folder",
        message: typeof rec.error.message === "string" ? rec.error.message : "Could not set document folder",
      };
    }
    if (typeof rec.message === "string") {
      return {
        code: typeof rec.code === "string" ? rec.code : "invalid_doc_folder",
        message: rec.message,
      };
    }
  }
  if (typeof err === "string" && err.trim()) {
    return { code: "invalid_doc_folder", message: err };
  }
  return { code: "invalid_doc_folder", message: "Could not set document folder" };
}

/** Validate and save the 문서 폴더 through Tauri IPC or `POST /api/doc-folder`. */
export async function setDocFolder(path: string | null): Promise<SetDocFolderResult> {
  if (rt.isTauri()) {
    try {
      const body = (await invoke("workspace_set_doc_folder", { path })) as { ok?: boolean; docFolder?: unknown };
      if (body && body.ok !== false) {
        return {
          ok: true,
          docFolder: typeof body.docFolder === "string" ? body.docFolder : null,
        };
      }
      return { ok: false, error: parseRpcError(body) };
    } catch (err) {
      return { ok: false, error: parseRpcError(err) };
    }
  }
  try {
    const res = await fetch("/api/doc-folder", {
      method: "POST",
      headers: rt.tokenHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ path }),
    });
    const body = (await res.json().catch(() => null)) as {
      ok?: boolean;
      docFolder?: unknown;
      error?: { code?: unknown; message?: unknown };
    } | null;
    if (res.ok && body && body.ok !== false) {
      return {
        ok: true,
        docFolder: typeof body.docFolder === "string" ? body.docFolder : null,
      };
    }
    return { ok: false, error: parseRpcError(body) };
  } catch (err) {
    return { ok: false, error: parseRpcError(err) };
  }
}

export async function listWorkspace(path = ""): Promise<WorkspaceListing | null> {
  if (rt.isTauri()) {
    try {
      const body = (await invoke("workspace_list", {
        path: path || null,
        recursive: false,
      })) as RawListing;
      return parseListingBody(body, path);
    } catch {
      return null;
    }
  }
  try {
    const url = `/api/workspace/list${path ? `?path=${encodeURIComponent(path)}` : ""}`;
    const res = await fetch(url, { headers: rt.tokenHeaders() });
    if (!res.ok) return null;
    const body = (await res.json()) as RawListing;
    return parseListingBody(body, path);
  } catch {
    return null;
  }
}

/**
 * The absolute path of a file in the 문서 폴더, from the bridge or Rust backend.
 *
 * The listing names files relative to the folder; the 파일 pane never joins
 * that onto a folder name itself (finding 3: `rootName` is only the folder's
 * bare name, so the joined path was relative and opened whatever the runtime's
 * working directory held under that name). `workspace_resolve` /
 * `/api/workspace/resolve` walks the path inside the folder with the same
 * confinement as every workspace route and answers its absolute path, or nothing.
 */
export async function resolveWorkspaceFile(relPath: string): Promise<string | null> {
  if (rt.isTauri()) {
    try {
      const body = (await invoke("workspace_resolve", { path: relPath })) as { ok?: boolean; path?: unknown };
      return body && body.ok !== false && typeof body.path === "string" && body.path ? body.path : null;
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
