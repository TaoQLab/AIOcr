"""No real clipboard writes, captures, AI requests, hotkey registration or action imports."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import time
import subprocess
import zipfile
import psutil
from package import ROOT, OUT, TARGETS, action


def check(name, title, folder, art, base):
    package = OUT / (name + "-Quicker-x64.zip")
    with zipfile.ZipFile(package) as z:
        z.extractall(base)
    group = base / package.stem
    engine = group / "engine"
    local = base / "Local"
    local.mkdir()
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "COMSPEC", "USERNAME", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP",
        "PROGRAMFILES", "PROGRAMW6432", "PROGRAMDATA", "PROGRAMFILES(X86)", "USERPROFILE", "PUBLIC",
        "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "USERDOMAIN"}}
    env.update(LOCALAPPDATA=str(local), APPDATA=str(base / "Roaming"), ASKAI_IDLE_TIMEOUT_SEC="180",
               PATH=os.environ["WINDIR"]+r"\System32;"+os.environ["WINDIR"])
    (base / "Roaming").mkdir()
    cfg = group / "Action.json"
    assert json.loads(cfg.read_bytes()) == action(name)
    assert (engine / "app/quicker.mode").exists()
    assert (engine / "app/start.py").read_bytes() == (ROOT / "standalone/start.py").read_bytes()
    for path in ("profiles.dpapi", "history.db", "instance.key", "performance.jsonl"):
        assert not list(group.rglob(path))
    print("Verifying", name, flush=True)
    cli = [str(group / "CopyAction.exe"), "--check"]
    subprocess.run(cli, env=env, cwd=group, timeout=30, check=True)
    template = json.loads(cfg.read_bytes())
    program = json.loads(template["Data"])
    for entry, branch in zip(template["ContextMenuData"].splitlines(), program["Steps"], strict=True):
        key = entry.split("|")[-1]
        run = branch["IfSteps"][-1]
        assert run["StepRunnerKey"] == "sys:run" and run["InputParams"]["path"]["Value"] == "@ENGINE@"
        assert run["InputParams"]["arg"]["Value"] == "--" + key
        assert 'case "--' + key + '":' in (ROOT / folder / "Tray.cs").read_text("utf-8")
    print("Native Quicker serialization and routes passed", flush=True)
    app = engine / (name + ".exe")
    profile = local / ("TaoQTools-" + name + "-Quicker")
    tray = subprocess.Popen([str(app), "--background"], cwd=engine, env=env)
    try:
        end = time.monotonic() + 120
        log = profile / "performance.jsonl"
        while not log.exists() or "resident_ready" not in log.read_text():
            if tray.poll() is not None or time.monotonic() >= end:
                raise RuntimeError("Quicker companion did not become ready")
            time.sleep(.3)
        assert (profile/"profiles.dpapi").is_file()
        assert not (local / name).exists() and not (local / "Quicker").exists()
        subprocess.run([str(app), "--background"], cwd=engine, env=env, check=True, timeout=20)
        subprocess.run([str(app), "--exit"], cwd=engine, env=env, check=True, timeout=55)
        assert tray.wait(35) == 0
        print(name, "packaged backend, isolated profile, warm re-entry and exit passed", flush=True)
    finally:
        for proc in psutil.process_iter(["exe"]):
            try:
                path = proc.info["exe"]
                if path and Path(path).is_relative_to(engine):
                    proc.terminate()
                    proc.wait(10)
            except psutil.NoSuchProcess:
                pass


if __name__ == "__main__":
    for target in TARGETS:
        with TemporaryDirectory(dir=OUT, prefix="Quicker test 中文 ", ignore_cleanup_errors=True) as tmp:
            check(*target, Path(tmp))
