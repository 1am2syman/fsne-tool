//! Native Win32 main window: maximized startup, F11 fullscreen, hide-to-tray on X, explicit exit.

#![cfg(windows)]

use crate::backend::{
    ensure_shortcuts_background, spawn_quit_helper, BackendEvent, BackendMonitor, EventQueue,
    RuntimePaths, WM_APP_BACKEND_EVENT,
};
use crate::config::{
    activate_message_name, exit_message_name, window_class_for_install, APP_PATH, PRODUCT_ID,
};
use crate::protocol::post_window_ready;
use crate::shell_state::{ProcessFailureKind, ViewAction, ViewState};
use crate::splash::{pt_in_rect, SplashRenderer, SplashState};
use crate::tray::{
    show_context_menu_for, TrayIcon, CMD_TRAY_FULLSCREEN, CMD_TRAY_OPEN, CMD_TRAY_OPEN_LOGS,
    CMD_TRAY_QUIT, WM_APP_TRAY,
};
use crate::webview::{
    resize_controller_to_client, set_controller_visible, WebViewHost,
    PROCESS_FAILED_BROWSER_EXITED, PROCESS_FAILED_MAIN_RENDERER, WM_APP_TOGGLE_FULLSCREEN,
    WM_APP_WV2_APP_READY, WM_APP_WV2_FAILED, WM_APP_WV2_NAVIGATED, WM_APP_WV2_PROCESS_FAILED,
    WM_APP_WV2_READY,
};
use crate::win_util::{
    append_log, current_process_created, register_window_message, shell_open_target, wide,
    OwnedIcon,
};
use std::cell::RefCell;
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};
use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2Controller;
use windows::core::PCWSTR;
use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, RECT, WPARAM};
use windows::Win32::Graphics::Dwm::{DwmFlush, DwmSetWindowAttribute, DWMWA_CAPTION_COLOR};
use windows::Win32::Graphics::Gdi::{
    BeginPaint, EndPaint, GetMonitorInfoW, InvalidateRect, MonitorFromWindow, UpdateWindow,
    MONITORINFO, MONITOR_DEFAULTTONEAREST, PAINTSTRUCT,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::GetCurrentProcessId;
use windows::Win32::UI::Input::KeyboardAndMouse::{VK_F11, VK_RETURN};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetMessageW,
    GetSystemMetrics, GetWindowLongPtrW, GetWindowLongW, GetWindowPlacement, IsIconic,
    IsWindowVisible, LoadCursorW, LoadImageW, PostMessageW, PostQuitMessage, RegisterClassExW,
    SendMessageW, SetForegroundWindow, SetTimer, SetWindowLongPtrW, SetWindowLongW,
    SetWindowPlacement, SetWindowPos, ShowWindow, TranslateMessage, KillTimer, CS_HREDRAW,
    CS_VREDRAW, GWL_EXSTYLE, GWL_STYLE, GWLP_USERDATA, HICON, HWND_TOP, ICON_BIG, ICON_SMALL,
    IDC_ARROW, IMAGE_ICON, LR_DEFAULTCOLOR, MSG, SM_CXICON, SM_CXSMICON, SM_CYICON, SM_CYSMICON,
    SWP_FRAMECHANGED, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOOWNERZORDER, SWP_NOSIZE, SWP_NOZORDER,
    SW_HIDE, SW_RESTORE, SW_SHOW, SW_SHOWMAXIMIZED, WINDOWPLACEMENT, WINDOW_EX_STYLE, WINDOW_STYLE,
    WM_APP, WM_CLOSE, WM_COMMAND, WM_CONTEXTMENU, WM_DESTROY, WM_DPICHANGED, WM_ERASEBKGND,
    WM_KEYDOWN, WM_LBUTTONDBLCLK, WM_LBUTTONUP, WM_MOUSEMOVE, WM_NCDESTROY, WM_PAINT, WM_RBUTTONUP,
    WM_SIZE, WM_SYSKEYDOWN, WM_TIMER, WNDCLASSEXW, WS_EX_CLIENTEDGE, WS_EX_DLGMODALFRAME,
    WS_EX_STATICEDGE, WS_EX_WINDOWEDGE, WS_MAXIMIZE, WS_OVERLAPPEDWINDOW, WS_POPUP,
};

const REVEAL_FALLBACK_TIMER_ID: usize = 1;
const NAV_TIMEOUT_TIMER_ID: usize = 2;
const WM_APP_SPLASH_TICK: u32 = WM_APP + 40;

/// Lightweight DWM VSync pacer that wakes the main UI thread on every monitor vblank
/// without blocking `GetMessageW` or suffering Win32 `WM_TIMER` 15.625ms quantization.
/// Never touches Direct2D, GDI, or `SendMessageW`, eliminating cross-thread HWND deadlocks.
struct SplashPacer {
    stop: Arc<AtomicBool>,
}

