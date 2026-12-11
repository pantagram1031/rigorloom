//! Read-only, root-confined workspace folder commands for Rigorloom Desktop.
//!
//! Mirrors `runtime/scripts/rt_ui.py` (`doc_folder_refusal`, `system_folder_refusal`,
//! `set_doc_folder`) and `runtime/scripts/rt_workspace.py` (`resolve_confined_path`,
//! `WorkspaceService.list_entries`, `WorkspaceService.resolve_entry`).
//!
//! All commands here execute outside the `Sidecar` mutex in `main.rs` so folder
//! browsing never blocks while long-running agent runs or renders hold the
//! runtime lock.

use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{json, Value};
use tauri::AppHandle;

use crate::prefs;

pub const MAX_LIST_ENTRIES: usize = 1000;
pub const MAX_TREE_DEPTH: usize = 12;
pub const MAX_PATH_LENGTH: usize = 4096;

pub const SUPPORTED_EXTENSIONS: &[&str] = &[".docx", ".hwp", ".hwpx", ".md"];
const DOC_FOLDER_PREF_KEYS: &[&str] = &["docFolder", "documentsRoot"];
const WINDOWS_SYSTEM_FOLDERS: &[&str] = &[
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
];

const UNIFORM_NOT_FOUND_CODE: &str = "workspace_not_found";
const UNIFORM_NOT_FOUND_MESSAGE: &str = "requested workspace entry was not found";

fn uniform_not_found() -> Value {
    json!({
        "code": UNIFORM_NOT_FOUND_CODE,
        "message": UNIFORM_NOT_FOUND_MESSAGE,
    })
}

fn invalid_doc_folder(message: impl Into<String>) -> Value {
    json!({
        "code": "invalid_doc_folder",
        "message": message.into(),
    })
}

/// Strip Windows extended-length verbatim prefixes (`\\?\` and `\\?\UNC\`)
/// produced by `std::fs::canonicalize` so paths remain clean for display,
/// prefix comparisons, and sidecar `session/open` calls.
fn strip_verbatim_prefix(path: PathBuf) -> PathBuf {
    let raw = path.to_string_lossy();
    if let Some(rest) = raw.strip_prefix(r"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{rest}"));
    }
    if let Some(rest) = raw.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path
}

fn canonicalize_clean(path: &Path) -> Result<PathBuf, std::io::Error> {
    fs::canonicalize(path).map(strip_verbatim_prefix)
}

