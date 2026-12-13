//! Cross-platform pure state machine for WebView2 reveal/error transitions and
//! backend crash log formatting. Kept free of Win32 APIs so every race condition
//! is deterministically unit-tested under `cargo test` on both Linux and Windows.

use crate::protocol::parse_startup_failure_line;

pub const POST_NAV_REVEAL_FALLBACK_MS: u32 = 1_500;
pub const NAV_TIMEOUT_MS: u32 = 60_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProcessFailureKind {
    BrowserExited,
    MainRendererFailed,
    Ignorable,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ViewAction {
    Navigate { attempt: u64 },
    Reload { attempt: u64 },
    StopNavigation,
    ReinitWebView,
    ArmRevealFallback { ms: u32 },
    ArmNavTimeout { ms: u32 },
    KillNavTimeout,
    KillAllTimers,
    RevealWebView,
    HideWebView,
    ShowError(String),
}

#[derive(Debug, Default, Clone)]
pub struct ViewState {
    pub backend_ready: bool,
    pub webview_ready: bool,
    pub navigated: bool,
    pub nav_succeeded: bool,
    pub webview_revealed: bool,
    pub has_error: bool,
    pub exiting: bool,
    pub attempt: u64,
}

impl ViewState {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn should_animate_splash(&self, hidden_to_tray: bool) -> bool {
        !self.webview_revealed && !hidden_to_tray && !self.has_error && !self.exiting
    }

    fn try_begin_navigation(&mut self) -> Vec<ViewAction> {
        if !self.backend_ready
            || !self.webview_ready
            || self.navigated
            || self.has_error
            || self.exiting
        {
            return Vec::new();
        }
        self.navigated = true;
        self.nav_succeeded = false;
        self.attempt += 1;
        vec![
            ViewAction::Navigate {
                attempt: self.attempt,
            },
            ViewAction::ArmNavTimeout { ms: NAV_TIMEOUT_MS },
        ]
    }

    pub fn on_backend_ready(&mut self) -> Vec<ViewAction> {
        if self.exiting || self.has_error {
            return Vec::new();
        }
        self.backend_ready = true;
        self.try_begin_navigation()
    }

    pub fn on_webview_ready(&mut self) -> Vec<ViewAction> {
        if self.exiting {
            return Vec::new();
        }
        self.webview_ready = true;
        self.try_begin_navigation()
    }

    pub fn on_navigate_call_failed(&mut self) -> Vec<ViewAction> {
        self.has_error = true;
        self.navigated = false;
        self.nav_succeeded = false;
        self.webview_revealed = false;
        self.attempt += 1;
        vec![
            ViewAction::KillAllTimers,
            ViewAction::StopNavigation,
            ViewAction::HideWebView,
            ViewAction::ShowError(
                "FSNE could not navigate to its local workspace. Click Retry to reconnect, or open logs for details."
                    .to_string(),
            ),
        ]
    }

    pub fn on_navigated(
        &mut self,
        attempt: u64,
        is_success: bool,
        is_cancelled: bool,
    ) -> Vec<ViewAction> {
        if self.exiting
            || self.has_error
            || !self.backend_ready
            || !self.navigated
            || attempt != self.attempt
        {
            return Vec::new();
        }
        if is_success {
            self.nav_succeeded = true;
            if self.webview_revealed {
                return vec![ViewAction::KillNavTimeout];
            }
            return vec![
                ViewAction::KillNavTimeout,
                ViewAction::ArmRevealFallback {
                    ms: POST_NAV_REVEAL_FALLBACK_MS,
                },
            ];
        }
        // Cancelled/superseded navigations (e.g. rapid redirects, downloads, or in-page reload)
        // must never hijack the splash or hide an active workspace.
        if is_cancelled {
            return Vec::new();
        }
        // Once the workspace is already revealed, never yank the live UI back to the startup error
        // splash on an in-app navigation error (backend exits are supervised separately via OS handle).
        if self.webview_revealed {
            return vec![ViewAction::KillNavTimeout];
        }
        // Never reveal Chromium's error page over the native splash; show the native Retry/Logs UI.
        self.has_error = true;
        self.navigated = false;
        self.nav_succeeded = false;
        self.webview_revealed = false;
        self.attempt += 1;
        vec![
            ViewAction::KillAllTimers,
            ViewAction::StopNavigation,
            ViewAction::HideWebView,
            ViewAction::ShowError(
                "FSNE could not load its local interface. Click Retry to reconnect, or open logs for details."
                    .to_string(),
            ),
        ]
    }

    pub fn on_app_ready(&mut self, attempt: u64) -> Vec<ViewAction> {
        if self.exiting
            || self.has_error
            || self.webview_revealed
            || !self.backend_ready
            || !self.webview_ready
            || !self.navigated
            || attempt != self.attempt
        {
            return Vec::new();
        }
        self.webview_revealed = true;
        vec![ViewAction::KillAllTimers, ViewAction::RevealWebView]
    }

    pub fn on_reveal_fallback_timer(&mut self) -> Vec<ViewAction> {
        if self.exiting
            || self.has_error
            || self.webview_revealed
            || !self.backend_ready
            || !self.webview_ready
            || !self.nav_succeeded
        {
            return Vec::new();
        }
        self.webview_revealed = true;
        vec![ViewAction::KillAllTimers, ViewAction::RevealWebView]
    }

    pub fn on_nav_timeout_timer(&mut self) -> Vec<ViewAction> {
        if self.exiting
            || self.has_error
            || self.webview_revealed
            || !self.navigated
            || self.nav_succeeded
        {
            return Vec::new();
        }
        self.has_error = true;
        self.navigated = false;
        self.webview_revealed = false;
        self.attempt += 1;
        vec![
            ViewAction::KillAllTimers,
            ViewAction::StopNavigation,
            ViewAction::HideWebView,
            ViewAction::ShowError(
                "FSNE timed out loading its workspace. Click Retry to reconnect, or open logs for details."
                    .to_string(),
            ),
        ]
    }

    pub fn on_startup_failed(&mut self) -> Vec<ViewAction> {
        self.has_error = true;
        self.backend_ready = false;
        self.navigated = false;
        self.nav_succeeded = false;
        self.webview_revealed = false;
        self.attempt += 1;
        vec![
            ViewAction::KillAllTimers,
            ViewAction::StopNavigation,
            ViewAction::HideWebView,
        ]
    }

    pub fn on_webview_failed(&mut self) -> Vec<ViewAction> {
        self.has_error = true;
        self.webview_ready = false;
        self.navigated = false;
        self.nav_succeeded = false;
        self.webview_revealed = false;
        self.attempt += 1;
        vec![
            ViewAction::KillAllTimers,
            ViewAction::StopNavigation,
            ViewAction::HideWebView,
        ]
    }

    pub fn on_retry(&mut self) -> Vec<ViewAction> {
        self.has_error = false;
        self.backend_ready = false;
        self.navigated = false;
        self.nav_succeeded = false;
        self.webview_revealed = false;
        self.attempt += 1;
        vec![
            ViewAction::KillAllTimers,
            ViewAction::StopNavigation,
            ViewAction::HideWebView,
        ]
    }

    pub fn on_process_failed(&mut self, kind: ProcessFailureKind) -> Vec<ViewAction> {
        if self.exiting || self.has_error {
            return Vec::new();
        }
        match kind {
            ProcessFailureKind::Ignorable => Vec::new(),
            ProcessFailureKind::BrowserExited => {
                self.webview_ready = false;
                self.navigated = false;
                self.nav_succeeded = false;
                self.webview_revealed = false;
                self.attempt += 1;
                vec![
                    ViewAction::KillAllTimers,
                    ViewAction::HideWebView,
                    ViewAction::ReinitWebView,
                ]
            }
            ProcessFailureKind::MainRendererFailed => {
                if !self.navigated {
                    return self.try_begin_navigation();
                }
                if self.webview_revealed {
                    return vec![ViewAction::Reload {
                        attempt: self.attempt,
                    }];
                }
                // Pre-reveal renderer crash: if the page never committed yet, Navigate() to the
                // app URL (calling Reload() on about:blank would reveal an empty white screen).
                let had_committed = self.nav_succeeded;
                self.nav_succeeded = false;
                self.attempt += 1;
                let recover = if had_committed {
                    ViewAction::Reload {
                        attempt: self.attempt,
                    }
                } else {
                    ViewAction::Navigate {
                        attempt: self.attempt,
                    }
                };
                vec![
                    ViewAction::KillAllTimers,
                    recover,
                    ViewAction::ArmNavTimeout { ms: NAV_TIMEOUT_MS },
                ]
            }
        }
    }

    pub fn on_prepare_exit(&mut self) -> bool {
        if self.exiting {
            return false;
        }
        self.exiting = true;
        self.attempt += 1;
        true
    }
}

/// Format a Win32/NTSTATUS exit code with hex when it is a high-bit exception code
/// (such as `0xC0000005` / `3221225477`), keeping small exit codes concise.
pub fn format_exit_code(code: u32) -> String {
    if code >= 0x8000_0000 {
        format!("0x{code:08X} ({code})")
    } else {
        code.to_string()
    }
}

fn is_non_fatal_log_line(raw: &str, trimmed: &str) -> bool {
    if trimmed.is_empty() {
        return true;
    }
    // Indented Python warning source-context lines (`  frame = pl.read_excel(...)`).
    if raw.starts_with(' ') || raw.starts_with('\t') {
        return true;
    }
    if trimmed.starts_with("FSNE app on http://") || trimmed.starts_with("FSNE app on https://") {
        return true;
    }
    if trimmed.contains("FutureWarning:")
        || trimmed.contains("DeprecationWarning:")
        || trimmed.contains("PendingDeprecationWarning:")
        || trimmed.contains("UserWarning:")
        || trimmed.contains("RuntimeWarning:")
        || trimmed.contains("ResourceWarning:")
    {
        return true;
    }
    false
}

fn is_exception_name(token: &str) -> bool {
    if token.is_empty()
        || !token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'.')
    {
        return false;
    }
    let leaf = token.rsplit('.').next().unwrap_or(token);
    leaf.ends_with("Error")
        || leaf.ends_with("Exception")
        || matches!(
            leaf,
            "SystemExit" | "KeyboardInterrupt" | "BadZipFile" | "RemoteDisconnected"
        )
}

