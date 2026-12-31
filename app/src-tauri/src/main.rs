mod hub;

use hub::{allows_navigation, Hub};
use std::ffi::OsString;
use std::path::PathBuf;
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    webview::{NewWindowResponse, PageLoadEvent},
    Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
};

const USAGE: &str = "workov-preview [--hub /absolute/path/to/trusted/hub [--smoke-test]]\n\
    Without --hub, only attach to a running dashboard. With --hub, start it if necessary.";

#[derive(Default)]
struct Options {
    hub: Option<PathBuf>,
    smoke: bool,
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
                _ => return Err(USAGE),
            }
        }
        if options.smoke && options.hub.is_none() {
            return Err(USAGE);
        }
        Ok(options)
    }
}

fn open_dashboard(launcher: &WebviewWindow, port: u16, smoke: bool) -> Result<(), String> {
    let url = tauri::Url::parse(&format!("http://127.0.0.1:{port}/")).unwrap();
    let mut builder = WebviewWindowBuilder::new(
        launcher.app_handle(),
        "dashboard",
        WebviewUrl::External(url),
    )
    .title("Workov Preview")
    .inner_size(1200., 780.)
    .min_inner_size(720., 500.)
    .center()
    .incognito(true)
    .on_navigation(move |url| allows_navigation(url, port))
    .on_new_window(|_, _| NewWindowResponse::Deny);
    if smoke {
        // Exercise the real page without giving the remote WebView an IPC permission.
        builder = builder
            .on_page_load(move |window, payload| {
                if matches!(payload.event(), PageLoadEvent::Finished)
                    && allows_navigation(payload.url(), port)
                    && window.eval(include_str!("smoke.js")).is_err()
                {
                    window.app_handle().exit(1);
                }
            })
            .on_document_title_changed(|window, title| match title.as_str() {
                "WORKOV_SMOKE_OK" => {
                    println!("WORKOV_SMOKE_OK");
                    window.app_handle().exit(0);
                }
                "WORKOV_SMOKE_FAILED" => {
                    eprintln!("Dashboard or quick tour did not render.");
                    window.app_handle().exit(1);
                }
                _ => {}
            });
    }
    builder
        .build()
        .map_err(|_| "Could not open the dashboard window.")?;
    launcher
        .destroy()
        .map_err(|_| "Could not close the launcher.".into())
}

#[tauri::command]
async fn connect(window: WebviewWindow, options: tauri::State<'_, Options>) -> Result<(), String> {
    if window.label() != "launcher" {
        return Err("Only the launcher can connect to a hub.".into());
    }
    let path = options.hub.clone();
    let result = tauri::async_runtime::spawn_blocking(move || Hub::connect(path.as_deref()))
        .await
        .unwrap_or_else(|_| Err("The dashboard check stopped unexpectedly.".into()))
        .and_then(|port| open_dashboard(&window, port, options.smoke));
    if let Err(message) = &result {
        if options.smoke {
            eprintln!("{message}");
            window.app_handle().exit(1);
        }
    }
    result
}

fn install_tray(app: &tauri::App) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "Show Workov", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit preview", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &quit])?;
    TrayIconBuilder::new()
        .icon(app.default_window_icon().unwrap().clone())
        .tooltip("Workov Preview")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "show" => {
                if let Some(window) = app
                    .get_webview_window("dashboard")
                    .or_else(|| app.get_webview_window("launcher"))
                {
                    let _ = window.show();
                    let _ = window.unminimize();
                    let _ = window.set_focus();
                }
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .build(app)?;
    Ok(())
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
    let smoke = options.smoke;
    tauri::Builder::default()
        .manage(options)
        .invoke_handler(tauri::generate_handler![connect])
        .setup(move |app| {
            if install_tray(app).is_err() {
                eprintln!("The desktop tray is unavailable.");
            }
            if smoke {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_secs(55));
                    eprintln!("The dashboard smoke test timed out.");
                    handle.exit(1);
                });
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("Could not run Workov Preview");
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
