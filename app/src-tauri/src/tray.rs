use crate::{desktop, services::call};
use serde_json::{json, Value};
use tauri::{
    menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    App, AppHandle, Manager, Wry,
};
use tauri_plugin_autostart::ManagerExt;

struct Tray {
    status: MenuItem<Wry>,
    phone: CheckMenuItem<Wry>,
    pet: CheckMenuItem<Wry>,
    login: CheckMenuItem<Wry>,
}

pub fn status(app: &AppHandle, text: &str) {
    if let Some(tray) = app.try_state::<Tray>() {
        let _ = tray.status.set_text(text);
    }
}

pub fn flags(app: &AppHandle, value: &Value) {
    if let Some(tray) = app.try_state::<Tray>() {
        let _ = tray.phone.set_checked(value["phone"] == true);
        let _ = tray.pet.set_checked(value["pet"] == true);
    }
}

fn action(app: &AppHandle, id: &str) -> Result<(), String> {
    let tray = app.state::<Tray>();
    match id {
        "show" => desktop::show(app),
        "setup" | "processes" | "chat" | "about" => desktop::open(app, id)?,
        "login" => {
            let login = app.autolaunch();
            let result = if tray.login.is_checked().unwrap_or(false) {
                login.enable()
            } else {
                login.disable()
            };
            let _ = tray.login.set_checked(login.is_enabled().unwrap_or(false));
            result.map_err(|e| e.to_string())?;
        }
        "pet" | "phone" => {
            let (item, method) = if id == "pet" {
                (&tray.pet, "pet:toggle")
            } else {
                (&tray.phone, "chat:remoteChat")
            };
            let on = item.is_checked().unwrap_or(false);
            if let Err(e) = call(app, method, json!(on)) {
                let _ = item.set_checked(!on);
                return Err(e);
            }
        }
        "quit" => app.exit(0),
        _ => {
            let result = call(app, id, Value::Null)?;
            if let Some(e) = result["error"].as_str() {
                return Err(e.to_string());
            }
        }
    }
    Ok(())
}

pub fn install(app: &App) -> tauri::Result<()> {
    let menu = Menu::new(app)?;
    let add =
        |id: &str, name: &str| menu.append(&MenuItem::with_id(app, id, name, true, None::<&str>)?);
    let divider = || menu.append(&PredefinedMenuItem::separator(app)?);
    let check = |id: &str, name: &str, on: bool| -> tauri::Result<_> {
        let item = CheckMenuItem::with_id(app, id, name, true, on, None::<&str>)?;
        menu.append(&item)?;
        Ok(item)
    };
    add("show", "Show Workov")?;
    add("chat", "Open chat")?;
    let status = MenuItem::with_id(app, "status", "Waiting for dashboard", false, None::<&str>)?;
    menu.append(&status)?;
    divider()?;
    add("fleet:pause", "Pause all")?;
    add("fleet:start", "Start fleet")?;
    add("fleet:restart", "Restart router")?;
    divider()?;
    add("setup:addProject", "Add project…")?;
    add("setup:pickFleet", "Choose hub…")?;
    add("processes", "Background processes…")?;
    add("setup", "Setup && checks…")?;
    divider()?;
    let pet = check("pet", "Desktop pet", false)?;
    add("pet:settings", "Pet settings…")?;
    let phone = check("phone", "Chat from the phone link", false)?;
    let login = check(
        "login",
        "Start when I sign in",
        app.autolaunch().is_enabled().unwrap_or(false),
    )?;
    if std::env::var_os("WV_NO_AUTOSTART").is_some() {
        login.set_enabled(false)?;
    }
    add("about", "About Workov")?;
    divider()?;
    add("quit:all", "Quit and stop this fleet…")?;
    add("quit", "Quit preview")?;
    app.manage(Tray {
        status,
        phone,
        pet,
        login,
    });
    TrayIconBuilder::with_id("workov")
        .icon(app.default_window_icon().unwrap().clone())
        .tooltip("Workov")
        .menu(&menu)
        // Linux indicators expose the menu only. On Windows and macOS a
        // primary click restores the app and a secondary click opens the menu.
        .show_menu_on_left_click(cfg!(target_os = "linux"))
        .on_tray_icon_event(|icon, event| {
            if matches!(
                event,
                TrayIconEvent::Click {
                    button: MouseButton::Left,
                    button_state: MouseButtonState::Up,
                    ..
                } | TrayIconEvent::DoubleClick {
                    button: MouseButton::Left,
                    ..
                }
            ) {
                desktop::show(icon.app_handle());
            }
        })
        .on_menu_event(|app, event| {
            let app = app.clone();
            let id = event.id().as_ref().to_owned();
            tauri::async_runtime::spawn_blocking(move || {
                if let Err(e) = action(&app, &id) {
                    desktop::notify(&app, "Workov", &e);
                }
            });
        })
        .build(app)?;
    Ok(())
}
