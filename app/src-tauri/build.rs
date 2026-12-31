use std::{fs, path::Path};

fn main() {
    // The Tauri CLI stages the complete runtime before packaging. A plain
    // cargo run reads source files directly and needs no staging step.
    fs::create_dir_all("runtime").unwrap();
    // Reuse the production renderers. Only the preload transport differs.
    let pages = Path::new("ui/pages");
    fs::create_dir_all(pages.join("pet")).unwrap();
    for file in [
        "start.html",
        "start-page.js",
        "processes.html",
        "processes-page.js",
        "about.html",
        "about-page.js",
        "chat.html",
        "chat.css",
        "chat-boot.js",
        "chat-md.js",
        "chat.js",
        "chat-activity.js",
        "pet/pet.html",
        "pet/settings.html",
        "pet/tokens.css",
        "pet/pet.css",
        "pet/config.js",
        "pet/physics.js",
        "pet/cast.js",
        "pet/rig.js",
        "pet/whip.js",
        "pet/page.js",
        "pet/mic.js",
        "pet/settings.js",
    ] {
        let source = format!("../{file}");
        println!("cargo:rerun-if-changed={source}");
        let mut content = fs::read_to_string(source).unwrap();
        if file.ends_with(".html") {
            let (prefix, preload) = match file {
                "chat.html" => ("..", "chat"),
                name if name.starts_with("pet/") => ("../..", "pet"),
                _ => ("..", "setup"),
            };
            // The Tauri CSP replaces the stricter Electron meta that blocks IPC.
            let start = content
                .find("<meta http-equiv=\"Content-Security-Policy\"")
                .unwrap();
            let end = start + content[start..].find('>').unwrap() + 1;
            content.replace_range(start..end, &format!(
                r#"<script src="{prefix}/ipc.js"></script><script src="{prefix}/{preload}-preload.js"></script>"#
            ));
        }
        let out = pages.join(file);
        if fs::read_to_string(&out).ok().as_ref() != Some(&content) {
            fs::write(out, content).unwrap();
        }
    }
    let manifest = tauri_build::AppManifest::new().commands(&["connect", "desktop", "shell"]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest)).unwrap()
}
