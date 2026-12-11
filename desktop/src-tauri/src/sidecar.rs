//! The Runtime Protocol v0 client. All protocol I/O lives here, in Rust.
//!
//! Two spike findings shape this module (Decision section of
//! `docs/desktop-shell-spike.md`):
//!
//! - **Finding 2 — batch before crossing IPC.** Emitting one Tauri event per
//!   JSONL line measured 1.1 MiB/s; counting the same lines in Rust and
//!   emitting once measured 7.0 MiB/s. Every notification and every stderr
//!   line therefore lands in `pending_out` and leaves on a timer as an array
//!   (`EMIT_INTERVAL`), never one event per line.
//! - **Finding 1 — confine the child.** `spawn` calls `jobkill::confine_to_job`
//!   immediately after the process exists and reports the outcome honestly in
//!   `SidecarStatus::job_confined`; the UI shows it rather than assuming it.
//!
//! The wire contract is `docs/runtime-protocol-v0.md`: one JSON object per
//! line, UTF-8, stdout frames only, stderr diagnostics only, `initialize`
//! first, and a `response`/`error` frame always echoing the request id.

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{json, Value};
use tauri::{AppHandle, Emitter};

use crate::jobkill;
use crate::python;

/// Batch window for outbound notifications. Spike finding 2.
const EMIT_INTERVAL: Duration = Duration::from_millis(100);

/// Tauri event names. One channel for batched activity, one for status changes.
pub const EVENT_ACTIVITY: &str = "runtime://activity";
pub const EVENT_STATUS: &str = "runtime://status";
/// The session's own `events.jsonl`, split out from general protocol chatter.
///
/// Two channels, not one filtered in the webview, and the reason is finding 2
/// again: the split happens where the lines are already being counted, so both
/// channels stay batched at the 100 ms window instead of one of them becoming
/// per-line work in JavaScript. It also keeps the document's history clean —
/// the timeline shows what happened to the document, not what this shell said
/// down a pipe.
pub const EVENT_EVENTS: &str = "runtime://events";

/// A single request may not outlive this. `tests/_runtime_client.py` uses 180 s
/// for the same reason: the Runtime spawns `form_inspect` children of its own,
/// and `tests/test_subprocess_bounds.py` measured a loaded cold repo-script
/// spawn at a 9.00 s median with a 36.46 s worst case.
const CALL_TIMEOUT: Duration = Duration::from_secs(180);

/// How the sidecar was resolved. Surfaced to the UI: a user who is running the
/// interpreter directly should be able to see that.
#[derive(Clone, Copy, Debug, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub enum SidecarMode {
    /// The PyInstaller one-dir bundle under `bundle.resources`.
    Packaged,
    /// A development checkout driven through a system interpreter.
    Interpreter,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SidecarStatus {
    pub running: bool,
    pub pid: Option<u32>,
    pub mode: Option<SidecarMode>,
    pub root: Option<String>,
    /// `Some(true)` confined, `Some(false)` the attempt failed (reason in
    /// `job_error`), `None` not attempted. Never silently assumed.
    pub job_confined: Option<bool>,
    pub job_error: Option<String>,
    /// Set once the sidecar has exited; `None` while it is alive.
    pub exit_code: Option<i32>,
    /// Why the shell believes the sidecar is unusable, in product language.
    pub failure: Option<String>,
    pub initialized: bool,
}

impl Default for SidecarStatus {
    fn default() -> Self {
        SidecarStatus {
            running: false,
            pid: None,
            mode: None,
            root: None,
            job_confined: None,
            job_error: None,
            exit_code: None,
            failure: None,
            initialized: false,
        }
    }
}

/// One batched activity record. `kind` is `frame` for a protocol notification,
/// `log` for a sidecar stderr line, `lifecycle` for spawn/exit.
#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Activity {
    pub seq: u64,
    pub at_ms: u64,
    pub kind: &'static str,
    pub text: Option<String>,
    pub frame: Option<Value>,
}

struct Pending {
    tx: Sender<Value>,
}

