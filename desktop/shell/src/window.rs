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
use crate::splash::{pt_in_rect, SplashRenderer, SplashState};
use crate::tray::{
    TrayIcon, CMD_TRAY_FULLSCREEN, CMD_TRAY_OPEN, CMD_TRAY_OPEN_LOGS, CMD_TRAY_QUIT, WM_APP_TRAY,
};
use crate::webview::{
    WebViewHost, WM_APP_TOGGLE_FULLSCREEN, WM_APP_WV2_APP_READY, WM_APP_WV2_FAILED,
    WM_APP_WV2_NAVIGATED, WM_APP_WV2_PROCESS_FAILED, WM_APP_WV2_READY,
};
use crate::win_util::{
    append_log, current_process_created, register_window_message, shell_open_target, wide,
    OwnedIcon,
};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};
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
    backend_ready: bool,
    navigated: bool,
    webview_revealed: bool,
    hidden_to_tray: bool,
    exiting: bool,
    exiting_flag: Arc<AtomicBool>,
    is_fullscreen: bool,
    saved_style: i32,
    saved_ex_style: i32,
    saved_placement: WINDOWPLACEMENT,
    _icon_big: Option<OwnedIcon>,
    _icon_small: Option<OwnedIcon>,
}

impl AppWindow {
    fn sync_splash_pacer(&mut self) {
        let should_animate = !self.webview_revealed
            && !self.hidden_to_tray
            && self.splash.error_text.is_none()
            && !self.exiting;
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

    fn paint_splash_direct(&mut self) {
        if self.webview_revealed || self.hidden_to_tray {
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

    fn reveal_webview(&mut self) {
        if self.webview_revealed || !self.webview.is_ready() {
            return;
        }
        unsafe {
            let _ = KillTimer(Some(self.hwnd), REVEAL_FALLBACK_TIMER_ID);
        }
        self.webview_revealed = true;
        self.sync_splash_pacer();
        self.splash_renderer.release_target();
        self.webview.resize_to_client();
        if !self.hidden_to_tray {
            self.webview.set_visible(true);
        }
    }

    fn try_navigate_if_ready(&mut self) {
        if !self.backend_ready || self.navigated || !self.webview.is_ready() {
            return;
        }
        if let Some(url) = self.pending_url.clone() {
            if self.webview.navigate(&url) {
                self.navigated = true;
                unsafe {
                    let _ = SetTimer(Some(self.hwnd), REVEAL_FALLBACK_TIMER_ID, 4000, None);
                }
            }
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

    fn hide_to_tray(&mut self) {
        self.hidden_to_tray = true;
        self.sync_splash_pacer();
        self.webview.set_visible(false);
        unsafe {
            let _ = ShowWindow(self.hwnd, SW_HIDE);
        }
        if let Some(ref mut tray) = self.tray {
            tray.set_tooltip("FSNE — Running in background");
        }
    }

    fn show_and_focus(&mut self) {
        self.hidden_to_tray = false;
        self.sync_splash_pacer();
        unsafe {
            if !IsWindowVisible(self.hwnd).as_bool() {
                let _ = ShowWindow(self.hwnd, SW_SHOW);
            } else if IsIconic(self.hwnd).as_bool() {
                let _ = ShowWindow(self.hwnd, SW_RESTORE);
            }
            let _ = SetForegroundWindow(self.hwnd);
        }
        if self.webview_revealed {
            self.webview.resize_to_client();
            self.webview.set_visible(true);
        } else {
            self.paint_splash_direct();
        }
        if let Some(ref mut tray) = self.tray {
            tray.set_tooltip("FSNE");
        }
    }

    fn toggle_fullscreen(&mut self) {
        self.set_fullscreen(!self.is_fullscreen);
    }

    fn set_fullscreen(&mut self, enable: bool) {
        if self.is_fullscreen == enable {
            return;
        }
        unsafe {
            if enable {
                self.saved_placement.length = core::mem::size_of::<WINDOWPLACEMENT>() as u32;
                let _ = GetWindowPlacement(self.hwnd, &mut self.saved_placement);
                self.saved_style = GetWindowLongW(self.hwnd, GWL_STYLE);
                self.saved_ex_style = GetWindowLongW(self.hwnd, GWL_EXSTYLE);

                let style = (self.saved_style & !(WS_OVERLAPPEDWINDOW.0 as i32 | WS_MAXIMIZE.0 as i32))
                    | (WS_POPUP.0 as i32);
                let ex_mask = (WS_EX_DLGMODALFRAME.0
                    | WS_EX_WINDOWEDGE.0
                    | WS_EX_CLIENTEDGE.0
                    | WS_EX_STATICEDGE.0) as i32;
                let ex_style = self.saved_ex_style & !ex_mask;

                SetWindowLongW(self.hwnd, GWL_STYLE, style);
                SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex_style);

                let mon = MonitorFromWindow(self.hwnd, MONITOR_DEFAULTTONEAREST);
                let mut mi = MONITORINFO {
                    cbSize: core::mem::size_of::<MONITORINFO>() as u32,
                    ..Default::default()
                };
                if GetMonitorInfoW(mon, &mut mi).as_bool() {
                    let _ = SetWindowPos(
                        self.hwnd,
                        Some(HWND_TOP),
                        mi.rcMonitor.left,
                        mi.rcMonitor.top,
                        mi.rcMonitor.right - mi.rcMonitor.left,
                        mi.rcMonitor.bottom - mi.rcMonitor.top,
                        SWP_NOOWNERZORDER | SWP_FRAMECHANGED,
                    );
                }
                self.is_fullscreen = true;
            } else {
                let restore_style = (self.saved_style & !(WS_POPUP.0 as i32))
                    | (WS_OVERLAPPEDWINDOW.0 as i32);
                SetWindowLongW(self.hwnd, GWL_STYLE, restore_style);
                SetWindowLongW(self.hwnd, GWL_EXSTYLE, self.saved_ex_style);
                self.saved_placement.length = core::mem::size_of::<WINDOWPLACEMENT>() as u32;
                let _ = SetWindowPlacement(self.hwnd, &self.saved_placement);
                let _ = SetWindowPos(
                    self.hwnd,
                    None,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_FRAMECHANGED,
                );
                self.is_fullscreen = false;
            }
        }
        self.webview.resize_to_client();
        if !self.webview_revealed {
            self.paint_splash_direct();
        }
    }

    fn retry_startup(&mut self) {
        self.splash.reset_for_retry("Retrying FSNE startup");
        self.backend_ready = false;
        self.navigated = false;
        self.webview_revealed = false;
        self.pending_url = None;
        unsafe {
            let _ = KillTimer(Some(self.hwnd), REVEAL_FALLBACK_TIMER_ID);
        }
        self.sync_splash_pacer();
        self.paint_splash_direct();
        if !self.webview.is_ready() {
            self.webview.start_init();
        }
        if let Some(mut old) = self.monitor.take() {
            old.stop();
        }
        self.monitor = Some(BackendMonitor::start(
            self.paths.clone(),
            self.hwnd.0 as isize,
            Arc::clone(&self.queue),
        ));
    }

    /// Tear down owned resources before `DestroyWindow`; caller invokes `DestroyWindow`
    /// after releasing its `&mut AppWindow` borrow so re-entrant `WM_DESTROY`/`WM_NCDESTROY`
    /// never aliases or frees an active Rust mutable reference.
    fn prepare_exit(&mut self) -> bool {
        if self.exiting {
            return false;
        }
        self.exiting = true;
        self.exiting_flag.store(true, Ordering::SeqCst);
        self.sync_splash_pacer();
        self.splash_renderer.release_target();
        unsafe {
            let _ = KillTimer(Some(self.hwnd), REVEAL_FALLBACK_TIMER_ID);
        }
        self.tray = None;
        self.webview.close();
        if let Some(mut mon) = self.monitor.take() {
            mon.stop();
        }
        true
    }

    fn handle_backend_events(&mut self) -> bool {
        for event in self.queue.drain() {
            match event {
                BackendEvent::Progress(text) => {
                    self.splash.status_text = text;
                    if !self.webview_revealed {
                        self.paint_splash_direct();
                    }
                }
                BackendEvent::BootListening(url) => {
                    // Record the app URL, but keep playing the native Frame-1 Selling Queue
                    // animation continuously until the real backend is ready (no double splash).
                    self.pending_url = Some(url);
                }
                BackendEvent::BackendReady { instance_nonce } => {
                    self.backend_ready = true;
                    self.splash.status_text = "Loading workspace".to_string();
                    self.report_window_ready_async(instance_nonce);
                    if self.pending_url.is_none() {
                        self.pending_url = Some(self.paths.app_url());
                    }
                    self.try_navigate_if_ready();
                }
                BackendEvent::StartupFailed(message) => {
                    self.splash.set_error(message);
                    self.webview_revealed = false;
                    self.webview.set_visible(false);
                    self.sync_splash_pacer();
                    unsafe {
                        let _ = KillTimer(Some(self.hwnd), REVEAL_FALLBACK_TIMER_ID);
                    }
                    if self.hidden_to_tray {
                        self.show_and_focus();
                    }
                    self.paint_splash_direct();
                }
                BackendEvent::BackendExited => {
                    return self.prepare_exit();
                }
            }
        }
        false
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

    let state = Box::new(AppWindow {
        hwnd,
        paths: paths.clone(),
        process_created,
        activate_msg,
        exit_msg,
        taskbar_created_msg,
        queue: Arc::clone(&queue),
        monitor: None,
        webview: WebViewHost::new(hwnd, paths.port, paths.webview_udf.clone()),
        tray,
        splash: SplashState::new(),
        splash_renderer: SplashRenderer::new(),
        splash_pacer: None,
        splash_tick_pending: Arc::new(AtomicBool::new(false)),
        pending_url: None,
        backend_ready: false,
        navigated: false,
        webview_revealed: false,
        hidden_to_tray: false,
        exiting: false,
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
    });

    let state_ptr = Box::into_raw(state);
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
    unsafe {
        (*state_ptr).monitor = Some(monitor);
        (*state_ptr).sync_splash_pacer();
        (*state_ptr).webview.start_init();
    }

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
    let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut AppWindow;
    if ptr.is_null() {
        return DefWindowProcW(hwnd, msg, wparam, lparam);
    }
    let app = &mut *ptr;

    if msg == app.activate_msg && app.activate_msg != 0 {
        app.show_and_focus();
        return LRESULT(0);
    }
    if msg == app.exit_msg && app.exit_msg != 0 {
        let should_destroy = app.prepare_exit();
        let _ = app;
        if should_destroy {
            let _ = DestroyWindow(hwnd);
        }
        return LRESULT(0);
    }
    if msg == app.taskbar_created_msg && app.taskbar_created_msg != 0 {
        if let Some(ref mut tray) = app.tray {
            let tip = if app.hidden_to_tray {
                "FSNE — Running in background"
            } else {
                "FSNE"
            };
            tray.ensure_added(tip);
        }
        return LRESULT(0);
    }

    match msg {
        WM_PAINT => {
            let mut ps = PAINTSTRUCT::default();
            let hdc = BeginPaint(hwnd, &mut ps);
            if !app.webview_revealed {
                app.splash_renderer.paint(
                    hwnd,
                    Some(hdc),
                    &mut app.splash,
                    &app.paths.shell_log,
                );
            }
            let _ = EndPaint(hwnd, &ps);
            LRESULT(0)
        }
        WM_ERASEBKGND => LRESULT(1),
        WM_SIZE => {
            app.webview.resize_to_client();
            if !app.webview_revealed {
                app.paint_splash_direct();
            }
            LRESULT(0)
        }
        WM_DPICHANGED => {
            if !app.is_fullscreen && lparam.0 != 0 {
                let suggested = &*(lparam.0 as *const RECT);
                let _ = SetWindowPos(
                    hwnd,
                    None,
                    suggested.left,
                    suggested.top,
                    suggested.right - suggested.left,
                    suggested.bottom - suggested.top,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
            }
            app.webview.resize_to_client();
            if !app.webview_revealed {
                app.paint_splash_direct();
            }
            LRESULT(0)
        }
        WM_KEYDOWN => {
            if wparam.0 == usize::from(VK_F11.0) {
                app.toggle_fullscreen();
                return LRESULT(0);
            }
            DefWindowProcW(hwnd, msg, wparam, lparam)
        }
        WM_SYSKEYDOWN => {
            if wparam.0 == usize::from(VK_RETURN.0) && (lparam.0 & (1 << 29)) != 0 {
                app.toggle_fullscreen();
                return LRESULT(0);
            }
            DefWindowProcW(hwnd, msg, wparam, lparam)
        }
        WM_MOUSEMOVE => {
            if !app.webview_revealed && app.splash.error_text.is_some() {
                let x = (lparam.0 & 0xFFFF) as i16 as i32;
                let y = ((lparam.0 >> 16) & 0xFFFF) as i16 as i32;
                let hr = pt_in_rect(app.splash.buttons.retry, x, y);
                let hl = pt_in_rect(app.splash.buttons.open_log, x, y);
                if hr != app.splash.hover_retry || hl != app.splash.hover_log {
                    app.splash.hover_retry = hr;
                    app.splash.hover_log = hl;
                    app.paint_splash_direct();
                }
            }
            LRESULT(0)
        }
        WM_LBUTTONUP => {
            if !app.webview_revealed && app.splash.error_text.is_some() {
                let x = (lparam.0 & 0xFFFF) as i16 as i32;
                let y = ((lparam.0 >> 16) & 0xFFFF) as i16 as i32;
                if pt_in_rect(app.splash.buttons.retry, x, y) {
                    app.retry_startup();
                } else if pt_in_rect(app.splash.buttons.open_log, x, y) {
                    if let Some(dir) = app.paths.backend_log.parent() {
                        let _ = std::fs::create_dir_all(dir);
                        shell_open_target(&dir.to_string_lossy());
                    }
                }
            }
            LRESULT(0)
        }
        WM_TIMER => {
            if wparam.0 == REVEAL_FALLBACK_TIMER_ID {
                app.reveal_webview();
            }
            LRESULT(0)
        }
        WM_APP_SPLASH_TICK => {
            app.splash_tick_pending.store(false, Ordering::Release);
            app.paint_splash_direct();
            LRESULT(0)
        }
        WM_APP_BACKEND_EVENT => {
            let should_destroy = app.handle_backend_events();
            let _ = app;
            if should_destroy {
                let _ = DestroyWindow(hwnd);
            }
            LRESULT(0)
        }
        WM_APP_WV2_READY => {
            app.try_navigate_if_ready();
            LRESULT(0)
        }
        WM_APP_WV2_NAVIGATED => {
            let is_success = wparam.0 != 0;
            if !is_success {
                // Reveal immediately on navigation error so WebView2's error page is not hidden.
                app.reveal_webview();
            } else if !app.webview_revealed {
                // Wait briefly for template.html to strip #fsne-boot and post `fsne:ready`.
                let _ = SetTimer(Some(hwnd), REVEAL_FALLBACK_TIMER_ID, 1200, None);
            }
            LRESULT(0)
        }
        WM_APP_WV2_APP_READY => {
            app.reveal_webview();
            LRESULT(0)
        }
        WM_APP_WV2_FAILED => {
            if let Some(err) = app.webview.take_error() {
                append_log(&app.paths.shell_log, &format!("WebView2 error: {err}"));
                app.splash.set_error(err);
                app.webview_revealed = false;
                app.sync_splash_pacer();
                let _ = KillTimer(Some(hwnd), REVEAL_FALLBACK_TIMER_ID);
                app.paint_splash_direct();
            }
            LRESULT(0)
        }
        WM_APP_WV2_PROCESS_FAILED => {
            let browser_exited = wparam.0 != 0;
            append_log(
                &app.paths.shell_log,
                &format!("WebView2 process failed (browser_exited={browser_exited}); recovering view."),
            );
            if browser_exited {
                app.webview.close();
                app.navigated = false;
                app.webview_revealed = false;
                app.sync_splash_pacer();
                app.paint_splash_direct();
                app.webview.start_init();
            } else if app.navigated {
                app.webview.reload();
            } else {
                app.try_navigate_if_ready();
            }
            LRESULT(0)
        }
        WM_APP_TOGGLE_FULLSCREEN => {
            app.toggle_fullscreen();
            LRESULT(0)
        }
        WM_APP_TRAY => {
            let event = (lparam.0 & 0xFFFF) as u32;
            match event {
                WM_LBUTTONUP | WM_LBUTTONDBLCLK => app.show_and_focus(),
                WM_RBUTTONUP | WM_CONTEXTMENU => {
                    if let Some(ref tray) = app.tray {
                        tray.show_context_menu(!app.hidden_to_tray);
                    }
                }
                _ => {}
            }
            LRESULT(0)
        }
        WM_COMMAND => {
            match wparam.0 & 0xFFFF {
                CMD_TRAY_OPEN => app.show_and_focus(),
                CMD_TRAY_FULLSCREEN => {
                    if app.hidden_to_tray {
                        app.show_and_focus();
                    }
                    app.toggle_fullscreen();
                }
                CMD_TRAY_OPEN_LOGS => {
                    if let Some(dir) = app.paths.backend_log.parent() {
                        let _ = std::fs::create_dir_all(dir);
                        shell_open_target(&dir.to_string_lossy());
                    }
                }
                CMD_TRAY_QUIT => {
                    spawn_quit_helper(&app.paths);
                }
                _ => {}
            }
            LRESULT(0)
        }
        WM_CLOSE => {
            // Clicking X hides the window to the system tray while keeping the backend and
            // long-running calculations alive. If startup failed, closing X exits cleanly.
            if app.splash.error_text.is_some() || app.exiting {
                let should_destroy = app.prepare_exit();
                let _ = app;
                if should_destroy {
                    let _ = DestroyWindow(hwnd);
                }
            } else {
                app.hide_to_tray();
            }
            LRESULT(0)
        }
        WM_DESTROY => {
            let _ = KillTimer(Some(hwnd), REVEAL_FALLBACK_TIMER_ID);
            app.exiting = true;
            app.exiting_flag.store(true, Ordering::SeqCst);
            app.splash_pacer = None;
            app.splash_renderer.release_target();
            app.tray = None;
            app.webview.close();
            if let Some(mut mon) = app.monitor.take() {
                mon.stop();
            }
            PostQuitMessage(0);
            LRESULT(0)
        }
        WM_NCDESTROY => {
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
            drop(Box::from_raw(ptr));
            LRESULT(0)
        }
        _ => DefWindowProcW(hwnd, msg, wparam, lparam),
    }
}
