//! Backend discovery, spawn, boot progress monitoring, and graceful exit observation.
//!
//! Preserves FSNE's existing Python backend contract:
//! - Spawns `runtime/windows-x64/fsne.exe -B start.py --desktop` outside any shell Job Object so
//!   the backend keeps owning its own maintenance lock, storage leases, Named Pipe, and nested
//!   children-only Job Object (surviving `X` hide-to-tray).
//! - Delegates `--quit` / `--status` / `--register` to bundled `pythonw.exe` / `python.exe`.

#![cfg(windows)]

use crate::config::{
    app_url, boot_event_name, normalize_windows_checkout, ready_event_name, shortcuts_need_sync,
    Action, CliOptions, APP_PATH, DEFAULT_HOST, DEFAULT_PORT,
};
use crate::protocol::{
    classify_backend_exit, get_app_status, get_boot_status, parse_startup_failure_line,
    wait_boot_change, BackendExitKind,
};
use crate::win_util::{append_log, wide, OwnedHandle};
use std::collections::VecDeque;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Seek, SeekFrom};
use std::os::windows::io::AsRawHandle;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};
use windows::core::PCWSTR;
use windows::Win32::Foundation::{HANDLE, HWND, LPARAM, WAIT_OBJECT_0, WPARAM};
use windows::Win32::System::Threading::{
    CreateEventW, GetExitCodeProcess, OpenProcess, WaitForSingleObject,
    PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_SYNCHRONIZE,
};
use windows::Win32::UI::WindowsAndMessaging::{PostMessageW, WM_APP};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const STILL_ACTIVE: u32 = 259;
const FALLBACK_MAX_HTTP_MISSES: u32 = 30;
pub const WM_APP_BACKEND_EVENT: u32 = WM_APP + 10;

#[derive(Debug, Clone)]
pub struct RuntimePaths {
    pub checkout: PathBuf,
    pub install_id: String,
    pub state_dir: PathBuf,
    pub backend_log: PathBuf,
    pub shell_log: PathBuf,
    pub webview_udf: PathBuf,
    pub shortcuts_stamp: PathBuf,
    pub shell_exe: PathBuf,
    pub fsne_backend_exe: PathBuf,
    pub python_exe: PathBuf,
    pub pythonw_exe: PathBuf,
    pub port: u16,
    pub custom_state_or_port: bool,
}

impl RuntimePaths {
    pub fn build(checkout: PathBuf, install_id: String, default_state_dir: PathBuf, opts: &CliOptions) -> Self {
        let custom_state_or_port = opts.port != DEFAULT_PORT || opts.state_dir.is_some();
        let state_dir = opts.state_dir.clone().unwrap_or(default_state_dir);
        let runtime = checkout.join("runtime").join("windows-x64");
        Self {
            backend_log: state_dir.join("logs").join("backend.log"),
            shell_log: state_dir.join("logs").join("shell.log"),
            webview_udf: state_dir.join("WebView2"),
            shortcuts_stamp: state_dir.join("shortcuts-shell-v1.stamp"),
            shell_exe: checkout.join("desktop").join("windows").join("FSNE.exe"),
            fsne_backend_exe: runtime.join("fsne.exe"),
            python_exe: runtime.join("python.exe"),
            pythonw_exe: runtime.join("pythonw.exe"),
            checkout,
            install_id,
            state_dir,
            port: opts.port,
            custom_state_or_port,
        }
    }

    pub fn app_url(&self) -> String {
        app_url(DEFAULT_HOST, self.port)
    }
}

#[derive(Debug, Clone)]
pub enum BackendEvent {
    Progress(String),
    BootListening(String),
    BackendReady { instance_nonce: String },
    StartupFailed(String),
    BackendExited,
}

pub struct EventQueue {
    items: Mutex<VecDeque<BackendEvent>>,
}

impl EventQueue {
    pub fn new() -> Self {
        Self {
            items: Mutex::new(VecDeque::new()),
        }
    }

    pub fn push_and_notify(&self, hwnd_raw: isize, event: BackendEvent) {
        if let Ok(mut guard) = self.items.lock() {
            guard.push_back(event);
        }
        let hwnd = HWND(hwnd_raw as *mut core::ffi::c_void);
        if !hwnd.0.is_null() {
            unsafe {
                let _ = PostMessageW(Some(hwnd), WM_APP_BACKEND_EVENT, WPARAM(0), LPARAM(0));
            }
        }
    }

