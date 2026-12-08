use std::env;
use std::path::PathBuf;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=FSNE.rc");
    println!("cargo:rerun-if-changed=FSNE.manifest");
    println!("cargo:rerun-if-changed=../assets/fsne.ico");

    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }

    let manifest_dir = PathBuf::from(env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR"));
    let rc_file = manifest_dir.join("FSNE.rc");
    let res_file = out_dir.join("FSNE.res");

    let compiler = env::var("RC").unwrap_or_else(|_| {
        if cfg!(windows) {
            "rc.exe".to_string()
        } else {
            "llvm-rc".to_string()
        }
    });

    let status = Command::new(&compiler)
        .current_dir(&manifest_dir)
        .arg("/C")
        .arg("65001")
        .arg("/FO")
        .arg(&res_file)
        .arg(&rc_file)
        .status()
        .unwrap_or_else(|err| panic!("failed to run resource compiler `{compiler}`: {err}"));

    assert!(
        status.success(),
        "resource compiler `{compiler}` exited with status {status}"
    );

    println!("cargo:rustc-link-arg={}", res_file.display());
}
