//! Kill-on-close Windows Job Object for the sidecar.
//!
//! Ported unchanged in substance from `spikes/shell-tauri/src-tauri/src/jobkill.rs`
//! on branch `claude/desktop-shell-spike`. The spike measured why it is not
//! optional (Decision section of `docs/desktop-shell-spike.md`, finding 1):
//!
//! | Sidecar build | stdin-EOF handling | Job object | Hard kill of the shell |
//! |---|---|---|---|
//! | `--console`   | exits on EOF | no  | clean, ~1 s |
//! | `--console`   | ignores EOF  | no  | clean, ~1 s |
//! | `--noconsole` | ignores EOF  | no  | **orphaned, alive at 25 s** |
//! | `--noconsole` | exits on EOF | no  | **orphaned, alive at 25 s** |
//! | `--noconsole` | ignores EOF  | yes | **clean, 1 s** |
//!
//! Two things that table settles. A `--console` sidecar only looked safe
//! because console-group teardown was doing the work, not the sidecar's own
//! logic — and a shipping app freezes `--noconsole` to avoid dragging a
//! `conhost.exe` into the process tree. And the sidecar's own stdin-EOF
//! handling does NOT save it: rows 3 and 4 differ in exactly that and orphan
//! identically. Treat EOF handling as defence in depth; the job object is the
//! mechanism.
//!
//! `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` is enforced by the kernel: when the
//! last handle to the job closes — which happens when the shell process dies,
//! however it dies, including `Stop-Process -Force` where no Rust cleanup runs
//! — every process in the job is terminated. Child processes inherit job
//! membership, so confining the sidecar also covers the `form_inspect` and
//! `preedit` children the Runtime spawns per call
//! (`runtime/scripts/rt_engine.py:192`).
//!
//! The handle is intentionally leaked: its lifetime must equal the shell
//! process's lifetime, and letting the OS close it on exit is exactly the
//! semantics wanted.

/// Prepare a child `Command` for process-group confinement before spawning.
///
/// On Unix, places the child into its own process group (`pgid == pid`) so
/// every grandchild it spawns inherits the same group and can be torn down
/// together on shutdown. On Windows, job-object assignment happens post-spawn.
#[cfg(unix)]
pub fn prepare_command(command: &mut std::process::Command) {
    use std::os::unix::process::CommandExt;
    command.process_group(0);
}

#[cfg(not(unix))]
pub fn prepare_command(_command: &mut std::process::Command) {}

#[cfg(windows)]
pub fn confine_to_job(pid: u32) -> Result<(), String> {
    use std::mem::size_of;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, SetInformationJobObject,
        JobObjectExtendedLimitInformation, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::{
        OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE,
    };

    unsafe {
        let job: HANDLE = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            return Err("CreateJobObjectW failed".into());
        }

        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let ok = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const core::ffi::c_void,
            size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        if ok == 0 {
            CloseHandle(job);
            return Err("SetInformationJobObject failed".into());
        }

        let proc = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid);
        if proc.is_null() {
            CloseHandle(job);
            return Err(format!("OpenProcess({pid}) failed"));
        }

        let assigned = AssignProcessToJobObject(job, proc);
        CloseHandle(proc);
        if assigned == 0 {
            CloseHandle(job);
            return Err("AssignProcessToJobObject failed".into());
        }
        // `job` is deliberately never closed — see the module comment. It is a
        // raw HANDLE with no Drop, so simply not calling CloseHandle leaks it
        // for the life of the process, which is exactly the intended lifetime.
        let _ = job;
        Ok(())
    }
}

#[cfg(unix)]
mod posix {
    extern "C" {
        pub(super) fn getpgid(pid: i32) -> i32;
        pub(super) fn setpgid(pid: i32, pgid: i32) -> i32;
        pub(super) fn kill(pid: i32, sig: i32) -> i32;
    }

    pub(super) const SIGTERM: i32 = 15;
    pub(super) const SIGKILL: i32 = 9;
}