    pub fn drain(&self) -> Vec<BackendEvent> {
        match self.items.lock() {
            Ok(mut guard) => guard.drain(..).collect(),
            Err(_) => Vec::new(),
        }
    }
}

pub struct BackendMonitor {
    stop: Arc<AtomicBool>,
    handle: Option<JoinHandle<()>>,
}

impl BackendMonitor {
    pub fn start(paths: RuntimePaths, hwnd_raw: isize, queue: Arc<EventQueue>) -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        let stop_bg = Arc::clone(&stop);
        let handle = thread::spawn(move || {
            run_monitor(paths, hwnd_raw, queue, stop_bg);
        });
        Self {
            stop,
            handle: Some(handle),
        }
    }

    pub fn stop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
    }
}

impl Drop for BackendMonitor {
    fn drop(&mut self) {
        self.stop();
    }
}

/// Run a non-window action (`--quit`, `--status`, `--register`) via the bundled stdlib tools.
pub fn run_delegated_action(paths: &RuntimePaths, action: &Action) -> Result<i32, String> {
    let mut cmd = match action {
        Action::Quit | Action::Status => {
            if !paths.pythonw_exe.is_file() {
                return Err(format!("Bundled PythonW is missing: {}", paths.pythonw_exe.display()));
            }
            let mut c = Command::new(&paths.pythonw_exe);
            c.arg("-B").arg(paths.checkout.join("desktop").join("__main__.py"));
            if *action == Action::Quit {
                c.arg("--quit");
            } else {
                c.arg("--status");
            }
            if paths.custom_state_or_port {
                c.arg("--state-dir")
                    .arg(&paths.state_dir)
                    .arg("--port")
                    .arg(paths.port.to_string());
            }
            c
        }
        Action::Register => {
            if !paths.python_exe.is_file() {
                return Err(format!("Bundled Python is missing: {}", paths.python_exe.display()));
            }
            let mut c = Command::new(&paths.python_exe);
            c.arg("-B")
                .arg("-m")
                .arg("desktop.registration")
                .arg("--register");
            if paths.custom_state_or_port {
                c.arg("--state-dir")
                    .arg(&paths.state_dir)
                    .arg("--port")
                    .arg(paths.port.to_string());
            }
            c
        }
        Action::Open => return Ok(0),
    };

    cmd.current_dir(&paths.checkout)
        .stdin(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW);
    let status = cmd
        .status()
        .map_err(|err| format!("Failed to launch desktop helper: {err}"))?;
    Ok(status.code().unwrap_or(1))
}

/// Spawn `Quit FSNE` detached (invoked from the system tray menu).
pub fn spawn_quit_helper(paths: &RuntimePaths) {
    if !paths.pythonw_exe.is_file() {
        return;
    }
    let mut cmd = Command::new(&paths.pythonw_exe);
    cmd.arg("-B")
        .arg(paths.checkout.join("desktop").join("__main__.py"))
        .arg("--quit");
    if paths.custom_state_or_port {
        cmd.arg("--state-dir")
            .arg(&paths.state_dir)
            .arg("--port")
            .arg(paths.port.to_string());
    }
    cmd.current_dir(&paths.checkout)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW);
    let _ = cmd.spawn();
}

/// Ensure Desktop/Start shortcuts exist and upgrade legacy `pythonw.exe` shortcuts once
/// without blocking UI startup.
pub fn ensure_shortcuts_background(paths: &RuntimePaths) {
    if paths.custom_state_or_port || !paths.python_exe.is_file() {
        return;
    }
    let userprofile = std::env::var_os("USERPROFILE").map(PathBuf::from);
    let appdata = std::env::var_os("APPDATA").map(PathBuf::from);
    let (desktop_exists, start_exists) = match (userprofile, appdata) {
        (Some(up), Some(ad)) => (
            up.join("Desktop").join("FSNE.lnk").is_file(),
            ad.join("Microsoft")
                .join("Windows")
                .join("Start Menu")
                .join("Programs")
                .join("FSNE.lnk")
                .is_file(),
        ),
        _ => (false, false),
    };
    let expected_exe = normalize_windows_checkout(&paths.shell_exe.to_string_lossy());
    let existing_stamp = fs::read_to_string(&paths.shortcuts_stamp).ok();
    if !shortcuts_need_sync(
        desktop_exists,
        start_exists,
        existing_stamp.as_deref(),
        &expected_exe,
    ) {
        return;
    }

    let python_exe = paths.python_exe.clone();
    let checkout = paths.checkout.clone();
    let stamp_path = paths.shortcuts_stamp.clone();
    let shell_log = paths.shell_log.clone();
    thread::spawn(move || {
        let status = Command::new(&python_exe)
            .arg("-B")
            .arg("-m")
            .arg("desktop.registration")
            .arg("--register")
            .current_dir(&checkout)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .status();
        match status {
            Ok(s) if s.success() => {
                if let Some(parent) = stamp_path.parent() {
                    let _ = fs::create_dir_all(parent);
                }
                let _ = fs::write(&stamp_path, format!("{expected_exe}\n"));
            }
            Ok(s) => {
                append_log(
                    &shell_log,
                    &format!("Background shortcut sync exited with status {s}."),
                );
            }
            Err(err) => {
                append_log(&shell_log, &format!("Background shortcut sync failed: {err}"));
            }
        }
    });
}

