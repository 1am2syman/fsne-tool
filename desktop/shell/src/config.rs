//! Cross-platform configuration, CLI parsing, install-ID derivation, and URL guards.

#![cfg_attr(not(windows), allow(dead_code))]

use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

pub const PRODUCT_ID: &str = "FSNE";
pub const AUMID: &str = "FSNE.Tool.Desktop";
pub const WINDOW_CLASS_PREFIX: &str = "FSNEWebViewMainWnd";
pub const DEFAULT_HOST: &str = "127.0.0.1";
pub const DEFAULT_PORT: u16 = 8770;
pub const APP_PATH: &str = "/fsne/";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Action {
    Open,
    Quit,
    Status,
    Register,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CliOptions {
    pub action: Action,
    pub port: u16,
    pub port_overridden: bool,
    pub state_dir: Option<PathBuf>,
}

impl Default for CliOptions {
    fn default() -> Self {
        Self {
            action: Action::Open,
            port: DEFAULT_PORT,
            port_overridden: false,
            state_dir: None,
        }
    }
}

pub fn parse_args<I, S>(args: I) -> Result<CliOptions, String>
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
{
    let mut opts = CliOptions::default();
    let mut iter = args.into_iter();
    while let Some(raw) = iter.next() {
        let arg = raw.as_ref();
        match arg {
            "--quit" => opts.action = Action::Quit,
            "--status" => opts.action = Action::Status,
            "--register" => opts.action = Action::Register,
            "--port" => {
                let value = iter
                    .next()
                    .ok_or_else(|| "missing value for --port".to_string())?;
                opts.port = parse_port(value.as_ref())?;
                opts.port_overridden = true;
            }
            "--state-dir" => {
                let value = iter
                    .next()
                    .ok_or_else(|| "missing value for --state-dir".to_string())?;
                opts.state_dir = Some(validate_state_dir(value.as_ref())?);
            }
            _ if arg.starts_with("--port=") => {
                opts.port = parse_port(&arg["--port=".len()..])?;
                opts.port_overridden = true;
            }
            _ if arg.starts_with("--state-dir=") => {
                opts.state_dir = Some(validate_state_dir(&arg["--state-dir=".len()..])?);
            }
            other => {
                return Err(format!("unrecognized argument: {other}"));
            }
        }
    }

    if opts.port != DEFAULT_PORT && opts.state_dir.is_none() {
        return Err("Desktop port override requires an isolated --state-dir".to_string());
    }
    Ok(opts)
}

fn parse_port(raw: &str) -> Result<u16, String> {
    let port: u16 = raw
        .parse()
        .map_err(|_| format!("invalid --port value: {raw}"))?;
    if port == 0 {
        return Err("--port must be between 1 and 65535".to_string());
    }
    Ok(port)
}

fn validate_state_dir(raw: &str) -> Result<PathBuf, String> {
    if raw.is_empty() {
        return Err("--state-dir cannot be empty".to_string());
    }
    let is_windows_abs = {
        let bytes = raw.as_bytes();
        (bytes.len() >= 3 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' && (bytes[2] == b'\\' || bytes[2] == b'/'))
            || raw.starts_with("\\\\")
    };
    let path = PathBuf::from(raw);
    if !path.is_absolute() && !is_windows_abs {
        return Err("--state-dir must be an absolute path".to_string());
    }
    Ok(path)
}

/// Normalize a canonical Windows checkout path identically to Python's `os.path.normcase(str(path.resolve()))`.
pub fn normalize_windows_checkout(path: &str) -> String {
    let stripped = if let Some(rest) = path.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{rest}")
    } else if let Some(rest) = path.strip_prefix(r"\\?\") {
        rest.to_string()
    } else {
        path.to_string()
    };
    let mut normalized = stripped.replace('/', "\\").to_lowercase();
    while normalized.len() > 3 && normalized.ends_with('\\') {
        normalized.pop();
    }
    normalized
}

/// Compute the 64-char lowercase hex `install_id` matching `desktop.instance.runtime_config`.
pub fn compute_install_id(canonical_checkout: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(canonical_checkout.as_bytes());
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(64);
    for byte in digest {
        use std::fmt::Write;
        let _ = write!(&mut hex, "{byte:02x}");
    }
    hex
}

pub fn window_class_for_install(install_id: &str) -> String {
    let prefix = &install_id[..install_id.len().min(16)];
    format!("{WINDOW_CLASS_PREFIX}_{prefix}")
}

pub fn mutex_name_for_install(install_id: &str) -> String {
    format!("Local\\FSNE.Shell.{install_id}")
}

pub fn activate_message_name(install_id: &str) -> String {
    format!("FSNE_SHELL_ACTIVATE_{install_id}")
}

pub fn exit_message_name(install_id: &str) -> String {
    format!("FSNE_SHELL_EXIT_{install_id}")
}

pub fn boot_event_name(install_id: &str) -> String {
    format!("Local\\FSNE-boot-{install_id}")
}

pub fn ready_event_name(install_id: &str) -> String {
    format!("Local\\FSNE-ready-{install_id}")
}

/// Locate the repository checkout root from the running `FSNE.exe` path.
/// Supports both `<checkout>/desktop/windows/FSNE.exe` and `<checkout>/FSNE.exe`.
pub fn resolve_checkout_root(exe_path: &Path) -> Result<PathBuf, String> {
    let exe_dir = exe_path
        .parent()
        .ok_or_else(|| format!("cannot determine directory for {}", exe_path.display()))?;
    if exe_dir.join("start.py").is_file() {
        return Ok(exe_dir.to_path_buf());
    }
    if let Some(grandparent) = exe_dir.parent().and_then(Path::parent) {
        if grandparent.join("start.py").is_file() {
            return Ok(grandparent.to_path_buf());
        }
    }
    Err(format!(
        "Could not locate FSNE repository root (start.py) from {}",
        exe_path.display()
    ))
}

pub fn app_url(host: &str, port: u16) -> String {
    format!("http://{host}:{port}{APP_PATH}")
}

/// True only when `url` targets this exact loopback app origin.
pub fn is_same_app_origin(url: &str, host: &str, port: u16) -> bool {
    let origin = format!("http://{host}:{port}");
    if url == origin {
        return true;
    }
    match url.strip_prefix(&origin) {
        Some(rest) => rest.starts_with('/') || rest.starts_with('?') || rest.starts_with('#'),
        None => false,
    }
}

/// True for safe external web URLs that may be handed to the system browser.
pub fn is_external_http_url(url: &str, host: &str, port: u16) -> bool {
    (url.starts_with("https://") || url.starts_with("http://")) && !is_same_app_origin(url, host, port)
}

/// Decide whether `FSNE.exe` should invoke `desktop.registration --register` in the background.
///
/// Triggers when either shortcut is missing OR when this checkout has not yet recorded a
/// successful shortcut upgrade to the current `FSNE.exe` target (seamlessly migrating legacy
/// `pythonw.exe` shortcuts on first launch after updating).
pub fn shortcuts_need_sync(
    desktop_exists: bool,
    start_exists: bool,
    stamp_text: Option<&str>,
    expected_exe: &str,
) -> bool {
    if !desktop_exists || !start_exists {
        return true;
    }
    let expected = normalize_windows_checkout(expected_exe);
    match stamp_text {
        Some(raw) => normalize_windows_checkout(raw.trim()) != expected,
        None => true,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn normalizes_windows_verbatim_paths_and_matches_python_sha256() {
        let norm = normalize_windows_checkout(r"\\?\C:\Users\Analyst\FSNE-Tool\");
        assert_eq!(norm, r"c:\users\analyst\fsne-tool");
        // Matches Python: hashlib.sha256(r"c:\users\analyst\fsne-tool".encode("utf-8")).hexdigest()
        let id = compute_install_id(&norm);
        assert_eq!(id.len(), 64);
        assert_eq!(
            id,
            "9fee4d12d66e7234aba54a8ad422be7a0d53a5be681356e48afc20df5c0f458c"
        );
    }

    #[test]
    fn normalizes_unc_verbatim_paths() {
        let norm = normalize_windows_checkout(r"\\?\UNC\Server\Share\FSNE\");
        assert_eq!(norm, r"\\server\share\fsne");
    }

    #[test]
    fn parses_cli_flags_and_enforces_port_state_dir_contract() {
        let default = parse_args(Vec::<&str>::new()).unwrap();
        assert_eq!(default.action, Action::Open);
        assert_eq!(default.port, 8770);
        assert!(!default.port_overridden);

        let err = parse_args(["--port", "8771"]).unwrap_err();
        assert!(err.contains("--state-dir"));

        let custom = parse_args(["--port=8771", "--state-dir", r"C:\Temp\fsne-state"]).unwrap();
        assert_eq!(custom.port, 8771);
        assert!(custom.port_overridden);
        assert_eq!(custom.state_dir, Some(PathBuf::from(r"C:\Temp\fsne-state")));

        let quit = parse_args(["--quit"]).unwrap();
        assert_eq!(quit.action, Action::Quit);

        assert!(parse_args(["--state-dir", "relative/path"]).is_err());
        assert!(parse_args(["--port", "0"]).is_err());
        assert!(parse_args(["--unknown"]).is_err());
    }

    #[test]
    fn validates_app_origin_strictly() {
        assert!(is_same_app_origin("http://127.0.0.1:8770/fsne/", "127.0.0.1", 8770));
        assert!(is_same_app_origin("http://127.0.0.1:8770/api/runs", "127.0.0.1", 8770));
        assert!(!is_same_app_origin("http://127.0.0.1:87701/fsne/", "127.0.0.1", 8770));
        assert!(!is_same_app_origin("http://127.0.0.1:8770.evil.com/", "127.0.0.1", 8770));
        assert!(is_external_http_url("https://docs.astral.sh/uv/", "127.0.0.1", 8770));
        assert!(!is_external_http_url("javascript:alert(1)", "127.0.0.1", 8770));
        assert!(!is_external_http_url("file:///C:/Windows/win.ini", "127.0.0.1", 8770));
    }

    #[test]
    fn resolves_checkout_from_desktop_windows_subdir() {
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let root = std::env::temp_dir().join(format!("fsne-shell-test-{stamp}"));
        let exe = root.join("desktop").join("windows").join("FSNE.exe");
        fs::create_dir_all(exe.parent().unwrap()).unwrap();
        fs::write(root.join("start.py"), b"# test\n").unwrap();
        let resolved = resolve_checkout_root(&exe).unwrap();
        assert_eq!(resolved, root);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn shortcuts_sync_triggers_for_missing_links_and_legacy_upgrades() {
        let exe = r"C:\Users\Analyst\fsne-tool\desktop\windows\FSNE.exe";
        assert!(shortcuts_need_sync(false, true, Some(exe), exe));
        assert!(shortcuts_need_sync(true, false, Some(exe), exe));
        // Existing legacy shortcuts without a shell stamp must upgrade once.
        assert!(shortcuts_need_sync(true, true, None, exe));
        // Moved checkout triggers an upgrade.
        assert!(shortcuts_need_sync(
            true,
            true,
            Some(r"C:\Old\fsne-tool\desktop\windows\FSNE.exe"),
            exe,
        ));
        // Matching stamp + both shortcuts present skips Python startup work.
        assert!(!shortcuts_need_sync(
            true,
            true,
            Some("c:\\users\\analyst\\fsne-tool\\desktop\\windows\\fsne.exe\n"),
            exe,
        ));
    }

}
