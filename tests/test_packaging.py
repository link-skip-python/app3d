"""The Windows installer (packaging/installer/installer.py) and the frozen-build launch commands."""

import os
import sys
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "packaging", "installer"))

installer = pytest.importorskip("installer")


def _setup_exe(tmp_path):
    """A fake setup EXE: some bytes (the installer program) with the payload zip appended."""
    payload = tmp_path / "payload.zip"
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("version.txt", "2.0.0")
        z.writestr("Easy3D.exe", b"MZ" + b"\0" * 2000)
        z.writestr("_internal/easy3d/guides/getting_started.md", "# hi")
        z.writestr("../escape.txt", "must not land outside")
    exe = tmp_path / "Easy3D-Setup.exe"
    exe.write_bytes(b"MZ" + os.urandom(5000) + payload.read_bytes())
    return exe


def test_installs_from_a_zip_appended_to_the_exe(tmp_path, monkeypatch):
    exe = _setup_exe(tmp_path)
    monkeypatch.setattr(sys, "argv", ["setup", "--payload", str(exe)])
    registered = []
    monkeypatch.setattr(installer, "_register", lambda *a: registered.append(a))
    monkeypatch.setattr(installer, "_shortcut", lambda *a: pytest.fail("no shortcuts were asked for"))
    target = tmp_path / "Programs" / "Easy3D"
    target.mkdir(parents=True)
    (target / "old_file.dll").write_text("from an older version")
    job = installer.Installer(str(target), desktop=False, start_menu=False)
    steps = []
    job.progress.connect(lambda f, t: steps.append(f))
    job._install()
    assert (target / "Easy3D.exe").read_bytes().startswith(b"MZ")
    assert (target / "_internal" / "easy3d" / "guides" / "getting_started.md").read_text() == "# hi"
    assert not (target / "old_file.dll").exists()                 # an upgrade replaces the program files
    assert not (tmp_path / "Programs" / "escape.txt").exists()   # zip paths cannot escape the folder
    assert steps[-1] == 1.0 and steps == sorted(steps)
    assert registered and registered[0][2] == "2.0.0"


def test_damaged_setup_is_reported(tmp_path, monkeypatch):
    bad = tmp_path / "bad.exe"
    bad.write_bytes(b"MZ" + b"\0" * 100)
    monkeypatch.setattr(sys, "argv", ["setup", "--payload", str(bad)])
    job = installer.Installer(str(tmp_path / "t"), False, False)
    errors = []
    job.finished.connect(errors.append)
    job._run()
    assert errors and errors[0]


def test_launch_commands_from_source_and_installed(monkeypatch, tmp_path):
    from easy3d import runtime
    assert runtime.app_command()[-2:] == ["-m", "easy3d"]
    assert runtime.bridge_command()[-1].endswith("bridge.py")
    monkeypatch.setattr(runtime, "FROZEN", True)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Easy3D.exe"))
    assert runtime.app_command() == [str(tmp_path / "Easy3D.exe")]
    assert runtime.bridge_command() == [str(tmp_path / "easy3d-mcp.exe")]
    assert runtime.module_command("easy3d.presets.thumbnails") == [
        str(tmp_path / "easy3d-mcp.exe"), "--run-module", "easy3d.presets.thumbnails"]
