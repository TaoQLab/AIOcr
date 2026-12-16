"""Check the actual release resource, then smoke-test the shipped tray with hotkeys disabled."""
import io
import json
from hashlib import sha256
import os
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile
import psutil

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "dist"
package = OUT / "AI截图OCR-独立版安装程序.exe"
raw = package.read_bytes()
end = raw.rindex(b"PK\x05\x06") + 22
files = ZipFile(io.BytesIO(raw[:end]))
records = dict(line.split("\t")[::-1] for line in files.read(".aiocr-installed").decode().splitlines()[1:])
assert set(records) | {".aiocr-installed"} == set(files.namelist())
for name, digest in records.items():
    data = files.read(name)
    assert sha256(data).hexdigest() == digest
    assert not name.startswith((".", "/")) and ".." not in Path(name).parts and "\\" not in name
    if name != "Uninstall.exe":
        assert data == (HERE / "payload" / name).read_bytes()
    if name.startswith("app/") and name.endswith((".py", ".js", ".html")):
        assert b"C:\\Users\\" not in data and b"fixture-only-key" not in data
print("Release manifest verified", len(records), "files", sha256(raw).hexdigest(), flush=True)

with TemporaryDirectory(prefix="tray-smoke-", dir=HERE / "testbin", ignore_cleanup_errors=True) as test:
    root = Path(test)
    home = root / "Local/AIOcr"
    home.mkdir(parents=True)
    (home / "tray-hotkeys.off").write_bytes(b"")
    program = root / "Program"
    files.extractall(program)
    env = os.environ.copy()
    env.update(LOCALAPPDATA=str(home.parent), ASKAI_IDLE_TIMEOUT_SEC="180",
               PATH=os.environ["WINDIR"] + r"\System32;" + os.environ["WINDIR"])
    for key in list(env):
        if key.upper().startswith(("PYTHON", "QUICKER", "WEBVIEW2", "OPENAI", "GEMINI", "DEEPSEEK")):
            env.pop(key)
    tray = sp.Popen([program / "AIOcr.exe", "--background"], cwd=program, env=env)
    def running():
        return [item for item in psutil.process_iter(["exe"]) if item.info["exe"]
                and Path(item.info["exe"]).is_relative_to(program)]
    try:
        deadline = time.monotonic() + 145
        while not (home / "performance.jsonl").exists() or "resident_ready" not in (home / "performance.jsonl").read_text():
            assert tray.poll() is None and time.monotonic() < deadline
            time.sleep(.3)
        assert "resident_ready" in (home / "performance.jsonl").read_text()
        names = sorted(item.name().lower() for item in running())
        print("Production background started", names, flush=True)
        assert names == ["aiocr.exe", "askaihost.exe", "pythonw.exe"]
        sp.run([program / "AIOcr.exe", "--background"], cwd=program, env=env, timeout=25, check=True)
        time.sleep(.8)
        assert tray.poll() is None
        assert sum(1 for proc in running() if proc.name().lower() == "aiocr.exe") == 1
        result = sp.run([program / "AIOcr.exe", "--exit"], cwd=program, env=env, timeout=30)
        if result.returncode == 2:
            time.sleep(3)
            result = sp.run([program / "AIOcr.exe", "--exit"], cwd=program, env=env, timeout=30)
        assert result.returncode == 0 and tray.wait(20) == 0
        assert not running()
        assert not (home / "history.db").exists()
        print("Production single tray and graceful exit passed.", flush=True)
    finally:
        for proc in running():
            try:
                proc.terminate()
                proc.wait(15)
            except psutil.NoSuchProcess:
                pass
        time.sleep(2)
