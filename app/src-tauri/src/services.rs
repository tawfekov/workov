//! Private request/reply transport. The renderer never gets a shell or a socket.
use crate::{desktop, tray};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{
    atomic::{AtomicU64, Ordering},
    mpsc, Mutex,
};
use std::time::Duration;
use tauri::{AppHandle, Manager};

pub type Response = Result<Value, String>;
const OFFLINE: &str = "The desktop helper stopped. Check Node.js and restart Workov.";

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
        // Never resolve host code relative to a user-selected project or hub.
        let root = Path::new(env!("CARGO_MANIFEST_DIR"));
        let mut cmd = Command::new("node");
        cmd.current_dir(root)
            .arg(root.join("node/host.cjs"))
            .env("NODE_PATH", root.join("node_modules"))
            .env_remove("NODE_OPTIONS")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
        }
        let mut process = cmd
            .spawn()
            .map_err(|_| "Install Node.js and run npm ci in app/src-tauri.")?;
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
