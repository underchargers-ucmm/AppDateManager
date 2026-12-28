// No console window beside the app on Windows.
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

use serde_json::{json, Value};
use std::{
    env,
    io::Write,
    path::PathBuf,
    process::{Command, Stdio},
};
use tauri_plugin_updater::UpdaterExt;
use std::{sync::{atomic::{AtomicBool, Ordering}, OnceLock}, time::Duration};
use tauri::{menu::MenuBuilder, tray::TrayIconBuilder, AppHandle, Manager, WindowEvent};

const PYTHON_ERROR: &str =
    "Install Python 3.11 or later (for example brew install python@3.12), then restart ADM.";

/// On Windows every program without its own window would otherwise open a black one.
fn program(path: impl AsRef<std::ffi::OsStr>) -> Command {
    #[allow(unused_mut)]
    let mut command = Command::new(path);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    command
}

/// Every key typed in the terminal is a call, so the search for Python runs once.
fn python(app: &AppHandle) -> Result<PathBuf, String> {
    static FOUND: OnceLock<PathBuf> = OnceLock::new();
    if let Some(path) = FOUND.get().filter(|path| path.is_file()) {
        return Ok(path.clone());
    }
    // The Windows installer brings its own Python.
    let bundled = app.path().resource_dir().map_err(|error| error.to_string())?.join("python/python.exe");
    let path = if cfg!(windows) && bundled.is_file() { bundled } else { find_python()? };
    let _ = FOUND.set(path.clone());
    Ok(path)
}

fn find_python() -> Result<PathBuf, String> {
    let mut candidates = env::var_os("ADM_PYTHON")
        .map(PathBuf::from)
        .into_iter()
        .collect::<Vec<_>>();
    for directory in ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"] {
        for name in [
            "python3",
            "python3.14",
            "python3.13",
            "python3.12",
            "python3.11",
        ] {
            candidates.push(PathBuf::from(directory).join(name));
        }
    }
    if let Some(path) = env::var_os("PATH") {
        candidates.extend(env::split_paths(&path).map(|directory| directory.join(if cfg!(windows) { "python.exe" } else { "python3" })));
    }
    candidates
        .into_iter()
        .filter(|path| path.is_absolute() && path.is_file())
        .find(|path| {
            program(path)
                .args([
                    "-I",
                    "-c",
                    "import sys; sys.exit(sys.version_info < (3, 11))",
                ])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status()
                .is_ok_and(|status| status.success())
        })
        .ok_or_else(|| PYTHON_ERROR.into())
}

fn worker(app: &AppHandle) -> Result<PathBuf, String> {
    let bundled = app
        .path()
        .resource_dir()
        .map_err(|error| error.to_string())?
        .join("worker/adm_worker.py");
    if bundled.is_file() {
        return Ok(bundled);
    }
    #[cfg(debug_assertions)]
    {
        let source = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../worker/adm_worker.py");
        if source.is_file() {
            return Ok(source);
        }
    }
    Err("ADM's worker files are missing. Reinstall the complete application bundle.".into())
}

fn call(app: &AppHandle, action: &str, data: Value) -> Result<Value, String> {
    let mut command = program(python(app)?);
    command
        .arg(worker(app)?)
        .arg("call")
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env("PYTHONUTF8", "1")
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    let data_dir = app
        .path()
        .app_data_dir()
        .map_err(|error| error.to_string())?;
    command.env("ADM_DATA_DIR", data_dir);
    let mut child = command
        .spawn()
        .map_err(|error| format!("Could not start ADM worker: {error}"))?;
    let input = json!({ "action": action, "data": data });
    let write_result = child
        .stdin
        .take()
        .ok_or("Worker input unavailable")?
        .write_all(input.to_string().as_bytes());
    let output = child
        .wait_with_output()
        .map_err(|error| error.to_string())?;
    write_result.map_err(|error| error.to_string())?;
    if !output.status.success() {
        return Err("Worker exited unexpectedly. Check Python and access to the application data directory.".into());
    }
    let response: Value = serde_json::from_slice(&output.stdout)
        .map_err(|_| "Worker did not return a valid response".to_string())?;
    if let Some(error) = response.get("error").and_then(Value::as_str) {
        return Err(error.to_owned());
    }
    response
        .get("ok")
        .cloned()
        .ok_or_else(|| "Worker response was empty".to_string())
}

