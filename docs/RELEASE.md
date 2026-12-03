# Release — NexoraOS

Cómo se saca una versión. Regla del proyecto: nadie publica sin revisión; el
release se crea como borrador y la publicación es manual.

## Estado de versionado

- Fuente única de versión: `nexora/__init__.py` (`__version__`, hoy `0.9.0-beta`).
  `pyproject.toml` la lee dinámicamente y los tests la verifican contra
  `defaults.json`.
- Debe coincidir en: `nexora/__init__.py`, `config/defaults.json`,
  `nexora/config/defaults.json` y `packaging/arch/PKGBUILD` (`pkgver`, sin
  sufijo beta).
- El tag dispara `.github/workflows/release.yml`: construye wheel + ISO y crea
  un **release borrador** en GitHub con ambos artefactos y su sha256.

## Sacar una beta (ejemplo: 0.9.0)

1. CI verde en `main` en los cinco workflows: CI (tests 3.10/3.12, lint,
   package, iso-build), CI NexoraOS Tools, Nexora Desktop (Rust), Seguridad y
   ISO NexoraOS.
2. Verificar coherencia de versión (lista anterior) y que `CHANGELOG.md`
   tenga la sección de la versión.
3. Crear y subir el tag:
   ```bash
   git tag v0.9.0 && git push origin v0.9.0
   ```
4. Esperar a que termine el workflow Release; se crea el borrador
   `NexoraOS v0.9.0` con el wheel y la ISO.
5. Revisar el borrador, verificar el sha256 de la ISO y publicar.

## Checklist para v1.0.0

La v1 exige verificación real, no solo código nuevo:

- [ ] Arranque de la ISO verificado en QEMU (UEFI y BIOS) y en hardware real.
- [ ] `nexora-installer` ejecutado de principio a fin en máquina real: A/B en
      btrfs, GRUB con respaldo, primer arranque del sistema instalado.
- [ ] NKE, watchdog y unidades systemd validados en un host real con permisos.
- [ ] Nexora Desktop (GTK3) ejecutado en una sesión gráfica real.
- [ ] Motor IA probado contra Ollama real en loopback.
- [ ] Arranque en frío: objetivo de consumo en reposo < 500 MB medido y
      publicado con la metodología (no se publican cifras sin medición).
- [ ] Programa eBPF concreto en producción o degradación declarada documentada.

Mientras quede algún punto sin marcar, la versión honesta es beta (0.9.x).