impl SplashPacer {
    fn start(hwnd: HWND, tick_pending: Arc<AtomicBool>) -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        let stop_bg = Arc::clone(&stop);
        let hwnd_raw = hwnd.0 as isize;
        tick_pending.store(false, Ordering::Release);
        let _ = thread::Builder::new()
            .name("fsne-splash-vsync".to_string())
            .spawn(move || {
                while !stop_bg.load(Ordering::Acquire) {
                    let t0 = Instant::now();
                    let flushed = unsafe { DwmFlush().is_ok() };
                    // Guard against headless/RDP environments where DwmFlush returns immediately.
                    if !flushed || t0.elapsed() < Duration::from_millis(4) {
                        thread::sleep(Duration::from_millis(16));
                    }
                    if stop_bg.load(Ordering::Acquire) {
                        break;
                    }
                    // Coalesce so a momentarily busy UI thread never accumulates stale frame ticks.
                    if !tick_pending.swap(true, Ordering::AcqRel) {
                        let target = HWND(hwnd_raw as *mut core::ffi::c_void);
                        unsafe {
                            let _ = PostMessageW(
                                Some(target),
                                WM_APP_SPLASH_TICK,
                                WPARAM(0),
                                LPARAM(0),
                            );
                        }
                    }
                }
            });
        Self { stop }
    }
}

impl Drop for SplashPacer {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
    }
}

struct AppWindow {
    hwnd: HWND,
    paths: RuntimePaths,
    process_created: String,
    activate_msg: u32,
    exit_msg: u32,
    taskbar_created_msg: u32,
    queue: Arc<EventQueue>,
    monitor: Option<BackendMonitor>,
    webview: WebViewHost,
    tray: Option<TrayIcon>,
    splash: SplashState,
    splash_renderer: SplashRenderer,
    splash_pacer: Option<SplashPacer>,
    splash_tick_pending: Arc<AtomicBool>,
    pending_url: Option<String>,
    view: ViewState,
    hidden_to_tray: bool,
    exiting_flag: Arc<AtomicBool>,
    is_fullscreen: bool,
    saved_style: i32,
    saved_ex_style: i32,
    saved_placement: WINDOWPLACEMENT,
    _icon_big: Option<OwnedIcon>,
    _icon_small: Option<OwnedIcon>,
}

/// Re-entrant Win32/COM operations executed strictly AFTER releasing the `RefCell<AppWindow>`
/// borrow in `wnd_proc`, preventing simultaneous `&mut AppWindow` aliasing (Rust UB) and
/// nested-message-loop use-after-free.
enum DeferredWin32 {
    ShowAndFocus,
    HideWindow,
    SetFullscreen { enable: bool },
    SetWindowRect(RECT),
    ResizeController(ICoreWebView2Controller),
    SetControllerVisible {
        ctrl: ICoreWebView2Controller,
        visible: bool,
    },
    CloseController(ICoreWebView2Controller),
    ShowTrayMenu { window_visible: bool },
    ShellOpen(String),
    DestroyWindow,
    PaintSplashIfUnrevealed,
}

impl AppWindow {
    fn sync_splash_pacer(&mut self) {
        let should_animate = self.view.should_animate_splash(self.hidden_to_tray)
            && self.splash.error_text.is_none();
        if should_animate {
            if self.splash_pacer.is_none() {
                self.splash_pacer = Some(SplashPacer::start(
                    self.hwnd,
                    Arc::clone(&self.splash_tick_pending),
                ));
            }
        } else {
            self.splash_pacer = None;
        }
    }

    fn kill_all_timers(&self) {
        unsafe {
            let _ = KillTimer(Some(self.hwnd), REVEAL_FALLBACK_TIMER_ID);
            let _ = KillTimer(Some(self.hwnd), NAV_TIMEOUT_TIMER_ID);
        }
    }

    fn paint_splash_direct(&mut self) {
        if self.view.webview_revealed || self.hidden_to_tray {
            return;
        }
        if unsafe { IsIconic(self.hwnd).as_bool() } {
            return;
        }
        if self.splash_renderer.is_gpu_ready() {
            if !self.splash_renderer.paint(
                self.hwnd,
                None,
                &mut self.splash,
                &self.paths.shell_log,
            ) {
                unsafe {
                    let _ = InvalidateRect(Some(self.hwnd), None, false);
                }
            }
        } else {
            unsafe {
                let _ = InvalidateRect(Some(self.hwnd), None, false);
            }
        }
    }

