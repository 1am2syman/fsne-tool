//! Safe RAII wrappers and Win32 utility helpers.

#![cfg(windows)]

use std::ffi::OsString;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::os::windows::ffi::OsStringExt;
use std::path::{Path, PathBuf};
use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, FILETIME, HANDLE, HWND};
use windows::Win32::System::Com::{CoInitializeEx, CoTaskMemFree, CoUninitialize, COINIT_APARTMENTTHREADED};
use windows::Win32::System::LibraryLoader::GetModuleFileNameW;
use windows::Win32::System::Threading::{GetCurrentProcess, GetProcessTimes};
use windows::Win32::UI::Shell::{
    FOLDERID_LocalAppData, SHGetKnownFolderPath, ShellExecuteW, KF_FLAG_DEFAULT,
};
use windows::Win32::UI::WindowsAndMessaging::{
    DestroyIcon, DestroyMenu, MessageBoxW, RegisterWindowMessageW, HICON, HMENU, MB_ICONERROR,
    MB_OK, MB_SETFOREGROUND, SW_SHOWNORMAL,
};

pub fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

pub struct OwnedHandle(HANDLE);

impl OwnedHandle {
    pub fn new(handle: HANDLE) -> Option<Self> {
        if handle.is_invalid() || handle.0.is_null() {
            None
        } else {
            Some(Self(handle))
        }
    }

    pub fn raw(&self) -> HANDLE {
        self.0
    }
}

impl Drop for OwnedHandle {
    fn drop(&mut self) {
        if !self.0.is_invalid() && !self.0.0.is_null() {
            unsafe {
                let _ = CloseHandle(self.0);
            }
        }
    }
}

pub struct OwnedIcon(HICON);

impl OwnedIcon {
    pub fn new(icon: HICON) -> Option<Self> {
        if icon.is_invalid() || icon.0.is_null() {
            None
        } else {
            Some(Self(icon))
        }
    }
}

impl Drop for OwnedIcon {
    fn drop(&mut self) {
        if !self.0.is_invalid() && !self.0.0.is_null() {
            unsafe {
                let _ = DestroyIcon(self.0);
            }
        }
    }
}

pub struct OwnedMenu(HMENU);

impl OwnedMenu {
    pub fn new(menu: HMENU) -> Option<Self> {
        if menu.is_invalid() || menu.0.is_null() {
            None
        } else {
            Some(Self(menu))
        }
    }

    pub fn raw(&self) -> HMENU {
        self.0
    }
}

impl Drop for OwnedMenu {
    fn drop(&mut self) {
        if !self.0.is_invalid() && !self.0.0.is_null() {
            unsafe {
                let _ = DestroyMenu(self.0);
            }
        }
    }
}

pub struct ComGuard {
    should_uninit: bool,
}

impl ComGuard {
    pub fn init_sta() -> Result<Self, String> {
        let hr = unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED) };
        if hr.is_ok() {
            Ok(Self { should_uninit: true })
        } else {
            Err(format!("CoInitializeEx failed: {hr:?}"))
        }
    }
}

impl Drop for ComGuard {
    fn drop(&mut self) {
        if self.should_uninit {
            unsafe {
                CoUninitialize();
            }
        }
    }
}

pub fn current_exe_path() -> Result<PathBuf, String> {
    let mut cap = 260usize;
    loop {
        let mut buf = vec![0u16; cap];
        let len = unsafe { GetModuleFileNameW(None, &mut buf) } as usize;
        if len == 0 {
            return Err("GetModuleFileNameW failed".to_string());
        }
        if len < cap - 1 {
            buf.truncate(len);
            return Ok(PathBuf::from(OsString::from_wide(&buf)));
        }
        cap *= 2;
        if cap > 65536 {
            return Err("executable path exceeds buffer limit".to_string());
        }
    }
}

/// Resolve LocalAppData strictly via SHGetKnownFolderPath (no env fallback), matching desktop/instance.py.
pub fn known_local_app_data() -> Result<PathBuf, String> {
    let raw: PWSTR = unsafe { SHGetKnownFolderPath(&FOLDERID_LocalAppData, KF_FLAG_DEFAULT, None) }
        .map_err(|err| format!("Cannot resolve LocalAppData known folder: {err}"))?;
    if raw.is_null() {
        return Err("LocalAppData known folder returned null".to_string());
    }
    let result = unsafe {
        let slice = raw.as_wide();
        let path = PathBuf::from(OsString::from_wide(slice));
        CoTaskMemFree(Some(raw.0.cast()));
        path
    };
    Ok(result)
}

/// Process creation FILETIME as decimal string, matching desktop/windows_pipe.py `_process_details`.
pub fn current_process_created() -> Result<String, String> {
    let mut created = FILETIME::default();
    let mut exited = FILETIME::default();
    let mut kernel = FILETIME::default();
    let mut user = FILETIME::default();
    unsafe {
        GetProcessTimes(
            GetCurrentProcess(),
            &mut created,
            &mut exited,
            &mut kernel,
            &mut user,
        )
    }
    .map_err(|err| format!("GetProcessTimes failed: {err}"))?;
    let ticks = ((created.dwHighDateTime as u64) << 32) | (created.dwLowDateTime as u64);
    Ok(ticks.to_string())
}

pub fn register_window_message(name: &str) -> u32 {
    let w = wide(name);
    unsafe { RegisterWindowMessageW(PCWSTR(w.as_ptr())) }
}

pub fn show_error_box(title: &str, message: &str) {
    let w_title = wide(title);
    let w_msg = wide(message);
    unsafe {
        MessageBoxW(
            Some(HWND::default()),
            PCWSTR(w_msg.as_ptr()),
            PCWSTR(w_title.as_ptr()),
            MB_OK | MB_ICONERROR | MB_SETFOREGROUND,
        );
    }
}

pub fn shell_open_target(target: &str) {
    let verb = wide("open");
    let file = wide(target);
    unsafe {
        ShellExecuteW(
            None,
            PCWSTR(verb.as_ptr()),
            PCWSTR(file.as_ptr()),
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOWNORMAL,
        );
    }
}

pub fn append_log(log_path: &Path, line: &str) {
    if let Some(parent) = log_path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(log_path) {
        let _ = writeln!(file, "{line}");
    }
}
