//! Apricot desktop shell.
//!
//! The whole app is the same React Native Web bundle the other platforms use
//! (built from ../mobile). This shell adds what a browser can't do well:
//! a real installer, one window per PC, "Save as" dialogs, opening links and
//! PDFs in the default apps, and signed automatic updates.

use tauri::Manager;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let mut builder = tauri::Builder::default()
        // Opening Apricot a second time focuses the window that is already open.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_process::init());

    builder = builder.setup(|app| {
        // Updates are only switched on in release builds that were given an
        // update feed and signing key (see .github/workflows/desktop.yml).
        if app.config().plugins.0.contains_key("updater") {
            app.handle().plugin(tauri_plugin_updater::Builder::new().build())?;
        }
        Ok(())
    });

    builder
        .run(tauri::generate_context!())
        .expect("error while running Apricot");
}