    fn apply_view_actions(&mut self, actions: Vec<ViewAction>, deferred: &mut Vec<DeferredWin32>) {
        // Keep tracker's current_attempt synced without rewriting in-flight NavigationId entries.
        let mut needs_splash_repaint = false;
        let mut initiated_navigation = false;
        for action in actions {
            match action {
                ViewAction::Navigate { attempt } => {
                    initiated_navigation = true;
                    let url = self
                        .pending_url
                        .clone()
                        .unwrap_or_else(|| self.paths.app_url());
                    if !self.webview.navigate(&url, attempt) {
                        append_log(&self.paths.shell_log, "Warning: WebView2 Navigate() failed.");
                        let fallback = self.view.on_navigate_call_failed();
                        self.apply_view_actions(fallback, deferred);
                        return;
                    }
                }
                ViewAction::Reload { attempt } => {
                    initiated_navigation = true;
                    if !self.webview.reload(attempt) {
                        append_log(&self.paths.shell_log, "Warning: WebView2 Reload() failed.");
                        let fallback = self.view.on_navigate_call_failed();
                        self.apply_view_actions(fallback, deferred);
                        return;
                    }
                }
                ViewAction::StopNavigation => {
                    self.webview.stop();
                }
                ViewAction::ReinitWebView => {
                    if let Some(ctrl) = self.webview.take_controller_for_close() {
                        deferred.push(DeferredWin32::CloseController(ctrl));
                    }
                    self.webview.start_init();
                    needs_splash_repaint = true;
                }
                ViewAction::ArmRevealFallback { ms } => unsafe {
                    let _ = SetTimer(Some(self.hwnd), REVEAL_FALLBACK_TIMER_ID, ms, None);
                },
                ViewAction::ArmNavTimeout { ms } => unsafe {
                    let _ = SetTimer(Some(self.hwnd), NAV_TIMEOUT_TIMER_ID, ms, None);
                },
                ViewAction::KillNavTimeout => unsafe {
                    let _ = KillTimer(Some(self.hwnd), NAV_TIMEOUT_TIMER_ID);
                },
                ViewAction::KillAllTimers => {
                    self.kill_all_timers();
                }
                ViewAction::RevealWebView => {
                    self.sync_splash_pacer();
                    self.splash_renderer.release_target();
                    if let Some(ctrl) = self.webview.clone_controller() {
                        deferred.push(DeferredWin32::ResizeController(ctrl.clone()));
                        if !self.hidden_to_tray {
                            deferred.push(DeferredWin32::SetControllerVisible {
                                ctrl,
                                visible: true,
                            });
                        }
                    }
                }
                ViewAction::HideWebView => {
                    if let Some(ctrl) = self.webview.clone_controller() {
                        deferred.push(DeferredWin32::SetControllerVisible {
                            ctrl,
                            visible: false,
                        });
                    }
                    needs_splash_repaint = true;
                }
                ViewAction::ShowError(message) => {
                    append_log(&self.paths.shell_log, &format!("View error: {message}"));
                    self.splash.set_error(message);
                    if self.hidden_to_tray {
                        self.prepare_show_and_focus(deferred);
                    }
                    needs_splash_repaint = true;
                }
            }
        }
        if !initiated_navigation {
            self.webview.sync_attempt_if_changed(self.view.attempt);
        }
        self.sync_splash_pacer();
        if needs_splash_repaint && !self.view.webview_revealed {
            deferred.push(DeferredWin32::PaintSplashIfUnrevealed);
        }
    }

    fn report_window_ready_async(&self, nonce: String) {
        let port = self.paths.port;
        let hwnd_raw = self.hwnd.0 as isize;
        let pid = unsafe { GetCurrentProcessId() };
        let created = self.process_created.clone();
        let shell_log = self.paths.shell_log.clone();
        let exiting = Arc::clone(&self.exiting_flag);
        thread::spawn(move || {
            // Retry briefly in case the backend is transiently busy with a first-load upgrade.
            for attempt in 0..12 {
                if exiting.load(Ordering::SeqCst) {
                    return;
                }
                if post_window_ready(port, APP_PATH, &nonce, hwnd_raw, pid, &created) {
                    return;
                }
                if attempt + 1 < 12 {
                    thread::sleep(Duration::from_millis(500));
                }
            }
            if !exiting.load(Ordering::SeqCst) {
                append_log(&shell_log, "Warning: backend did not confirm /api/app/window-ready.");
            }
        });
    }

    fn prepare_hide_to_tray(&mut self, deferred: &mut Vec<DeferredWin32>) {
        self.hidden_to_tray = true;
        self.sync_splash_pacer();
        if let Some(ctrl) = self.webview.clone_controller() {
            deferred.push(DeferredWin32::SetControllerVisible {
                ctrl,
                visible: false,
            });
        }
        deferred.push(DeferredWin32::HideWindow);
        if let Some(ref mut tray) = self.tray {
            tray.set_tooltip("FSNE — Running in background");
        }
    }

    fn prepare_show_and_focus(&mut self, deferred: &mut Vec<DeferredWin32>) {
        self.hidden_to_tray = false;
        self.sync_splash_pacer();
        deferred.push(DeferredWin32::ShowAndFocus);
        if self.view.webview_revealed {
            if let Some(ctrl) = self.webview.clone_controller() {
                deferred.push(DeferredWin32::ResizeController(ctrl.clone()));
                deferred.push(DeferredWin32::SetControllerVisible {
                    ctrl,
                    visible: true,
                });
            }
        } else {
            deferred.push(DeferredWin32::PaintSplashIfUnrevealed);
        }
        if let Some(ref mut tray) = self.tray {
            tray.set_tooltip("FSNE");
        }
    }