fn spawn_backend(paths: &RuntimePaths) -> Result<Child, String> {
    if !paths.fsne_backend_exe.is_file() {
        return Err(format!(
            "Bundled FSNE backend runtime is missing: {}",
            paths.fsne_backend_exe.display()
        ));
    }
    if let Some(parent) = paths.backend_log.parent() {
        fs::create_dir_all(parent)
            .map_err(|err| format!("Cannot create log folder {}: {err}", parent.display()))?;
    }
    let stdout_file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&paths.backend_log)
        .map_err(|err| format!("Cannot open backend log {}: {err}", paths.backend_log.display()))?;
    let stderr_file = stdout_file
        .try_clone()
        .map_err(|err| format!("Cannot clone backend log handle: {err}"))?;

    let mut cmd = Command::new(&paths.fsne_backend_exe);
    cmd.arg("-B")
        .arg(paths.checkout.join("start.py"))
        .arg("--desktop");
    if paths.custom_state_or_port {
        cmd.arg("--state-dir")
            .arg(&paths.state_dir)
            .arg("--port")
            .arg(paths.port.to_string());
    }
    cmd.current_dir(&paths.checkout)
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout_file))
        .stderr(Stdio::from(stderr_file))
        .creation_flags(CREATE_NO_WINDOW);

    cmd.spawn()
        .map_err(|err| format!("Cannot start FSNE backend: {err}"))
}

fn open_named_event(name: &str) -> Option<OwnedHandle> {
    let w = wide(name);
    let raw = unsafe { CreateEventW(None, true, false, PCWSTR(w.as_ptr())) }.ok()?;
    OwnedHandle::new(raw)
}

fn read_last_failure_line(log_path: &Path) -> Option<String> {
    let mut file = File::open(log_path).ok()?;
    let size = file.metadata().ok()?.len();
    let start = size.saturating_sub(65536);
    file.seek(SeekFrom::Start(start)).ok()?;
    let mut buf = Vec::new();
    file.read_to_end(&mut buf).ok()?;
    let text = String::from_utf8_lossy(&buf);
    for raw in text.lines().rev() {
        let line = raw.trim();
        if line.is_empty() {
            continue;
        }
        if let Some((_code, message)) = parse_startup_failure_line(line) {
            return Some(message);
        }
        return Some(line.chars().take(240).collect());
    }
    None
}

