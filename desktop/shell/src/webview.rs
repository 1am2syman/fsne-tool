//! Memory-safe WebView2 controller backed by Microsoft's official `WebView2LoaderStatic.lib`.
//!
//! Uses `webview2-com` + `windows::core::implement` COM handlers (compiler-generated, spec-compliant
//! `QueryInterface` and atomic refcounting) with zero undocumented WebView2 entry points.

#![cfg(windows)]

use crate::config::{is_external_http_url, is_same_app_origin, DEFAULT_HOST};
use crate::win_util::{append_log, shell_open_target, wide};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use webview2_com::Microsoft::Web::WebView2::Win32::{
    CreateCoreWebView2EnvironmentWithOptions, ICoreWebView2, ICoreWebView2Controller,
    ICoreWebView2Controller2, ICoreWebView2_13, COREWEBVIEW2_COLOR,
    COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN, COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN,
    COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC, COREWEBVIEW2_PREFERRED_COLOR_SCHEME_LIGHT,
    COREWEBVIEW2_PROCESS_FAILED_KIND, COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED,
    COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED,
    COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_UNRESPONSIVE,
    COREWEBVIEW2_WEB_ERROR_STATUS, COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED,
};
use webview2_com::{
    AcceleratorKeyPressedEventHandler, CreateCoreWebView2ControllerCompletedHandler,
    CreateCoreWebView2EnvironmentCompletedHandler, NavigationCompletedEventHandler,
    NavigationStartingEventHandler, NewWindowRequestedEventHandler, ProcessFailedEventHandler,
    WebMessageReceivedEventHandler,
};
use windows::core::{Interface, PCWSTR, PWSTR};
use windows::Win32::Foundation::{HWND, LPARAM, RECT, WPARAM};
use windows::Win32::System::Com::CoTaskMemFree;
use windows::Win32::UI::Input::KeyboardAndMouse::{GetKeyState, VK_F11, VK_MENU, VK_RETURN};
use windows::Win32::UI::WindowsAndMessaging::{GetClientRect, PostMessageW, WM_APP};

pub const WM_APP_WV2_READY: u32 = WM_APP + 30;
pub const WM_APP_WV2_NAVIGATED: u32 = WM_APP + 31;
pub const WM_APP_WV2_FAILED: u32 = WM_APP + 32;
pub const WM_APP_TOGGLE_FULLSCREEN: u32 = WM_APP + 33;
pub const WM_APP_WV2_PROCESS_FAILED: u32 = WM_APP + 34;
pub const WM_APP_WV2_APP_READY: u32 = WM_APP + 35;
pub const PROCESS_FAILED_MAIN_RENDERER: usize = 1;
pub const PROCESS_FAILED_BROWSER_EXITED: usize = 2;

#[derive(Default)]
struct NavTracker {
    pending_attempt: Option<u64>,
    current_attempt: u64,
    nav_attempts: HashMap<u64, u64>,
}

#[derive(Default)]
pub struct SharedWebView {
    pub controller: Option<ICoreWebView2Controller>,
    pub webview: Option<ICoreWebView2>,
    pub last_error: Option<String>,
}

pub struct WebViewHost {
    shared: Arc<Mutex<SharedWebView>>,
    hwnd: HWND,
    port: u16,
    udf: PathBuf,
    shell_log: PathBuf,
    nav_tracker: Arc<Mutex<NavTracker>>,
    init_generation: Arc<AtomicU64>,
    initializing: bool,
}

impl WebViewHost {
    pub fn new(hwnd: HWND, port: u16, udf: PathBuf, shell_log: PathBuf) -> Self {
        Self {
            shared: Arc::new(Mutex::new(SharedWebView::default())),
            hwnd,
            port,
            udf,
            shell_log,
            nav_tracker: Arc::new(Mutex::new(NavTracker::default())),
            init_generation: Arc::new(AtomicU64::new(0)),
            initializing: false,
        }
    }