    fn prepare_toggle_fullscreen(&mut self, deferred: &mut Vec<DeferredWin32>) {
        let enable = !self.is_fullscreen;
        if enable {
            unsafe {
                self.saved_placement.length = core::mem::size_of::<WINDOWPLACEMENT>() as u32;
                let _ = GetWindowPlacement(self.hwnd, &mut self.saved_placement);
                self.saved_style = GetWindowLongW(self.hwnd, GWL_STYLE);
                self.saved_ex_style = GetWindowLongW(self.hwnd, GWL_EXSTYLE);
            }
        }
        self.is_fullscreen = enable;
        deferred.push(DeferredWin32::SetFullscreen { enable });
        if let Some(ctrl) = self.webview.clone_controller() {
            deferred.push(DeferredWin32::ResizeController(ctrl));
        }
        if !self.view.webview_revealed {
            deferred.push(DeferredWin32::PaintSplashIfUnrevealed);
        }
    }

    fn retry_startup(&mut self, deferred: &mut Vec<DeferredWin32>) {
        self.splash.reset_for_retry("Retrying FSNE startup");
        self.pending_url = None;
        let actions = self.view.on_retry();
        self.apply_view_actions(actions, deferred);
        if !self.webview.is_ready() {
            self.webview.start_init();
        }
        if let Some(mut old) = self.monitor.take() {
            old.stop();
        }
        // Discard any stale events pushed by the stopped monitor before starting the fresh attempt.
        let _ = self.queue.drain();
        self.monitor = Some(BackendMonitor::start(
            self.paths.clone(),
            self.hwnd.0 as isize,
            Arc::clone(&self.queue),
        ));
    }

    /// Tear down owned resources before `DestroyWindow`; re-entrant COM `Close()` and
    /// `DestroyWindow` are queued in `deferred` and executed after releasing `RefMut<AppWindow>`.
    fn prepare_exit(&mut self, deferred: &mut Vec<DeferredWin32>) {
        if !self.view.on_prepare_exit() {
            return;
        }
        self.webview.invalidate_attempt(self.view.attempt);
        self.exiting_flag.store(true, Ordering::SeqCst);
        self.sync_splash_pacer();
        self.splash_renderer.release_target();
        self.kill_all_timers();
        self.tray = None;
        if let Some(ctrl) = self.webview.take_controller_for_close() {
            deferred.push(DeferredWin32::CloseController(ctrl));
        }
        if let Some(mut mon) = self.monitor.take() {
            mon.stop();
        }
        deferred.push(DeferredWin32::DestroyWindow);
    }

    fn handle_backend_events(&mut self, deferred: &mut Vec<DeferredWin32>) {
        for event in self.queue.drain() {
            match event {
                BackendEvent::Progress(text) => {
                    self.splash.status_text = text;
                    if !self.view.webview_revealed {
                        deferred.push(DeferredWin32::PaintSplashIfUnrevealed);
                    }
                }
                BackendEvent::BootListening(url) => {
                    // Record the app URL, but keep playing the native Frame-1 Selling Queue
                    // animation continuously until the real backend is ready (no double splash).
                    self.pending_url = Some(url);
                }
                BackendEvent::BackendReady { instance_nonce } => {
                    self.splash.status_text = "Loading workspace".to_string();
                    self.report_window_ready_async(instance_nonce);
                    if self.pending_url.is_none() {
                        self.pending_url = Some(self.paths.app_url());
                    }
                    let actions = self.view.on_backend_ready();
                    self.apply_view_actions(actions, deferred);
                }
                BackendEvent::StartupFailed(message) => {
                    append_log(&self.paths.shell_log, &format!("Startup failed: {message}"));
                    self.splash.set_error(message);
                    let actions = self.view.on_startup_failed();
                    self.apply_view_actions(actions, deferred);
                    if self.hidden_to_tray {
                        self.prepare_show_and_focus(deferred);
                    }
                }
                BackendEvent::BackendExited => {
                    self.prepare_exit(deferred);
                    return;
                }
            }
        }
    }
}