/// The two handles a cancel needs, held apart from the `Sidecar` manager.
///
/// This exists because of a deadlock, not for tidiness. `runtime_call` holds
/// the manager's mutex for the whole round trip, so a `runtime_cancel` that
/// also took that mutex could never run while the call it means to cancel was
/// still in flight — it would block until the apply it was trying to stop had
/// already finished. The stdin handle and the tag map are behind their own
/// short-lived locks, so a clone of them can reach the pipe from another
/// command thread. That is the whole trick, and it is the reason cancellation
/// works at all.
#[derive(Clone)]
pub struct CancelHandle {
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    tags: Arc<Mutex<HashMap<String, String>>>,
}

impl CancelHandle {
    /// Write the protocol's cancel FRAME for whatever call carries `tag`.
    ///
    /// A cancel is not a request: it takes no response, and the reader thread
    /// must act on it while the request it names is still running (§9). So
    /// this writes one line and returns; the cancelled call comes back through
    /// its own channel with a `cancelled` error, or completes normally if it
    /// had already passed its last checkpoint. Cancellation is cooperative
    /// between ops, never a kill.
    ///
    /// Returns false when no call is currently carrying that tag.
    pub fn cancel(&self, tag: &str) -> bool {
        let Some(id) = self.tags.lock().unwrap().get(tag).cloned() else {
            return false;
        };
        let frame = json!({ "kind": "cancel", "id": id });
        let Ok(line) = serde_json::to_string(&frame) else {
            return false;
        };
        let mut guard = self.stdin.lock().unwrap();
        let Some(w) = guard.as_mut() else { return false };
        w.write_all(line.as_bytes())
            .and_then(|_| w.write_all(b"\n"))
            .and_then(|_| w.flush())
            .is_ok()
    }
}

pub struct Sidecar {
    child: Arc<Mutex<Option<Child>>>,
    /// Behind its own mutex so `call` can take `&self` and still serialise
    /// writes: Tauri dispatches commands from a pool, and two interleaved
    /// half-written frames would corrupt the stream.
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    pending: Arc<Mutex<HashMap<String, Pending>>>,
    /// Caller-chosen tag -> the request id currently carrying it. The webview
    /// never sees a protocol id, so this is how it names a call to cancel.
    tags: Arc<Mutex<HashMap<String, String>>>,
    next_id: AtomicU64,
    status: Arc<Mutex<SidecarStatus>>,
    stop_flag: Arc<AtomicBool>,
    out_buf: Arc<Mutex<Vec<Activity>>>,
    /// `event` notifications only, on their own timer-drained buffer.
    events_buf: Arc<Mutex<Vec<Value>>>,
    seq: Arc<AtomicU64>,
    started: Instant,
}

impl Default for Sidecar {
    fn default() -> Self {
        Sidecar {
            child: Arc::new(Mutex::new(None)),
            stdin: Arc::new(Mutex::new(None)),
            pending: Arc::new(Mutex::new(HashMap::new())),
            tags: Arc::new(Mutex::new(HashMap::new())),
            next_id: AtomicU64::new(0),
            status: Arc::new(Mutex::new(SidecarStatus::default())),
            stop_flag: Arc::new(AtomicBool::new(false)),
            out_buf: Arc::new(Mutex::new(Vec::new())),
            events_buf: Arc::new(Mutex::new(Vec::new())),
            seq: Arc::new(AtomicU64::new(0)),
            started: Instant::now(),
        }
    }
}

/// Where the sidecar executable or script lives, and how to invoke it.
pub struct Launch {
    pub program: PathBuf,
    pub args: Vec<String>,
    pub mode: SidecarMode,
}

