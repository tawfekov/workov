use crate::{
    desktop,
    hub::{allows_navigation, Hub},
    services::{call, Response},
    tray, Options,
};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use tauri::{
    webview::{NewWindowResponse, PageLoadEvent, WebviewBuilder},
    window::WindowBuilder,
    AppHandle, LogicalPosition, LogicalSize, Manager, Rect, Webview, WebviewUrl,
};
use tauri_plugin_opener::OpenerExt;

#[derive(Default)]
pub struct Session {
    current: Mutex<Option<(Hub, bool)>>,
    switching: Mutex<()>,
    layout: Mutex<()>,
}

// Reopening Setup must not grant an attach-only session permission to run scripts.
fn startup_allowed(
    current: Option<&(Hub, bool)>,
    path: &Path,
    reconnect: bool,
    approved: bool,
) -> Result<bool, String> {
    if !reconnect && approved {
        return Ok(true);
    }
    match current {
        Some((hub, trusted)) if dunce::simplified(&hub.root) == dunce::simplified(path) => {
            Ok(*trusted)
        }
        _ => Err("Hub changed. Choose the hub again in Setup.".into()),
    }
}

pub fn switch(
    app: &AppHandle,
    path: PathBuf,
    reconnect: bool,
    approved: bool,
) -> Result<(), String> {
    let state = app.state::<Session>();
    let _guard = state
        .switching
        .try_lock()
        .map_err(|_| "A dashboard connection is already in progress.")?;
    let old = state.current.lock().unwrap().clone();
    let trusted = startup_allowed(old.as_ref(), &path, reconnect, approved)?;
    let hub = Hub::connect(&path, trusted)?;
    activate(app, hub, trusted, reconnect)
}

pub fn activate(app: &AppHandle, hub: Hub, trusted: bool, reconnect: bool) -> Result<(), String> {
    let state = app.state::<Session>();
    let options = app.state::<Options>();
    let same = state
        .current
        .lock()
        .unwrap()
        .as_ref()
        .is_some_and(|(active, _)| *active == hub);
    let flags = call(
        app,
        "host:bind",
        json!({"hub":dunce::simplified(&hub.root),"port":hub.port}),
    )?;
    tray::flags(app, &flags);
    *state.current.lock().unwrap() = Some((hub.clone(), trusted));
    if flags["pet"] == true {
        let _ = call(app, "pet:state", Value::Null);
    }
    if same && app.get_webview("dashboard").is_some() {
        if !reconnect {
            desktop::show(app);
        }
        if reconnect {
            if let Some(view) = app.get_webview("dashboard") {
                let _ = view.reload();
            }
        }
    } else {
        if let Some(old) = app.get_window("dashboard") {
            old.destroy().map_err(|e| e.to_string())?;
        }
        build(
            app,
            hub.port,
            options.smoke,
            options.hidden
                && !reconnect
                && app.tray_by_id("workov").is_some()
                && app.get_window("setup").is_none(),
        )
        .map_err(|e| e.to_string())?;
    }
    if !reconnect {
        if let Some(w) = app.get_window("launcher") {
            let _ = w.hide();
        }
        // A hidden setup page would keep probing provider CLIs in the background.
        if let Some(w) = app.get_window("setup") {
            let _ = w.destroy();
        }
    }
    Ok(())
}

