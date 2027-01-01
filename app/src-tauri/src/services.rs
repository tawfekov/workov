//! Private request/reply transport. The renderer never gets a shell or a socket.
use crate::{desktop, tray};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{
    atomic::{AtomicU64, Ordering},
    mpsc, Mutex,
};
use std::time::Duration;
use tauri::{AppHandle, Manager};

pub type Response = Result<Value, String>;
const OFFLINE: &str = "The desktop helper stopped. Check Node.js and restart Workov.";

// Never load helper code from the active project, hub or working directory.
// Only development builds use the checkout. Release builds travel with the kit.
fn service_root(_app: &AppHandle) -> Result<PathBuf, String> {
    #[cfg(debug_assertions)]
    let kit = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(2)
        .expect("app/src-tauri must be inside the kit")
        .to_owned();
    #[cfg(not(debug_assertions))]
    let kit = _app
        .path()
        .resource_dir()
        .map_err(|e| e.to_string())?
        .join("runtime");
    let app_dir = kit.join("app");
    if !app_dir.join("src-tauri/node/host.cjs").is_file()
        || !app_dir.join("node_modules/zod/package.json").is_file()
        || !kit.join("install.sh").is_file()
    {
        return Err(if cfg!(debug_assertions) {
            "Missing desktop services. Run npm ci in app."
        } else {
            "The Workov runtime is missing or incomplete. Reinstall Workov."
        }
        .into());
    }
    Ok(app_dir)
}

// Tauri canonicalizes its resource folder, which on Windows gives a \\?\C:\ path.
// Node cannot load a script from such a path and exits at once.
fn helper(root: &Path) -> Command {
    let root = dunce::simplified(root);
    let mut cmd = Command::new("node");
    cmd.current_dir(root)
        .arg(root.join("src-tauri/node/host.cjs"))
        .env_remove("NODE_PATH")
        .env_remove("NODE_OPTIONS");
    cmd
}

#[derive(Default)]
pub struct Services {
    child: Mutex<Option<Child>>,
    pipe: Mutex<Option<ChildStdin>>,
    pending: Mutex<HashMap<u64, mpsc::Sender<Response>>>,
    serial: AtomicU64,
}

impl Services {
    pub fn start(&self, app: &AppHandle) -> Result<(), String> {
        let mut child = self.child.lock().unwrap();
        if child.is_some() {
            return Ok(());
        }
        let root = service_root(app)?;
        let mut cmd = helper(&root);
        cmd.stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
        }
        let mut process = cmd.spawn().map_err(|_| {
            "Workov could not start Node.js. Install Node.js 22.12 or newer on PATH."
        })?;
        let stdout = process.stdout.take().unwrap();
        *self.pipe.lock().unwrap() = process.stdin.take();
        *child = Some(process);
        let app = app.clone();
        std::thread::spawn(move || {
            let service = app.state::<Services>();
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                if let Ok(msg) = serde_json::from_str::<Value>(&line) {
                    service.receive(&app, msg);
                }
            }
            service.pipe.lock().unwrap().take();
            service.pending.lock().unwrap().clear();
            let child = service.child.lock().unwrap().take();
            if let Some(mut child) = child {
                let _ = child.wait();
            }
        });
        Ok(())
    }

    fn send(&self, msg: Value) -> Result<(), String> {
        let mut input = self.pipe.lock().unwrap();
        writeln!(input.as_mut().ok_or(OFFLINE)?, "{msg}").map_err(|_| OFFLINE.into())
    }

    fn receive(&self, app: &AppHandle, mut msg: Value) {
        if let Some(id) = msg["id"].as_u64() {
            if let Some(complete) = self.pending.lock().unwrap().remove(&id) {
                let result = match msg["error"].as_str() {
                    Some(text) => Err(text.to_owned()),
                    None => Ok(msg["value"].take()),
                };
                let _ = complete.send(result);
            }
        } else if let Some(reply) = msg["request"].as_u64() {
            // A native dialog can stay open while chat and the pet stream events.
            let app = app.clone();
            tauri::async_runtime::spawn_blocking(move || {
                let args = msg["args"].take();
                let result = desktop::native(&app, msg["action"].as_str().unwrap_or(""), args);
                let _ = app.state::<Services>().send(match result {
                    Ok(value) => json!({ "reply":reply, "value":value }),
                    Err(error) => json!({ "reply":reply, "error":error }),
                });
            });
        } else if let Some(flags) = msg.get("flags") {
            tray::flags(app, flags);
        } else {
            let payload = msg["payload"].take();
            if let (Some(target), Some(event)) = (msg["target"].as_str(), msg["event"].as_str()) {
                desktop::send(app, target, event, payload);
            }
        }
    }
    pub fn call(&self, method: &str, args: Value) -> Response {
        let id = self.serial.fetch_add(1, Ordering::Relaxed) + 1;
        let (tx, rx) = mpsc::channel();
        self.pending.lock().unwrap().insert(id, tx);
        let result = self
            .send(json!({"id":id,"method":method,"args":args}))
            .and_then(|_| {
                let timeout = if method == "host:init" { 10 } else { 600 };
                rx.recv_timeout(Duration::from_secs(timeout))
                    .unwrap_or_else(|_| Err(OFFLINE.into()))
            });
        self.pending.lock().unwrap().remove(&id);
        result
    }

    pub fn stop(&self) {
        self.pipe.lock().unwrap().take();
        self.pending.lock().unwrap().clear();
        // Let the helper stop its own chat, speech and phone services on EOF.
        let child = self.child.lock().unwrap().take();
        if let Some(mut child) = child {
            for _ in 0..40 {
                if matches!(child.try_wait(), Ok(Some(_))) {
                    return;
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

pub fn call(app: &AppHandle, method: &str, args: Value) -> Response {
    app.state::<Services>().call(method, args)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn helper_starts_from_a_canonical_folder() {
        let dir = std::env::temp_dir().join(format!("workov-helper-{}", std::process::id()));
        let scripts = dir.join("src-tauri/node");
        fs::create_dir_all(&scripts).unwrap();
        fs::write(scripts.join("host.cjs"), "console.log('ready')").unwrap();
        let output = helper(&dir.canonicalize().unwrap()).output().unwrap();
        fs::remove_dir_all(&dir).unwrap();
        assert!(output.status.success());
        assert_eq!(String::from_utf8_lossy(&output.stdout).trim(), "ready");
    }
}