/// Resolve the sidecar without guessing.
///
/// The packaged one-dir bundle wins when it is present; a dev checkout falls
/// back to the interpreter. Both are reported to the UI (`SidecarStatus.mode`)
/// so "why is this slow / why does this work on my machine" is answerable.
pub fn resolve_launch(resource_dir: Option<&Path>, repo_root: &Path, root: &Path) -> Result<Launch, String> {
    let exe_name = if cfg!(windows) { "rigorloomd.exe" } else { "rigorloomd" };
    if let Some(dir) = resource_dir {
        // `bundle.resources` keeps the path as written in tauri.conf.json, so
        // "resources/rigorloomd/**/*" lands at <resource_dir>/resources/
        // rigorloomd/. The bare form is tried too, so moving the declaration
        // later does not silently fall back to the dev interpreter.
        for candidate in [
            dir.join("resources").join("rigorloomd").join(exe_name),
            dir.join("rigorloomd").join(exe_name),
        ] {
            if candidate.is_file() {
                return Ok(Launch {
                    program: candidate,
                    args: vec![
                        "--entry".into(),
                        "host".into(),
                        "--root".into(),
                        root.to_string_lossy().into_owned(),
                    ],
                    mode: SidecarMode::Packaged,
                });
            }
        }
    }
    let serve = repo_root.join("runtime").join("scripts").join("serve.py");
    if !serve.is_file() {
        return Err(format!(
            "런타임을 찾지 못했습니다. 패키지된 사이드카도 없고 개발용 스크립트도 없습니다 ({}).",
            serve.display()
        ));
    }
    let python = python::resolve_python();
    Ok(Launch {
        program: PathBuf::from(python),
        args: vec![
            serve.to_string_lossy().into_owned(),
            "--entry".into(),
            "host".into(),
            "--root".into(),
            root.to_string_lossy().into_owned(),
            "--engine-root".into(),
            repo_root.to_string_lossy().into_owned(),
        ],
        mode: SidecarMode::Interpreter,
    })
}

impl Sidecar {
    pub fn status(&self) -> SidecarStatus {
        self.status.lock().unwrap().clone()
    }

    fn push(&self, kind: &'static str, text: Option<String>, frame: Option<Value>) {
        let seq = self.seq.fetch_add(1, Ordering::Relaxed);
        let at_ms = self.started.elapsed().as_millis() as u64;
        self.out_buf.lock().unwrap().push(Activity { seq, at_ms, kind, text, frame });
    }

