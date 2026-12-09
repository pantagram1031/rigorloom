//! Read-only, root-confined workspace folder IPC for Tauri desktop mode.
//!
//! Mirrors the path confinement and uniform-error invariants of
//! `runtime/scripts/rt_workspace.py`:
//! - Strictly read-only: only directory listing and openable-file resolution.
//! - Path confinement: rejects `..`, `.`, dotfiles, absolute POSIX/Windows
//!   paths, drive letters, UNC paths, NUL/control characters, `:` (NTFS ADS),
//!   and symlinks that dangle, escape `docFolder`, or point to hidden segments.
//! - Uniform not-found error: missing paths, traversal attempts, symlink
//!   escapes, dotfiles, and unsupported files all return the exact same error.

use std::cmp::Ordering;
use std::path::{Component, Path, PathBuf};

#[cfg(not(workspace_standalone_test))]
use serde::Serialize;
#[cfg(not(workspace_standalone_test))]
use tauri::AppHandle;

#[cfg(not(workspace_standalone_test))]
use crate::prefs;

const MAX_PATH_LENGTH: usize = 4096;
const MAX_LIST_ENTRIES: usize = 1000;
const SUPPORTED_EXTENSIONS: &[&str] = &["hwp", "hwpx", "docx", "md"];

const UNIFORM_NOT_FOUND_CODE: &str = "workspace_not_found";
const UNIFORM_NOT_FOUND_MESSAGE: &str = "requested workspace entry was not found";

#[derive(Debug, Clone, PartialEq, Eq)]
#[cfg_attr(not(workspace_standalone_test), derive(Serialize))]
pub struct WorkspaceError {
    pub code: &'static str,
    pub message: &'static str,
}

