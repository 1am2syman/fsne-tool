//! FSNE native Windows WebView2 shell.
//!
//! Keeps FSNE's bundled Python runtime, atomic `.fsne-packages`, Named Pipe lifecycle control,
//! NTFS storage leases, and verified updater intact while owning the native Win32 window,
//! stable AUMID, system tray, Frame-1 splash, and Microsoft's official static WebView2 loader.

#![cfg_attr(windows, windows_subsystem = "windows")]

mod animation;
mod config;
mod protocol;
mod shell_state;

#[cfg(windows)]
mod backend;
#[cfg(windows)]
mod single_instance;
#[cfg(windows)]
mod splash;
#[cfg(windows)]
mod tray;
#[cfg(windows)]
mod webview;
#[cfg(windows)]
mod win_util;
#[cfg(windows)]
mod window;

#[cfg(windows)]
fn run() -> Result<i32, String> {
    use config::{
        compute_install_id, normalize_windows_checkout, parse_args, resolve_checkout_root, Action,
        AUMID, PRODUCT_ID,
    };
    use windows::core::PCWSTR;
    use windows::Win32::UI::HiDpi::{
        SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
    };
    use windows::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID;

    let aumid = win_util::wide(AUMID);
    unsafe {
        let _ = SetCurrentProcessExplicitAppUserModelID(PCWSTR(aumid.as_ptr()));
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    }

    let _com = win_util::ComGuard::init_sta()?;

    let raw_args: Vec<String> = std::env::args().skip(1).collect();
    let opts = parse_args(&raw_args)?;

    let exe_path = win_util::current_exe_path()?;
    let checkout_raw = resolve_checkout_root(&exe_path)?;
    let checkout = std::fs::canonicalize(&checkout_raw).unwrap_or(checkout_raw);
    let canonical = normalize_windows_checkout(&checkout.to_string_lossy());
    let install_id = compute_install_id(&canonical);
    let local_app_data = win_util::known_local_app_data()?;
    let default_state = local_app_data.join(PRODUCT_ID).join(&install_id);
    // Strip any verbatim `\\?\` prefix before passing checkout to child Python/cmd processes.
    let clean_checkout = std::path::PathBuf::from(
        checkout
            .to_string_lossy()
            .strip_prefix(r"\\?\")
            .unwrap_or(&checkout.to_string_lossy()),
    );
    let paths = backend::RuntimePaths::build(clean_checkout, install_id.clone(), default_state, &opts);

    if opts.action != Action::Open {
        return backend::run_delegated_action(&paths, &opts.action);
    }

    match single_instance::acquire_or_activate(&install_id)? {
        single_instance::InstanceAcquisition::ActivatedExisting => Ok(0),
        single_instance::InstanceAcquisition::Primary(_guard) => window::run_main_window(paths),
    }
}

#[cfg(windows)]
fn main() {
    match run() {
        Ok(code) => std::process::exit(code),
        Err(message) => {
            win_util::show_error_box("FSNE", &message);
            std::process::exit(1);
        }
    }
}

#[cfg(not(windows))]
fn main() {
    eprintln!("FSNE.exe is a Windows desktop shell. On Linux, run `uv run python -m server` or `cargo test`.");
    std::process::exit(2);
}
