import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]


class DistroLayoutTests(unittest.TestCase):
    def test_iso_profile_uses_image_paths_and_nested_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copied = root / "repo"
            shutil.copytree(
                REPO,
                copied,
                ignore=shutil.ignore_patterns(
                    ".git", "__pycache__", "*.pyc", "target", "out", "work", "nexoraos"
                ),
            )
            releng = root / "releng"
            (releng / "airootfs").mkdir(parents=True)
            (releng / "profiledef.sh").write_text(
                'iso_name="archiso"\n'
                'iso_publisher="test"\n'
                'iso_version="1"\n'
                'iso_label="TEST"\n'
                'install_dir="arch"\n',
                encoding="utf-8",
            )
            fake_bin = root / "bin"
            fake_bin.mkdir()
            (fake_bin / "python3").write_text(
                """#!/usr/bin/env bash
set -e
if [[ ${1:-} == - ]]; then
  echo '0.9.0-beta'
  exit 0
fi
if [[ ${1:-} == -m && ${2:-} == build ]]; then
  out=
  while [[ $# -gt 0 ]]; do
    if [[ $1 == --outdir ]]; then out=$2; shift 2; else shift; fi
  done
  mkdir -p "$out"
  printf fake > "$out/nexora_os-0.9.0-beta-py3-none-any.whl"
  exit 0
fi
if [[ ${1:-} == -m && ${2:-} == installer ]]; then exit 0; fi
exit 1
""",
                encoding="utf-8",
            )
            (fake_bin / "cargo").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
            (fake_bin / "python3").chmod(0o755)
            (fake_bin / "cargo").chmod(0o755)
            desktop_bin = copied / "system/desktop-rs/bin"
            desktop_bin.mkdir()
            for name in ("nexora-sessiond", "nexora-panel"):
                binary = desktop_bin / name
                binary.write_text(name, encoding="utf-8")
                binary.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            env["NEXORA_RELENG_DIR"] = str(releng)
            subprocess.run(
                ["bash", "system/archiso/build.sh", "assemble"],
                cwd=copied,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            profile = copied / "system/archiso/nexoraos/airootfs"
            expected_links = {
                "nexora-core": "/usr/lib/nexora/tools/core/nexora-core",
                "nexora-guardian-core": "/usr/lib/nexora/tools/security/core/nexora-guardian-core",
                "nexora-antivirus": "/usr/lib/nexora/tools/sentinel/antivirus/nexora-antivirus",
            }
            for name, target in expected_links.items():
                link = profile / "usr/local/bin" / name
                self.assertTrue(link.is_symlink(), name)
                self.assertEqual(os.readlink(link), target)
            for name in ("nexora-sessiond", "nexora-panel"):
                self.assertTrue((profile / "usr/local/bin" / name).is_file(), name)
            for link in (profile / "usr/local/bin").iterdir():
                if link.is_symlink():
                    self.assertFalse(os.readlink(link).startswith(str(root)), str(link))

    def test_make_install_contains_nested_tools_and_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                ["make", "-C", "system", "install", f"DESTDIR={tmp}"],
                cwd=REPO,
                check=True,
                capture_output=True,
                text=True,
            )
            root = Path(tmp)
            expected_links = {
                "nexora-guardian-core": "/usr/lib/nexora/security/core/nexora-guardian-core",
                "nexora-nke": "/usr/lib/nexora/nke/nexora-nke",
                "nexora-watchdog": "/usr/lib/nexora/watchdogs/nexora-watchdog",
            }
            for name, target in expected_links.items():
                self.assertEqual(os.readlink(root / "usr/bin" / name), target)
            for name in (
                "nexora-core.service",
                "nexora-guardian-core.service",
                "nexora-nke.service",
                "nexora-watchdog.timer",
                "nexora-doctor.timer",
            ):
                self.assertTrue((root / "usr/lib/systemd/system" / name).is_file(), name)

    def test_installer_snapshots_from_btrfs_top_level(self):
        installer = (REPO / "system/archiso/airootfs/usr/local/bin/nexora-installer").read_text(
            encoding="utf-8"
        )
        self.assertIn('mount -o subvolid=5 "$PART_ROOT" /mnt-ab', installer)
        self.assertIn(
            "btrfs subvolume snapshot /mnt-ab/@root-a /mnt-ab/@root-b", installer
        )
        self.assertNotIn("btrfs subvolume snapshot /mnt/@root-a", installer)
        self.assertIn("<<'CHROOT'", installer)
        self.assertIn("<<'GRUBCHROOT'", installer)


if __name__ == "__main__":
    unittest.main()
