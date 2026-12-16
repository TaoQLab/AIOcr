"""Run an isolated setup/upgrade/uninstall test. The fixture never writes to the registry."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import psutil

from build import HERE, CSC, build
from verify_package import verify


def until(fn, timeout=35):
    end = monotonic() + timeout
    while monotonic() < end:
        if fn():
            return
        sleep(.08)
    raise AssertionError("Timed out waiting for the fixture")


with TemporaryDirectory(prefix="隔离 test-", dir=HERE) as tmp:
    root = Path(tmp)
    source = root / "Fixture.cs"
    source.write_text('''
using System;
using System.IO;
using System.Threading;
static class Fixture {
  static int Main(string[] args) {
    string root = AppDomain.CurrentDomain.BaseDirectory;
    string stop = Path.Combine(root, "stopped");
    string run = Path.Combine(root, "running");
    if (args.Length > 0 && args[0] == "--exit") {
      if (File.Exists(Path.Combine(root, "busy"))) return 2;
      File.WriteAllText(stop, "exit");
      return 0;
    }
    File.WriteAllText(run, "start");
    for (int i=0; i<6000 && !File.Exists(stop); i++) Thread.Sleep(25);
    File.Delete(run);
    return 0;
  }
}
''', encoding="utf-8")
    payload = root / "fixture-payload"
    payload.mkdir()
    (payload / "app").mkdir()
    subprocess.run([str(CSC), "/nologo", "/target:winexe", "/platform:x64",
                    "/out:" + str(payload / "AIOcr.exe"), str(source)], check=True)
    app = root / "Local/Programs/AIOcr"
    private = root / "Local/AIOcr"
    private.mkdir(parents=True)
    profile = private / "profiles.dpapi"
    profile.write_bytes(b"user-specific encrypted data")
    unrelated = {}
    for name in ("Local/Programs/AIWindow/AIWindow.exe", "Local/AIWindow/profiles.dpapi",
                 "Local/Quicker/AskAIWindow/profiles.dpapi", "Local/Quicker/data/quicker.db",
                 "Desktop/AI小窗.lnk", "Menu/AI小窗.lnk", "Local/AIOcr/ocr_settings.json"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
        unrelated[path] = path.read_bytes()
    registration = root / "installed.txt"
    startup = root / "startup.txt"
    missing = root / "missing-runtime"
    fault = root / "error.txt"
    shortcut = root / "Menu/AI截图OCR.lnk"
    desktop = root / "Desktop/AI截图OCR.lnk"
    a, b = root / "v1.exe", root / "v2.exe"
    (payload / "app/legacy.txt").write_bytes(b"old")
    (payload / "app/current.txt").write_bytes(b"one")
    for entry in ("profiles.dpapi", "app/instance.key", "window_settings.json",
                  "ocr_settings.json", "ocr-window-placement.json", "ocr-sessions", "AIWindow.exe"):
        sample = payload / entry
        sample.write_bytes(b"excluded")
        try:
            build(payload, a, "1.0.0", fixture=root)
        except ValueError as error:
            assert "Unexpected private" in str(error)
        else:
            raise AssertionError("Unsafe input accepted: " + entry)
        sample.unlink()
    build(payload, a, "1.0.0", fixture=root)
    verify(a, payload)
    (payload / "app/legacy.txt").unlink()
    (payload / "app/current.txt").write_bytes(b"two")
    (payload / "app/added.txt").write_bytes(b"new")
    build(payload, b, "1.1.0", fixture=root)
    verify(b, payload)

    def invoke(exe, expected=0):
        fault.unlink(missing_ok=True)
        code = subprocess.run([str(exe), "--quiet"], cwd=root, timeout=45,
                              creationflags=subprocess.CREATE_NO_WINDOW).returncode
        assert code == expected, (code, fault.read_text(encoding="utf-8") if fault.exists() else "")

    missing.touch()
    invoke(a, 3)
    missing.unlink()
    assert not app.exists() and not registration.exists()
    app.mkdir(parents=True)
    foreign = app / "keep.txt"
    foreign.write_bytes(b"unrelated directory")
    invoke(a, 1)
    assert foreign.read_bytes() == b"unrelated directory" and not registration.exists()
    foreign.unlink()
    invoke(a)
    assert registration.read_text() == "1.0.0" and shortcut.is_file() and desktop.is_file()
    extra = app / "app/untouched.txt"
    extra.write_bytes(b"unmanaged")
    local = app / "app/current.txt"
    local.write_bytes(b"local change")
    invoke(b, 1)
    assert local.read_bytes() == b"local change" and registration.read_text() == "1.0.0"
    local.write_bytes(b"one")
    (app / "busy").touch()
    with subprocess.Popen([str(app / "AIOcr.exe")], cwd=root,
                          creationflags=subprocess.CREATE_NO_WINDOW) as fake:
        try:
            until(lambda: (app / "running").exists())
            invoke(b, 1)
            assert fake.poll() is None and local.read_bytes() == b"one"
            (app / "busy").unlink()
            invoke(b)
            assert fake.wait(timeout=5) == 0 and (app / "stopped").read_text() == "exit"
        finally:
            if fake.poll() is None:
                (app / "stopped").touch()
                fake.wait(timeout=10)
    (app / "stopped").unlink()
    assert local.read_bytes() == b"two" and not (app / "app/legacy.txt").exists()
    assert registration.read_text() == "1.1.0" and extra.read_bytes() == b"unmanaged"

    def remove():
        invoke(app / "Uninstall.exe")
        until(lambda: fault.exists() or (not registration.exists() and not desktop.exists() and not shortcut.exists()))
        assert not fault.exists(), fault.read_text(encoding="utf-8")
        until(lambda: not any(p.info["name"] and p.info["name"].startswith("AIOcr-remove-")
                              and (root / "Temp" / p.info["name"]).exists() for p in psutil.process_iter(("name",))))
        assert not (app / "AIOcr.exe").exists() and not (app / "Uninstall.exe").exists()
        assert profile.read_bytes() == b"user-specific encrypted data"

    startup.write_text("another tool", encoding="utf-8")
    remove()
    assert extra.read_bytes() == b"unmanaged" and startup.read_text() == "another tool"
    extra.unlink()
    (app / "app").rmdir()
    app.rmdir()
    invoke(b)
    startup.write_text('"' + str(app / "AIOcr.exe") + '" --background', encoding="utf-8")
    remove()
    assert not app.exists() and not startup.exists()
    assert all(path.read_bytes() == value for path, value in unrelated.items())
    print("Missing-runtime guard, install, modified-file guard, busy app, graceful upgrade, "
          "shortcuts, startup ownership, uninstall, private payload exclusions and co-existence passed.")
