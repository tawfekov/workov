//! End-to-end assertions in the live platform WebViews. Extended checks are
//! opt-in because they modify the disposable profile's pet settings.
use crate::services::call;
use serde_json::{json, Value};
use std::sync::{mpsc, Once};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager};

fn wait(app: &AppHandle, label: &str, test: &str) -> Result<(), String> {
    let start = Instant::now();
    loop {
        if let Some(view) = app.get_webview(label) {
            let (tx, rx) = mpsc::channel();
            let js = format!("(()=>{{try{{return Boolean({test})}}catch{{return false}}}})()");
            let _ = view.eval_with_callback(js, move |v| {
                let _ = tx.send(v);
            });
            if rx
                .recv_timeout(Duration::from_secs(2))
                .is_ok_and(|s| s == "true")
            {
                println!("PASS {label}");
                return Ok(());
            }
        }
        if start.elapsed() > Duration::from_secs(8) {
            return Err(format!("Desktop WebView failed its check: {label}"));
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

fn exercise(app: &AppHandle) -> Result<(), String> {
    let dashboard = app.get_webview("dashboard").ok_or("Missing dashboard.")?;
    dashboard
        .eval(
            r#"
      (async()=>{
        try {
          await window.__TAURI__.core.invoke('desktop',{method:'about:version',args:null});
          return;
        } catch { /* local-only command must be denied */ }
        document.querySelector('#system-btn').click();
        for (const action of ['about', 'chat', 'setup']) {
          document.querySelector('[data-desktop-action="' + action + '"]').click();
        }
        document.querySelector('#sys-processes-btn').click();
        document.querySelector('#system-close').click();
        document.querySelector('#tab-chat-btn').click();
        window.__checkedShell=true;
      })()"#,
        )
        .map_err(|e| e.to_string())?;
    wait(
        app,
        "dashboard",
        "window.__checkedShell && window.fleetShell",
    )?;
    wait(
        app,
        "about",
        "document.querySelector('#ver').textContent.startsWith('version ')",
    )?;
    let chat="window.fleetChat && document.querySelector('#box') && document.querySelector('#go').onclick";
    wait(app, "chat-embedded", chat)?;
    dashboard
        .eval("document.querySelector('[data-tab=workspace]').click()")
        .map_err(|e| e.to_string())?;
    wait(app, "chat-workspace", chat)?;
    dashboard
        .eval("document.querySelector('[data-tab=kanban]').click()")
        .map_err(|e| e.to_string())?;
    for (label,check) in [
        ("chat",chat),
        ("setup","window.fleetSetup && !document.getElementById('foot').hidden && document.body.innerText.includes('Git')"),
        ("processes","window.fleetProcesses && document.querySelector('#list .empty,#list .row')"),
    ]{
        wait(app,label,check)?;
    }
    // Exercise the return from Setup all the way through Node and back to
    // the native dashboard, including cleanup of the periodic checks.
    app.get_webview("setup")
        .ok_or("Missing setup window.")?
        .eval("document.getElementById('go').click()")
        .map_err(|e| e.to_string())?;
    for _ in 0..50 {
        if app.get_webview("setup").is_none() {
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    if app.get_webview("setup").is_some() {
        return Err("Setup did not return to the dashboard.".into());
    }
    call(app, "pet:settings", Value::Null)?;
    wait(
        app,
        "pet-settings",
        "document.querySelector('#tabs [data-n=Character]')",
    )?;
    call(app, "pet:change", json!({"enabled":true,"listen":false}))?;
    wait(app,"pet","document.querySelector('#petSvg').children.length > 0 && document.querySelector('#pet').style.transform.startsWith('translate(')")?;
    call(app, "pet:typed", json!("jump"))?;
    call(app, "pet:change", json!({"enabled":false}))?;
    Ok(())
}

pub fn windows(app: AppHandle) {
    static START: Once = Once::new();
    START.call_once(|| {
        std::thread::spawn(move || {
            if std::env::var_os("WORKOV_TAURI_FULL_SMOKE").is_some()
                && std::env::var_os("WORKOV_TAURI_FIXTURE").is_some()
            {
                if let Err(message) = exercise(&app) {
                    eprintln!("{message}");
                    app.exit(1);
                    return;
                }
            }
            println!("WORKOV_SMOKE_OK");
            app.exit(0);
        });
    });
}