fn not_found() -> WorkspaceError {
    WorkspaceError {
        code: UNIFORM_NOT_FOUND_CODE,
        message: UNIFORM_NOT_FOUND_MESSAGE,
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
#[cfg_attr(not(workspace_standalone_test), derive(Serialize))]
#[cfg_attr(not(workspace_standalone_test), serde(rename_all = "camelCase"))]
pub struct WorkspaceEntry {
    pub name: String,
    pub rel_path: String,
    pub kind: &'static str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
#[cfg_attr(not(workspace_standalone_test), derive(Serialize))]
#[cfg_attr(not(workspace_standalone_test), serde(rename_all = "camelCase"))]
pub struct WorkspaceListResult {
    pub ok: bool,
    pub root_name: String,
    pub path: String,
    pub entries: Vec<WorkspaceEntry>,
    pub truncated: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
#[cfg_attr(not(workspace_standalone_test), derive(Serialize))]
#[cfg_attr(not(workspace_standalone_test), serde(rename_all = "camelCase"))]
pub struct WorkspaceResolveResult {
    pub ok: bool,
    pub path: String,
}

fn is_supported_file_name(name: &str) -> bool {
    let Some(ext) = Path::new(name).extension().and_then(|e| e.to_str()) else {
        return false;
    };
    let lower = ext.to_ascii_lowercase();
    SUPPORTED_EXTENSIONS.iter().any(|&allowed| allowed == lower)
}

fn has_windows_drive_prefix(raw: &str) -> bool {
    let bytes = raw.as_bytes();
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
}

fn is_confined_visible_target(resolved_root: &Path, resolved_target: &Path) -> bool {
    let Ok(rel) = resolved_target.strip_prefix(resolved_root) else {
        return false;
    };
    for comp in rel.components() {
        match comp {
            Component::Normal(os_part) => {
                let Some(part) = os_part.to_str() else {
                    return false;
                };
                if part.is_empty() || part.starts_with('.') || part.contains(':') {
                    return false;
                }
            }
            _ => return false,
        }
    }
    true
}

fn safe_rel_posix(resolved_root: &Path, target: &Path) -> Result<String, WorkspaceError> {
    let rel = target.strip_prefix(resolved_root).map_err(|_| not_found())?;
    let mut parts = Vec::new();
    for comp in rel.components() {
        match comp {
            Component::Normal(os_part) => {
                let part = os_part.to_str().ok_or_else(not_found)?;
                parts.push(part);
            }
            _ => return Err(not_found()),
        }
    }
    Ok(parts.join("/"))
}

#[cfg_attr(not(windows), allow(dead_code))]
fn strip_windows_verbatim_str(raw: &str) -> String {
    if let Some(stripped) = raw.strip_prefix(r"\\?\UNC\") {
        return format!(r"\\{stripped}");
    }
    if let Some(stripped) = raw.strip_prefix(r"\\?\") {
        return stripped.to_string();
    }
    raw.to_string()
}

fn strip_windows_verbatim(path: &Path) -> String {
    let raw = path.to_string_lossy();
    #[cfg(windows)]
    {
        return strip_windows_verbatim_str(&raw);
    }
    #[cfg(not(windows))]
    {
        raw.into_owned()
    }
}

pub fn resolve_confined_path(
    root: &Path,
    raw_rel: Option<&str>,
    allow_root: bool,
) -> Result<PathBuf, WorkspaceError> {
    let resolved_root = std::fs::canonicalize(root).map_err(|_| not_found())?;
    if !resolved_root.is_dir() {
        return Err(not_found());
    }

    let Some(raw) = raw_rel else {
        return if allow_root {
            Ok(resolved_root)
        } else {
            Err(not_found())
        };
    };

    if raw.is_empty() || raw == "." {
        return if allow_root {
            Ok(resolved_root)
        } else {
            Err(not_found())
        };
    }

    if raw.len() > MAX_PATH_LENGTH {
        return Err(not_found());
    }

    if raw.bytes().any(|b| b == 0 || b < 32 || b == 127) {
        return Err(not_found());
    }

    if raw.starts_with('/') || raw.starts_with('\\') || has_windows_drive_prefix(raw) {
        return Err(not_found());
    }

    let stripped = raw.trim_end_matches(|c| c == '/' || c == '\\');
    if stripped.is_empty() {
        return if allow_root {
            Ok(resolved_root)
        } else {
            Err(not_found())
        };
    }

    let mut parts = Vec::new();
    for part in stripped.split(|c| c == '/' || c == '\\') {
        if part.is_empty() {
            continue;
        }
        if part == "." || part == ".." || part.starts_with('.') || part.contains(':') {
            return Err(not_found());
        }
        parts.push(part);
    }
    if parts.is_empty() {
        return Err(not_found());
    }

    let mut current = resolved_root.clone();
    for part in parts {
        let candidate = current.join(part);
        let meta = std::fs::symlink_metadata(&candidate).map_err(|_| not_found())?;
        if meta.file_type().is_symlink() {
            let resolved_hop = std::fs::canonicalize(&candidate).map_err(|_| not_found())?;
            if !is_confined_visible_target(&resolved_root, &resolved_hop) {
                return Err(not_found());
            }
            current = resolved_hop;
        } else {
            current = candidate;
        }
    }

    let final_path = std::fs::canonicalize(&current).map_err(|_| not_found())?;
    if !is_confined_visible_target(&resolved_root, &final_path) {
        return Err(not_found());
    }
    Ok(final_path)
}

fn cmp_names(a: &str, b: &str) -> Ordering {
    a.to_lowercase()
        .cmp(&b.to_lowercase())
        .then_with(|| a.cmp(b))
}

pub fn list_entries(
    root: &Path,
    raw_rel: Option<&str>,
) -> Result<WorkspaceListResult, WorkspaceError> {
    let resolved_root = std::fs::canonicalize(root).map_err(|_| not_found())?;
    if !resolved_root.is_dir() {
        return Err(not_found());
    }

    let target_dir = resolve_confined_path(&resolved_root, raw_rel, true)?;
    if !target_dir.is_dir() {
        return Err(not_found());
    }

    let dir_iter = std::fs::read_dir(&target_dir).map_err(|_| not_found())?;
    let mut dirs: Vec<(String, String)> = Vec::new();
    let mut files: Vec<(String, String)> = Vec::new();

    for entry_res in dir_iter {
        let Ok(entry) = entry_res else {
            continue;
        };
        let os_name = entry.file_name();
        let Some(name) = os_name.to_str() else {
            continue;
        };
        if name.is_empty() || name.starts_with('.') || name.contains(':') {
            continue;
        }

        let item_path = target_dir.join(name);
        let Ok(lmeta) = std::fs::symlink_metadata(&item_path) else {
            continue;
        };

        let Ok(rel_path) = safe_rel_posix(&resolved_root, &item_path) else {
            continue;
        };

        if lmeta.file_type().is_symlink() {
            let Ok(resolved_item) = std::fs::canonicalize(&item_path) else {
                continue;
            };
            if !is_confined_visible_target(&resolved_root, &resolved_item) {
                continue;
            }
            let Ok(meta) = std::fs::metadata(&resolved_item) else {
                continue;
            };
            if meta.is_dir() {
                dirs.push((name.to_string(), rel_path));
            } else if meta.is_file() {
                let resolved_name = resolved_item
                    .file_name()
                    .and_then(|n| n.to_str())
                    .unwrap_or("");
                if is_supported_file_name(name) && is_supported_file_name(resolved_name) {
                    files.push((name.to_string(), rel_path));
                }
            }
        } else if lmeta.is_dir() {
            dirs.push((name.to_string(), rel_path));
        } else if lmeta.is_file() && is_supported_file_name(name) {
            files.push((name.to_string(), rel_path));
        }
    }

    dirs.sort_by(|a, b| cmp_names(&a.0, &b.0));
    files.sort_by(|a, b| cmp_names(&a.0, &b.0));

    let mut entries = Vec::with_capacity((dirs.len() + files.len()).min(MAX_LIST_ENTRIES));
    let mut truncated = false;

    for (name, rel_path) in dirs {
        if entries.len() >= MAX_LIST_ENTRIES {
            truncated = true;
            break;
        }
        entries.push(WorkspaceEntry {
            name,
            rel_path,
            kind: "dir",
        });
    }

    if !truncated {
        for (name, rel_path) in files {
            if entries.len() >= MAX_LIST_ENTRIES {
                truncated = true;
                break;
            }
            entries.push(WorkspaceEntry {
                name,
                rel_path,
                kind: "file",
            });
        }
    }

    let root_name = resolved_root
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("")
        .to_string();
    let rel_dir = safe_rel_posix(&resolved_root, &target_dir)?;

    Ok(WorkspaceListResult {
        ok: true,
        root_name,
        path: rel_dir,
        entries,
        truncated,
    })
}

pub fn resolve_entry(
    root: &Path,
    raw_rel: Option<&str>,
) -> Result<WorkspaceResolveResult, WorkspaceError> {
    let target = resolve_confined_path(root, raw_rel, false)?;
    let meta = std::fs::metadata(&target).map_err(|_| not_found())?;
    let name = target.file_name().and_then(|n| n.to_str()).unwrap_or("");
    if !meta.is_file() || !is_supported_file_name(name) {
        return Err(not_found());
    }
    Ok(WorkspaceResolveResult {
        ok: true,
        path: strip_windows_verbatim(&target),
    })
}

#[cfg(not(workspace_standalone_test))]
fn configured_doc_folder(app: &AppHandle) -> Result<PathBuf, WorkspaceError> {
    let saved = prefs::load(app);
    let raw = saved
        .get("docFolder")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(not_found)?;
    Ok(PathBuf::from(raw))
}

#[cfg(not(workspace_standalone_test))]
#[tauri::command]
pub fn workspace_list(
    app: AppHandle,
    path: Option<String>,
) -> Result<WorkspaceListResult, WorkspaceError> {
    let root = configured_doc_folder(&app)?;
    list_entries(&root, path.as_deref())
}

#[cfg(not(workspace_standalone_test))]
#[tauri::command]
pub fn workspace_resolve(
    app: AppHandle,
    path: String,
) -> Result<WorkspaceResolveResult, WorkspaceError> {
    let root = configured_doc_folder(&app)?;
    resolve_entry(&root, Some(path.as_str()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "rigorloom-ws-test-{label}-{}-{nanos}",
            std::process::id()
        ));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn lists_root_and_subdirectories_filtering_hidden_and_unsupported() {
        let root = make_temp_dir("list");
        fs::create_dir_all(root.join("Reports/Q4")).unwrap();
        fs::create_dir_all(root.join(".hidden_dir")).unwrap();
        fs::write(root.join("alpha.hwpx"), b"zip").unwrap();
        fs::write(root.join("notes.md"), b"# hi").unwrap();
        fs::write(root.join("ignore.txt"), b"nope").unwrap();
        fs::write(root.join(".secret.hwpx"), b"nope").unwrap();
        fs::write(root.join("Reports/Q4/budget.hwp"), b"hwp").unwrap();
        fs::write(root.join("Reports/Q4/memo.docx"), b"docx").unwrap();

        let top = list_entries(&root, None).unwrap();
        assert!(top.ok);
        assert_eq!(top.path, "");
        assert_eq!(
            top.entries
                .iter()
                .map(|e| (e.name.as_str(), e.rel_path.as_str(), e.kind))
                .collect::<Vec<_>>(),
            vec![
                ("Reports", "Reports", "dir"),
                ("alpha.hwpx", "alpha.hwpx", "file"),
                ("notes.md", "notes.md", "file"),
            ]
        );

        let sub = list_entries(&root, Some("Reports/Q4")).unwrap();
        assert_eq!(sub.path, "Reports/Q4");
        assert_eq!(
            sub.entries
                .iter()
                .map(|e| (e.name.as_str(), e.rel_path.as_str(), e.kind))
                .collect::<Vec<_>>(),
            vec![
                ("budget.hwp", "Reports/Q4/budget.hwp", "file"),
                ("memo.docx", "Reports/Q4/memo.docx", "file"),
            ]
        );

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn resolves_confined_supported_files_and_rejects_traversal_and_unsupported() {
        let root = make_temp_dir("resolve");
        fs::create_dir_all(root.join("sub")).unwrap();
        let target = root.join("sub/form.hwpx");
        fs::write(&target, b"hwpx").unwrap();
        fs::write(root.join("sub/readme.txt"), b"txt").unwrap();
        fs::write(root.join(".dot.hwpx"), b"dot").unwrap();

        let ok = resolve_entry(&root, Some("sub/form.hwpx")).unwrap();
        assert!(ok.ok);
        let expected_canonical = fs::canonicalize(&target).unwrap();
        assert_eq!(ok.path, strip_windows_verbatim(&expected_canonical));
        assert_eq!(fs::canonicalize(&ok.path).unwrap(), expected_canonical);
        assert!(!ok.path.starts_with(r"\\?\"));

        let bad_inputs = [
            "",
            ".",
            "..",
            "../outside.hwpx",
            "sub/../../etc/passwd",
            "/etc/passwd",
            r"\Windows\System32",
            r"C:\Windows\win.ini",
            "C:relative.hwpx",
            r"\\server\share\doc.hwpx",
            ".dot.hwpx",
            "sub/readme.txt",
            "sub",
            "sub/form.hwpx:stream",
            "sub/\0form.hwpx",
            "sub/missing.hwpx",
        ];
        for bad in bad_inputs {
            let err = resolve_entry(&root, Some(bad)).unwrap_err();
            assert_eq!(err, not_found(), "expected uniform not_found for {bad:?}");
        }

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn strips_windows_verbatim_prefixes() {
        assert_eq!(
            strip_windows_verbatim_str(r"\\?\C:\Temp\rigorloom\sub\form.hwpx"),
            r"C:\Temp\rigorloom\sub\form.hwpx"
        );
        assert_eq!(
            strip_windows_verbatim_str(r"\\?\UNC\server\share\docs\form.hwpx"),
            r"\\server\share\docs\form.hwpx"
        );
        assert_eq!(
            strip_windows_verbatim_str(r"C:\Temp\rigorloom\form.hwpx"),
            r"C:\Temp\rigorloom\form.hwpx"
        );
        assert_eq!(
            strip_windows_verbatim_str("/tmp/sub/form.hwpx"),
            "/tmp/sub/form.hwpx"
        );
    }

    #[cfg(unix)]
    #[test]
    fn rejects_escaping_and_hidden_symlinks() {
        use std::os::unix::fs::symlink;

        let root = make_temp_dir("sym-root");
        let outside = make_temp_dir("sym-outside");
        let outside_file = outside.join("secret.hwpx");
        fs::write(&outside_file, b"secret").unwrap();
        let hidden_inside = root.join(".hidden.hwpx");
        fs::write(&hidden_inside, b"hidden").unwrap();
        let safe_inside = root.join("safe.hwpx");
        fs::write(&safe_inside, b"safe").unwrap();

        symlink(&outside_file, root.join("escape.hwpx")).unwrap();
        symlink(&outside, root.join("escape_dir")).unwrap();
        symlink(&hidden_inside, root.join("to_hidden.hwpx")).unwrap();
        symlink(root.join("nonexistent.hwpx"), root.join("dangling.hwpx")).unwrap();
        symlink(&safe_inside, root.join("alias.hwpx")).unwrap();

        let listed = list_entries(&root, None).unwrap();
        let names: Vec<&str> = listed.entries.iter().map(|e| e.name.as_str()).collect();
        assert_eq!(names, vec!["alias.hwpx", "safe.hwpx"]);

        assert_eq!(resolve_entry(&root, Some("escape.hwpx")).unwrap_err(), not_found());
        assert_eq!(resolve_entry(&root, Some("escape_dir/secret.hwpx")).unwrap_err(), not_found());
        assert_eq!(resolve_entry(&root, Some("to_hidden.hwpx")).unwrap_err(), not_found());
        assert_eq!(resolve_entry(&root, Some("dangling.hwpx")).unwrap_err(), not_found());
        assert!(resolve_entry(&root, Some("alias.hwpx")).is_ok());

        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&outside);
    }
}
