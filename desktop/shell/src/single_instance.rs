//! Per-install single-instance guard and existing-window activation.

#![cfg(windows)]

use crate::config::{activate_message_name, mutex_name_for_install, window_class_for_install};
use crate::win_util::{register_window_message, wide, OwnedHandle};
use windows::core::PCWSTR;
use windows::Win32::Foundation::{GetLastError, ERROR_ALREADY_EXISTS};
use windows::Win32::System::Threading::CreateMutexW;
use windows::Win32::UI::WindowsAndMessaging::{
    AllowSetForegroundWindow, FindWindowW, GetWindowThreadProcessId, PostMessageW,
};

pub struct SingleInstanceGuard {
    _mutex: OwnedHandle,
}

pub enum InstanceAcquisition {
    Primary(SingleInstanceGuard),
    ActivatedExisting,
}

pub fn acquire_or_activate(install_id: &str) -> Result<InstanceAcquisition, String> {
    let name = wide(&mutex_name_for_install(install_id));
    let handle = unsafe { CreateMutexW(None, true, PCWSTR(name.as_ptr())) }
        .map_err(|err| format!("CreateMutexW failed: {err}"))?;
    let already_exists = unsafe { GetLastError() } == ERROR_ALREADY_EXISTS;
    let guard = OwnedHandle::new(handle)
        .ok_or_else(|| "CreateMutexW returned an invalid handle".to_string())?;

    if already_exists {
        activate_existing_window(install_id);
        return Ok(InstanceAcquisition::ActivatedExisting);
    }

    Ok(InstanceAcquisition::Primary(SingleInstanceGuard {
        _mutex: guard,
    }))
}

fn activate_existing_window(install_id: &str) {
    let class_name = wide(&window_class_for_install(install_id));
    let activate_msg = register_window_message(&activate_message_name(install_id));
    if activate_msg == 0 {
        return;
    }

    if let Ok(hwnd) = unsafe { FindWindowW(PCWSTR(class_name.as_ptr()), PCWSTR::null()) } {
        if !hwnd.is_invalid() && !hwnd.0.is_null() {
            let mut pid: u32 = 0;
            unsafe {
                GetWindowThreadProcessId(hwnd, Some(&mut pid));
                if pid != 0 {
                    let _ = AllowSetForegroundWindow(pid);
                }
                let _ = PostMessageW(Some(hwnd), activate_msg, Default::default(), Default::default());
            }
        }
    }
}