    pub fn spawn(&mut self, app: &AppHandle, launch: Launch, root: &Path) -> Result<SidecarStatus, String> {
        self.shutdown();
        self.stop_flag = Arc::new(AtomicBool::new(false));
        self.started = Instant::now();

        let mut command = Command::new(&launch.program);
        command
            .args(&launch.args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            // The cp949 lesson (engine/scripts/cli_io.py:3): a Korean-locale
            // console kills non-ASCII JSON unless UTF-8 is forced.
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1");
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            // CREATE_NO_WINDOW: no console flash, and no conhost.exe in the
            // process tree (spike obligation 4).
            command.creation_flags(0x0800_0000);
        }
        jobkill::prepare_command(&mut command);

        let mut child = command
            .spawn()
            .map_err(|e| format!("사이드카를 시작하지 못했습니다: {e} ({})", launch.program.display()))?;
        let pid = child.id();

        // Spike finding 1. Do this before anything else can fail.
        let (confined, job_error) = match jobkill::confine_to_job(pid) {
            Ok(()) => (Some(true), None),
            Err(e) => (Some(false), Some(e)),
        };

        let stdin = child.stdin.take().ok_or("사이드카 stdin을 열지 못했습니다")?;
        let stdout = child.stdout.take().ok_or("사이드카 stdout을 열지 못했습니다")?;
        let stderr = child.stderr.take().ok_or("사이드카 stderr를 열지 못했습니다")?;

        {
            let mut status = self.status.lock().unwrap();
            *status = SidecarStatus {
                running: true,
                pid: Some(pid),
                mode: Some(launch.mode),
                root: Some(root.to_string_lossy().into_owned()),
                job_confined: confined,
                job_error: job_error.clone(),
                exit_code: None,
                failure: None,
                initialized: false,
            };
        }
        self.push("lifecycle", Some(format!("사이드카 시작 pid={pid}")), None);

        // --- reader: protocol frames -------------------------------------
        {
            let pending = Arc::clone(&self.pending);
            let out_buf = Arc::clone(&self.out_buf);
            let events_buf = Arc::clone(&self.events_buf);
            let seq = Arc::clone(&self.seq);
            let started = self.started;
            std::thread::spawn(move || {
                let reader = BufReader::new(stdout);
                for line in reader.lines() {
                    let Ok(line) = line else { break };
                    if line.trim().is_empty() {
                        continue;
                    }
                    let frame: Value = match serde_json::from_str(&line) {
                        Ok(v) => v,
                        Err(e) => {
                            let n = seq.fetch_add(1, Ordering::Relaxed);
                            out_buf.lock().unwrap().push(Activity {
                                seq: n,
                                at_ms: started.elapsed().as_millis() as u64,
                                kind: "log",
                                text: Some(format!("프레임을 해석하지 못했습니다: {e}")),
                                frame: None,
                            });
                            continue;
                        }
                    };
                    let kind = frame.get("kind").and_then(Value::as_str).unwrap_or("");
                    if kind == "response" || kind == "error" {
                        let id = frame.get("id").and_then(Value::as_str).unwrap_or("").to_string();
                        let waiter = pending.lock().unwrap().remove(&id);
                        if let Some(p) = waiter {
                            let _ = p.tx.send(frame);
                            continue;
                        }
                    }
                    // The session's own events go to their own channel, in
                    // arrival order, which is the order `read_events` produced
                    // them in — the seq is the line index, so the webview can
                    // de-duplicate a replay without needing this to be exact.
                    if kind == "notification"
                        && frame.get("method").and_then(Value::as_str) == Some("event")
                    {
                        if let Some(params) = frame.get("params") {
                            events_buf.lock().unwrap().push(params.clone());
                            continue;
                        }
                    }
                    // Notifications, and any answer nobody is waiting for, are
                    // activity. Batched, never one IPC event per line.
                    let n = seq.fetch_add(1, Ordering::Relaxed);
                    out_buf.lock().unwrap().push(Activity {
                        seq: n,
                        at_ms: started.elapsed().as_millis() as u64,
                        kind: "frame",
                        text: None,
                        frame: Some(frame),
                    });
                }
            });
        }

        // --- reader: stderr diagnostics ----------------------------------
        {
            let out_buf = Arc::clone(&self.out_buf);
            let seq = Arc::clone(&self.seq);
            let started = self.started;
            std::thread::spawn(move || {
                let reader = BufReader::new(stderr);
                for line in reader.lines() {
                    let Ok(line) = line else { break };
                    if line.trim().is_empty() {
                        continue;
                    }
                    let n = seq.fetch_add(1, Ordering::Relaxed);
                    out_buf.lock().unwrap().push(Activity {
                        seq: n,
                        at_ms: started.elapsed().as_millis() as u64,
                        kind: "log",
                        text: Some(line),
                        frame: None,
                    });
                }
            });
        }

        // --- emitter: the only place activity crosses IPC ----------------
        // One thread drains both buffers on the same window. Two timers would
        // be two chances to interleave the document's history with protocol
        // chatter at different rates for no gain.
        {
            let app = app.clone();
            let out_buf = Arc::clone(&self.out_buf);
            let events_buf = Arc::clone(&self.events_buf);
            let stop = Arc::clone(&self.stop_flag);
            std::thread::spawn(move || loop {
                std::thread::sleep(EMIT_INTERVAL);
                let activity: Vec<Activity> = {
                    let mut guard = out_buf.lock().unwrap();
                    std::mem::take(&mut *guard)
                };
                let events: Vec<Value> = {
                    let mut guard = events_buf.lock().unwrap();
                    std::mem::take(&mut *guard)
                };
                if !activity.is_empty() {
                    let _ = app.emit(EVENT_ACTIVITY, activity);
                }
                if !events.is_empty() {
                    let _ = app.emit(EVENT_EVENTS, events);
                }
                if stop.load(Ordering::Relaxed) {
                    return;
                }
            });
        }

        *self.stdin.lock().unwrap() = Some(stdin);
        *self.child.lock().unwrap() = Some(child);
        Ok(self.status())
    }

    /// Watch for the sidecar exiting and surface it. Spike gate M12: a dead
    /// sidecar must be visible and recoverable, never a silent zombie.
    pub fn watch_exit(&mut self, app: &AppHandle) {
        let app = app.clone();
        self.watch_exit_with_callback(Duration::from_millis(250), move |snapshot| {
            let _ = app.emit(EVENT_STATUS, snapshot);
        });
    }