fn execute_deferred(hwnd: HWND, cell: &Rc<RefCell<AppWindow>>, deferred: Vec<DeferredWin32>) {
    for op in deferred {
        match op {
            DeferredWin32::ShowAndFocus => unsafe {
                if !IsWindowVisible(hwnd).as_bool() {
                    let _ = ShowWindow(hwnd, SW_SHOW);
                } else if IsIconic(hwnd).as_bool() {
                    let _ = ShowWindow(hwnd, SW_RESTORE);
                }
                let _ = SetForegroundWindow(hwnd);
            },
            DeferredWin32::HideWindow => unsafe {
                let _ = ShowWindow(hwnd, SW_HIDE);
            },
            DeferredWin32::SetFullscreen { enable } => {
                let snapshot = cell.try_borrow().ok().map(|app| {
                    (app.saved_style, app.saved_ex_style, app.saved_placement)
                });
                if let Some((saved_style, saved_ex_style, mut saved_placement)) = snapshot {
                    unsafe {
                        if enable {
                            let style = (saved_style
                                & !(WS_OVERLAPPEDWINDOW.0 as i32 | WS_MAXIMIZE.0 as i32))
                                | (WS_POPUP.0 as i32);
                            let ex_mask = (WS_EX_DLGMODALFRAME.0
                                | WS_EX_WINDOWEDGE.0
                                | WS_EX_CLIENTEDGE.0
                                | WS_EX_STATICEDGE.0) as i32;
                            let ex_style = saved_ex_style & !ex_mask;

                            SetWindowLongW(hwnd, GWL_STYLE, style);
                            SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style);

                            let mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
                            let mut mi = MONITORINFO {
                                cbSize: core::mem::size_of::<MONITORINFO>() as u32,
                                ..Default::default()
                            };
                            if GetMonitorInfoW(mon, &mut mi).as_bool() {
                                let _ = SetWindowPos(
                                    hwnd,
                                    Some(HWND_TOP),
                                    mi.rcMonitor.left,
                                    mi.rcMonitor.top,
                                    mi.rcMonitor.right - mi.rcMonitor.left,
                                    mi.rcMonitor.bottom - mi.rcMonitor.top,
                                    SWP_NOOWNERZORDER | SWP_FRAMECHANGED,
                                );
                            }
                        } else {
                            let restore_style = (saved_style & !(WS_POPUP.0 as i32))
                                | (WS_OVERLAPPEDWINDOW.0 as i32);
                            SetWindowLongW(hwnd, GWL_STYLE, restore_style);
                            SetWindowLongW(hwnd, GWL_EXSTYLE, saved_ex_style);
                            saved_placement.length = core::mem::size_of::<WINDOWPLACEMENT>() as u32;
                            let _ = SetWindowPlacement(hwnd, &saved_placement);
                            let _ = SetWindowPos(
                                hwnd,
                                None,
                                0,
                                0,
                                0,
                                0,
                                SWP_NOMOVE
                                    | SWP_NOSIZE
                                    | SWP_NOZORDER
                                    | SWP_NOOWNERZORDER
                                    | SWP_FRAMECHANGED,
                            );
                        }
                    }
                }
            }
            DeferredWin32::SetWindowRect(suggested) => unsafe {
                let _ = SetWindowPos(
                    hwnd,
                    None,
                    suggested.left,
                    suggested.top,
                    suggested.right - suggested.left,
                    suggested.bottom - suggested.top,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
            },
            DeferredWin32::ResizeController(ctrl) => {
                resize_controller_to_client(hwnd, &ctrl);
            }
            DeferredWin32::SetControllerVisible { ctrl, visible } => {
                set_controller_visible(&ctrl, visible);
            }
            DeferredWin32::CloseController(ctrl) => unsafe {
                let _ = ctrl.Close();
            },
            DeferredWin32::ShowTrayMenu { window_visible } => {
                show_context_menu_for(hwnd, window_visible);
            }
            DeferredWin32::ShellOpen(target) => {
                shell_open_target(&target);
            }
            DeferredWin32::DestroyWindow => unsafe {
                let _ = DestroyWindow(hwnd);
            },
            DeferredWin32::PaintSplashIfUnrevealed => {
                if let Ok(mut app) = cell.try_borrow_mut() {
                    if !app.view.webview_revealed {
                        app.paint_splash_direct();
                    }
                }
            }
        }
    }
}