    pub fn invalidate_attempt(&self, attempt: u64) {
        if let Ok(mut tracker) = self.nav_tracker.lock() {
            tracker.pending_attempt = None;
            tracker.current_attempt = attempt;
        }
    }

    pub fn sync_attempt_if_changed(&self, attempt: u64) {
        if let Ok(mut tracker) = self.nav_tracker.lock() {
            if tracker.current_attempt != attempt {
                tracker.pending_attempt = None;
                tracker.current_attempt = attempt;
            }
        }
    }

    pub fn is_current_gen(&self, gen: u64) -> bool {
        self.init_generation.load(Ordering::SeqCst) == gen
    }

    pub fn accept_ready(&mut self, gen: u64) -> bool {
        if self.init_generation.load(Ordering::SeqCst) != gen || !self.is_ready() {
            return false;
        }
        self.initializing = false;
        true
    }

    pub fn start_init(&mut self) {
        if self.initializing {
            return;
        }
        self.initializing = true;
        let gen = self.init_generation.fetch_add(1, Ordering::SeqCst) + 1;
        if let Ok(mut guard) = self.shared.lock() {
            guard.last_error = None;
        }
        let _ = std::fs::create_dir_all(&self.udf);

        let hwnd_raw = self.hwnd.0 as isize;
        let shared = Arc::clone(&self.shared);
        let port = self.port;
        let udf_wide = wide(&self.udf.to_string_lossy());
        let shell_log = self.shell_log.clone();
        let nav_tracker = Arc::clone(&self.nav_tracker);
        let init_gen = Arc::clone(&self.init_generation);

        let env_handler = CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(
            move |err, env| {
                if init_gen.load(Ordering::SeqCst) != gen {
                    return Ok(());
                }
                if let Err(e) = err {
                    record_error(
                        &shared,
                        hwnd_raw,
                        gen,
                        format!(
                            "Microsoft Edge WebView2 Runtime is required ({e:?}). Install Evergreen WebView2 Runtime and click Retry, or run start-fsne.bat."
                        ),
                    );
                    return Ok(());
                }
                let Some(env) = env else {
                    record_error(
                        &shared,
                        hwnd_raw,
                        gen,
                        "WebView2 environment creation returned null.".to_string(),
                    );
                    return Ok(());
                };

                let shared_ctrl = Arc::clone(&shared);
                let shell_log_ctrl = shell_log.clone();
                let nav_tracker_ctrl = Arc::clone(&nav_tracker);
                let init_gen_ctrl = Arc::clone(&init_gen);
                let hwnd = HWND(hwnd_raw as *mut core::ffi::c_void);
                let ctrl_handler = CreateCoreWebView2ControllerCompletedHandler::create(Box::new(
                    move |err2, ctrl| {
                        if init_gen_ctrl.load(Ordering::SeqCst) != gen {
                            if let Some(obsolete) = ctrl {
                                unsafe {
                                    let _ = obsolete.Close();
                                }
                            }
                            return Ok(());
                        }
                        if let Err(e2) = err2 {
                            record_error(
                                &shared_ctrl,
                                hwnd_raw,
                                gen,
                                format!("Failed to initialize WebView2 controller ({e2:?})."),
                            );
                            return Ok(());
                        }
                        let Some(controller) = ctrl else {
                            record_error(
                                &shared_ctrl,
                                hwnd_raw,
                                gen,
                                "WebView2 controller creation returned null.".to_string(),
                            );
                            return Ok(());
                        };

                        unsafe {
                            if let Ok(ctrl2) = controller.cast::<ICoreWebView2Controller2>() {
                                if let Err(err) = ctrl2.SetDefaultBackgroundColor(COREWEBVIEW2_COLOR {
                                    A: 255,
                                    R: 0xF5,
                                    G: 0xF6,
                                    B: 0xF8,
                                }) {
                                    append_log(
                                        &shell_log_ctrl,
                                        &format!("Warning: SetDefaultBackgroundColor failed: {err:?}"),
                                    );
                                }
                            }
                            let mut rc = RECT::default();
                            let _ = GetClientRect(hwnd, &mut rc);
                            let _ = controller.SetBounds(rc);
                            let _ = controller.SetIsVisible(false);

                            // Intercept F11 and Alt+Enter for borderless fullscreen toggle.
                            let mut accel_tok = Default::default();
                            let accel_handler = AcceleratorKeyPressedEventHandler::create(Box::new(
                                move |_, args| {
                                    let Some(args) = args else { return Ok(()); };
                                    let mut kind = Default::default();
                                    let mut vk: u32 = 0;
                                    if args.KeyEventKind(&mut kind).is_ok()
                                        && args.VirtualKey(&mut vk).is_ok()
                                    {
                                        let is_f11 = kind == COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN
                                            && vk == u32::from(VK_F11.0);
                                        let is_alt_enter = kind
                                            == COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN
                                            && vk == u32::from(VK_RETURN.0)
                                            && (GetKeyState(i32::from(VK_MENU.0)) & (0x8000u16 as i16)) != 0;
                                        if is_f11 || is_alt_enter {
                                            let _ = args.SetHandled(true);
                                            let _ = PostMessageW(
                                                Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
                                                WM_APP_TOGGLE_FULLSCREEN,
                                                WPARAM(0),
                                                LPARAM(0),
                                            );
                                        }
                                    }
                                    Ok(())
                                },
                            ));
                            let _ = controller.add_AcceleratorKeyPressed(&accel_handler, &mut accel_tok);

                            match controller.CoreWebView2() {
                                Err(err) => {
                                    let _ = controller.Close();
                                    record_error(
                                        &shared_ctrl,
                                        hwnd_raw,
                                        gen,
                                        format!("Failed to acquire CoreWebView2 instance ({err:?})."),
                                    );
                                }
                                Ok(webview) => {
                                    if let Ok(settings) = webview.Settings() {
                                        let _ = settings.SetIsStatusBarEnabled(false);
                                        let _ = settings.SetAreDefaultContextMenusEnabled(true);
                                        let _ = settings.SetAreDevToolsEnabled(true);
                                    }
                                    // Pin WebView2 to light color scheme so OS dark mode never paints #121212 chrome.
                                    if let Ok(webview13) = webview.cast::<ICoreWebView2_13>() {
                                        if let Ok(profile) = webview13.Profile() {
                                            if let Err(err) = profile.SetPreferredColorScheme(
                                                COREWEBVIEW2_PREFERRED_COLOR_SCHEME_LIGHT,
                                            ) {
                                                append_log(
                                                    &shell_log_ctrl,
                                                    &format!("Warning: SetPreferredColorScheme(LIGHT) failed: {err:?}"),
                                                );
                                            }
                                        }
                                    }

                                    // Correlate NavigationStarting -> NavigationCompleted by WebView2 NavigationId
                                    // so a stale aborted navigation can never inherit a newer retry's attempt ID.
                                    let nav_tracker_start = Arc::clone(&nav_tracker_ctrl);
                                    let init_gen_start = Arc::clone(&init_gen_ctrl);
                                    let mut start_tok = Default::default();
                                    let start_handler = NavigationStartingEventHandler::create(Box::new(
                                        move |_, args| {
                                            if init_gen_start.load(Ordering::SeqCst) != gen {
                                                return Ok(());
                                            }
                                            if let Some(a) = args {
                                                let mut nav_id: u64 = 0;
                                                if a.NavigationId(&mut nav_id).is_ok() {
                                                    if let Ok(mut tracker) = nav_tracker_start.lock() {
                                                        if !tracker.nav_attempts.contains_key(&nav_id) {
                                                            let attempt = tracker
                                                                .pending_attempt
                                                                .take()
                                                                .unwrap_or(tracker.current_attempt);
                                                            if tracker.nav_attempts.len() > 32 {
                                                                let cur = tracker.current_attempt;
                                                                tracker.nav_attempts.retain(|_, &mut v| v == cur);
                                                            }
                                                            tracker.nav_attempts.insert(nav_id, attempt);
                                                        }
                                                    }
                                                }
                                            }
                                            Ok(())
                                        },
                                    ));
                                    let _ = webview.add_NavigationStarting(&start_handler, &mut start_tok);

                                    let nav_tracker_done = Arc::clone(&nav_tracker_ctrl);
                                    let init_gen_done = Arc::clone(&init_gen_ctrl);
                                    let mut nav_tok = Default::default();
                                    let nav_handler = NavigationCompletedEventHandler::create(Box::new(
                                        move |_, args| {
                                            if init_gen_done.load(Ordering::SeqCst) != gen {
                                                return Ok(());
                                            }
                                            let mut is_success = true;
                                            let mut is_cancelled = false;
                                            let mut nav_id: Option<u64> = None;
                                            if let Some(a) = args {
                                                let mut ok = windows_core::BOOL(0);
                                                if a.IsSuccess(&mut ok).is_ok() {
                                                    is_success = ok.as_bool();
                                                }
                                                let mut status = COREWEBVIEW2_WEB_ERROR_STATUS::default();
                                                if a.WebErrorStatus(&mut status).is_ok() {
                                                    is_cancelled = status == COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED;
                                                }
                                                let mut id: u64 = 0;
                                                if a.NavigationId(&mut id).is_ok() {
                                                    nav_id = Some(id);
                                                }
                                            }
                                            let attempt = nav_tracker_done
                                                .lock()
                                                .ok()
                                                .and_then(|mut t| nav_id.and_then(|id| t.nav_attempts.remove(&id)))
                                                .unwrap_or(0);
                                            let flags = usize::from(is_success) | (usize::from(is_cancelled) << 1);
                                            let _ = PostMessageW(
                                                Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
                                                WM_APP_WV2_NAVIGATED,
                                                WPARAM(flags),
                                                LPARAM(attempt as isize),
                                            );
                                            Ok(())
                                        },
                                    ));
                                    let _ = webview.add_NavigationCompleted(&nav_handler, &mut nav_tok);

                                    let nav_tracker_msg = Arc::clone(&nav_tracker_ctrl);
                                    let init_gen_msg = Arc::clone(&init_gen_ctrl);
                                    let mut msg_tok = Default::default();
                                    let msg_handler = WebMessageReceivedEventHandler::create(Box::new(
                                        move |_, args| {
                                            if init_gen_msg.load(Ordering::SeqCst) != gen {
                                                return Ok(());
                                            }
                                            let Some(args) = args else { return Ok(()); };
                                            let mut raw = PWSTR::null();
                                            if args.TryGetWebMessageAsString(&mut raw).is_ok() && !raw.is_null() {
                                                let text = raw.to_string().unwrap_or_default();
                                                CoTaskMemFree(Some(raw.0.cast()));
                                                if text == "fsne:ready" {
                                                    let attempt = nav_tracker_msg
                                                        .lock()
                                                        .ok()
                                                        .and_then(|t| {
                                                            if t.pending_attempt.is_some() {
                                                                None
                                                            } else {
                                                                Some(t.current_attempt)
                                                            }
                                                        });
                                                    if let Some(attempt) = attempt {
                                                        let _ = PostMessageW(
                                                            Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
                                                            WM_APP_WV2_APP_READY,
                                                            WPARAM(0),
                                                            LPARAM(attempt as isize),
                                                        );
                                                    }
                                                }
                                            }
                                            Ok(())
                                        },
                                    ));
                                    let _ = webview.add_WebMessageReceived(&msg_handler, &mut msg_tok);

                                    // Keep external links in the default system browser; keep FSNE inside the app.
                                    let mut nw_tok = Default::default();
                                    let nw_handler = NewWindowRequestedEventHandler::create(Box::new(
                                        move |sender, args| {
                                            let Some(args) = args else { return Ok(()); };
                                            let mut uri_raw = PWSTR::null();
                                            if args.Uri(&mut uri_raw).is_ok() && !uri_raw.is_null() {
                                                let uri = uri_raw.to_string().unwrap_or_default();
                                                CoTaskMemFree(Some(uri_raw.0.cast()));
                                                if is_external_http_url(&uri, DEFAULT_HOST, port) {
                                                    let _ = args.SetHandled(true);
                                                    shell_open_target(&uri);
                                                } else if is_same_app_origin(&uri, DEFAULT_HOST, port) {
                                                    let _ = args.SetHandled(true);
                                                    if let Some(wv) = sender {
                                                        let w_uri = wide(&uri);
                                                        let _ = wv.Navigate(PCWSTR(w_uri.as_ptr()));
                                                    }
                                                } else {
                                                    // Block unknown schemes (file://, javascript:, etc.) in popups.
                                                    let _ = args.SetHandled(true);
                                                }
                                            }
                                            Ok(())
                                        },
                                    ));
                                    let _ = webview.add_NewWindowRequested(&nw_handler, &mut nw_tok);

                                    // Recover only from main-browser or top-level renderer failures; let Chromium
                                    // self-recover GPU/utility/sandbox exits without wiping active UI state.
                                    let shell_log_pf = shell_log_ctrl.clone();
                                    let init_gen_pf = Arc::clone(&init_gen_ctrl);
                                    let mut pf_tok = Default::default();
                                    let pf_handler = ProcessFailedEventHandler::create(Box::new(
                                        move |_, args| {
                                            if init_gen_pf.load(Ordering::SeqCst) != gen {
                                                return Ok(());
                                            }
                                            let kind = args
                                                .and_then(|a| {
                                                    let mut k = COREWEBVIEW2_PROCESS_FAILED_KIND::default();
                                                    a.ProcessFailedKind(&mut k).ok().map(|_| k)
                                                });
                                            let code = match kind {
                                                Some(k) if k == COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED => {
                                                    Some(PROCESS_FAILED_BROWSER_EXITED)
                                                }
                                                Some(k)
                                                    if k == COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED
                                                        || k == COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_UNRESPONSIVE =>
                                                {
                                                    Some(PROCESS_FAILED_MAIN_RENDERER)
                                                }
                                                other => {
                                                    append_log(
                                                        &shell_log_pf,
                                                        &format!(
                                                            "WebView2 auxiliary process exited ({other:?}); letting Chromium self-recover without reload."
                                                        ),
                                                    );
                                                    None
                                                }
                                            };
                                            if let Some(code) = code {
                                                let _ = PostMessageW(
                                                    Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
                                                    WM_APP_WV2_PROCESS_FAILED,
                                                    WPARAM(code),
                                                    LPARAM(gen as isize),
                                                );
                                            }
                                            Ok(())
                                        },
                                    ));
                                    let _ = webview.add_ProcessFailed(&pf_handler, &mut pf_tok);

                                    if let Ok(mut guard) = shared_ctrl.lock() {
                                        guard.controller = Some(controller);
                                        guard.webview = Some(webview);
                                        guard.last_error = None;
                                    }
                                    let _ = PostMessageW(
                                        Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
                                        WM_APP_WV2_READY,
                                        WPARAM(0),
                                        LPARAM(gen as isize),
                                    );
                                }
                            }
                        }
                        Ok(())
                    },
                ));

                if let Err(e) = unsafe { env.CreateCoreWebView2Controller(hwnd, &ctrl_handler) } {
                    record_error(
                        &shared,
                        hwnd_raw,
                        gen,
                        format!("CreateCoreWebView2Controller failed ({e:?})."),
                    );
                }
                Ok(())
            },
        ));