    fn watch_exit_with_callback(
        &self,
        poll_interval: Duration,
        on_status: impl Fn(SidecarStatus) + Send + 'static,
    ) {
        let Some(pid) = self.child.lock().unwrap().as_ref().map(Child::id) else {
            return;
        };
        let child = Arc::clone(&self.child);
        let status = Arc::clone(&self.status);
        let pending = Arc::clone(&self.pending);
        let out_buf = Arc::clone(&self.out_buf);
        let seq = Arc::clone(&self.seq);
        let started = self.started;
        std::thread::spawn(move || {
            loop {
                std::thread::sleep(poll_interval);
                let exit_outcome = {
                    let mut child_guard = child.lock().unwrap_or_else(|e| e.into_inner());
                    match child_guard.as_mut() {
                        Some(c) if c.id() == pid => match c.try_wait() {
                            Ok(Some(exit_status)) => Some(exit_status.code()),
                            Ok(None) => (!process_alive(pid)).then_some(None),
                            Err(_) => (!process_alive(pid)).then_some(None),
                        },
                        _ => return, // taken by shutdown or restart
                    }
                };
                let Some(exit_code) = exit_outcome else {
                    let still_ours = status.lock().unwrap().pid == Some(pid);
                    if !still_ours {
                        return;
                    }
                    continue;
                };
                let mut guard = status.lock().unwrap();
                if guard.pid != Some(pid) {
                    return; // replaced by a restart; this watcher is stale
                }
                guard.running = false;
                guard.initialized = false;
                guard.exit_code = exit_code;
                guard.failure = Some(
                    "사이드카가 종료되었습니다. 문서 상태는 남아 있습니다. 다시 시작할 수 있습니다."
                        .into(),
                );
                let snapshot = guard.clone();
                drop(guard);
                // Anyone waiting will otherwise hang until CALL_TIMEOUT.
                pending.lock().unwrap().clear();
                let n = seq.fetch_add(1, Ordering::Relaxed);
                out_buf.lock().unwrap().push(Activity {
                    seq: n,
                    at_ms: started.elapsed().as_millis() as u64,
                    kind: "lifecycle",
                    text: Some(format!("사이드카 종료 pid={pid}")),
                    frame: None,
                });
                on_status(snapshot);
                return;
            }
        });
    }

    pub fn mark_initialized(&self) {
        self.status.lock().unwrap().initialized = true;
    }

    /// One request, one answer. Returns the `result` object, or the protocol's
    /// own `error` object — passed through intact, because
    /// `docs/runtime-protocol-v0.md` §3.7 requires it: the refusal payload is
    /// what makes the refusal fixable, and flattening it to a message is the
    /// documented mistake.
    pub fn call(&self, method: &str, params: Option<Value>) -> Result<Value, Value> {
        self.call_tagged(method, params, None)
    }

