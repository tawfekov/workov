//! Locate an installed hub. The launcher never accepts a path or a token from the WebView.
use serde::Deserialize;
use serde_json::Value;
use std::env;
use std::fs;
use std::io::{ErrorKind, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const CONFIG: &str = "specs/worker-fleet.config.json";
const STARTER: &str = ".claude/scripts/start-dashboard.sh";
const WRONG_SERVER: &str = "The port is occupied, but the service did not identify itself as this Workov hub. Check the dashboard port or choose another hub.";
const TIMEOUT: Duration = Duration::from_secs(3);

fn settings(file: &Path) -> Result<Value, String> {
    let invalid = || format!("Check the JSON settings in {}.", file.display());
    let text =
        fs::read_to_string(file).map_err(|_| format!("Could not read {}.", file.display()))?;
    let value: Value =
        serde_json::from_str(text.trim_start_matches('\u{feff}')).map_err(|_| invalid())?;
    if !value.is_object() {
        return Err(invalid());
    }
    Ok(value)
}

fn discover_in(
    home: &Path,
    hub_dir: Option<PathBuf>,
    data: Option<PathBuf>,
) -> Result<PathBuf, String> {
    if let Some(path) = hub_dir {
        return Ok(path);
    }
    if let Some(path) = data {
        return Ok(path.join("hub"));
    }
    let base = home.join(".workov");
    let location = base.join("location.json");
    if location.exists() {
        let cfg = settings(&location)?;
        if let Some(path) = cfg["hub"].as_str().filter(|s| !s.is_empty()) {
            return Ok(PathBuf::from(path));
        }
        if let Some(path) = cfg["root"].as_str().filter(|s| !s.is_empty()) {
            return Ok(PathBuf::from(path).join("hub"));
        }
    }
    let registered = base.join("hub.json");
    if registered.exists() {
        return settings(&registered)?["root"]
            .as_str()
            .filter(|s| !s.is_empty())
            .map(PathBuf::from)
            .ok_or_else(|| "Check the hub root in ~/.workov/hub.json.".into());
    }
    Ok(home.join("Workov/hub"))
}

// Python reports the resolved path with normal Windows drive letters. Compare
// lexically so an untrusted reply cannot trigger a filesystem or UNC lookup.
fn same_root(root: &Path, other: &Path) -> bool {
    other.is_absolute() && dunce::simplified(root) == dunce::simplified(other)
}

// --port can override the config without changing it. The live server writes
// its effective port to this registry. Only use it to look for an existing hub.
fn registered_port(home: &Path, root: &Path) -> Option<u16> {
    let registry = settings(&home.join(".workov/hub.json")).ok()?;
    if !same_root(root, Path::new(registry["root"].as_str()?)) {
        return None;
    }
    u16::try_from(registry["port"].as_u64()?)
        .ok()
        .filter(|p| *p != 0)
}

fn configured_port(root: &Path) -> Result<u16, String> {
    let path = root.join(CONFIG);
    let config = settings(&path)?;
    let Some(dashboard) = config.get("dashboard") else {
        return Ok(3080);
    };
    let invalid = || {
        format!(
            "Set dashboard.port to a port from 1 to 65535 in {}.",
            path.display()
        )
    };
    let Some(port) = dashboard.as_object().ok_or_else(invalid)?.get("port") else {
        return Ok(3080);
    };
    port.as_u64()
        .and_then(|n| u16::try_from(n).ok())
        .or_else(|| port.as_str()?.parse().ok())
        .filter(|p| *p != 0)
        .ok_or_else(invalid)
}

#[derive(Deserialize)]
struct Identity {
    app: String,
    root: PathBuf,
    pid: u32,
    port: u16,
}

#[derive(Clone, PartialEq)]
pub struct Hub {
    pub root: PathBuf,
    pub port: u16,
}

impl Hub {
    pub fn path(explicit: Option<&Path>) -> Result<PathBuf, String> {
        let configured = |key| {
            env::var_os(key)
                .filter(|s| !s.is_empty())
                .map(PathBuf::from)
        };
        let path = match explicit {
            Some(path) => path.to_owned(),
            None => discover_in(
                &env::home_dir().ok_or("Cannot find your home directory.")?,
                configured("WV_HUB_DIR"),
                configured("WORKOV_HOME"),
            )?,
        };
        Ok(path)
    }

    fn locate(path: &Path) -> Result<Self, String> {
        if !path.is_absolute() || !path.join(CONFIG).is_file() {
            return Err(format!("No installed Workov hub found at {}. Install a hub first or pass its absolute path with --hub.", path.display()));
        }
        let root = path
            .canonicalize()
            .map_err(|_| "Cannot open the hub directory.")?;
        let port = configured_port(&root)?;
        Ok(Self { root, port })
    }

    fn accepts(&self, response: &str) -> bool {
        let Some((headers, body)) = response.split_once("\r\n\r\n") else {
            return false;
        };
        let mut status = headers
            .lines()
            .next()
            .unwrap_or("")
            .split_ascii_whitespace();
        if !matches!(status.next(), Some("HTTP/1.0" | "HTTP/1.1")) || status.next() != Some("200") {
            return false;
        }
        let Ok(peer) = serde_json::from_str::<Identity>(body) else {
            return false;
        };
        peer.app == "worker-fleet"
            && peer.port == self.port
            && peer.pid > 0
            && same_root(&self.root, &peer.root)
    }

    // Only a refused connection counts as offline. Never start a second server
    // because an occupied port timed out, redirected, or served a different hub.
    fn running(&self) -> Result<bool, String> {
        let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, self.port));
        let mut connection = match TcpStream::connect_timeout(&addr, TIMEOUT) {
            Ok(stream) => stream,
            Err(error) if error.kind() == ErrorKind::ConnectionRefused => return Ok(false),
            Err(_) => {
                return Err("Cannot contact the dashboard on the local network interface.".into())
            }
        };
        let request =
            format!("GET /api/identity HTTP/1.0\r\nHost: {addr}\r\nConnection: close\r\n\r\n");
        connection
            .set_write_timeout(Some(TIMEOUT))
            .and_then(|_| connection.write_all(request.as_bytes()))
            .map_err(|_| WRONG_SERVER)?;
        let deadline = Instant::now() + TIMEOUT;
        let mut reply = Vec::new();
        let mut chunk = [0; 2048];
        while reply.len() < 32 * 1024 {
            connection
                .set_read_timeout(Some(deadline.saturating_duration_since(Instant::now())))
                .map_err(|_| WRONG_SERVER)?;
            let n = connection.read(&mut chunk).map_err(|_| WRONG_SERVER)?;
            if n == 0 {
                return if self.accepts(std::str::from_utf8(&reply).map_err(|_| WRONG_SERVER)?) {
                    Ok(true)
                } else {
                    Err(WRONG_SERVER.into())
                };
            }
            reply.extend_from_slice(&chunk[..n]);
        }
        Err(WRONG_SERVER.into())
    }

    fn start(&self) -> Result<(), String> {
        if !self.root.join(STARTER).is_file() {
            return Err("The dashboard startup script is missing. Reinstall this hub.".into());
        }
        #[cfg(windows)]
        let bash = ["ProgramFiles", "ProgramFiles(x86)"]
            .iter()
            .filter_map(env::var_os)
            .map(|p| PathBuf::from(p).join("Git/bin/bash.exe"))
            .find(|p| p.is_file())
            .ok_or("Install Git for Windows with Git Bash.")?;
        #[cfg(not(windows))]
        let bash = "bash";
        // The script's output may contain a private sign-in link.
        let status = Command::new(bash)
            .current_dir(&self.root)
            .args([
                STARTER,
                "--tunnel",
                "local",
                "--port",
                &self.port.to_string(),
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map_err(|_| "Cannot run Bash in the hub directory.")?;
        if status.code() == Some(75) {
            return Err("Start the dashboard from a terminal outside Codex, then retry.".into());
        }
        if !status.success() || !self.running()? {
            return Err(
                "Startup failed. Check job/dashboard-server.log in your hub and retry.".into(),
            );
        }
        Ok(())
    }

    pub fn connect(path: &Path, trusted: bool) -> Result<Self, String> {
        let hub = Self::locate(path)?;
        let registered = env::home_dir().and_then(|home| registered_port(&home, &hub.root));
        if let Some(port) = registered.filter(|&port| port != hub.port) {
            let existing = Self {
                root: hub.root.clone(),
                port,
            };
            match existing.running() {
                Ok(true) => return Ok(existing),
                Ok(false) => {}
                // A stale record should not block an already healthy hub.
                // Never start a new one after an ambiguous response.
                Err(_) if hub.running()? => return Ok(hub),
                Err(error) => return Err(error),
            }
        }
        if !hub.running()? {
            // Discovery is read-only. Only a trusted folder supplied by the
            // owner on the command line can authorize executing its scripts.
            if !trusted {
                return Err(format!("Start the dashboard in {} or relaunch with --hub and the path to this trusted installation.", hub.root.display()));
            }
            hub.start()?;
        }
        Ok(hub)
    }
}

pub fn allows_navigation(url: &tauri::Url, port: u16) -> bool {
    url.scheme() == "http"
        && url.host_str() == Some("127.0.0.1")
        && url.port_or_known_default() == Some(port)
        && url.username().is_empty()
        && url.password().is_none()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn hub_precedence_and_legacy_port_strings() {
        let home = env::temp_dir().join(format!("workov-discovery-{}", std::process::id()));
        let config = home.join(".workov");
        fs::create_dir(&home).unwrap();
        fs::create_dir(&config).unwrap();
        let discover = |hub, data| discover_in(&home, hub, data).unwrap();
        assert_eq!(discover(None, None), home.join("Workov/hub"));
        fs::write(
            config.join("location.json"),
            json!({"root": home.join("storage")}).to_string(),
        )
        .unwrap();
        assert_eq!(discover(None, None), home.join("storage/hub"));
        fs::write(
            config.join("hub.json"),
            json!({"root": home.join("registered"), "port": 4096}).to_string(),
        )
        .unwrap();
        assert_eq!(discover(None, None), home.join("storage/hub"));
        assert_eq!(registered_port(&home, &home.join("storage/hub")), None);
        fs::remove_file(config.join("location.json")).unwrap();
        assert_eq!(discover(None, None), home.join("registered"));
        assert_eq!(registered_port(&home, &home.join("registered")), Some(4096));
        assert_eq!(discover(None, Some(home.clone())), home.join("hub"));
        assert_eq!(
            discover(Some(home.join("one")), Some(home.clone())),
            home.join("one")
        );

        fs::create_dir_all(home.join("specs")).unwrap();
        let file = home.join("specs/worker-fleet.config.json");
        fs::write(&file, "\u{feff}{\"dashboard\":{\"port\":\"3821\"}}").unwrap();
        assert_eq!(configured_port(&home).unwrap(), 3821);
        fs::write(&file, "{}").unwrap();
        assert_eq!(configured_port(&home).unwrap(), 3080);
        for bad in [
            "{",
            "[]",
            "{\"dashboard\":[]}",
            "{\"dashboard\":{\"port\":0}}",
            "{\"dashboard\":{\"port\":65536}}",
            "{\"dashboard\":{\"port\":\"0x50\"}}",
        ] {
            fs::write(&file, bad).unwrap();
            assert!(configured_port(&home).is_err());
        }
        fs::remove_dir_all(&home).unwrap();
    }

    #[test]
    fn require_correct_identity_even_on_loopback() {
        let root = env::temp_dir().canonicalize().unwrap();
        let hub = Hub {
            root: root.clone(),
            port: 3900,
        };
        let good = json!({"app":"worker-fleet","port":3900,"pid":1,"root":root});
        let response = |status, body: &Value| {
            format!("HTTP/1.0 {status} test\r\nContent-Type: application/json\r\n\r\n{body}")
        };
        assert!(hub.accepts(&response(200, &good)));
        assert!(!hub.accepts(&response(302, &good)));
        assert!(!hub.accepts(&format!("other 200 OK\r\n\r\n{good}")));
        assert!(!hub.accepts("HTTP/1.0 200 OK\r\n\r\n{}"));
        for (key, wrong) in [
            ("port", json!(3901)),
            ("app", json!("other")),
            ("pid", json!(0)),
            ("root", json!(root.join("missing"))),
        ] {
            let mut identity = good.clone();
            identity[key] = wrong;
            assert!(!hub.accepts(&response(200, &identity)));
        }
    }

    #[test]
    fn navigation_is_bound_to_the_verified_origin() {
        let valid = |url| allows_navigation(&tauri::Url::parse(url).unwrap(), 3900);
        assert!(valid("http://127.0.0.1:3900/"));
        assert!(valid("http://127.0.0.1:3900/?tab=projects"));
        for other in [
            "http://localhost:3900/",
            "http://127.0.0.1:3901/",
            "https://127.0.0.1:3900/",
            "http://127.0.0.1:3900@evil.example/",
            "http://name@127.0.0.1:3900/",
            "file:///tmp/x",
        ] {
            assert!(!valid(other));
        }
    }
}
