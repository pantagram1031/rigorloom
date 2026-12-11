//! Shared Python interpreter discovery for dev-mode child processes.
//!
//! Used by `sidecar.rs`, `agenthost.rs`, `taskpacks.rs`, and `main.rs` so every
//! dev-mode Python invocation honors `RIGORLOOM_PYTHON` consistently and falls
//! back to the right OS default (`python` on Windows, `python3` elsewhere).

pub const PYTHON_ENV: &str = "RIGORLOOM_PYTHON";

/// Default Python executable name for this host OS when `RIGORLOOM_PYTHON` is
/// unset or blank.
pub const fn default_python() -> &'static str {
    if cfg!(windows) {
        "python"
    } else {
        "python3"
    }
}

/// Resolve the Python interpreter from an optional override value, trimming
/// surrounding whitespace and falling back to the OS default when unset or empty.
pub fn resolve_python_from(override_val: Option<&str>) -> String {
    override_val
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .unwrap_or_else(|| default_python().to_string())
}

/// Resolve the Python interpreter from `RIGORLOOM_PYTHON` or the OS default.
pub fn resolve_python() -> String {
    let env_val = std::env::var(PYTHON_ENV).ok();
    resolve_python_from(env_val.as_deref())
}

#[cfg(test)]
pub(crate) mod test_support {
    use std::ffi::OsString;
    use std::sync::{Mutex, MutexGuard};

    use super::PYTHON_ENV;

    static ENV_LOCK: Mutex<()> = Mutex::new(());

    /// Serializes tests that mutate `RIGORLOOM_PYTHON` and restores the
    /// previous value on drop.
    pub(crate) struct PythonEnvGuard {
        _lock: MutexGuard<'static, ()>,
        previous: Option<OsString>,
    }

    impl PythonEnvGuard {
        pub(crate) fn set(value: Option<&str>) -> Self {
            let lock = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
            let previous = std::env::var_os(PYTHON_ENV);
            match value {
                Some(v) => std::env::set_var(PYTHON_ENV, v),
                None => std::env::remove_var(PYTHON_ENV),
            }
            Self {
                _lock: lock,
                previous,
            }
        }
    }

    impl Drop for PythonEnvGuard {
        fn drop(&mut self) {
            match &self.previous {
                Some(v) => std::env::set_var(PYTHON_ENV, v),
                None => std::env::remove_var(PYTHON_ENV),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::test_support::PythonEnvGuard;
    use super::*;

    #[test]
    fn default_matches_host_os() {
        if cfg!(windows) {
            assert_eq!(default_python(), "python");
        } else {
            assert_eq!(default_python(), "python3");
        }
    }

    #[test]
    fn resolve_honors_override_and_ignores_blank_values() {
        assert_eq!(
            resolve_python_from(Some("  /custom/bin/python3.12  ")),
            "/custom/bin/python3.12"
        );
        assert_eq!(resolve_python_from(Some("")), default_python());
        assert_eq!(resolve_python_from(Some("   ")), default_python());
        assert_eq!(resolve_python_from(None), default_python());
    }

    #[test]
    fn resolve_reads_rigorloom_python_env() {
        let _unset = PythonEnvGuard::set(None);
        assert_eq!(resolve_python(), default_python());
        drop(_unset);

        let _custom = PythonEnvGuard::set(Some("/opt/rigorloom/python"));
        assert_eq!(resolve_python(), "/opt/rigorloom/python");
    }
}