    /// `call`, plus a caller-chosen tag that `cancel` can name.
    pub fn call_tagged(
        &self,
        method: &str,
        params: Option<Value>,
        tag: Option<String>,
    ) -> Result<Value, Value> {
        {
            let status = self.status.lock().unwrap();
            if !status.running {
                return Err(json!({
                    "code": "sidecar_down",
                    "message": status.failure.clone().unwrap_or_else(||
                        "사이드카가 실행 중이 아닙니다.".into()),
                }));
            }
        }
        let n = self.next_id.fetch_add(1, Ordering::Relaxed) + 1;
        let id = format!("d{n}");
        let mut frame = json!({ "kind": "request", "id": id, "method": method });
        if let Some(p) = params {
            frame["params"] = p;
        }
        let (tx, rx): (Sender<Value>, Receiver<Value>) = channel();
        self.pending.lock().unwrap().insert(id.clone(), Pending { tx });
        if let Some(name) = tag.clone() {
            self.tags.lock().unwrap().insert(name, id.clone());
        }

        let clear_tag = |tags: &Arc<Mutex<HashMap<String, String>>>| {
            if let Some(name) = tag.as_ref() {
                let mut guard = tags.lock().unwrap();
                if guard.get(name) == Some(&id) {
                    guard.remove(name);
                }
            }
        };

        let line = match serde_json::to_string(&frame) {
            Ok(line) => line,
            Err(e) => {
                self.pending.lock().unwrap().remove(&id);
                clear_tag(&self.tags);
                return Err(json!({
                    "code": "frame_malformed",
                    "message": format!("요청을 직렬화하지 못했습니다: {e}"),
                }));
            }
        };
        {
            let mut guard = self.stdin.lock().unwrap();
            let Some(w) = guard.as_mut() else {
                drop(guard);
                self.pending.lock().unwrap().remove(&id);
                clear_tag(&self.tags);
                return Err(json!({ "code": "sidecar_down", "message": "사이드카 stdin이 없습니다." }));
            };
            let res = w
                .write_all(line.as_bytes())
                .and_then(|_| w.write_all(b"\n"))
                .and_then(|_| w.flush());
            if let Err(e) = res {
                drop(guard);
                self.pending.lock().unwrap().remove(&id);
                clear_tag(&self.tags);
                return Err(json!({
                    "code": "sidecar_down",
                    "message": format!("사이드카에 쓰지 못했습니다: {e}"),
                }));
            }
        }

        let outcome = match rx.recv_timeout(CALL_TIMEOUT) {
            Ok(frame) => {
                if frame.get("kind").and_then(Value::as_str) == Some("response") {
                    Ok(frame.get("result").cloned().unwrap_or(Value::Null))
                } else {
                    Err(frame.get("error").cloned().unwrap_or_else(
                        || json!({ "code": "frame_malformed", "message": "error 프레임에 error가 없습니다." }),
                    ))
                }
            }
            Err(_) => {
                self.pending.lock().unwrap().remove(&id);
                let status = self.status.lock().unwrap();
                Err(json!({
                    "code": if status.running { "timeout" } else { "sidecar_down" },
                    "message": if status.running {
                        format!("{method} 요청이 {}초 안에 응답하지 않았습니다.", CALL_TIMEOUT.as_secs())
                    } else {
                        status.failure.clone().unwrap_or_else(|| "사이드카가 종료되었습니다.".into())
                    },
                }))
            }
        };
        clear_tag(&self.tags);
        outcome
    }

    /// A clone of the handles a cancel needs, usable without the manager lock.
    pub fn cancel_handle(&self) -> CancelHandle {
        CancelHandle {
            stdin: Arc::clone(&self.stdin),
            tags: Arc::clone(&self.tags),
        }
    }

    /// Graceful shutdown: EOF on stdin is what `serve.py` documents as a clean
    /// stop (exit 0). The job object (Windows) or process-group teardown (Unix)
    /// is the guarantee that no grandchildren leak.
    pub fn shutdown(&mut self) {
        self.stop_flag.store(true, Ordering::Relaxed);
        self.stdin.lock().unwrap_or_else(|e| e.into_inner()).take();
        if let Some(mut child) = self.child.lock().unwrap_or_else(|e| e.into_inner()).take() {
            let pid = child.id();
            let deadline = Instant::now() + Duration::from_secs(5);
            loop {
                match child.try_wait() {
                    Ok(Some(_)) => break,
                    Ok(None) if Instant::now() < deadline => {
                        std::thread::sleep(Duration::from_millis(50));
                    }
                    _ => {
                        jobkill::terminate_group(pid);
                        let _ = child.kill();
                        let _ = child.wait();
                        break;
                    }
                }
            }
            // Tear down any lingering grandchild processes in the group on Unix.
            jobkill::terminate_group(pid);
        }
        self.pending.lock().unwrap_or_else(|e| e.into_inner()).clear();
        self.tags.lock().unwrap_or_else(|e| e.into_inner()).clear();
        let mut status = self.status.lock().unwrap_or_else(|e| e.into_inner());
        status.running = false;
        status.initialized = false;
        status.pid = None;
    }
}

impl Drop for Sidecar {
    fn drop(&mut self) {
        if self
            .child
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .is_some()
        {
            self.shutdown();
        }
    }
}

