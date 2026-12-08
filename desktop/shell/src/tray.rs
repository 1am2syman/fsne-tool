//! RAII Windows system tray icon (`Shell_NotifyIconW`) with context menu and TaskbarCreated recovery.

#![cfg(windows)]

use crate::win_util::{wide, OwnedMenu};
use windows::core::PCWSTR;
use windows::Win32::Foundation::{HWND, POINT};
use windows::Win32::UI::Shell::{
    Shell_NotifyIconW, NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD, NIM_DELETE, NIM_MODIFY,
    NOTIFYICONDATAW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    AppendMenuW, CreatePopupMenu, GetCursorPos, PostMessageW, SetForegroundWindow,
    SetMenuDefaultItem, TrackPopupMenu, HICON, MF_SEPARATOR, MF_STRING, TPM_BOTTOMALIGN,
    TPM_LEFTALIGN, TPM_RIGHTBUTTON, WM_APP, WM_NULL,
};

pub const WM_APP_TRAY: u32 = WM_APP + 20;
pub const CMD_TRAY_OPEN: usize = 4001;
pub const CMD_TRAY_FULLSCREEN: usize = 4002;
pub const CMD_TRAY_OPEN_LOGS: usize = 4003;
pub const CMD_TRAY_QUIT: usize = 4004;

pub struct TrayIcon {
    hwnd: HWND,
    icon: HICON,
    added: bool,
}

impl TrayIcon {
    pub fn add(hwnd: HWND, icon: HICON, tooltip: &str) -> Self {
        let mut tray = Self {
            hwnd,
            icon,
            added: false,
        };
        tray.ensure_added(tooltip);
        tray
    }

    pub fn ensure_added(&mut self, tooltip: &str) {
        let data = build_nid(self.hwnd, self.icon, tooltip);
        let ok = unsafe { Shell_NotifyIconW(NIM_ADD, &data) }.as_bool();
        self.added = ok;
    }

    pub fn set_tooltip(&mut self, tooltip: &str) {
        if !self.added {
            self.ensure_added(tooltip);
            return;
        }
        let data = build_nid(self.hwnd, self.icon, tooltip);
        unsafe {
            let _ = Shell_NotifyIconW(NIM_MODIFY, &data);
        }
    }

    pub fn show_context_menu(&self, window_visible: bool) {
        let menu = match unsafe { CreatePopupMenu() }
            .ok()
            .and_then(OwnedMenu::new)
        {
            Some(m) => m,
            None => return,
        };

        let open_label = wide(if window_visible { "Show FSNE" } else { "Open FSNE" });
        let fs_label = wide("Toggle Fullscreen (F11)");
        let logs_label = wide("Open Logs Folder");
        let quit_label = wide("Quit FSNE");

        unsafe {
            let _ = AppendMenuW(menu.raw(), MF_STRING, CMD_TRAY_OPEN, PCWSTR(open_label.as_ptr()));
            let _ = AppendMenuW(
                menu.raw(),
                MF_STRING,
                CMD_TRAY_FULLSCREEN,
                PCWSTR(fs_label.as_ptr()),
            );
            let _ = AppendMenuW(menu.raw(), MF_SEPARATOR, 0, PCWSTR::null());
            let _ = AppendMenuW(
                menu.raw(),
                MF_STRING,
                CMD_TRAY_OPEN_LOGS,
                PCWSTR(logs_label.as_ptr()),
            );
            let _ = AppendMenuW(menu.raw(), MF_STRING, CMD_TRAY_QUIT, PCWSTR(quit_label.as_ptr()));
            let _ = SetMenuDefaultItem(menu.raw(), CMD_TRAY_OPEN as u32, 0);

            let mut pt = POINT::default();
            let _ = GetCursorPos(&mut pt);
            let _ = SetForegroundWindow(self.hwnd);
            let _ = TrackPopupMenu(
                menu.raw(),
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
                pt.x,
                pt.y,
                Some(0),
                self.hwnd,
                None,
            );
            let _ = PostMessageW(Some(self.hwnd), WM_NULL, Default::default(), Default::default());
        }
    }
}

impl Drop for TrayIcon {
    fn drop(&mut self) {
        if self.added {
            let mut data = NOTIFYICONDATAW::default();
            data.cbSize = core::mem::size_of::<NOTIFYICONDATAW>() as u32;
            data.hWnd = self.hwnd;
            data.uID = 1;
            unsafe {
                let _ = Shell_NotifyIconW(NIM_DELETE, &data);
            }
            self.added = false;
        }
    }
}

fn build_nid(hwnd: HWND, icon: HICON, tooltip: &str) -> NOTIFYICONDATAW {
    let mut data = NOTIFYICONDATAW::default();
    data.cbSize = core::mem::size_of::<NOTIFYICONDATAW>() as u32;
    data.hWnd = hwnd;
    data.uID = 1;
    data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
    data.uCallbackMessage = WM_APP_TRAY;
    data.hIcon = icon;

    let encoded: Vec<u16> = tooltip.encode_utf16().collect();
    let max_len = data.szTip.len().saturating_sub(1);
    let copy_len = encoded.len().min(max_len);
    data.szTip[..copy_len].copy_from_slice(&encoded[..copy_len]);
    data.szTip[copy_len] = 0;
    data
}