        let res = unsafe {
            CreateCoreWebView2EnvironmentWithOptions(
                PCWSTR::null(),
                PCWSTR(udf_wide.as_ptr()),
                None,
                &env_handler,
            )
        };
        if let Err(e) = res {
            self.initializing = false;
            record_error(
                &self.shared,
                hwnd_raw,
                gen,
                format!(
                    "Microsoft Edge WebView2 Runtime is not available ({e:?}). Install Evergreen WebView2 Runtime and click Retry, or run start-fsne.bat."
                ),
            );
        }
    }

    pub fn is_ready(&self) -> bool {
        self.shared
            .lock()
            .map(|g| g.webview.is_some() && g.controller.is_some())
            .unwrap_or(false)
    }

    pub fn take_error_for_gen(&mut self, gen: u64) -> Option<String> {
        if self.init_generation.load(Ordering::SeqCst) != gen {
            return None;
        }
        self.initializing = false;
        self.shared.lock().ok().and_then(|mut g| g.last_error.take())
    }

    pub fn clone_controller(&self) -> Option<ICoreWebView2Controller> {
        self.shared.lock().ok().and_then(|g| g.controller.clone())
    }

    pub fn navigate(&self, url: &str, attempt: u64) -> bool {
        if let Ok(mut tracker) = self.nav_tracker.lock() {
            tracker.pending_attempt = Some(attempt);
            tracker.current_attempt = attempt;
        }
        let wv = self.shared.lock().ok().and_then(|g| g.webview.clone());
        let Some(wv) = wv else {
            return false;
        };
        let w = wide(url);
        let ok = unsafe { wv.Navigate(PCWSTR(w.as_ptr())) }.is_ok();
        if !ok {
            if let Ok(mut tracker) = self.nav_tracker.lock() {
                tracker.pending_attempt = None;
            }
        }
        ok
    }

    pub fn reload(&self, attempt: u64) -> bool {
        if let Ok(mut tracker) = self.nav_tracker.lock() {
            tracker.pending_attempt = Some(attempt);
            tracker.current_attempt = attempt;
        }
        let wv = self.shared.lock().ok().and_then(|g| g.webview.clone());
        let Some(wv) = wv else {
            return false;
        };
        let ok = unsafe { wv.Reload() }.is_ok();
        if !ok {
            if let Ok(mut tracker) = self.nav_tracker.lock() {
                tracker.pending_attempt = None;
            }
        }
        ok
    }

    pub fn stop(&self) {
        if let Ok(mut tracker) = self.nav_tracker.lock() {
            tracker.pending_attempt = None;
        }
        let wv = self.shared.lock().ok().and_then(|g| g.webview.clone());
        if let Some(wv) = wv {
            unsafe {
                let _ = wv.Stop();
            }
        }
    }

    pub fn take_controller_for_close(&mut self) -> Option<ICoreWebView2Controller> {
        self.initializing = false;
        self.init_generation.fetch_add(1, Ordering::SeqCst);
        if let Ok(mut tracker) = self.nav_tracker.lock() {
            tracker.pending_attempt = None;
            tracker.nav_attempts.clear();
        }
        if let Ok(mut guard) = self.shared.lock() {
            guard.webview = None;
            guard.controller.take()
        } else {
            None
        }
    }

    pub fn close(&mut self) {
        if let Some(ctrl) = self.take_controller_for_close() {
            unsafe {
                let _ = ctrl.Close();
            }
        }
    }
}

pub fn resize_controller_to_client(hwnd: HWND, ctrl: &ICoreWebView2Controller) {
    let mut rc = RECT::default();
    unsafe {
        let _ = GetClientRect(hwnd, &mut rc);
        let _ = ctrl.SetBounds(rc);
    }
}

pub fn set_controller_visible(ctrl: &ICoreWebView2Controller, visible: bool) {
    unsafe {
        let _ = ctrl.SetIsVisible(visible);
        if visible {
            let _ = ctrl.MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
        }
    }
}

impl Drop for WebViewHost {
    fn drop(&mut self) {
        self.close();
    }
}

fn record_error(shared: &Arc<Mutex<SharedWebView>>, hwnd_raw: isize, gen: u64, message: String) {
    if let Ok(mut guard) = shared.lock() {
        guard.last_error = Some(message);
    }
    unsafe {
        let _ = PostMessageW(
            Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
            WM_APP_WV2_FAILED,
            WPARAM(0),
            LPARAM(gen as isize),
        );
    }
}