fn is_python_exception_line(trimmed: &str) -> bool {
    if let Some((prefix, _rest)) = trimmed.split_once(':') {
        return is_exception_name(prefix);
    }
    is_exception_name(trimmed)
}

/// Extract a real crash/startup failure line from the bytes appended to `backend.log`
/// during the current backend launch. Never misreports warnings or normal banners.
pub fn extract_backend_failure_detail(launch_log_bytes: &[u8]) -> Option<String> {
    let text = String::from_utf8_lossy(launch_log_bytes);
    // Pass 1: explicit FSNE startup failure marker takes highest priority.
    for raw in text.lines().rev() {
        let trimmed = raw.trim();
        if let Some((_code, message)) = parse_startup_failure_line(trimmed) {
            return Some(message);
        }
    }
    // Pass 2: Python faulthandler native fatal exception header.
    for raw in text.lines().rev() {
        let trimmed = raw.trim();
        if trimmed.starts_with("Windows fatal exception:")
            || trimmed.starts_with("Fatal Python error:")
        {
            return Some(trimmed.chars().take(240).collect());
        }
    }
    // Pass 3: top-level Python exception line near the tail of the log (last 40 non-empty
    // lines so an hour-old caught exception never misattributes a silent native fast-fail).
    let mut inspected = 0usize;
    for raw in text.lines().rev() {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            continue;
        }
        inspected += 1;
        if inspected > 40 {
            break;
        }
        if is_non_fatal_log_line(raw, trimmed) {
            continue;
        }
        if is_python_exception_line(trimmed) {
            return Some(trimmed.chars().take(240).collect());
        }
    }
    None
}

