//! nexora-panel: barra de escritorio de Nexora Desktop (Rust + GTK3).
//!
//! Fase 1 del reemplazo de XFCE: lanzador de aplicaciones, terminal, estado
//! del NKE (perfil adaptativo), consumo de RAM y reloj.

use gtk::gdk;
use gtk::prelude::*;
use gtk::{glib, Application, ApplicationWindow, Box as GtkBox, Button, Label, Orientation};

const APP_ID: &str = "org.nexoraos.panel";

fn main() -> glib::ExitCode {
    let app = Application::builder().application_id(APP_ID).build();
    app.connect_activate(build_ui);
    app.run()
}

fn ram_usage_mb() -> String {
    let text = std::fs::read_to_string("/proc/meminfo").unwrap_or_default();
    let mut total = 0u64;
    let mut avail = 0u64;
    for line in text.lines() {
        if line.starts_with("MemTotal:") {
            total = line.split_whitespace().nth(1).and_then(|v| v.parse().ok()).unwrap_or(0);
        }
        if line.starts_with("MemAvailable:") {
            avail = line.split_whitespace().nth(1).and_then(|v| v.parse().ok()).unwrap_or(0);
        }
    }
    if total == 0 {
        "n/d".to_string()
    } else {
        format!("{} MB / {} MB", (total - avail) / 1024, total / 1024)
    }
}

fn nke_profile() -> String {
    for path in ["/var/lib/nexora/nke/state.json", "/root/.local/state/nexora/nke/state.json"] {
        if let Ok(text) = std::fs::read_to_string(path) {
            if let Some(pos) = text.find("\"profile\":\"") {
                let rest = &text[pos + 11..];
                if let Some(end) = rest.find('"') {
                    return rest[..end].to_string();
                }
            }
        }
    }
    "-".to_string()
}

fn hour() -> String {
    chrono::Local::now().format("%H:%M").to_string()
}

fn build_ui(app: &Application) {
    let win = ApplicationWindow::builder()
        .application(app)
        .title("Nexora Panel")
        .default_width(1024)
        .default_height(30)
        .resizable(false)
        .build();
    win.set_decorated(false);
    win.set_type_hint(gdk::WindowTypeHint::Dock);

    let bar = GtkBox::new(Orientation::Horizontal, 10);

    let launch = Button::with_label("Aplicaciones");
    launch.connect_clicked(|_| {
        let _ = std::process::Command::new("nexora-desktop-launcher").spawn();
    });

    let terminal = Button::with_label("Terminal");
    terminal.connect_clicked(|_| {
        for term in ["xfce4-terminal", "xterm"] {
            if std::process::Command::new(term).spawn().is_ok() {
                break;
            }
        }
    });

    let profile_label = Label::new(Some("perfil: -"));
    let ram_label = Label::new(Some("RAM: -"));
    let clock_label = Label::new(Some("--:--"));

    let ram_c = ram_label.clone();
    let profile_c = profile_label.clone();
    glib::timeout_add_seconds_local(2, move || {
        ram_c.set_text(&format!("RAM: {}", ram_usage_mb()));
        profile_c.set_text(&format!("perfil: {}", nke_profile()));
        glib::ControlFlow::Continue
    });

    let clock_c = clock_label.clone();
    glib::timeout_add_seconds_local(1, move || {
        clock_c.set_text(&hour());
        glib::ControlFlow::Continue
    });

    bar.pack_start(&launch, false, false, 0);
    bar.pack_start(&terminal, false, false, 0);
    bar.pack_end(&clock_label, false, false, 0);
    bar.pack_end(&ram_label, false, false, 0);
    bar.pack_end(&profile_label, false, false, 0);
    win.add(&bar);
    win.show_all();
}
