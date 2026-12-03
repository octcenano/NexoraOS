//! nexora-sessiond: daemon de sesion de Nexora Desktop (Rust, std puro).
//!
//! Comparte el almacen de preferencias con nexora-session (prefs.json) y
//! expone un socket Unix con los comandos PING, STATUS, GET <k>, SET <k> <v>.

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::PathBuf;
use std::thread;

const SOCKET_NAME: &str = "nexora-sessiond.sock";

fn prefs_path() -> PathBuf {
    let base = std::env::var("HOME").unwrap_or_else(|_| "/root".to_string());
    PathBuf::from(base).join(".config/nexora/session/prefs.json")
}

/// Parser minimalista de JSON plano {"clave":"valor", ...} (std puro).
fn parse_flat_json(text: &str) -> HashMap<String, String> {
    let mut map = HashMap::new();
    let bytes: Vec<char> = text.chars().collect();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == '"' {
            let mut key = String::new();
            i += 1;
            while i < bytes.len() && bytes[i] != '"' {
                key.push(bytes[i]);
                i += 1;
            }
            i += 1; // cierre de clave
            while i < bytes.len() && bytes[i] != ':' {
                i += 1;
            }
            i += 1; // dos puntos
            while i < bytes.len() && bytes[i] != '"' {
                i += 1;
            }
            if i >= bytes.len() {
                break;
            }
            let mut value = String::new();
            i += 1;
            while i < bytes.len() && bytes[i] != '"' {
                value.push(bytes[i]);
                i += 1;
            }
            i += 1;
            map.insert(key, value);
        } else {
            i += 1;
        }
    }
    map
}

fn load_prefs() -> HashMap<String, String> {
    std::fs::read_to_string(prefs_path())
        .map(|t| parse_flat_json(&t))
        .unwrap_or_default()
}

fn save_prefs(prefs: &HashMap<String, String>) -> std::io::Result<()> {
    let path = prefs_path();
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let mut out = String::from("{\n");
    let mut keys: Vec<&String> = prefs.keys().collect();
    keys.sort();
    for (n, k) in keys.iter().enumerate() {
        out.push_str(&format!("  \"{}\": \"{}\"{}", k, prefs[*k], if n + 1 < keys.len() { "," } else { "" }));
        out.push('\n');
    }
    out.push_str("}\n");
    std::fs::write(path, out)
}

fn handle_client(stream: UnixStream) {
    let peer = match stream.try_clone() {
        Ok(s) => s,
        Err(_) => return,
    };
    let mut reader = BufReader::new(stream);
    let mut writer = peer;
    let mut line = String::new();
    if reader.read_line(&mut line).is_err() {
        return;
    }
    let line = line.trim().to_string();
    let reply = match line.split_whitespace().collect::<Vec<_>>().as_slice() {
        ["PING"] => "PONG".to_string(),
        ["STATUS"] => {
            let prefs = load_prefs();
            format!("sesion=activa preferencias={}", prefs.len())
        }
        ["GET", k] => {
            let prefs = load_prefs();
            prefs.get(*k).cloned().unwrap_or_default()
        }
        ["SET", k, v] => {
            let mut prefs = load_prefs();
            prefs.insert(k.to_string(), v.to_string());
            match save_prefs(&prefs) {
                Ok(_) => "OK".to_string(),
                Err(e) => format!("ERROR {e}"),
            }
        }
        _ => "ERROR comando desconocido".to_string(),
    };
    let _ = writeln!(writer, "{reply}");
}

fn run_daemon() -> std::io::Result<()> {
    let dir = std::env::var("XDG_RUNTIME_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("/tmp"));
    let sock = dir.join(SOCKET_NAME);
    let _ = std::fs::remove_file(&sock);
    let listener = UnixListener::bind(&sock)?;
    eprintln!("[sessiond] escuchando en {}", sock.display());
    for stream in listener.incoming() {
        match stream {
            Ok(s) => {
                thread::spawn(move || handle_client(s));
            }
            Err(e) => eprintln!("[sessiond] aceptacion fallida: {e}"),
        }
    }
    Ok(())
}

fn query(command: &str) -> std::io::Result<String> {
    let dir = std::env::var("XDG_RUNTIME_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("/tmp"));
    let mut stream = UnixStream::connect(dir.join(SOCKET_NAME))?;
    stream.write_all(format!("{command}\n").as_bytes())?;
    let mut reader = BufReader::new(stream);
    let mut reply = String::new();
    reader.read_line(&mut reply)?;
    Ok(reply.trim().to_string())
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let result = match args.as_slice() {
        [] | ["run"] => run_daemon().map(|_| String::new()),
        ["status"] => query("STATUS"),
        ["ping"] => query("PING"),
        ["get", k] => query(&format!("GET {k}")),
        ["set", k, v] => query(&format!("SET {k} {v}")),
        _ => Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "uso: nexora-sessiond {run|status|ping|get <k>|set <k> <v>}",
        )),
    };
    match result {
        Ok(text) => {
            if !text.is_empty() {
                println!("{text}");
            }
        }
        Err(e) => {
            eprintln!("[sessiond] {e}");
            std::process::exit(1);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parsea_json_plano() {
        let map = parse_flat_json(r#"{"aura_tema": "oscuro", "idioma": "es"}"#);
        assert_eq!(map.get("aura_tema").map(String::as_str), Some("oscuro"));
        assert_eq!(map.get("idioma").map(String::as_str), Some("es"));
        assert!(map.get("ausente").is_none());
    }

    #[test]
    fn ignora_json_vacio() {
        assert!(parse_flat_json("").is_empty());
        assert!(parse_flat_json("   ").is_empty());
    }
}