fn run_monitor(
    paths: RuntimePaths,
    hwnd_raw: isize,
    queue: Arc<EventQueue>,
    stop: Arc<AtomicBool>,
) {
    let url = paths.app_url();
    let mut child: Option<Child> = None;

    // 1. Check whether the backend is already ready or booting.
    if let Some(app) = get_app_status(paths.port, APP_PATH) {
        if app.app == "fsne" && app.state == "ready" {
            append_log(&paths.shell_log, "Reusing already-ready FSNE backend.");
            queue.push_and_notify(hwnd_raw, BackendEvent::BootListening(url.clone()));
            queue.push_and_notify(
                hwnd_raw,
                BackendEvent::BackendReady {
                    instance_nonce: app.instance,
                },
            );
            watch_until_backend_exits(&paths, hwnd_raw, &queue, &stop, None, app.pid);
            return;
        }
    }

    let already_booting = get_boot_status(paths.port, APP_PATH).is_some();
    if !already_booting {
        queue.push_and_notify(hwnd_raw, BackendEvent::Progress("Starting FSNE backend...".to_string()));
        match spawn_backend(&paths) {
            Ok(proc) => {
                append_log(&paths.shell_log, &format!("Spawned backend PID={}", proc.id()));
                child = Some(proc);
            }
            Err(err) => {
                append_log(&paths.shell_log, &format!("Spawn failed: {err}"));
                queue.push_and_notify(hwnd_raw, BackendEvent::StartupFailed(err));
                return;
            }
        }
    }

    // 2. Wait for the HTTP listener to bind (using the Win32 boot event for instant wakeup).
    let boot_event = open_named_event(&boot_event_name(&paths.install_id));
    let boot_deadline = Instant::now() + Duration::from_secs(60);

    while !stop.load(Ordering::SeqCst) {
        if let Some(boot) = get_boot_status(paths.port, APP_PATH) {
            queue.push_and_notify(hwnd_raw, BackendEvent::BootListening(url.clone()));
            if let Some(err) = boot.error {
                queue.push_and_notify(hwnd_raw, BackendEvent::StartupFailed(err));
                return;
            }
            if !boot.progress.is_empty() {
                queue.push_and_notify(hwnd_raw, BackendEvent::Progress(boot.progress));
            }
            break;
        }

        if let Some(ref mut proc) = child {
            if let Ok(Some(status)) = proc.try_wait() {
                let code = status.code().unwrap_or(1);
                if code == 75 {
                    // Another backend instance won the startup race; attach to it.
                    append_log(&paths.shell_log, "Backend exited 75 (reusing existing instance).");
                    child = None;
                    continue;
                }
                let detail = read_last_failure_line(&paths.backend_log)
                    .unwrap_or_else(|| format!("FSNE backend exited with code {code}."));
                append_log(&paths.shell_log, &format!("Backend exited early ({code}): {detail}"));
                queue.push_and_notify(hwnd_raw, BackendEvent::StartupFailed(detail));
                return;
            }
        }

        if Instant::now() >= boot_deadline {
            queue.push_and_notify(
                hwnd_raw,
                BackendEvent::StartupFailed(
                    "FSNE backend did not start listening within 60 seconds.".to_string(),
                ),
            );
            return;
        }

        if let Some(ref ev) = boot_event {
            let res = unsafe { WaitForSingleObject(ev.raw(), 50) };
            if res == WAIT_OBJECT_0 {
                continue;
            }
        } else {
            thread::sleep(Duration::from_millis(50));
        }
    }

    // 3. Track boot progress until /api/app reports state == "ready".
    let ready_event = open_named_event(&ready_event_name(&paths.install_id));
    let mut seq: Option<i64> = None;

    while !stop.load(Ordering::SeqCst) {
        if let Some(app) = get_app_status(paths.port, APP_PATH) {
            if app.app == "fsne" && app.state == "ready" {
                append_log(&paths.shell_log, "FSNE backend reached ready state.");
                queue.push_and_notify(
                    hwnd_raw,
                    BackendEvent::BackendReady {
                        instance_nonce: app.instance,
                    },
                );
                watch_until_backend_exits(&paths, hwnd_raw, &queue, &stop, child, app.pid);
                return;
            }
            if app.state == "stopping" || app.state == "stopped" {
                queue.push_and_notify(
                    hwnd_raw,
                    BackendEvent::StartupFailed("FSNE backend is stopping. Try opening again shortly.".to_string()),
                );
                return;
            }
        }

        if let Some(snap) = wait_boot_change(paths.port, APP_PATH, seq, 2.0) {
            seq = snap.seq;
            if let Some(err) = snap.error {
                queue.push_and_notify(hwnd_raw, BackendEvent::StartupFailed(err));
                return;
            }
            if !snap.progress.is_empty() {
                queue.push_and_notify(hwnd_raw, BackendEvent::Progress(snap.progress));
            }
            if snap.ready {
                continue;
            }
        } else {
            if let Some(ref mut proc) = child {
                if let Ok(Some(status)) = proc.try_wait() {
                    let code = status.code().unwrap_or(1);
                    if code == 75 {
                        child = None;
                        continue;
                    }
                    let detail = read_last_failure_line(&paths.backend_log)
                        .unwrap_or_else(|| format!("FSNE backend exited with code {code}."));
                    queue.push_and_notify(hwnd_raw, BackendEvent::StartupFailed(detail));
                    return;
                }
            }
            if let Some(ref ev) = ready_event {
                let _ = unsafe { WaitForSingleObject(ev.raw(), 150) };
            } else {
                thread::sleep(Duration::from_millis(150));
            }
        }
    }
}

fn open_process_for_watch(pid: u32) -> Option<OwnedHandle> {
    if pid == 0 {
        return None;
    }
    let access = PROCESS_SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION;
    let raw = unsafe { OpenProcess(access, false, pid) }.ok()?;
    OwnedHandle::new(raw)
}

