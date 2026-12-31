use crate::{
    dashboard, pet,
    services::{call, Response},
    tray,
};
use serde_json::{json, Value};
use tauri::{
    webview::NewWindowResponse, AppHandle, Manager, Webview, WebviewUrl, WebviewWindowBuilder, Wry,
};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;

pub fn local(url: &tauri::Url) -> bool {
    matches!(
        (url.scheme(), url.host_str()),
        ("tauri", Some("localhost")) | ("http" | "https", Some("tauri.localhost"))
    ) && url.port().is_none()
}

pub fn local_window<'a>(
    app: &'a AppHandle,
    label: &str,
    page: &str,
    title: &str,
    width: f64,
    height: f64,
) -> WebviewWindowBuilder<'a, Wry, AppHandle> {
    let path = format!("/{}", page.split('?').next().unwrap());
    let handle = app.clone();
    WebviewWindowBuilder::new(app, label, WebviewUrl::App(page.into()))
        .disable_drag_drop_handler()
        .title(title)
        .inner_size(width, height)
        .center()
        .on_navigation(move |url| local(url) && url.path() == path)
        .on_new_window(move |url, _| {
            if url.scheme() == "https" {
                let _ = handle.opener().open_url(url.as_str(), None::<&str>);
            }
            NewWindowResponse::Deny
        })
}

pub fn focus(app: &AppHandle, label: &str) -> bool {
    if let Some(window) = app.get_window(label) {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
        return true;
    }
    false
}

pub fn open(app: &AppHandle, label: &str) -> Result<(), String> {
    let (page, title, w, h) = match label {
        "setup" => (
            "pages/start.html?force=1&name=Workov",
            "Setup & checks",
            840.,
            780.,
        ),
        "about" => ("pages/about.html?name=Workov", "About Workov", 400., 540.),
        "chat" => ("pages/chat.html?name=Workov", "Workov Chat", 1000., 760.),
        "processes" => (
            "pages/processes.html?name=Workov",
            "Background processes",
            800.,
            640.,
        ),
        _ => return Err("Unknown desktop window.".into()),
    };
    if !focus(app, label) {
        local_window(app, label, page, title, w, h)
            .min_inner_size(380., 400.)
            .build()
            .map_err(|e| e.to_string())?;
    }
    Ok(())
}

pub fn pet_event(app: &AppHandle, method: &'static str) {
    let app = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let _ = call(&app, method, Value::Null);
    });
}

pub fn show(app: &AppHandle) {
    if focus(app, "dashboard") {
        pet_event(app, "pet:mainShown");
    } else if !focus(app, "setup") && !focus(app, "chat") {
        focus(app, "launcher");
    }
}

pub fn send(app: &AppHandle, label: &str, event: &str, payload: Value) {
    let labels: &[&str] = match label {
        "chat" => &["chat", "chat-embedded", "chat-workspace"],
        "pet" | "pet-settings" | "setup" | "processes" => &[label],
        _ => return,
    };
    let js = format!("window.workov?.dispatch({}, {payload})", json!(event));
    for label in labels {
        if let Some(view) = app.get_webview(label) {
            let _ = view.eval(&js);
        }
    }
}

fn permitted(label: &str, method: &str) -> bool {
    match label {
        "launcher" => method == "setup:openWindow",
        "setup" => method.starts_with("setup:"),
        "processes" => matches!(method, "proc:list" | "proc:stop"),
        "about" => method == "about:version",
        "chat" | "chat-embedded" | "chat-workspace" => {
            method.starts_with("chat:") && method != "chat:remoteChat"
        }
        "pet" | "pet-settings" => method.starts_with("pet:") && method != "pet:drive",
        _ => false,
    }
}

