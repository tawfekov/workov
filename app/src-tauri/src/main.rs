#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod dashboard;
mod desktop;
mod hub;
mod pet;
mod services;
mod smoke;
mod tray;

use hub::Hub;
use serde_json::json;
use services::Services;
use std::ffi::OsString;
use std::path::PathBuf;
use tauri::{Manager, RunEvent, WebviewWindow, WindowEvent};
use tauri_plugin_window_state::StateFlags;

const USAGE: &str = "workov [--hub /absolute/path/to/trusted/hub [--smoke-test]] [--setup | --chat | --hidden | --selftest]\n\
    Without --hub, only attach to a running dashboard. With --hub, start it if necessary.";

#[derive(Default)]
struct Options {
    hub: Option<PathBuf>,
    smoke: bool,
    hidden: bool,
    chat: bool,
    setup: bool,
    selftest: bool,
}

impl Options {
    fn parse(mut args: impl Iterator<Item = OsString>) -> Result<Self, &'static str> {
        let mut options = Self::default();
        while let Some(arg) = args.next() {
            match arg.to_str() {
                Some("--hub") if options.hub.is_none() => {
                    let path = PathBuf::from(args.next().ok_or(USAGE)?);
                    if !path.is_absolute() {
                        return Err(USAGE);
                    }
                    options.hub = Some(path);
                }
                Some("--smoke-test") => options.smoke = true,
                Some("--hidden") => options.hidden = true,
                Some("--setup") => options.setup = true,
                Some("--chat") => options.chat = true,
                Some("--selftest") => options.selftest = true,
                _ => return Err(USAGE),
            }
        }
        if (options.smoke && options.hub.is_none())
            || [
                options.setup,
                options.chat,
                options.hidden,
                options.smoke,
                options.selftest,
            ]
            .iter()
            .filter(|x| **x)
            .count()
                > 1
        {
            return Err(USAGE);
        }
        Ok(options)
    }
}

fn initialize(app: &tauri::AppHandle) -> Result<(), String> {
    let options = app.state::<Options>();
    let path = Hub::path(options.hub.as_deref())?;
    let services = app.state::<Services>();
    services.start(app)?;
    let dir = std::env::var_os("WV_TEST_DIR")
        .map(PathBuf::from)
        .unwrap_or(app.path().app_config_dir().map_err(|e| e.to_string())?);
    let flags = services.call("host:init", json!({"hub":path,"dataDir":dir}))?;
    tray::flags(app, &flags);
    if options.chat {
        desktop::open(app, "chat")?;
    }
    if !options.setup {
        match Hub::connect(&path, options.hub.is_some()) {
            Ok(hub) => return dashboard::activate(app, hub, options.hub.is_some(), false),
            Err(error) if options.hub.is_some() => return Err(error),
            Err(_) => {}
        }
    }
    if !options.chat {
        desktop::open(app, "setup")?;
    }
    if let Some(window) = app.get_window("launcher") {
        let _ = window.hide();
    }
    Ok(())
}

#[tauri::command]
async fn connect(window: WebviewWindow) -> Result<(), String> {
    if window.label() != "launcher" {
        return Err("Only the launcher can connect.".into());
    }
    let app = window.app_handle().clone();
    let result = tauri::async_runtime::spawn_blocking(move || initialize(&app))
        .await
        .map_err(|_| "Startup interrupted.")?;
    if let Err(message) = &result {
        if window.state::<Options>().smoke {
            eprintln!("{message}");
            window.app_handle().exit(1);
        } else {
            let _ = window.show();
        }
    }
    result
}

fn selftest(options: &Options) {
    let result = Hub::path(options.hub.as_deref()).and_then(|path| Hub::connect(&path, false));
    let ok = result.is_ok();
    println!(
        "{}",
        match result {
            Ok(hub) =>
                json!({"selftest":true,"fleet":hub.root,"port":hub.port,"dashboard":"reachable"}),
            Err(error) => json!({"selftest":true,"dashboard":"unavailable","error":error}),
        }
    );
    if !ok {
        std::process::exit(1);
    }
}