fn emit_observed_backend_exit(
    paths: &RuntimePaths,
    hwnd_raw: isize,
    queue: &Arc<EventQueue>,
    exit_code: Option<u32>,
) {
    match classify_backend_exit(exit_code) {
        BackendExitKind::Clean => {
            append_log(&paths.shell_log, "Backend exited cleanly (code=0); exiting shell.");
            queue.push_and_notify(hwnd_raw, BackendEvent::BackendExited);
        }
        BackendExitKind::Crashed(code) => {
            let detail = read_last_failure_line(&paths.backend_log).unwrap_or_else(|| {
                format!("FSNE backend stopped unexpectedly (exit code {code}). Click Retry to restart.")
            });
            append_log(
                &paths.shell_log,
                &format!("Backend exited unexpectedly (code={code}): {detail}"),
            );
            queue.push_and_notify(hwnd_raw, BackendEvent::StartupFailed(detail));
        }
    }
}

fn wait_on_owned_process_handle(
    paths: &RuntimePaths,
    hwnd_raw: isize,
    queue: &Arc<EventQueue>,
    stop: &Arc<AtomicBool>,
    handle: OwnedHandle,
) {
    while !stop.load(Ordering::SeqCst) {
        let wait = unsafe { WaitForSingleObject(handle.raw(), 250) };
        if wait == WAIT_OBJECT_0 {
            let mut raw_code: u32 = 1;
            let exit_code = if unsafe { GetExitCodeProcess(handle.raw(), &mut raw_code) }.is_ok()
                && raw_code != STILL_ACTIVE
            {
                Some(raw_code)
            } else {
                None
            };
            emit_observed_backend_exit(paths, hwnd_raw, queue, exit_code);
            return;
        }
    }
}

/// Observe backend process liveness via its OS process handle so heavy Python work (e.g.
/// wire-cache upgrades or Excel parsing under GIL contention) can never trigger a false exit.
fn watch_until_backend_exits(
    paths: &RuntimePaths,
    hwnd_raw: isize,
    queue: &Arc<EventQueue>,
    stop: &Arc<AtomicBool>,
    mut child: Option<Child>,
    observed_pid: Option<u32>,
) {
    // 1. Primary path: we spawned the backend directly and own its Child process handle.
    if let Some(ref mut proc) = child {
        let raw_handle = HANDLE(proc.as_raw_handle());
        while !stop.load(Ordering::SeqCst) {
            let wait = unsafe { WaitForSingleObject(raw_handle, 250) };
            if wait == WAIT_OBJECT_0 {
                let exit_code = proc
                    .try_wait()
                    .ok()
                    .flatten()
                    .and_then(|s| s.code())
                    .map(|c| c as u32);
                emit_observed_backend_exit(paths, hwnd_raw, queue, exit_code);
                return;
            }
        }
        return;
    }

    // 2. Reused backend path: wait on an OS handle opened by the reported backend PID.
    if let Some(handle) = observed_pid.and_then(open_process_for_watch) {
        wait_on_owned_process_handle(paths, hwnd_raw, queue, stop, handle);
        return;
    }

    // 3. Defensive fallback (e.g. older backend without `pid` in /api/app):
    // tolerate transient stalls and immediately upgrade to an OS handle once `pid` appears.
    let mut consecutive_misses = 0u32;
    while !stop.load(Ordering::SeqCst) {
        thread::sleep(Duration::from_millis(1000));
        if stop.load(Ordering::SeqCst) {
            return;
        }
        match get_app_status(paths.port, APP_PATH) {
            Some(app) if app.app == "fsne" && app.state == "stopped" => {
                emit_observed_backend_exit(paths, hwnd_raw, queue, Some(0));
                return;
            }
            Some(app) if app.app == "fsne" => {
                consecutive_misses = 0;
                if let Some(handle) = app.pid.and_then(open_process_for_watch) {
                    wait_on_owned_process_handle(paths, hwnd_raw, queue, stop, handle);
                    return;
                }
            }
            _ => {
                consecutive_misses += 1;
                if consecutive_misses >= FALLBACK_MAX_HTTP_MISSES {
                    append_log(
                        &paths.shell_log,
                        "Backend stopped responding (no OS handle available); exiting shell.",
                    );
                    queue.push_and_notify(hwnd_raw, BackendEvent::BackendExited);
                    return;
                }
            }
        }
    }
}