#[tauri::command]
pub async fn desktop(webview: Webview, method: String, args: Value) -> Response {
    if !permitted(webview.label(), &method) || !webview.url().is_ok_and(|url| local(&url)) {
        return Err("Not available to this window.".into());
    }
    let app = webview.app_handle().clone();
    tauri::async_runtime::spawn_blocking(move || {
        if method == "setup:openWindow" {
            open(&app, "setup")?;
            return Ok(Value::Null);
        }
        if method.starts_with("pet:window:") {
            return pet::handle(&app, &method, args);
        }
        call(&app, &method, args)
    })
    .await
    .map_err(|_| "Desktop request interrupted.")?
}
pub fn notify(app: &AppHandle, title: &str, body: &str) {
    if title.starts_with("Claude")
        && ["chat", "dashboard"].iter().any(|label| {
            app.get_window(label)
                .is_some_and(|w| w.is_focused().unwrap_or(false))
        })
    {
        return;
    }
    let _ = app.notification().builder().title(title).body(body).show();
}

// Only the private helper can ask for a dialog, external launch or hub switch.
pub fn native(app: &AppHandle, action: &str, args: Value) -> Response {
    let title = args["title"].as_str().unwrap_or("Workov");
    let body = args["body"].as_str().unwrap_or("");
    match action {
        "folder" | "files" => {
            let mut picker = app.dialog().file().set_title(title);
            if let Some(dir) = args["defaultPath"].as_str() {
                picker = picker.set_directory(dir);
            }
            if action == "folder" {
                return Ok(json!(picker
                    .blocking_pick_folder()
                    .and_then(|p| p.into_path().ok())));
            }
            return Ok(json!(picker
                .blocking_pick_files()
                .unwrap_or_default()
                .into_iter()
                .filter_map(|p| p.into_path().ok())
                .collect::<Vec<_>>()));
        }
        "notify" => notify(app, title, body),
        "status" => tray::status(app, args.as_str().unwrap_or("Workov")),
        "alert" => {
            app.dialog().message(body).title(title).blocking_show();
        }
        "confirm" => {
            return Ok(json!(app
                .dialog()
                .message(body)
                .title(title)
                .buttons(MessageDialogButtons::OkCancel)
                .blocking_show()))
        }
        "open" => {
            let url =
                tauri::Url::parse(args["url"].as_str().unwrap_or("")).map_err(|_| "Invalid URL")?;
            if url.scheme() != "https" || url.host_str().is_none() {
                return Err("Expected HTTPS.".into());
            }
            app.opener()
                .open_url(url.as_str(), None::<&str>)
                .map_err(|e| e.to_string())?;
        }
        "reveal" => app
            .opener()
            .reveal_item_in_dir(args["path"].as_str().ok_or("Expected a file path.")?)
            .map_err(|e| e.to_string())?,
        "dashboard" if app.get_window("dashboard").is_none() => open(app, "setup")?,
        "dashboard" => show(app),
        "chat" => open(app, "chat")?,
        "launch" | "reconnect" => {
            let root = args["hub"].as_str().ok_or("Missing hub path.")?;
            return Ok(
                match dashboard::switch(
                    app,
                    root.into(),
                    action == "reconnect",
                    args["approved"] == true,
                ) {
                    Ok(()) => json!({"ok":true}),
                    Err(error) => json!({"ok":false,"error":error}),
                },
            );
        }
        "exit" => app.exit(0),
        k if k.starts_with("pet:") => return pet::handle(app, k, args),
        _ => return Err("Unknown native request.".into()),
    }
    Ok(Value::Null)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn privileged_calls_are_isolated() {
        assert!(permitted("chat-embedded", "chat:say"));
        assert!(permitted("processes", "proc:stop"));
        assert!(permitted("setup", "setup:addProject"));
        for (label, method) in [
            ("dashboard", "chat:say"),
            ("chat", "chat:remoteChat"),
            ("pet", "pet:drive"),
            ("about", "setup:addProject"),
            ("setup", "quit:all"),
            ("launcher", "proc:list"),
            ("pet-settings", "chat:answer"),
        ] {
            assert!(!permitted(label, method));
        }
    }
}