pub fn run_main_window(paths: RuntimePaths) -> Result<i32, String> {
    let hmodule = unsafe { GetModuleHandleW(PCWSTR::null()) }
        .map_err(|err| format!("GetModuleHandleW failed: {err}"))?;
    let hinstance = HINSTANCE(hmodule.0);

    let class_name = wide(&window_class_for_install(&paths.install_id));
    let title = wide(PRODUCT_ID);

    let icon_big_raw = unsafe {
        LoadImageW(
            Some(hinstance),
            PCWSTR(1usize as *const u16),
            IMAGE_ICON,
            GetSystemMetrics(SM_CXICON),
            GetSystemMetrics(SM_CYICON),
            LR_DEFAULTCOLOR,
        )
    }
    .ok()
    .map(|h| HICON(h.0));
    let icon_small_raw = unsafe {
        LoadImageW(
            Some(hinstance),
            PCWSTR(1usize as *const u16),
            IMAGE_ICON,
            GetSystemMetrics(SM_CXSMICON),
            GetSystemMetrics(SM_CYSMICON),
            LR_DEFAULTCOLOR,
        )
    }
    .ok()
    .map(|h| HICON(h.0));

    let wc = WNDCLASSEXW {
        cbSize: core::mem::size_of::<WNDCLASSEXW>() as u32,
        style: CS_HREDRAW | CS_VREDRAW,
        lpfnWndProc: Some(wnd_proc),
        hInstance: hinstance,
        hIcon: icon_big_raw.unwrap_or_default(),
        hIconSm: icon_small_raw.unwrap_or_default(),
        hCursor: unsafe { LoadCursorW(None, IDC_ARROW) }.unwrap_or_default(),
        lpszClassName: PCWSTR(class_name.as_ptr()),
        ..Default::default()
    };
    if unsafe { RegisterClassExW(&wc) } == 0 {
        return Err("RegisterClassExW failed".to_string());
    }

    let hwnd = unsafe {
        CreateWindowExW(
            WINDOW_EX_STYLE(0),
            PCWSTR(class_name.as_ptr()),
            PCWSTR(title.as_ptr()),
            WINDOW_STYLE(WS_OVERLAPPEDWINDOW.0),
            windows::Win32::UI::WindowsAndMessaging::CW_USEDEFAULT,
            windows::Win32::UI::WindowsAndMessaging::CW_USEDEFAULT,
            1360,
            840,
            None,
            None,
            Some(hinstance),
            None,
        )
    }
    .map_err(|err| format!("CreateWindowExW failed: {err}"))?;

    if let Some(ico) = icon_big_raw {
        unsafe {
            let _ = SendMessageW(hwnd, windows::Win32::UI::WindowsAndMessaging::WM_SETICON, Some(WPARAM(ICON_BIG as usize)), Some(LPARAM(ico.0 as isize)));
        }
    }
    if let Some(ico) = icon_small_raw {
        unsafe {
            let _ = SendMessageW(hwnd, windows::Win32::UI::WindowsAndMessaging::WM_SETICON, Some(WPARAM(ICON_SMALL as usize)), Some(LPARAM(ico.0 as isize)));
        }
    }

    // Match FSNE light-mode header color on Windows 11 caption bars (ignored harmlessly on Win10).
    let caption_col = COLORREF(0x00F8_F6F5);
    unsafe {
        let _ = DwmSetWindowAttribute(
            hwnd,
            DWMWA_CAPTION_COLOR,
            &caption_col as *const COLORREF as *const core::ffi::c_void,
            core::mem::size_of::<COLORREF>() as u32,
        );
    }

    let queue = Arc::new(EventQueue::new());
    let process_created = current_process_created()?;
    let activate_msg = register_window_message(&activate_message_name(&paths.install_id));
    let exit_msg = register_window_message(&exit_message_name(&paths.install_id));
    let taskbar_created_msg = register_window_message("TaskbarCreated");

    let tray_icon_handle = icon_small_raw.or(icon_big_raw).unwrap_or_default();
    let tray = Some(TrayIcon::add(hwnd, tray_icon_handle, "FSNE"));

    let state = Rc::new(RefCell::new(AppWindow {
        hwnd,
        paths: paths.clone(),
        process_created,
        activate_msg,
        exit_msg,
        taskbar_created_msg,
        queue: Arc::clone(&queue),
        monitor: None,
        webview: WebViewHost::new(
            hwnd,
            paths.port,
            paths.webview_udf.clone(),
            paths.shell_log.clone(),
        ),
        tray,
        splash: SplashState::new(),
        splash_renderer: SplashRenderer::new(),
        splash_pacer: None,
        splash_tick_pending: Arc::new(AtomicBool::new(false)),
        pending_url: None,
        view: ViewState::new(),
        hidden_to_tray: false,
        exiting_flag: Arc::new(AtomicBool::new(false)),
        is_fullscreen: false,
        saved_style: WS_OVERLAPPEDWINDOW.0 as i32,
        saved_ex_style: 0,
        saved_placement: WINDOWPLACEMENT {
            length: core::mem::size_of::<WINDOWPLACEMENT>() as u32,
            ..Default::default()
        },
        _icon_big: icon_big_raw.and_then(OwnedIcon::new),
        _icon_small: icon_small_raw.and_then(OwnedIcon::new),
    }));

    let state_ptr = Rc::into_raw(Rc::clone(&state));
    unsafe {
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, state_ptr as isize);
    }

    // Show normal maximized window with native titlebar and paint Frame-1 splash synchronously!
    unsafe {
        let _ = ShowWindow(hwnd, SW_SHOWMAXIMIZED);
        let _ = UpdateWindow(hwnd);
        let _ = SetForegroundWindow(hwnd);
    }

    // Start VSync splash pacer, WebView2 init, and Python backend monitor in parallel.
    ensure_shortcuts_background(&paths);
    let monitor = BackendMonitor::start(paths, hwnd.0 as isize, queue);
    {
        let mut app = state.borrow_mut();
        app.monitor = Some(monitor);
        app.sync_splash_pacer();
        app.webview.start_init();
    }
    drop(state);

    let mut msg = MSG::default();
    unsafe {
        while GetMessageW(&mut msg, None, 0, 0).as_bool() {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }

    Ok(msg.wParam.0 as i32)
}