#[cfg(windows)]
fn process_alive(pid: u32) -> bool {
    use windows_sys::Win32::Foundation::{CloseHandle, STILL_ACTIVE};
    use windows_sys::Win32::System::Threading::{
        GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if handle.is_null() {
            return false;
        }
        let mut code: u32 = 0;
        let ok = GetExitCodeProcess(handle, &mut code);
        CloseHandle(handle);
        ok != 0 && code == STILL_ACTIVE as u32
    }
}

#[cfg(unix)]
fn process_alive(pid: u32) -> bool {
    extern "C" {
        fn kill(pid: i32, sig: i32) -> i32;
    }
    if pid == 0 || pid > i32::MAX as u32 {
        return false;
    }
    let exists = unsafe { kill(pid as i32, 0) } == 0
        || std::io::Error::last_os_error().kind() == std::io::ErrorKind::PermissionDenied;
    if !exists {
        return false;
    }
    // On Linux, an exited but unreaped child remains in /proc as a zombie ('Z')
    // or dead ('X') process and still answers `kill(pid, 0) == 0`.
    #[cfg(target_os = "linux")]
    if let Ok(stat) = std::fs::read_to_string(format!("/proc/{pid}/stat")) {
        if let Some(after_comm) = stat.rsplit_once(") ").map(|(_, rest)| rest) {
            if let Some(state) = after_comm.chars().next() {
                if state == 'Z' || state == 'X' {
                    return false;
                }
            }
        }
    }
    true
}

#[cfg(not(any(windows, unix)))]
fn process_alive(_pid: u32) -> bool {
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolve_launch_honors_python_override_and_os_default() {
        let repo = std::env::temp_dir().join(format!(
            "rigorloom-sidecar-py-test-{}",
            std::process::id()
        ));
        let serve = repo.join("runtime").join("scripts").join("serve.py");
        let root = repo.join("root");
        std::fs::create_dir_all(serve.parent().unwrap()).unwrap();
        std::fs::write(&serve, "# test stub\n").unwrap();

        {
            let _env = python::test_support::PythonEnvGuard::set(None);
            let launch = resolve_launch(None, &repo, &root).unwrap();
            assert_eq!(launch.mode, SidecarMode::Interpreter);
            assert_eq!(launch.program, PathBuf::from(python::default_python()));
        }
        {
            let _env = python::test_support::PythonEnvGuard::set(Some("/custom/sidecar-py"));
            let launch = resolve_launch(None, &repo, &root).unwrap();
            assert_eq!(launch.mode, SidecarMode::Interpreter);
            assert_eq!(launch.program, PathBuf::from("/custom/sidecar-py"));
        }

        let _ = std::fs::remove_dir_all(&repo);
    }

    #[cfg(unix)]
    #[test]
    fn process_alive_and_watch_exit_detect_child_termination_on_unix() {
        // 1. Direct `process_alive` check on a short-lived child.
        let mut short_child = Command::new("/bin/sh")
            .arg("-c")
            .arg("sleep 0.1")
            .spawn()
            .expect("spawn short child");
        let short_pid = short_child.id();
        assert!(process_alive(short_pid));
        let _ = short_child.wait();
        assert!(!process_alive(short_pid));

        // 2. `watch_exit_with_callback` transitions SidecarStatus to stopped when child exits.
        let mut command = Command::new("/bin/sh");
        command.arg("-c").arg("sleep 0.15; exit 7");
        jobkill::prepare_command(&mut command);
        let child = command.spawn().expect("spawn watched child");
        let pid = child.id();

        let sidecar = Sidecar::default();
        {
            let mut st = sidecar.status.lock().unwrap();
            st.running = true;
            st.initialized = true;
            st.pid = Some(pid);
        }
        *sidecar.child.lock().unwrap() = Some(child);

        let (tx, rx) = channel();
        sidecar.watch_exit_with_callback(Duration::from_millis(25), move |snapshot| {
            let _ = tx.send(snapshot);
        });

        let snapshot = rx
            .recv_timeout(Duration::from_secs(3))
            .expect("watch_exit should emit stopped status after child exits");
        assert!(!snapshot.running);
        assert!(!snapshot.initialized);
        assert_eq!(snapshot.exit_code, Some(7));
        assert!(snapshot.failure.is_some());
        assert!(!sidecar.status().running);
    }
}