fn main() {
    let mut args = std::env::args_os().skip(1).peekable();
    if args
        .peek()
        .is_some_and(|arg| arg == "--help" || arg == "-h")
    {
        println!("{USAGE}");
        return;
    }
    let options = Options::parse(args).unwrap_or_else(|message| {
        eprintln!("{message}");
        std::process::exit(2);
    });
    if options.selftest {
        return selftest(&options);
    }
    let smoke = options.smoke;
    let demo = std::env::var_os("WORKOV_TAURI_FIXTURE").is_some();
    let mut builder = tauri::Builder::default();
    if !smoke && !demo {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, args, _| {
            let app = app.clone();
            tauri::async_runtime::spawn_blocking(move || {
                if args.iter().any(|arg| arg == "--chat") {
                    let _ = desktop::open(&app, "chat");
                } else if args.iter().any(|arg| arg == "--setup") {
                    let _ = desktop::open(&app, "setup");
                } else {
                    desktop::show(&app);
                }
            });
        }));
    }
    let mut login = vec!["--hidden".to_owned()];
    if let Some(path) = &options.hub {
        login.extend(["--hub".to_owned(), path.display().to_string()]);
    }
    let app = builder
        .manage(options)
        .manage(Services::default())
        .manage(dashboard::Session::default())
        .plugin(tauri_plugin_autostart::Builder::new().args(login).build())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(StateFlags::SIZE | StateFlags::POSITION | StateFlags::MAXIMIZED)
                .with_filter(|label| {
                    matches!(
                        label,
                        "dashboard" | "chat" | "setup" | "processes" | "pet-settings"
                    )
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![
            connect,
            desktop::desktop,
            dashboard::shell
        ])
        .setup(move |app| {
            if tray::install(app).is_err() {
                eprintln!("The desktop tray is unavailable.");
            }
            if !app.state::<Options>().hidden {
                app.get_window("launcher").unwrap().show()?;
            }
            if smoke {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_secs(60));
                    eprintln!("Desktop smoke test timed out.");
                    handle.exit(1);
                });
            }
            Ok(())
        })
        .on_window_event(move |window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                match window.label() {
                    "dashboard"
                        if !demo
                            && !smoke
                            && window.app_handle().tray_by_id("workov").is_some() =>
                    {
                        api.prevent_close();
                        let _ = window.hide();
                        desktop::pet_event(window.app_handle(), "pet:mainHidden");
                    }
                    "dashboard" | "launcher" => window.app_handle().exit(0),
                    "pet-settings" => desktop::pet_event(window.app_handle(), "pet:settingsClosed"),
                    "pet" => {
                        api.prevent_close();
                        let handle = window.app_handle().clone();
                        tauri::async_runtime::spawn_blocking(move || {
                            let _ = services::call(&handle, "pet:toggle", json!(false));
                        });
                    }
                    "setup" | "chat"
                        if window.get_window("dashboard").is_none()
                            && window
                                .get_window("launcher")
                                .is_some_and(|w| !w.is_visible().unwrap_or_default()) =>
                    {
                        window.app_handle().exit(0)
                    }
                    _ => {}
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("Could not run Workov");
    app.run(|app, event| {
        if matches!(event, RunEvent::Exit) {
            app.state::<Services>().stop();
        }
    });
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_explicit_absolute_paths_allow_startup() {
        let parse = |args: &[&str]| Options::parse(args.iter().map(OsString::from));
        assert!(parse(&[]).unwrap().hub.is_none());
        for args in [
            vec!["--hub"],
            vec!["--hub", "."],
            vec!["--smoke-test"],
            vec!["--other"],
        ] {
            assert!(parse(&args).is_err());
        }
        let dir = std::env::temp_dir();
        let ok = parse(&["--hub", dir.to_str().unwrap(), "--smoke-test"]).unwrap();
        assert_eq!(ok.hub, Some(dir));
        assert!(ok.smoke);
    }
}
