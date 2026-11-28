# Nexora Desktop (Rust)

Escritorio propio de NexoraOS escrito en Rust. Sustituye progresivamente a
XFCE (estrategia strangler): XFCE sigue disponible mientras madura Nexora
Desktop, pero el objetivo del proyecto es reemplazarlo por completo.

## Fases

| Fase | Alcance | Estado |
|---|---|---|
| 1 | nexora-sessiond (daemon de sesion, std puro) y nexora-panel (barra GTK3 con lanzador, terminal, perfil NKE, RAM y reloj) | implementada |
| 2 | Gestor de ventanas ligero integrado, area de notificacion, applets | pendiente |
| 3 | Gestor de archivos, configurador grafico completo, retirada de XFCE | pendiente |

## Uso

    cargo build --release
    ./target/release/nexora-sessiond run      # daemon de sesion
    ./target/release/nexora-sessiond status   # consulta por socket Unix
    ./target/release/nexora-panel             # barra de escritorio

nexora-sessiond expone /run/user/$UID/nexora-sessiond.sock con comandos
PING, STATUS, GET <clave> y SET <clave> <valor>, y comparte el mismo almacen
de preferencias que nexora-session (prefs.json), de modo que Aura y la
personalizacion son comunes al escritorio Rust y a las herramientas bash.
