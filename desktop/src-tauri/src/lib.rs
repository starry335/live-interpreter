mod supervisor;

use std::path::PathBuf;
use std::sync::Mutex;
use supervisor::{SupervisorConnection, SupervisorHandle};
use tauri::{Manager, RunEvent, State};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_opener::OpenerExt;

struct AppState {
    supervisor: Mutex<Option<SupervisorHandle>>,
    startup_error: Mutex<Option<String>>,
}

#[tauri::command]
fn get_supervisor_info(state: State<'_, AppState>) -> Result<SupervisorConnection, String> {
    let mut guard = state
        .supervisor
        .lock()
        .map_err(|_| "内部锁异常".to_string())?;
    if let Some(ref handle) = *guard {
        return Ok(handle.connection.clone());
    }
    match SupervisorHandle::spawn() {
        Ok(handle) => {
            if let Ok(mut err_guard) = state.startup_error.lock() {
                *err_guard = None;
            }
            let conn = handle.connection.clone();
            *guard = Some(handle);
            Ok(conn)
        }
        Err(err) => {
            if let Ok(mut err_guard) = state.startup_error.lock() {
                *err_guard = Some(err.clone());
            }
            Err(err)
        }
    }
}

#[tauri::command]
async fn pick_directory(
    app: tauri::AppHandle,
    default_path: Option<String>,
) -> Result<Option<String>, String> {
    let mut builder = app.dialog().file().set_title("选择工作目录");
    if let Some(dir) = default_path {
        let p = PathBuf::from(dir);
        if p.is_dir() {
            builder = builder.set_directory(p);
        }
    }
    let chosen = builder.blocking_pick_folder();
    Ok(chosen.map(|f| f.to_string()))
}

#[tauri::command]
async fn pick_hotwords_file(
    app: tauri::AppHandle,
    default_path: Option<String>,
) -> Result<Option<String>, String> {
    let mut builder = app
        .dialog()
        .file()
        .set_title("选择外部热词表")
        .add_filter("热词词表", &["txt", "json"]);
    if let Some(dir) = default_path {
        let p = PathBuf::from(dir);
        if p.is_dir() {
            builder = builder.set_directory(p);
        }
    }
    let chosen = builder.blocking_pick_file();
    Ok(chosen.map(|f| f.to_string()))
}

#[tauri::command]
fn open_path(app: tauri::AppHandle, path: String) -> Result<(), String> {
    if path.trim().is_empty() {
        return Err("路径为空".to_string());
    }
    app.opener()
        .open_path(path, None::<&str>)
        .map_err(|e| format!("无法打开路径：{e}"))
}

#[tauri::command]
fn open_url(app: tauri::AppHandle, url: String) -> Result<(), String> {
    app.opener()
        .open_url(url, None::<&str>)
        .map_err(|e| format!("无法打开链接：{e}"))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(AppState {
            supervisor: Mutex::new(None),
            startup_error: Mutex::new(None),
        })
        .setup(|app| {
            let state = app.state::<AppState>();
            match SupervisorHandle::spawn() {
                Ok(handle) => {
                    if let Ok(mut guard) = state.supervisor.lock() {
                        *guard = Some(handle);
                    }
                }
                Err(err) => {
                    if let Ok(mut err_guard) = state.startup_error.lock() {
                        *err_guard = Some(err);
                    }
                }
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_supervisor_info,
            pick_directory,
            pick_hotwords_file,
            open_path,
            open_url,
        ])
        .build(tauri::generate_context!())
        .expect("error while building Live Interpreter desktop app");

    app.run(|app_handle, event| {
        if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
            let state = app_handle.state::<AppState>();
            let taken = state.supervisor.lock().ok().and_then(|mut g| g.take());
            if let Some(mut handle) = taken {
                handle.shutdown();
            }
        }
    });
}