/// Format `(shell_log_entry, ui_error_message)` for an unexpected backend exit.
pub fn format_backend_crash(
    pid: Option<u32>,
    code: u32,
    detail: Option<&str>,
) -> (String, String) {
    let code_str = format_exit_code(code);
    let pid_log = pid.map(|p| format!(" PID={p}")).unwrap_or_default();
    let pid_ui = pid.map(|p| format!("PID {p}, ")).unwrap_or_default();
    match detail.map(str::trim).filter(|s| !s.is_empty()) {
        Some(msg) => (
            format!("Backend{pid_log} exited unexpectedly (code={code_str}): {msg}"),
            format!("FSNE backend stopped unexpectedly ({pid_ui}exit {code_str}): {msg}"),
        ),
        None => (
            format!("Backend{pid_log} exited unexpectedly (code={code_str})."),
            format!(
                "FSNE backend stopped unexpectedly ({pid_ui}exit {code_str}). Click Retry to restart, or open logs for details."
            ),
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn navigation_arms_timeout_only_and_never_pre_response_reveal_timer() {
        let mut s = ViewState::new();
        assert!(s.on_webview_ready().is_empty());
        let actions = s.on_backend_ready();
        assert_eq!(
            actions,
            vec![
                ViewAction::Navigate { attempt: 1 },
                ViewAction::ArmNavTimeout { ms: NAV_TIMEOUT_MS },
            ]
        );
        // No pre-response reveal fallback timer may fire and reveal an empty WebView2.
        assert!(s.on_reveal_fallback_timer().is_empty());
        assert!(!s.webview_revealed);
    }

    #[test]
    fn normal_startup_reveals_on_fsne_ready_or_post_nav_fallback() {
        let mut s = ViewState::new();
        s.on_webview_ready();
        s.on_backend_ready();

        let nav_ok = s.on_navigated(1, true, false);
        assert_eq!(
            nav_ok,
            vec![
                ViewAction::KillNavTimeout,
                ViewAction::ArmRevealFallback {
                    ms: POST_NAV_REVEAL_FALLBACK_MS,
                },
            ]
        );
        let reveal = s.on_app_ready(1);
        assert_eq!(reveal, vec![ViewAction::KillAllTimers, ViewAction::RevealWebView]);
        assert!(s.webview_revealed);

        // Second scenario: fsne:ready arrives slightly after nav fallback timer.
        let mut s2 = ViewState::new();
        s2.on_backend_ready();
        s2.on_webview_ready();
        s2.on_navigated(1, true, false);
        assert_eq!(
            s2.on_reveal_fallback_timer(),
            vec![ViewAction::KillAllTimers, ViewAction::RevealWebView]
        );
        assert!(s2.on_app_ready(1).is_empty());
    }

    #[test]
    fn late_nav_failure_success_and_fsne_ready_cannot_cover_startup_failed_ui() {
        let mut s = ViewState::new();
        s.on_webview_ready();
        s.on_backend_ready(); // attempt = 1

        // Backend crashes with 0xC0000005 while navigation is in flight.
        let fail_actions = s.on_startup_failed();
        assert_eq!(
            fail_actions,
            vec![
                ViewAction::KillAllTimers,
                ViewAction::StopNavigation,
                ViewAction::HideWebView,
            ]
        );
        assert!(s.has_error);
        assert!(!s.webview_revealed);
        assert_eq!(s.attempt, 2);

        // Every late callback from attempt 1 must be ignored so Retry/Open Logs stays visible!
        assert!(s.on_navigated(1, false, false).is_empty());
        assert!(s.on_navigated(1, true, false).is_empty());
        assert!(s.on_app_ready(1).is_empty());
        assert!(s.on_reveal_fallback_timer().is_empty());
        assert!(s.on_nav_timeout_timer().is_empty());
        assert!(!s.webview_revealed);
        assert!(s.has_error);
    }

    #[test]
    fn navigation_error_shows_native_retry_instead_of_revealing_chromium_error_page() {
        let mut s = ViewState::new();
        s.on_webview_ready();
        s.on_backend_ready(); // attempt = 1

        // Cancelled navigation during startup is ignored without showing an error splash.
        assert!(s.on_navigated(1, false, true).is_empty());
        assert!(!s.has_error);

        let actions = s.on_navigated(1, false, false);
        assert_eq!(actions.len(), 4);
        assert_eq!(actions[0], ViewAction::KillAllTimers);
        assert_eq!(actions[1], ViewAction::StopNavigation);
        assert_eq!(actions[2], ViewAction::HideWebView);
        assert!(matches!(actions[3], ViewAction::ShowError(_)));
        assert!(!s.webview_revealed);
        assert!(s.has_error);
    }

    #[test]
    fn post_reveal_navigation_error_or_cancel_never_hides_live_workspace() {
        let mut s = ViewState::new();
        s.on_webview_ready();
        s.on_backend_ready(); // attempt = 1
        s.on_navigated(1, true, false);
        s.on_app_ready(1);
        assert!(s.webview_revealed);

        assert!(s.on_navigated(1, false, true).is_empty());
        assert_eq!(s.on_navigated(1, false, false), vec![ViewAction::KillNavTimeout]);
        assert!(s.webview_revealed);
        assert!(!s.has_error);
    }

    #[test]
    fn navigate_call_failure_transitions_to_retryable_error_instead_of_hanging() {
        let mut s = ViewState::new();
        s.on_webview_ready();
        s.on_backend_ready();
        let actions = s.on_navigate_call_failed();
        assert_eq!(actions[0], ViewAction::KillAllTimers);
        assert_eq!(actions[1], ViewAction::StopNavigation);
        assert_eq!(actions[2], ViewAction::HideWebView);
        assert!(matches!(actions[3], ViewAction::ShowError(_)));
        assert!(s.has_error);
        assert!(!s.navigated);
        assert!(!s.webview_revealed);
    }

    #[test]
    fn webview_failure_and_retry_hide_webview_and_bump_attempt() {
        let mut s = ViewState::new();
        s.on_webview_ready();
        s.on_backend_ready();
        s.on_navigated(1, true, false);
        s.on_app_ready(1);
        assert!(s.webview_revealed);

        let wf = s.on_webview_failed();
        assert_eq!(
            wf,
            vec![
                ViewAction::KillAllTimers,
                ViewAction::StopNavigation,
                ViewAction::HideWebView,
            ]
        );
        assert!(!s.webview_revealed);
        assert!(!s.webview_ready);

        let rt = s.on_retry();
        assert_eq!(
            rt,
            vec![
                ViewAction::KillAllTimers,
                ViewAction::StopNavigation,
                ViewAction::HideWebView,
            ]
        );
        assert!(!s.has_error);
        let attempt_before = s.attempt;
        s.on_webview_ready();
        let nav = s.on_backend_ready();
        assert_eq!(
            nav,
            vec![
                ViewAction::Navigate {
                    attempt: attempt_before + 1,
                },
                ViewAction::ArmNavTimeout { ms: NAV_TIMEOUT_MS },
            ]
        );
    }

    #[test]
    fn extract_backend_failure_ignores_polars_future_warning_and_banners() {
        let log = concat!(
            "FSNE app on http://127.0.0.1:8770/  (runs in C:\\runs)\r\n",
            "C:\\repo\\src\\saved_reports.py:48: FutureWarning: from_arrow(<ArrowStreamExportable>)\r\n",
            "  frame = pl.read_excel(path.read_bytes(), sheet_id=1, infer_schema_length=0)\r\n",
        );
        assert_eq!(extract_backend_failure_detail(log.as_bytes()), None);
    }

    #[test]
    fn extract_backend_failure_handles_bare_and_qualified_exceptions_and_ignores_stale_ones() {
        assert_eq!(
            extract_backend_failure_detail(b"Traceback (most recent call last):\nMemoryError\n").as_deref(),
            Some("MemoryError")
        );
        assert_eq!(
            extract_backend_failure_detail(b"zipfile.BadZipFile: File is not a zip file\n").as_deref(),
            Some("zipfile.BadZipFile: File is not a zip file")
        );
        // Stale caught exception buried >40 lines back must not misattribute a silent crash.
        let mut stale = String::from("PermissionError: old warning\n");
        for i in 0..45 {
            stale.push_str(&format!("FSNE app on http://127.0.0.1:8770/ req {i}\n"));
        }
        assert_eq!(extract_backend_failure_detail(stale.as_bytes()), None);
    }

    #[test]
    fn extract_backend_failure_prefers_startup_marker_and_faulthandler() {
        let fault = concat!(
            "FSNE app on http://127.0.0.1:8770/\n",
            "Windows fatal exception: access violation\n",
            "Current thread 0x00001234 (most recent call first):\n",
            "  File \"server/runs.py\", line 483\n",
        );
        assert_eq!(
            extract_backend_failure_detail(fault.as_bytes()).as_deref(),
            Some("Windows fatal exception: access violation")
        );

        let marker = "RuntimeError: inner\nFSNE_STARTUP_FAILURE {\"code\":\"bind_conflict\",\"message\":\"Port 8770 is busy.\"}\n";
        assert_eq!(
            extract_backend_failure_detail(marker.as_bytes()).as_deref(),
            Some("Port 8770 is busy.")
        );

        let py_exc = "Traceback (most recent call last):\n  File \"a.py\", line 1\nOSError: disk full\n";
        assert_eq!(
            extract_backend_failure_detail(py_exc.as_bytes()).as_deref(),
            Some("OSError: disk full")
        );
    }

    #[test]
    fn process_failure_splash_animation_and_exit_transitions_stay_consistent() {
        let mut s = ViewState::new();
        assert!(s.should_animate_splash(false));
        assert!(!s.should_animate_splash(true));

        s.on_webview_ready();
        s.on_backend_ready(); // attempt = 1, nav_succeeded = false

        // GPU/utility exits are ignored without reloading or wiping state.
        assert!(s.on_process_failed(ProcessFailureKind::Ignorable).is_empty());

        // Pre-commit renderer crash re-navigates (never Reloads about:blank) and re-arms timeout!
        let pre_commit = s.on_process_failed(ProcessFailureKind::MainRendererFailed);
        assert_eq!(
            pre_commit,
            vec![
                ViewAction::KillAllTimers,
                ViewAction::Navigate { attempt: 2 },
                ViewAction::ArmNavTimeout { ms: NAV_TIMEOUT_MS },
            ]
        );

        // Post-commit pre-reveal renderer crash reloads AND re-arms navigation timeout!
        s.on_navigated(2, true, false);
        let post_commit = s.on_process_failed(ProcessFailureKind::MainRendererFailed);
        assert_eq!(
            post_commit,
            vec![
                ViewAction::KillAllTimers,
                ViewAction::Reload { attempt: 3 },
                ViewAction::ArmNavTimeout { ms: NAV_TIMEOUT_MS },
            ]
        );

        let reinit = s.on_process_failed(ProcessFailureKind::BrowserExited);
        assert_eq!(
            reinit,
            vec![
                ViewAction::KillAllTimers,
                ViewAction::HideWebView,
                ViewAction::ReinitWebView,
            ]
        );
        assert!(s.on_prepare_exit());
        assert!(!s.on_prepare_exit());
        assert!(!s.should_animate_splash(false));
        assert!(s.on_process_failed(ProcessFailureKind::BrowserExited).is_empty());
    }

    #[test]
    fn format_backend_crash_includes_pid_and_hex_ntstatus() {
        let (log, ui) = format_backend_crash(Some(16656), 0xC000_0005, None);
        assert_eq!(
            log,
            "Backend PID=16656 exited unexpectedly (code=0xC0000005 (3221225477))."
        );
        assert!(ui.contains("PID 16656"));
        assert!(ui.contains("0xC0000005"));
        assert!(ui.contains("Retry"));
    }
}