fn build(app: &AppHandle, port: u16, smoke: bool, hidden: bool) -> tauri::Result<()> {
    let url = tauri::Url::parse(&format!("http://127.0.0.1:{port}/")).unwrap();
    // Only the dashboard RPC, never a global plugin or local-page command.
    let cap = json!({"identifier":format!("dashboard-{port}"),"webviews":["dashboard"],"local":false,
       "remote":{"urls":[format!("{url}*")]},"permissions":["allow-shell"]});
    app.add_capability(cap.to_string().as_str())?;
    let app_handle = app.clone();
    let mut webview = WebviewBuilder::new("dashboard", WebviewUrl::External(url))
        // Let HTML handle board drags and file drops, including on WebView2.
        .disable_drag_drop_handler()
        .incognito(true)
        .auto_resize()
        .initialization_script(include_str!("dashboard.js"))
        .on_navigation(move |url| allows_navigation(url, port))
        .on_new_window(move |url, _| {
            if url.scheme() == "https" || (allows_navigation(&url, port) && url.query().is_none()) {
                let _ = app_handle.opener().open_url(url.as_str(), None::<&str>);
            }
            NewWindowResponse::Deny
        });
    if smoke {
        webview = webview
            .on_page_load(move |view, payload| {
                if matches!(payload.event(), PageLoadEvent::Finished)
                    && allows_navigation(payload.url(), port)
                    && view.eval(include_str!("smoke.js")).is_err()
                {
                    view.app_handle().exit(1);
                }
            })
            .on_document_title_changed(|view, title| match title.as_str() {
                "WORKOV_SMOKE_OK" => crate::smoke::windows(view.app_handle().clone()),
                "WORKOV_SMOKE_FAILED" => {
                    eprintln!("Dashboard or tour check failed.");
                    view.app_handle().exit(1);
                }
                _ => {}
            });
    }
    let window = WindowBuilder::new(app, "dashboard")
        .title("Workov Preview")
        .inner_size(1200., 780.)
        .min_inner_size(720., 500.)
        .center()
        .visible(false)
        .build()?;
    window.add_child(webview, LogicalPosition::new(0., 0.), window.inner_size()?)?;
    if !hidden {
        window.show()?;
        window.set_focus()?;
    }
    Ok(())
}
fn layout(view: &Webview, args: Value) -> tauri::Result<()> {
    let app = view.app_handle();
    let state = app.state::<Session>();
    let _guard = state.layout.lock().unwrap();
    let workspace = args["workspace"] == true;
    let label = if workspace {
        "chat-workspace"
    } else {
        "chat-embedded"
    };
    for other in ["chat-embedded", "chat-workspace"] {
        if other != label || args.is_null() {
            if let Some(other) = app.get_webview(other) {
                other.hide()?;
            }
        }
    }
    if args.is_null() {
        return Ok(());
    }
    let win = view.window();
    let size = win.inner_size()?.to_logical::<f64>(win.scale_factor()?);
    let bounded = |k: &str, max: f64| args[k].as_f64().unwrap_or_default().clamp(0., max);
    let pos = LogicalPosition::new(bounded("x", size.width), bounded("y", size.height));
    let sz = LogicalSize::new(
        bounded("width", size.width - pos.x),
        bounded("height", size.height - pos.y),
    );
    if sz.width < 70. || sz.height < 70. {
        return Ok(());
    }
    if let Some(chat) = app.get_webview(label) {
        chat.set_bounds(Rect {
            position: pos.into(),
            size: sz.into(),
        })?;
        chat.show()?;
    } else {
        let mode = if workspace {
            "embedded=1"
        } else {
            "host=desktop"
        };
        let builder = WebviewBuilder::new(
            label,
            WebviewUrl::App(format!("pages/chat.html?{mode}").into()),
        )
        .disable_drag_drop_handler()
        .on_navigation(|u| desktop::local(u) && u.path() == "/pages/chat.html")
        .on_new_window(|_, _| NewWindowResponse::Deny);
        win.add_child(builder, pos, sz)?;
    }
    Ok(())
}

fn mapping(method: &str) -> Option<&'static str> {
    match method {
        "chatTheme" => Some("chat:theme"),
        "chatFolder" => Some("chat:workspaceFolder"),
        "chatActive" => Some("chat:chatActive"),
        "chatAttach" => Some("chat:attach"),
        "chatPickFolder" => Some("chat:pickFolder"),
        "chatForgetRecent" => Some("chat:forgetRecent"),
        _ => None,
    }
}

#[tauri::command]
pub async fn shell(webview: Webview, method: String, args: Value) -> Response {
    let app = webview.app_handle().clone();
    let port = app
        .state::<Session>()
        .current
        .lock()
        .unwrap()
        .as_ref()
        .map(|(h, _)| h.port)
        .ok_or("No dashboard.")?;
    if webview.label() != "dashboard"
        || !webview
            .url()
            .is_ok_and(|u| allows_navigation(&u, port) && u.path() == "/")
    {
        return Err("Not the active dashboard.".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        match method.as_str() {
            "layout" => layout(&webview, args).map_err(|e| e.to_string())?,
            "openProcesses" => desktop::open(&app, "processes")?,
            "setup" | "chat" | "about" => desktop::open(&app, &method)?,
            "petSettings" => return call(&app, "pet:settings", Value::Null),
            "addProject" => return call(&app, "setup:addProject", Value::Null),
            "quitAll" => return call(&app, "quit:all", Value::Null),
            k => {
                return call(
                    &app,
                    mapping(k).ok_or("Unsupported dashboard request.")?,
                    args,
                )
            }
        }
        Ok(Value::Null)
    })
    .await
    .map_err(|_| "Dashboard request interrupted.")?
}

#[cfg(test)]
mod tests {
    use super::{startup_allowed, Hub};
    #[test]
    fn setup_and_reconnect_preserve_attach_only_mode() {
        let path = std::env::temp_dir();
        let other = path.join("other");
        let mut current = (
            Hub {
                root: path.clone(),
                port: 3080,
            },
            false,
        );
        for reconnect in [true, false] {
            assert!(!startup_allowed(Some(&current), &path, reconnect, false).unwrap());
            assert!(startup_allowed(Some(&current), &other, reconnect, false).is_err());
        }
        assert!(startup_allowed(Some(&current), &other, true, true).is_err());
        assert!(startup_allowed(None, &other, false, true).unwrap());
        current.1 = true;
        assert!(startup_allowed(Some(&current), &path, true, false).unwrap());
    }

    #[test]
    fn dashboard_cannot_send_prompts_or_control_the_host() {
        for method in [
            "chat:say",
            "chat:answer",
            "pet:drive",
            "proc:stop",
            "setup:launch",
            "chat:remoteChat",
            "host:bind",
        ] {
            assert!(super::mapping(method).is_none());
        }
    }
}
