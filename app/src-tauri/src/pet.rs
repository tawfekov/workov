//! Native host for the shared pet renderer. Only the local pet can control its
//! cursor region. Page actions come from the trusted sidecar, never a renderer.
use serde::Serialize;
use serde_json::{json, Value};
use std::sync::mpsc;
use std::time::Duration;
use tauri::{AppHandle, Manager, Monitor, WebviewWindow};

const PET: &str = "pet";
const SETTINGS: &str = "pet-settings";

#[derive(Clone, Copy, Serialize)]
struct Area {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
}

impl Area {
    fn from_monitor(m: &Monitor) -> Self {
        let scale = m.scale_factor();
        let p = m.work_area().position.to_logical(scale);
        let s = m.work_area().size.to_logical(scale);
        Self {
            x: p.x,
            y: p.y,
            width: s.width,
            height: s.height,
        }
    }

    fn contains(&self, x: i64, y: i64) -> bool {
        let dx = x - i64::from(self.x);
        let dy = y - i64::from(self.y);
        dx >= 0 && dx < i64::from(self.width) && dy >= 0 && dy <= i64::from(self.height)
    }
}

// Wayland does not expose global pointer coordinates. Use a regular sized
// companion there and on macOS, where transparent windows require private APIs.
fn overlay() -> bool {
    !(cfg!(target_os = "macos")
        || (cfg!(target_os = "linux")
            && std::env::var_os("WAYLAND_DISPLAY").is_some()
            && std::env::var("GDK_BACKEND").as_deref() != Ok("x11")))
}

fn origin(win: &WebviewWindow) -> tauri::Result<Area> {
    let scale = win.scale_factor()?;
    let size = win.inner_size()?.to_logical(scale);
    let mut area = Area {
        x: 0,
        y: 0,
        width: size.width,
        height: size.height,
    };
    if overlay() {
        let pos = win.outer_position()?.to_logical(scale);
        area.x = pos.x;
        area.y = pos.y;
    }
    Ok(area)
}

fn show(app: &AppHandle, args: &Value) -> tauri::Result<()> {
    if let Some(window) = app.get_webview_window(PET) {
        return window.show();
    }
    let title = args["name"].as_str().unwrap_or("Workov pet");
    let mut builder =
        crate::desktop::local_window(app, PET, "pages/pet/pet.html", title, 420., 460.)
            .always_on_top(args["onTop"].as_bool().unwrap_or(true))
            .resizable(false)
            .visible(false)
            .focused(false);
    if overlay() {
        let at = &args["at"];
        let monitors = app.available_monitors()?;
        let selected = monitors
            .iter()
            .find(|monitor| {
                let area = Area::from_monitor(monitor);
                at["x"]
                    .as_i64()
                    .zip(at["y"].as_i64())
                    .is_some_and(|(x, y)| area.contains(x, y))
            })
            .cloned()
            .or(app.primary_monitor()?);
        if let Some(monitor) = selected {
            let area = Area::from_monitor(&monitor);
            builder = builder
                .position(area.x.into(), area.y.into())
                .inner_size(area.width.into(), area.height.into());
        }
        builder = builder
            .decorations(false)
            .transparent(true)
            .shadow(false)
            .skip_taskbar(true)
            .focusable(false);
    }
    let win = builder.build()?;
    // GTK realizes the native surface when the window is shown.
    win.show()?;
    if overlay() {
        win.set_ignore_cursor_events(true)?;
    }
    Ok(())
}

fn settings(app: &AppHandle, args: &Value) -> tauri::Result<()> {
    if let Some(window) = app.get_webview_window(SETTINGS) {
        window.show()?;
        window.set_focus()?;
        if args["tab"].is_string() {
            crate::desktop::send(app, SETTINGS, "tab", args["tab"].clone());
        }
        return Ok(());
    }
    let mut page = String::from("pages/pet/settings.html");
    if let Some(tab) = args["tab"]
        .as_str()
        .filter(|s| s.chars().all(char::is_alphabetic))
    {
        page.push_str("?tab=");
        page.push_str(tab);
    }
    crate::desktop::local_window(app, SETTINGS, &page, "Pet settings", 860., 660.)
        .min_inner_size(620., 460.)
        .build()?;
    Ok(())
}