unsafe extern "system" fn wnd_proc(
    hwnd: HWND,
    msg: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *const RefCell<AppWindow>;
    if ptr.is_null() {
        return DefWindowProcW(hwnd, msg, wparam, lparam);
    }

    if msg == WM_NCDESTROY {
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
        // Release the window's owned reference; any outer wnd_proc frame holding a cloned Rc
        // stays valid until it unwinds (zero use-after-free even across nested modal loops).
        drop(Rc::from_raw(ptr));
        return LRESULT(0);
    }

    // Pin a strong Rc reference for the duration of this wnd_proc invocation.
    Rc::increment_strong_count(ptr);
    let cell = Rc::from_raw(ptr);

    let mut deferred = Vec::new();
    let result = {
        let Ok(mut app) = cell.try_borrow_mut() else {
            if msg == WM_PAINT {
                let mut ps = PAINTSTRUCT::default();
                let _ = BeginPaint(hwnd, &mut ps);
                let _ = EndPaint(hwnd, &ps);
                let _ = InvalidateRect(Some(hwnd), None, false);
                return LRESULT(0);
            }
            return DefWindowProcW(hwnd, msg, wparam, lparam);
        };

        if msg == app.activate_msg && app.activate_msg != 0 {
            app.prepare_show_and_focus(&mut deferred);
            Some(LRESULT(0))
        } else if msg == app.exit_msg && app.exit_msg != 0 {
            app.prepare_exit(&mut deferred);
            Some(LRESULT(0))
        } else if msg == app.taskbar_created_msg && app.taskbar_created_msg != 0 {
            let tip = if app.hidden_to_tray {
                "FSNE — Running in background"
            } else {
                "FSNE"
            };
            if let Some(ref mut tray) = app.tray {
                tray.ensure_added(tip);
            }
            Some(LRESULT(0))
        } else {
            match msg {
                WM_PAINT => {
                    let mut ps = PAINTSTRUCT::default();
                    let hdc = BeginPaint(hwnd, &mut ps);
                    let app = &mut *app;
                    if !app.view.webview_revealed {
                        app.splash_renderer.paint(
                            hwnd,
                            Some(hdc),
                            &mut app.splash,
                            &app.paths.shell_log,
                        );
                    }
                    let _ = EndPaint(hwnd, &ps);
                    Some(LRESULT(0))
                }
                WM_ERASEBKGND => Some(LRESULT(1)),
                WM_SIZE => {
                    if let Some(ctrl) = app.webview.clone_controller() {
                        deferred.push(DeferredWin32::ResizeController(ctrl));
                    }
                    if !app.view.webview_revealed {
                        deferred.push(DeferredWin32::PaintSplashIfUnrevealed);
                    }
                    Some(LRESULT(0))
                }
                WM_DPICHANGED => {
                    if !app.is_fullscreen && lparam.0 != 0 {
                        let suggested = *(lparam.0 as *const RECT);
                        deferred.push(DeferredWin32::SetWindowRect(suggested));
                    }
                    if let Some(ctrl) = app.webview.clone_controller() {
                        deferred.push(DeferredWin32::ResizeController(ctrl));
                    }
                    if !app.view.webview_revealed {
                        deferred.push(DeferredWin32::PaintSplashIfUnrevealed);
                    }
                    Some(LRESULT(0))
                }
                WM_KEYDOWN => {
                    if wparam.0 == usize::from(VK_F11.0) {
                        app.prepare_toggle_fullscreen(&mut deferred);
                        Some(LRESULT(0))
                    } else {
                        None
                    }
                }
                WM_SYSKEYDOWN => {
                    if wparam.0 == usize::from(VK_RETURN.0) && (lparam.0 & (1 << 29)) != 0 {
                        app.prepare_toggle_fullscreen(&mut deferred);
                        Some(LRESULT(0))
                    } else {
                        None
                    }
                }
                WM_MOUSEMOVE => {
                    if !app.view.webview_revealed && app.splash.error_text.is_some() {
                        let x = (lparam.0 & 0xFFFF) as i16 as i32;
                        let y = ((lparam.0 >> 16) & 0xFFFF) as i16 as i32;
                        let hr = pt_in_rect(app.splash.buttons.retry, x, y);
                        let hl = pt_in_rect(app.splash.buttons.open_log, x, y);
                        if hr != app.splash.hover_retry || hl != app.splash.hover_log {
                            app.splash.hover_retry = hr;
                            app.splash.hover_log = hl;
                            deferred.push(DeferredWin32::PaintSplashIfUnrevealed);
                        }
                    }
                    Some(LRESULT(0))
                }
                WM_LBUTTONUP => {
                    if !app.view.webview_revealed && app.splash.error_text.is_some() {
                        let x = (lparam.0 & 0xFFFF) as i16 as i32;
                        let y = ((lparam.0 >> 16) & 0xFFFF) as i16 as i32;
                        if pt_in_rect(app.splash.buttons.retry, x, y) {
                            app.retry_startup(&mut deferred);
                        } else if pt_in_rect(app.splash.buttons.open_log, x, y) {
                            if let Some(dir) = app.paths.backend_log.parent() {
                                let _ = std::fs::create_dir_all(dir);
                                deferred.push(DeferredWin32::ShellOpen(dir.to_string_lossy().into_owned()));
                            }
                        }
                    }
                    Some(LRESULT(0))
                }
                WM_TIMER => {
                    let actions = match wparam.0 {
                        REVEAL_FALLBACK_TIMER_ID => app.view.on_reveal_fallback_timer(),
                        NAV_TIMEOUT_TIMER_ID => app.view.on_nav_timeout_timer(),
                        _ => Vec::new(),
                    };
                    app.apply_view_actions(actions, &mut deferred);
                    Some(LRESULT(0))
                }
                WM_APP_SPLASH_TICK => {
                    app.splash_tick_pending.store(false, Ordering::Release);
                    app.paint_splash_direct();
                    Some(LRESULT(0))
                }
                WM_APP_BACKEND_EVENT => {
                    app.handle_backend_events(&mut deferred);
                    Some(LRESULT(0))
                }
                WM_APP_WV2_READY => {
                    let gen = lparam.0 as u64;
                    if app.webview.accept_ready(gen) {
                        let actions = app.view.on_webview_ready();
                        app.apply_view_actions(actions, &mut deferred);
                    }
                    Some(LRESULT(0))
                }
                WM_APP_WV2_NAVIGATED => {
                    let is_success = (wparam.0 & 1) != 0;
                    let is_cancelled = (wparam.0 & 2) != 0;
                    let attempt = lparam.0 as u64;
                    if !is_success && !is_cancelled {
                        append_log(
                            &app.paths.shell_log,
                            &format!("WebView2 navigation failed (attempt={attempt})."),
                        );
                    }
                    let actions = app.view.on_navigated(attempt, is_success, is_cancelled);
                    app.apply_view_actions(actions, &mut deferred);
                    Some(LRESULT(0))
                }
                WM_APP_WV2_APP_READY => {
                    let attempt = lparam.0 as u64;
                    let actions = app.view.on_app_ready(attempt);
                    app.apply_view_actions(actions, &mut deferred);
                    Some(LRESULT(0))
                }
                WM_APP_WV2_FAILED => {
                    let gen = lparam.0 as u64;
                    if let Some(err) = app.webview.take_error_for_gen(gen) {
                        append_log(&app.paths.shell_log, &format!("WebView2 error: {err}"));
                        app.splash.set_error(err);
                        let actions = app.view.on_webview_failed();
                        app.apply_view_actions(actions, &mut deferred);
                        if app.hidden_to_tray {
                            app.prepare_show_and_focus(&mut deferred);
                        }
                    }
                    Some(LRESULT(0))
                }
                WM_APP_WV2_PROCESS_FAILED => {
                    let gen = lparam.0 as u64;
                    if app.webview.is_current_gen(gen) {
                        let kind = match wparam.0 {
                            PROCESS_FAILED_BROWSER_EXITED => ProcessFailureKind::BrowserExited,
                            PROCESS_FAILED_MAIN_RENDERER => ProcessFailureKind::MainRendererFailed,
                            _ => ProcessFailureKind::Ignorable,
                        };
                        append_log(
                            &app.paths.shell_log,
                            &format!("WebView2 process failed ({kind:?}); recovering view."),
                        );
                        let actions = app.view.on_process_failed(kind);
                        app.apply_view_actions(actions, &mut deferred);
                    }
                    Some(LRESULT(0))
                }
                WM_APP_TOGGLE_FULLSCREEN => {
                    app.prepare_toggle_fullscreen(&mut deferred);
                    Some(LRESULT(0))
                }
                WM_APP_TRAY => {
                    let event = (lparam.0 & 0xFFFF) as u32;
                    match event {
                        WM_LBUTTONUP | WM_LBUTTONDBLCLK => {
                            app.prepare_show_and_focus(&mut deferred);
                        }
                        WM_RBUTTONUP | WM_CONTEXTMENU => {
                            if app.tray.is_some() {
                                deferred.push(DeferredWin32::ShowTrayMenu {
                                    window_visible: !app.hidden_to_tray,
                                });
                            }
                        }
                        _ => {}
                    }
                    Some(LRESULT(0))
                }
                WM_COMMAND => {
                    match wparam.0 & 0xFFFF {
                        CMD_TRAY_OPEN => app.prepare_show_and_focus(&mut deferred),
                        CMD_TRAY_FULLSCREEN => {
                            if app.hidden_to_tray {
                                app.prepare_show_and_focus(&mut deferred);
                            }
                            app.prepare_toggle_fullscreen(&mut deferred);
                        }
                        CMD_TRAY_OPEN_LOGS => {
                            if let Some(dir) = app.paths.backend_log.parent() {
                                let _ = std::fs::create_dir_all(dir);
                                deferred.push(DeferredWin32::ShellOpen(dir.to_string_lossy().into_owned()));
                            }
                        }
                        CMD_TRAY_QUIT => {
                            spawn_quit_helper(&app.paths);
                        }
                        _ => {}
                    }
                    Some(LRESULT(0))
                }
                WM_CLOSE => {
                    // Clicking X hides the window to the system tray while keeping the backend and
                    // long-running calculations alive. If startup failed, closing X exits cleanly.
                    if app.splash.error_text.is_some() || app.view.exiting {
                        app.prepare_exit(&mut deferred);
                    } else {
                        app.prepare_hide_to_tray(&mut deferred);
                    }
                    Some(LRESULT(0))
                }
                WM_DESTROY => {
                    app.kill_all_timers();
                    app.view.exiting = true;
                    app.exiting_flag.store(true, Ordering::SeqCst);
                    app.splash_pacer = None;
                    app.splash_renderer.release_target();
                    app.tray = None;
                    if let Some(ctrl) = app.webview.take_controller_for_close() {
                        deferred.push(DeferredWin32::CloseController(ctrl));
                    }
                    if let Some(mut mon) = app.monitor.take() {
                        mon.stop();
                    }
                    PostQuitMessage(0);
                    Some(LRESULT(0))
                }
                _ => None,
            }
        }
    };

    if !deferred.is_empty() {
        execute_deferred(hwnd, &cell, deferred);
    }

    match result {
        Some(res) => res,
        None => DefWindowProcW(hwnd, msg, wparam, lparam),
    }
}