#[tauri::command]
async fn adm(app: AppHandle, action: String, mut data: Value) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        if (action.starts_with("self_update_") && action != "self_update_status") || action == "desktop_start" {
            return Err("Use the native update controls.".into());
        }
        if action == "ui_control_capture" {
            let window = app.get_webview_window("main").ok_or("ADM window unavailable")?;
            if !window.is_visible().unwrap_or(false) || window.is_minimized().unwrap_or(true) {
                return Err("Open the ADM window before requesting evidence.".into());
            }
            let object = data.as_object_mut().ok_or("Missing screenshot ticket")?;
            object.insert("pid".into(), json!(std::process::id()));
        }
        if action == "cloud_billing_dashboard" {
            let url = match data.get("page").and_then(Value::as_str) {
                Some("usage") => "https://supabase.com/dashboard/org/haucqmfevjnzzavdczma/usage",
                Some("billing") => "https://supabase.com/dashboard/org/haucqmfevjnzzavdczma/billing",
                Some("tokens") => "https://supabase.com/dashboard/account/tokens",
                _ => return Err("Unsupported dashboard page.".into()),
            };
            #[cfg(target_os = "macos")]
            if Command::new("/usr/bin/open").arg(url).status().map_err(|e| e.to_string())?.success() {
                return Ok(json!(true));
            }
            #[cfg(windows)]
            if program("rundll32.exe").args(["url.dll,FileProtocolHandler", url]).status().map_err(|e| e.to_string())?.success() {
                return Ok(json!(true));
            }
            return Err(format!("Open this official dashboard locally: {url}"));
        }
        if action == "reveal" {
            let path = call(&app, "artifact_path", data)?;
            let path = path.as_str().ok_or("Artifact file unavailable")?;
            #[cfg(target_os = "macos")]
            if Command::new("/usr/bin/open")
                .args(["-R", path])
                .status()
                .map_err(|error| error.to_string())?
                .success()
            {
                return Ok(json!(true));
            }
            #[cfg(windows)]
            {
                // Explorer reports a failure even when it works.
                program("explorer.exe").arg(format!("/select,{path}")).status().map_err(|error| error.to_string())?;
                return Ok(json!(true));
            }
            #[cfg(not(windows))]
            return Err(format!("Open this artifact from your file manager: {path}"));
        }
        call(&app, &action, data)
    })
    .await
    .map_err(|error| error.to_string())?
}

static INSTALLING: AtomicBool = AtomicBool::new(false);

struct InstallGuard;
impl Drop for InstallGuard {
    fn drop(&mut self) { INSTALLING.store(false, Ordering::Release); }
}

