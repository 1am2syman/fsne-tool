//! Memory-safe WebView2 controller backed by Microsoft's official `WebView2LoaderStatic.lib`.
//!
//! Uses `webview2-com` + `windows::core::implement` COM handlers (compiler-generated, spec-compliant
//! `QueryInterface` and atomic refcounting) with zero undocumented WebView2 entry points.

#![cfg(windows)]

use crate::config::{is_external_http_url, is_same_app_origin, DEFAULT_HOST};
use crate::win_util::{shell_open_target, wide};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use webview2_com::Microsoft::Web::WebView2::Win32::{
    CreateCoreWebView2EnvironmentWithOptions, ICoreWebView2, ICoreWebView2Controller,
    ICoreWebView2Controller2, COREWEBVIEW2_COLOR, COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN,
    COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN, COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC,
    COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED,
};
use webview2_com::{
    AcceleratorKeyPressedEventHandler, CreateCoreWebView2ControllerCompletedHandler,
    CreateCoreWebView2EnvironmentCompletedHandler, NavigationCompletedEventHandler,
    NewWindowRequestedEventHandler, ProcessFailedEventHandler, WebMessageReceivedEventHandler,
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
    initializing: bool,
}

impl WebViewHost {
    pub fn new(hwnd: HWND, port: u16, udf: PathBuf) -> Self {
        Self {
            shared: Arc::new(Mutex::new(SharedWebView::default())),
            hwnd,
            port,
            udf,
            initializing: false,
        }
    }