fn user_home_dir() -> Option<PathBuf> {
    #[cfg(windows)]
    {
        if let Some(profile) = std::env::var_os("USERPROFILE") {
            if !profile.is_empty() {
                return Some(PathBuf::from(profile));
            }
        }
        if let (Some(drive), Some(path)) = (std::env::var_os("HOMEDRIVE"), std::env::var_os("HOMEPATH")) {
            let mut combined = drive;
            combined.push(path);
            if !combined.is_empty() {
                return Some(PathBuf::from(combined));
            }
        }
        None
    }
    #[cfg(not(windows))]
    {
        std::env::var_os("HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
    }
}

fn is_windows_drive_prefix(s: &str) -> bool {
    let bytes = s.as_bytes();
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
}

fn is_windows_absolute_str(s: &str) -> bool {
    if s.starts_with(r"\\") {
        return true;
    }
    let bytes = s.as_bytes();
    bytes.len() >= 3
        && bytes[0].is_ascii_alphabetic()
        && bytes[1] == b':'
        && (bytes[2] == b'\\' || bytes[2] == b'/')
}

fn is_absolute_path_str(s: &str) -> bool {
    Path::new(s).is_absolute() || is_windows_absolute_str(s) || s.starts_with('/')
}

/// Normalize dot segments lexically without touching the filesystem, mirroring
/// `os.path.normpath` for both POSIX and Windows spellings so `/tmp` is still
/// recognized before macOS symlink resolution turns it into `/private/tmp`.
fn normalize_lexical(raw: &str) -> String {
    let s = raw.trim();
    if let Some(rest) = s.strip_prefix(r"\\") {
        let parts: Vec<&str> = rest.split(['\\', '/']).filter(|p| !p.is_empty()).collect();
        if parts.len() < 2 {
            return format!(r"\\{}", parts.join(r"\"));
        }
        let server = parts[0];
        let share = parts[1];
        let mut stack: Vec<&str> = Vec::new();
        for part in &parts[2..] {
            match *part {
                "." => {}
                ".." => {
                    stack.pop();
                }
                other => stack.push(other),
            }
        }
        if stack.is_empty() {
            return format!(r"\\{server}\{share}");
        }
        return format!(r"\\{server}\{share}\{}", stack.join(r"\"));
    }

    if is_windows_absolute_str(s) {
        let drive = &s[..2];
        let rest = &s[3..];
        let mut stack: Vec<&str> = Vec::new();
        for part in rest.split(['\\', '/']).filter(|p| !p.is_empty()) {
            match part {
                "." => {}
                ".." => {
                    stack.pop();
                }
                other => stack.push(other),
            }
        }
        if stack.is_empty() {
            return format!(r"{drive}\");
        }
        return format!(r"{drive}\{}", stack.join(r"\"));
    }

    if s.starts_with('/') {
        let mut stack: Vec<&str> = Vec::new();
        for part in s.split('/').filter(|p| !p.is_empty()) {
            match part {
                "." => {}
                ".." => {
                    stack.pop();
                }
                other => stack.push(other),
            }
        }
        if stack.is_empty() {
            return "/".to_string();
        }
        return format!("/{}", stack.join("/"));
    }

    s.to_string()
}

/// Mirrors `runtime/scripts/rt_ui.py:system_folder_refusal`.
///
/// Refuses filesystem/drive roots, any folder directly under a root (`/etc`,
/// `/tmp`, `/home`, `/usr`, `/var`, `C:\Users`), Windows system folders
/// (`Windows`, `Program Files`, `Program Files (x86)`, `ProgramData`) and
/// everything inside them, and UNC share roots (`\\nas\share`). A folder inside
/// a UNC share (`\\nas\share\docs`) is allowed.
pub fn system_folder_refusal_str(raw: &str) -> Option<&'static str> {
    let norm = normalize_lexical(raw);

    // UNC path: \\server\share[\sub...]
    if let Some(rest) = norm.strip_prefix(r"\\") {
        let parts: Vec<&str> = rest.split(['\\', '/']).filter(|p| !p.is_empty()).collect();
        if parts.len() <= 2 {
            return Some("a filesystem or drive root cannot be the document folder");
        }
        return None;
    }

    // Windows drive path: C:\...
    if is_windows_absolute_str(&norm) {
        let rest = &norm[3..];
        let below: Vec<&str> = rest.split(['\\', '/']).filter(|p| !p.is_empty()).collect();
        if below.is_empty() {
            return Some("a filesystem or drive root cannot be the document folder");
        }
        let first_lower = below[0].to_ascii_lowercase();
        if WINDOWS_SYSTEM_FOLDERS.contains(&first_lower.as_str()) {
            return Some("a Windows system folder cannot be the document folder");
        }
        if below.len() == 1 {
            return Some("a folder directly under the filesystem root cannot be the document folder");
        }
        return None;
    }

    // POSIX absolute path: /...
    if let Some(rest) = norm.strip_prefix('/') {
        let below: Vec<&str> = rest.split('/').filter(|p| !p.is_empty()).collect();
        if below.is_empty() {
            return Some("a filesystem or drive root cannot be the document folder");
        }
        if below.len() == 1 {
            return Some("a folder directly under the filesystem root cannot be the document folder");
        }
        return None;
    }

    None
}

/// Validate a candidate 문서 폴더 path against all rules in `rt_ui.py:doc_folder_refusal`.
pub fn validate_doc_folder(
    raw: &str,
    home_dir: Option<&Path>,
    store_roots: &[PathBuf],
) -> Result<PathBuf, String> {
    if raw.trim().is_empty() || raw.contains('\0') {
        return Err("the document folder must be a path".into());
    }
    if !is_absolute_path_str(raw) {
        return Err("the document folder must be an absolute path".into());
    }
    let given = PathBuf::from(raw);
    let folder = canonicalize_clean(&given)
        .map_err(|_| "the document folder does not exist".to_string())?;
    if !folder.is_dir() {
        return Err("the document folder is not a directory".into());
    }

    // Check both lexical spelling and canonicalized path (e.g. /tmp -> /private/tmp).
    let given_str = given.to_string_lossy();
    if let Some(why) = system_folder_refusal_str(&given_str) {
        return Err(why.into());
    }
    let folder_str = folder.to_string_lossy();
    if let Some(why) = system_folder_refusal_str(&folder_str) {
        return Err(why.into());
    }

    if let Some(home) = home_dir {
        if let Ok(home_resolved) = canonicalize_clean(home) {
            if folder == home_resolved {
                return Err("the whole home folder cannot be the document folder".into());
            }
        }
    }

    for store in store_roots {
        let store_resolved = canonicalize_clean(store).unwrap_or_else(|_| store.clone());
        if folder == store_resolved || folder.starts_with(&store_resolved) {
            return Err("the runtime's own store cannot be the document folder".into());
        }
    }

    Ok(folder)
}

fn is_supported_file_name(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    SUPPORTED_EXTENSIONS.iter().any(|ext| lower.ends_with(ext))
}

fn is_confined_visible_target(resolved_root: &Path, resolved_target: &Path) -> bool {
    let Ok(rel) = resolved_target.strip_prefix(resolved_root) else {
        return false;
    };
    for comp in rel.components() {
        let Some(part) = comp.as_os_str().to_str() else {
            return false;
        };
        if part.is_empty() || part.starts_with('.') || part.contains(':') {
            return false;
        }
    }
    true
}

/// Resolve `raw_rel` strictly inside `root`, returning a uniform not-found
/// error on any traversal, hidden segment, ADS, or symlink escape.
pub fn resolve_confined_path(
    root: &Path,
    raw_rel: Option<&str>,
    allow_root: bool,
) -> Result<PathBuf, Value> {
    let resolved_root = canonicalize_clean(root).map_err(|_| uniform_not_found())?;
    if !resolved_root.is_dir() {
        return Err(uniform_not_found());
    }

    let raw = match raw_rel {
        None | Some("") | Some(".") => {
            return if allow_root {
                Ok(resolved_root)
            } else {
                Err(uniform_not_found())
            };
        }
        Some(s) => s,
    };

    if raw.len() > MAX_PATH_LENGTH {
        return Err(uniform_not_found());
    }
    if raw.bytes().any(|b| b < 32 || b == 127) {
        return Err(uniform_not_found());
    }
    if raw.starts_with('/') || raw.starts_with('\\') || is_windows_drive_prefix(raw) {
        return Err(uniform_not_found());
    }

    let stripped = raw.trim_end_matches(['/', '\\']);
    if stripped.is_empty() {
        return if allow_root {
            Ok(resolved_root)
        } else {
            Err(uniform_not_found())
        };
    }

    let mut parts: Vec<&str> = Vec::new();
    for part in stripped.split(['/', '\\']) {
        if part.is_empty() || part == "." || part == ".." {
            return Err(uniform_not_found());
        }
        if part.starts_with('.') || part.contains(':') {
            return Err(uniform_not_found());
        }
        parts.push(part);
    }

    // Walk component-by-component, confining every symlink hop strictly inside root.
    let mut current = resolved_root.clone();
    for part in parts {
        let candidate = current.join(part);
        let meta = fs::symlink_metadata(&candidate).map_err(|_| uniform_not_found())?;
        if meta.file_type().is_symlink() {
            let resolved_hop = canonicalize_clean(&candidate).map_err(|_| uniform_not_found())?;
            if !is_confined_visible_target(&resolved_root, &resolved_hop) {
                return Err(uniform_not_found());
            }
            current = resolved_hop;
        } else {
            current = candidate;
        }
    }

    let final_path = canonicalize_clean(&current).map_err(|_| uniform_not_found())?;
    if !is_confined_visible_target(&resolved_root, &final_path) {
        return Err(uniform_not_found());
    }
    Ok(final_path)
}

fn safe_rel_posix(resolved_root: &Path, target: &Path) -> String {
    let Ok(rel) = target.strip_prefix(resolved_root) else {
        return String::new();
    };
    let parts: Vec<String> = rel
        .components()
        .filter_map(|c| c.as_os_str().to_str().map(|s| s.to_string()))
        .collect();
    parts.join("/")
}

fn format_mtime_utc(meta: &fs::Metadata) -> String {
    let secs = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs() as i64)
        .unwrap_or_else(|| {
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_secs() as i64)
                .unwrap_or(0)
        });
    // Civil date/time from Unix timestamp (Howard Hinnant's algorithm).
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    let hour = rem / 3600;
    let minute = (rem % 3600) / 60;
    let second = rem % 60;

    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = (yoe as i64) + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = y + if m <= 2 { 1 } else { 0 };
    format!("{year:04}-{m:02}-{d:02}T{hour:02}:{minute:02}:{second:02}Z")
}

fn entry_metadata(resolved_root: &Path, entry_path: &Path, meta: &fs::Metadata, is_dir: bool) -> Value {
    let name = entry_path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("")
        .to_string();
    let rel_posix = safe_rel_posix(resolved_root, entry_path);
    let mtime = format_mtime_utc(meta);
    if is_dir {
        json!({
            "name": name,
            "relPath": rel_posix,
            "kind": "dir",
            "mtimeUtc": mtime,
        })
    } else {
        let ext = entry_path
            .extension()
            .and_then(|e| e.to_str())
            .map(|e| format!(".{}", e.to_ascii_lowercase()))
            .unwrap_or_default();
        json!({
            "name": name,
            "relPath": rel_posix,
            "kind": "file",
            "extension": ext,
            "size": meta.len(),
            "mtimeUtc": mtime,
        })
    }
}

/// Core directory listing implementation, testable without a Tauri `AppHandle`.
pub fn list_entries_in_root(
    root: &Path,
    rel_path: Option<&str>,
    recursive: bool,
    max_depth: usize,
) -> Result<Value, Value> {
    let resolved_root = canonicalize_clean(root).map_err(|_| uniform_not_found())?;
    let target_dir = resolve_confined_path(&resolved_root, rel_path, true)?;
    if !target_dir.is_dir() {
        return Err(uniform_not_found());
    }

    let depth_limit = if recursive {
        max_depth.clamp(1, MAX_TREE_DEPTH)
    } else {
        1
    };

    let mut entries: Vec<Value> = Vec::new();
    let mut truncated = false;
    let mut visited_dirs: HashSet<PathBuf> = HashSet::new();

    #[allow(clippy::too_many_arguments)]
    fn walk(
        resolved_root: &Path,
        current_dir: &Path,
        depth: usize,
        depth_limit: usize,
        visited_dirs: &mut HashSet<PathBuf>,
        entries: &mut Vec<Value>,
        truncated: &mut bool,
    ) {
        let Ok(canon_dir) = canonicalize_clean(current_dir) else {
            return;
        };
        if !visited_dirs.insert(canon_dir) {
            return;
        }

        let Ok(read_dir) = fs::read_dir(current_dir) else {
            return;
        };

        let mut child_dirs: Vec<(String, PathBuf, fs::Metadata, bool)> = Vec::new();
        let mut child_files: Vec<(String, PathBuf, fs::Metadata)> = Vec::new();

        for item in read_dir.flatten() {
            let os_name = item.file_name();
            let Some(name) = os_name.to_str() else {
                continue;
            };
            if name.is_empty() || name.starts_with('.') || name.contains(':') {
                continue;
            }
            let item_path = current_dir.join(name);
            let Ok(lmeta) = fs::symlink_metadata(&item_path) else {
                continue;
            };

            if lmeta.file_type().is_symlink() {
                let Ok(resolved_item) = canonicalize_clean(&item_path) else {
                    continue;
                };
                if !is_confined_visible_target(resolved_root, &resolved_item) {
                    continue;
                }
                let Ok(meta) = fs::metadata(&resolved_item) else {
                    continue;
                };
                if meta.is_dir() {
                    // Include confined symlinked dir entry, but never recurse into it.
                    child_dirs.push((name.to_string(), item_path, meta, false));
                } else if meta.is_file() {
                    let resolved_name = resolved_item
                        .file_name()
                        .and_then(|n| n.to_str())
                        .unwrap_or("");
                    if is_supported_file_name(name) && is_supported_file_name(resolved_name) {
                        child_files.push((name.to_string(), item_path, meta));
                    }
                }
            } else if lmeta.is_dir() {
                child_dirs.push((name.to_string(), item_path, lmeta, true));
            } else if lmeta.is_file() && is_supported_file_name(name) {
                child_files.push((name.to_string(), item_path, lmeta));
            }
        }

        child_dirs.sort_by(|a, b| {
            a.0.to_lowercase()
                .cmp(&b.0.to_lowercase())
                .then_with(|| a.0.cmp(&b.0))
        });
        child_files.sort_by(|a, b| {
            a.0.to_lowercase()
                .cmp(&b.0.to_lowercase())
                .then_with(|| a.0.cmp(&b.0))
        });

        for (_name, dpath, meta, can_recurse) in child_dirs {
            if entries.len() >= MAX_LIST_ENTRIES {
                *truncated = true;
                return;
            }
            entries.push(entry_metadata(resolved_root, &dpath, &meta, true));
            if can_recurse && depth < depth_limit {
                walk(
                    resolved_root,
                    &dpath,
                    depth + 1,
                    depth_limit,
                    visited_dirs,
                    entries,
                    truncated,
                );
                if *truncated {
                    return;
                }
            }
        }

        for (_name, fpath, meta) in child_files {
            if entries.len() >= MAX_LIST_ENTRIES {
                *truncated = true;
                return;
            }
            entries.push(entry_metadata(resolved_root, &fpath, &meta, false));
        }
    }

    walk(
        &resolved_root,
        &target_dir,
        1,
        depth_limit,
        &mut visited_dirs,
        &mut entries,
        &mut truncated,
    );

    let root_name = resolved_root
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("")
        .to_string();

    Ok(json!({
        "ok": true,
        "rootName": root_name,
        "path": safe_rel_posix(&resolved_root, &target_dir),
        "entries": entries,
        "truncated": truncated,
        "supportedExtensions": SUPPORTED_EXTENSIONS,
    }))
}

/// Core file resolution implementation, testable without a Tauri `AppHandle`.
pub fn resolve_entry_in_root(root: &Path, rel_path: &str) -> Result<Value, Value> {
    let resolved_root = canonicalize_clean(root).map_err(|_| uniform_not_found())?;
    let target = resolve_confined_path(&resolved_root, Some(rel_path), false)?;
    let meta = fs::metadata(&target).map_err(|_| uniform_not_found())?;
    let name = target.file_name().and_then(|n| n.to_str()).unwrap_or("");
    if !meta.is_file() || !is_supported_file_name(name) {
        return Err(uniform_not_found());
    }
    Ok(json!({
        "ok": true,
        "path": target.to_string_lossy(),
        "entry": entry_metadata(&resolved_root, &target, &meta, false),
    }))
}

fn app_store_roots(app: &AppHandle) -> Vec<PathBuf> {
    let mut roots = vec![crate::default_root(app)];
    let loaded = prefs::load(app);
    if let Some(raw_root) = loaded.get("root").and_then(Value::as_str) {
        if !raw_root.trim().is_empty() {
            let p = PathBuf::from(raw_root);
            if !roots.contains(&p) {
                roots.push(p);
            }
        }
    }
    roots
}

fn active_doc_folder(app: &AppHandle) -> Option<PathBuf> {
    let loaded = prefs::load(app);
    let home = user_home_dir();
    let stores = app_store_roots(app);
    for key in DOC_FOLDER_PREF_KEYS {
        if let Some(raw) = loaded.get(*key).and_then(Value::as_str) {
            if !raw.trim().is_empty() {
                return validate_doc_folder(raw, home.as_deref(), &stores).ok();
            }
        }
    }
    None
}

// --- Tauri commands (outside Sidecar mutex) ---------------------------------

#[tauri::command]
pub fn workspace_set_doc_folder(app: AppHandle, path: Option<String>) -> Result<Value, Value> {
    let Some(raw) = path else {
        prefs::merge(&app, json!({ "docFolder": null, "documentsRoot": null }))
            .map_err(|e| invalid_doc_folder(e))?;
        return Ok(json!({ "ok": true, "docFolder": null }));
    };

    let home = user_home_dir();
    let stores = app_store_roots(&app);
    let folder = validate_doc_folder(&raw, home.as_deref(), &stores)
        .map_err(invalid_doc_folder)?;
    let folder_str = folder.to_string_lossy().into_owned();
    prefs::merge(
        &app,
        json!({ "docFolder": folder_str, "documentsRoot": null }),
    )
    .map_err(invalid_doc_folder)?;
    Ok(json!({ "ok": true, "docFolder": folder_str }))
}

#[tauri::command]
pub fn workspace_list(
    app: AppHandle,
    path: Option<String>,
    recursive: Option<bool>,
    max_depth: Option<usize>,
) -> Result<Value, Value> {
    let root = active_doc_folder(&app).ok_or_else(uniform_not_found)?;
    let rec = recursive.unwrap_or(false);
    let depth = max_depth.unwrap_or(if rec { MAX_TREE_DEPTH } else { 1 });
    list_entries_in_root(&root, path.as_deref(), rec, depth)
}

#[tauri::command]
pub fn workspace_resolve(app: AppHandle, path: String) -> Result<Value, Value> {
    let root = active_doc_folder(&app).ok_or_else(uniform_not_found)?;
    resolve_entry_in_root(&root, &path)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    static COUNTER: AtomicUsize = AtomicUsize::new(0);

    fn make_temp_dir(label: &str) -> PathBuf {
        let n = COUNTER.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir()
            .join(format!("rigorloom-ws-test-{}-{}-{n}", std::process::id(), label))
            .join("workspace");
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        canonicalize_clean(&dir).unwrap()
    }

    #[test]
    fn refuses_roots_direct_children_and_windows_system_folders() {
        let refused = [
            "/",
            "/etc",
            "/tmp",
            "/home",
            "/usr",
            "/var",
            r"C:\",
            r"D:\",
            r"C:\Users",
            r"C:\Windows",
            r"c:\windows\System32",
            r"C:\Program Files",
            r"C:\Program Files\Rigorloom",
            r"C:\Program Files (x86)\App",
            r"C:\ProgramData",
            r"C:\ProgramData\Microsoft\Windows",
            r"\\nas\share",
        ];
        for path in refused {
            assert!(
                system_folder_refusal_str(path).is_some(),
                "expected refusal for {path}"
            );
        }

        let allowed = [
            "/home/alice/Documents",
            r"C:\Users\example\Documents",
            r"D:\공문\2026",
            r"\\nas\share\문서",
        ];
        for path in allowed {
            assert!(
                system_folder_refusal_str(path).is_none(),
                "expected allowed for {path}, got {:?}",
                system_folder_refusal_str(path)
            );
        }
    }

    #[test]
    fn validates_doc_folder_against_home_and_runtime_store() {
        let base = make_temp_dir("validate");
        let home = base.join("home");
        let docs = home.join("Documents");
        let store = base.join("runtime-root");
        let store_sub = store.join("sessions");
        let file = docs.join("note.hwpx");
        fs::create_dir_all(&docs).unwrap();
        fs::create_dir_all(&store_sub).unwrap();
        fs::write(&file, b"PK").unwrap();

        assert!(validate_doc_folder("", Some(&home), &[store.clone()]).is_err());
        assert!(validate_doc_folder("relative/dir", Some(&home), &[store.clone()]).is_err());
        assert!(validate_doc_folder("/nonexistent/path/xyz", Some(&home), &[store.clone()]).is_err());
        assert!(validate_doc_folder(file.to_str().unwrap(), Some(&home), &[store.clone()]).is_err());
        assert!(validate_doc_folder(home.to_str().unwrap(), Some(&home), &[store.clone()]).is_err());
        assert!(validate_doc_folder(store.to_str().unwrap(), Some(&home), &[store.clone()]).is_err());
        assert!(validate_doc_folder(store_sub.to_str().unwrap(), Some(&home), &[store.clone()]).is_err());

        let ok = validate_doc_folder(docs.to_str().unwrap(), Some(&home), &[store.clone()]).unwrap();
        assert_eq!(ok, canonicalize_clean(&docs).unwrap());

        let _ = fs::remove_dir_all(base.parent().unwrap());
    }

    #[test]
    fn filters_hidden_files_and_unsupported_extensions_and_sorts_dirs_first() {
        let root = make_temp_dir("list");
        fs::create_dir_all(root.join("beta")).unwrap();
        fs::create_dir_all(root.join("Alpha")).unwrap();
        fs::create_dir_all(root.join(".hidden-dir")).unwrap();
        fs::write(root.join(".secret.hwpx"), b"PK").unwrap();
        fs::write(root.join("readme.txt"), b"nope").unwrap();
        fs::write(root.join("z.md"), b"# hi").unwrap();
        fs::write(root.join("A.HWPX"), b"PK").unwrap();
        fs::write(root.join("beta").join("nested.hwp"), b"hwp").unwrap();
        fs::write(root.join("beta").join("form.docx"), b"docx").unwrap();

        let res = list_entries_in_root(&root, None, false, 1).unwrap();
        let names: Vec<&str> = res["entries"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["name"].as_str().unwrap())
            .collect();
        assert_eq!(names, vec!["Alpha", "beta", "A.HWPX", "z.md"]);

        let sub = list_entries_in_root(&root, Some("beta"), false, 1).unwrap();
        let sub_paths: Vec<&str> = sub["entries"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["relPath"].as_str().unwrap())
            .collect();
        assert_eq!(sub_paths, vec!["beta/form.docx", "beta/nested.hwp"]);

        let resolved = resolve_entry_in_root(&root, "beta/nested.hwp").unwrap();
        assert_eq!(
            PathBuf::from(resolved["path"].as_str().unwrap()),
            canonicalize_clean(&root.join("beta").join("nested.hwp")).unwrap()
        );

        // Unsupported and hidden files return uniform workspace_not_found.
        for bad in ["readme.txt", ".secret.hwpx", ".hidden-dir", "../outside", "/etc/passwd", "C:\\Windows", "a:b.hwpx", "beta"] {
            let err = resolve_entry_in_root(&root, bad).unwrap_err();
            assert_eq!(err["code"], UNIFORM_NOT_FOUND_CODE, "for {bad}");
        }

        let _ = fs::remove_dir_all(root.parent().unwrap());
    }

    #[test]
    fn enforces_max_tree_depth_and_entry_cap() {
        let root = make_temp_dir("depth");
        let mut cur = root.clone();
        for i in 0..15 {
            cur = cur.join(format!("d{i:02}"));
            fs::create_dir_all(&cur).unwrap();
        }
        fs::write(cur.join("deep.md"), b"deep").unwrap();

        let res = list_entries_in_root(&root, None, true, 99).unwrap();
        let entries = res["entries"].as_array().unwrap();
        // MAX_TREE_DEPTH = 12 => d00..d11 (12 nested directories), d12..d14 and deep.md excluded.
        assert_eq!(entries.len(), MAX_TREE_DEPTH);

        let _ = fs::remove_dir_all(root.parent().unwrap());
    }

    #[cfg(unix)]
    #[test]
    fn rejects_escaping_dangling_and_hidden_symlinks() {
        use std::os::unix::fs::symlink;

        let base = make_temp_dir("symlink");
        let root = base.join("docs");
        let outside = base.join("outside");
        fs::create_dir_all(&root).unwrap();
        fs::create_dir_all(&outside).unwrap();
        fs::create_dir_all(root.join(".hidden")).unwrap();
        fs::create_dir_all(root.join("real_sub")).unwrap();

        fs::write(outside.join("leak.hwpx"), b"secret").unwrap();
        fs::write(root.join(".hidden").join("secret.md"), b"hidden").unwrap();
        fs::write(root.join("real_sub").join("ok.md"), b"ok").unwrap();

        symlink(outside.join("leak.hwpx"), root.join("escape.hwpx")).unwrap();
        symlink(&outside, root.join("escape_dir")).unwrap();
        symlink(root.join("does_not_exist.hwpx"), root.join("dangling.hwpx")).unwrap();
        symlink(root.join(".hidden").join("secret.md"), root.join("to_hidden.md")).unwrap();
        symlink(root.join("real_sub").join("ok.md"), root.join("confined_link.md")).unwrap();
        symlink(root.join("real_sub"), root.join("confined_dir_link")).unwrap();

        let res = list_entries_in_root(&root, None, true, 4).unwrap();
        let rels: Vec<&str> = res["entries"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["relPath"].as_str().unwrap())
            .collect();

        // Escaping, dangling, and hidden-target symlinks are omitted.
        assert!(!rels.contains(&"escape.hwpx"));
        assert!(!rels.contains(&"escape_dir"));
        assert!(!rels.contains(&"dangling.hwpx"));
        assert!(!rels.contains(&"to_hidden.md"));
        // Confined file symlink is included; confined dir symlink is included without recursing into it.
        assert!(rels.contains(&"confined_link.md"));
        assert!(rels.contains(&"confined_dir_link"));
        assert!(!rels.contains(&"confined_dir_link/ok.md"));
        assert!(rels.contains(&"real_sub/ok.md"));

        // Direct resolve of escaping/dangling/hidden symlinks returns uniform not-found.
        for bad in ["escape.hwpx", "escape_dir/leak.hwpx", "dangling.hwpx", "to_hidden.md"] {
            let err = resolve_entry_in_root(&root, bad).unwrap_err();
            assert_eq!(err["code"], UNIFORM_NOT_FOUND_CODE, "for {bad}");
        }
        assert!(resolve_entry_in_root(&root, "confined_link.md").is_ok());

        let _ = fs::remove_dir_all(base.parent().unwrap());
    }
}