fn window_action(win: &WebviewWindow, action: &str, args: &Value) -> tauri::Result<Value> {
    match action {
        "pet:window:layout" => {
            let here = origin(win)?;
            let areas = if overlay() {
                win.available_monitors()?
                    .iter()
                    .map(Area::from_monitor)
                    .collect()
            } else {
                vec![here]
            };
            return Ok(json!({"areas":areas, "origin":here, "overlay":overlay()}));
        }
        "pet:window:area" => {
            if overlay() {
                for monitor in win.available_monitors()? {
                    let area = Area::from_monitor(&monitor);
                    if args["x"] == area.x && args["y"] == area.y {
                        win.set_position(monitor.work_area().position)?;
                        win.set_size(monitor.work_area().size)?;
                        return Ok(json!(area));
                    }
                }
            }
            return Ok(json!(origin(win)?));
        }
        "pet:window:cursor" => {
            let p = win.cursor_position()?;
            let at = win.outer_position()?;
            let scale = win.scale_factor()?;
            return Ok(json!({"x": (p.x-f64::from(at.x))/scale, "y": (p.y-f64::from(at.y))/scale}));
        }
        "pet:window:solid" if overlay() => win.set_ignore_cursor_events(args != true)?,
        "pet:window:focus" => {
            if overlay() {
                win.set_focusable(args == true)?;
            }
            if args == true {
                win.set_focus()?;
            }
        }
        _ => {}
    }
    Ok(Value::Null)
}

// Called on the service thread. Only drive the verified dashboard. In particular
// never run a script in a privileged window such as settings or native chat.
fn drive(app: &AppHandle, args: &Value) -> Result<Value, String> {
    let dashboard = app
        .get_webview("dashboard")
        .ok_or("Dashboard unavailable.")?;
    let port = args["port"]
        .as_u64()
        .and_then(|p| u16::try_from(p).ok())
        .ok_or("No hub.")?;
    let url = dashboard.url().map_err(|e| e.to_string())?;
    if !crate::hub::allows_navigation(&url, port) || url.path() != "/" {
        return Err("Unknown dashboard origin.".into());
    }
    if args["visible"] == true && !dashboard.window().is_visible().unwrap_or(false) {
        return Ok(Value::Null);
    }
    let script = args["script"].as_str().ok_or("No pet action.")?;
    let (tx, rx) = mpsc::channel();
    dashboard
        .eval_with_callback(script, move |result| {
            let _ = tx.send(result);
        })
        .map_err(|e| e.to_string())?;
    let result = rx
        .recv_timeout(Duration::from_secs(2))
        .map_err(|_| "Dashboard unavailable.")?;
    Ok(serde_json::from_str(&result).unwrap_or(Value::Null))
}

pub fn handle(app: &AppHandle, action: &str, args: Value) -> Result<Value, String> {
    if action == "pet:drive" {
        return drive(app, &args);
    }
    let result = match action {
        "pet:show" => show(app, &args),
        "pet:settings" => settings(app, &args),
        "pet:hide" => app
            .get_webview_window(PET)
            .map_or(Ok(()), |win| win.destroy()),
        "pet:top" => app
            .get_webview_window(PET)
            .map_or(Ok(()), |win| win.set_always_on_top(args == true)),
        _ if action.starts_with("pet:window:") => {
            let win = app
                .get_webview_window(PET)
                .ok_or("The desktop pet is closed.")?;
            return window_action(&win, action, &args).map_err(|e| e.to_string());
        }
        _ => return Err("Unsupported pet window operation.".into()),
    };
    result.map(|_| Value::Null).map_err(|e| e.to_string())
}