/// Verify (or assign) that `pid` leads its own POSIX process group so
/// `terminate_group(pid)` can tear down the child and all of its descendants.
#[cfg(unix)]
pub fn confine_to_job(pid: u32) -> Result<(), String> {
    if pid == 0 || pid > i32::MAX as u32 {
        return Err(format!("invalid pid {pid} for process group confinement"));
    }
    let raw_pid = pid as i32;
    let pgid = unsafe { posix::getpgid(raw_pid) };
    if pgid == raw_pid {
        return Ok(());
    }
    if unsafe { posix::setpgid(raw_pid, raw_pid) } == 0 {
        return Ok(());
    }
    // The child may already have been placed in its own group via
    // `CommandExt::process_group(0)` and exec'd (which makes `setpgid` from the
    // parent fail with EACCES); re-check `getpgid` before reporting failure.
    if unsafe { posix::getpgid(raw_pid) } == raw_pid {
        return Ok(());
    }
    Err(format!(
        "failed to confine pid {pid} to its own process group: {}",
        std::io::Error::last_os_error()
    ))
}

/// Tear down the entire POSIX process group rooted at `pid` (SIGTERM, brief
/// grace period, then SIGKILL) so grandchild processes cannot leak on exit.
#[cfg(unix)]
pub fn terminate_group(pid: u32) {
    if pid == 0 || pid > i32::MAX as u32 || pid == std::process::id() {
        return;
    }
    let neg_pgid = -(pid as i32);
    // Probe whether any process remains in the group before signalling.
    if unsafe { posix::kill(neg_pgid, 0) } != 0
        && std::io::Error::last_os_error().kind() != std::io::ErrorKind::PermissionDenied
    {
        return;
    }
    unsafe {
        posix::kill(neg_pgid, posix::SIGTERM);
    }
    let deadline = std::time::Instant::now() + std::time::Duration::from_millis(250);
    while std::time::Instant::now() < deadline {
        if unsafe { posix::kill(neg_pgid, 0) } != 0
            && std::io::Error::last_os_error().kind() != std::io::ErrorKind::PermissionDenied
        {
            return;
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
    unsafe {
        posix::kill(neg_pgid, posix::SIGKILL);
    }
}

#[cfg(not(unix))]
pub fn terminate_group(_pid: u32) {}

#[cfg(not(any(windows, unix)))]
pub fn confine_to_job(_pid: u32) -> Result<(), String> {
    Err("process group confinement is unsupported on this OS".into())
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::io::Read;
    use std::process::{Command, Stdio};

    #[test]
    fn posix_process_group_teardown_kills_child_and_grandchild() {
        let mut command = Command::new("/bin/sh");
        command
            .arg("-c")
            .arg("sleep 60 & echo $!; wait")
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        prepare_command(&mut command);

        let mut child = command.spawn().expect("spawn /bin/sh");
        let pid = child.id();
        confine_to_job(pid).expect("confine child to its own process group");

        let mut stdout = child.stdout.take().unwrap();
        let mut buf = [0u8; 64];
        let mut line = String::new();
        loop {
            let n = stdout.read(&mut buf).expect("read grandchild pid");
            if n == 0 {
                break;
            }
            line.push_str(&String::from_utf8_lossy(&buf[..n]));
            if line.contains('\n') {
                break;
            }
        }
        let grandchild_pid: i32 = line
            .trim()
            .parse()
            .expect("expected numeric grandchild pid from sh");

        // Confirm grandchild is alive before teardown.
        assert_eq!(unsafe { posix::kill(grandchild_pid, 0) }, 0);

        terminate_group(pid);
        let _ = child.wait();

        // Give the kernel a brief window to reap the terminated grandchild.
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(2);
        let mut grandchild_gone = false;
        while std::time::Instant::now() < deadline {
            if unsafe { posix::kill(grandchild_pid, 0) } != 0 {
                grandchild_gone = true;
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        assert!(
            grandchild_gone,
            "grandchild pid {grandchild_pid} leaked after terminate_group({pid})"
        );
    }
}