    pub fn start_init(&mut self) {
        if self.initializing {
            return;
        }
        self.initializing = true;
        let _ = std::fs::create_dir_all(&self.udf);

        let hwnd_raw = self.hwnd.0 as isize;
        let shared = Arc::clone(&self.shared);
        let port = self.port;
        let udf_wide = wide(&self.udf.to_string_lossy());

        let env_handler = CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(
            move |err, env| {
                if let Err(e) = err {
                    record_error(
                        &shared,
                        hwnd_raw,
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
                        "WebView2 environment creation returned null.".to_string(),
                    );
                    return Ok(());
                };

                let shared_ctrl = Arc::clone(&shared);
                let hwnd = HWND(hwnd_raw as *mut core::ffi::c_void);
                let ctrl_handler = CreateCoreWebView2ControllerCompletedHandler::create(Box::new(
                    move |err2, ctrl| {
                        if let Err(e2) = err2 {
                            record_error(
                                &shared_ctrl,
                                hwnd_raw,
                                format!("Failed to initialize WebView2 controller ({e2:?})."),
                            );
                            return Ok(());
                        }
                        let Some(controller) = ctrl else {
                            record_error(
                                &shared_ctrl,
                                hwnd_raw,
                                "WebView2 controller creation returned null.".to_string(),
                            );
                            return Ok(());
                        };

                        unsafe {
                            if let Ok(ctrl2) = controller.cast::<ICoreWebView2Controller2>() {
                                let _ = ctrl2.SetDefaultBackgroundColor(COREWEBVIEW2_COLOR {
                                    A: 255,
                                    R: 0xF5,
                                    G: 0xF6,
                                    B: 0xF8,
                                });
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

                            if let Ok(webview) = controller.CoreWebView2() {
                                if let Ok(settings) = webview.Settings() {
                                    let _ = settings.SetIsStatusBarEnabled(false);
                                    let _ = settings.SetAreDefaultContextMenusEnabled(true);
                                    let _ = settings.SetAreDevToolsEnabled(true);
                                }

                                // Notify window on navigation completion (with success flag) and on explicit app ready signal.
                                let mut nav_tok = Default::default();
                                let nav_handler = NavigationCompletedEventHandler::create(Box::new(
                                    move |_, args| {
                                        let is_success = args
                                            .and_then(|a| {
                                                let mut ok = windows_core::BOOL(0);
                                                a.IsSuccess(&mut ok).ok().map(|_| ok.as_bool())
                                            })
                                            .unwrap_or(true);
                                        let _ = PostMessageW(
                                            Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
                                            WM_APP_WV2_NAVIGATED,
                                            WPARAM(usize::from(is_success)),
                                            LPARAM(0),
                                        );
                                        Ok(())
                                    },
                                ));
                                let _ = webview.add_NavigationCompleted(&nav_handler, &mut nav_tok);

                                let mut msg_tok = Default::default();
                                let msg_handler = WebMessageReceivedEventHandler::create(Box::new(
                                    move |_, args| {
                                        let Some(args) = args else { return Ok(()); };
                                        let mut raw = PWSTR::null();
                                        if args.TryGetWebMessageAsString(&mut raw).is_ok() && !raw.is_null() {
                                            let text = raw.to_string().unwrap_or_default();
                                            CoTaskMemFree(Some(raw.0.cast()));
                                            if text == "fsne:ready" {
                                                let _ = PostMessageW(
                                                    Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
                                                    WM_APP_WV2_APP_READY,
                                                    WPARAM(0),
                                                    LPARAM(0),
                                                );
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

                                // Recover from renderer/browser crashes without touching the Python backend.
                                let mut pf_tok = Default::default();
                                let pf_handler = ProcessFailedEventHandler::create(Box::new(
                                    move |_, args| {
                                        let is_browser_exit = args
                                            .and_then(|a| {
                                                let mut kind = Default::default();
                                                a.ProcessFailedKind(&mut kind).ok().map(|_| kind)
                                            })
                                            .map(|k| k == COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED)
                                            .unwrap_or(false);
                                        let _ = PostMessageW(
                                            Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
                                            WM_APP_WV2_PROCESS_FAILED,
                                            WPARAM(usize::from(is_browser_exit)),
                                            LPARAM(0),
                                        );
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
                                    LPARAM(0),
                                );
                            }
                        }
                        Ok(())
                    },
                ));

                if let Err(e) = unsafe { env.CreateCoreWebView2Controller(hwnd, &ctrl_handler) } {
                    record_error(
                        &shared,
                        hwnd_raw,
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

    pub fn take_error(&mut self) -> Option<String> {
        self.initializing = false;
        self.shared.lock().ok().and_then(|mut g| g.last_error.take())
    }

    pub fn navigate(&self, url: &str) -> bool {
        let Ok(guard) = self.shared.lock() else {
            return false;
        };
        let Some(ref wv) = guard.webview else {
            return false;
        };
        let w = wide(url);
        unsafe { wv.Navigate(PCWSTR(w.as_ptr())) }.is_ok()
    }

    pub fn reload(&self) {
        if let Ok(guard) = self.shared.lock() {
            if let Some(ref wv) = guard.webview {
                unsafe {
                    let _ = wv.Reload();
                }
            }
        }
    }

    pub fn resize_to_client(&self) {
        if let Ok(guard) = self.shared.lock() {
            if let Some(ref ctrl) = guard.controller {
                let mut rc = RECT::default();
                unsafe {
                    let _ = GetClientRect(self.hwnd, &mut rc);
                    let _ = ctrl.SetBounds(rc);
                }
            }
        }
    }

    pub fn set_visible(&self, visible: bool) {
        if let Ok(guard) = self.shared.lock() {
            if let Some(ref ctrl) = guard.controller {
                unsafe {
                    let _ = ctrl.SetIsVisible(visible);
                    if visible {
                        let _ = ctrl.MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
                    }
                }
            }
        }
    }

    pub fn close(&mut self) {
        self.initializing = false;
        // Release the mutex before invoking COM `Close()`, which may synchronously
        // re-enter `wnd_proc` (e.g. `WM_SIZE` / focus) on this UI thread.
        let controller = if let Ok(mut guard) = self.shared.lock() {
            guard.webview = None;
            guard.controller.take()
        } else {
            None
        };
        if let Some(ctrl) = controller {
            unsafe {
                let _ = ctrl.Close();
            }
        }
    }
}

impl Drop for WebViewHost {
    fn drop(&mut self) {
        self.close();
    }
}

fn record_error(shared: &Arc<Mutex<SharedWebView>>, hwnd_raw: isize, message: String) {
    if let Ok(mut guard) = shared.lock() {
        guard.last_error = Some(message);
    }
    unsafe {
        let _ = PostMessageW(
            Some(HWND(hwnd_raw as *mut core::ffi::c_void)),
            WM_APP_WV2_FAILED,
            WPARAM(0),
            LPARAM(0),
        );
    }
}