fn updater(app: &AppHandle) -> Result<tauri_plugin_updater::Updater, String> {
    let key = option_env!("ADM_UPDATER_PUBLIC_KEY").filter(|key| !key.trim().is_empty())
        .ok_or("This build has no pinned update signing key. Install the signed bootstrap release first.")?;
    app.updater_builder()
        .pubkey(key)
        .timeout(Duration::from_secs(180))
        .build()
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn adm_update_check(app: AppHandle) -> Result<Value, String> {
    let current = app.package_info().version.to_string();
    if option_env!("ADM_UPDATER_PUBLIC_KEY").filter(|key| !key.trim().is_empty()).is_none() {
        return Ok(json!({"current":current,"configured":false,"update":null}));
    }
    let update = updater(&app)?.check().await.map_err(|e| e.to_string())?;
    Ok(json!({"current":current,"configured":true,"update":update.map(|u| json!({
        "version":u.version,"notes":u.body
    }))}))
}

#[tauri::command]
async fn adm_update_install(app: AppHandle, expected: String) -> Result<(), String> {
    if !cfg!(target_os = "macos") { return Err("Self-update is supported on macOS only.".into()); }
    if INSTALLING.swap(true, Ordering::AcqRel) { return Err("An update is already running.".into()); }
    let _guard = InstallGuard;
    let update = updater(&app)?.check().await.map_err(|e| e.to_string())?
        .ok_or("No newer release is available.")?;
    if update.version != expected { return Err("The available release changed. Check again before installing.".into()); }
    if update.download_url.scheme() != "https" { return Err("Update downloads require HTTPS.".into()); }
    let bytes = update.download(|_, _| {}, || {}).await.map_err(|e| e.to_string())?;
    let current = app.package_info().version.to_string();
    let a = app.clone();
    let target = expected.clone();
    tauri::async_runtime::spawn_blocking(move || call(&a, "self_update_prepare", json!({"current":current,"target":target})))
        .await.map_err(|e| e.to_string())??;
    // Fail closed if the installer fails: the on-disk bundle may have changed.
    update.install(bytes).map_err(|e| format!("Install failed; queue remains held. See self-update recovery instructions: {e}"))?;
    app.restart();
}

#[tauri::command]
async fn adm_update_resume(app: AppHandle) -> Result<(), String> {
    if INSTALLING.swap(true, Ordering::AcqRel) {
        return Err("An update is already running.".into());
    }
    let _guard = InstallGuard;
    let version = app.package_info().version.to_string();
    tauri::async_runtime::spawn_blocking(move || {
        if call(&app, "desktop_start", json!({ "current": version }))? == Value::Bool(true) {
            Ok(())
        } else {
            Err("Install the prepared ADM version before resuming the health check.".into())
        }
    })
    .await
    .map_err(|error| error.to_string())?
}


fn show_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        // Remembers size, position and zoom; positions on a disconnected display are not restored.
        // Fullscreen and visibility are left out so ADM never relaunches fullscreen or hidden.
        .plugin(tauri_plugin_window_state::Builder::new()
            .with_state_flags(tauri_plugin_window_state::StateFlags::SIZE
                | tauri_plugin_window_state::StateFlags::POSITION
                | tauri_plugin_window_state::StateFlags::MAXIMIZED)
            .build())
        .setup(|app| {
            let menu = MenuBuilder::new(app)
                .text("show", "Open AppDateManager")
                .separator()
                .text("pause", "Pause queue")
                .text("resume", "Resume queue")
                .separator()
                .text("quit", "Quit AppDateManager")
                .build()?;
            let mut tray = TrayIconBuilder::new().menu(&menu).tooltip("AppDateManager");
            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            #[cfg(target_os = "macos")]
            {
                tray = tray.title("ADM");
            }
            tray.on_menu_event(|app, event| match event.id().as_ref() {
                "show" => show_window(app),
                "quit" => app.exit(0),
                "pause" | "resume" => {
                    let app = app.clone();
                    let paused = event.id().as_ref() == "pause";
                    tauri::async_runtime::spawn_blocking(move || {
                        if call(&app, "settings", json!({ "paused": paused })).is_ok() && !paused {
                            let _ = call(&app, "wake", json!({}));
                        }
                    });
                }
                _ => {}
            })
            .build(app)?;
            let app = app.handle().clone();
            tauri::async_runtime::spawn_blocking(move || {
                let version = app.package_info().version.to_string();
                let _ = call(&app, "desktop_start", json!({ "current": version }));
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .invoke_handler(tauri::generate_handler![adm, adm_update_check, adm_update_install, adm_update_resume])
        .build(tauri::generate_context!())
        .expect("Unable to initialize AppDateManager")
        .run(|_app, _event| {
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Reopen { .. } = _event {
                show_window(_app);
            }
        });
}
