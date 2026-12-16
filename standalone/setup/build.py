"""Build a user-only .NET Framework setup executable using the Windows inbox compiler."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
OUTPUT = HERE.parents[1] / "dist" / "AI截图OCR-独立版安装程序.exe"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
BLOCKED = {"instance.key", "profiles.dpapi", "history.db", "history.db-shm", "history.db-wal",
           "window_settings.json", "window-placement.json", "ocr_settings.json", "performance.jsonl",
           "ocr-window-placement.json", "tray-hotkeys.off", "aiwindow.exe",
           "uninstall.exe", ".aiocr-installed", ".aiwindow-installed", ".env", "startup.log"}


def build(payload: Path, out: Path, version: str, icon: Path | None = None, *, fixture=None):
    if payload.is_symlink() or payload.is_junction() or out.is_symlink():
        raise ValueError("The installer inputs or output cannot be redirected.")
    payload, out = payload.resolve(), out.resolve()
    if out.is_relative_to(payload) or not (payload / "AIOcr.exe").is_file():
        raise ValueError("An independent payload with AIOcr.exe and a separate output are required.")
    if not re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", version):
        raise ValueError("Use a numeric major.minor.patch version.")
    if fixture and (not fixture.resolve().is_relative_to(HERE) or not out.is_relative_to(fixture.resolve())):
        raise ValueError("Test builds must be contained in the setup test directory.")
    if not fixture:
        for name in ("runtime/pythonw.exe", "app/start.py", "app/host/AskAiHost.exe",
                     "app/ai_ocr.py", "app/webui/ocr.html", "app/webui/ocr.js",
                     "app/webui/vendor/katex/katex.min.js",
                     "app/host/WebView2Loader.dll", "app/host/Microsoft.Web.WebView2.Wpf.dll",
                     "app/host/Microsoft.Web.WebView2.Core.dll"):
            if not (payload / name).is_file():
                raise ValueError("Missing standalone file: " + name)
    files = []
    for path in sorted(payload.rglob("*")):
        rel = path.relative_to(payload)
        if (path.is_junction() or path.is_symlink() or path.name.lower() in BLOCKED
                or path.suffix.lower() in {".dpapi", ".key", ".log", ".pyc", ".jsonl", ".db", ".sqlite"}
                or set(part.lower() for part in rel.parts) & {
                    "generated", "profile-backups", "history-files", "webview-profile", "inbox",
                    "ocr-sessions", "ocr-cache", "__pycache__", ".git"}):
            raise ValueError("Unexpected private, generated, or linked entry in payload: " + str(rel))
        if path.is_file():
            files.append((path, rel.as_posix()))
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="build-", dir=HERE) as tmp:
        root = Path(tmp)
        metadata = root / "Version.cs"
        metadata.write_text(
            'using System.Reflection;\n[assembly: AssemblyTitle("AI截图OCR")]\n'
            f'[assembly: AssemblyVersion("{version}.0")]\n[assembly: AssemblyFileVersion("{version}.0")]\n'
            '[assembly: AssemblyProduct("AI截图OCR")]\n'
            'static class Package { public const string Version = "' + version + '";'
            + ('public const string TestPath = ' + json.dumps(str(fixture.resolve()), ensure_ascii=False) + ';'
               if fixture else '') + '}\n', encoding="utf-8",
        )
        flags = [str(CSC), "/nologo", "/codepage:65001", "/target:winexe", "/platform:x64", "/optimize+",
                 "/win32manifest:" + str(HERE / "setup.manifest"),
                 "/reference:System.Windows.Forms.dll", "/reference:System.IO.Compression.dll",
                 "/reference:Microsoft.CSharp.dll"]
        if icon:
            flags.append("/win32icon:" + str(icon.resolve()))
        if fixture:
            flags.append("/define:TEST_INSTALL")

        def compile_to(target, *more):
            subprocess.run([*flags, *more, "/out:" + str(target), str(metadata), str(HERE / "Setup.cs")],
                           cwd=HERE, check=True)

        remove = root / "Uninstall.exe"
        compile_to(remove, "/define:UNINSTALL")
        files.append((remove, "Uninstall.exe"))
        archive = root / "payload.zip"
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=8) as pack:
            records = ["AIOcr-v1"]
            for path, name in files:
                data = path.read_bytes()
                pack.writestr(name, data)
                records.append(sha256(data).hexdigest() + "\t" + name)
            pack.writestr(".aiocr-installed", ("\n".join(records) + "\n").encode("utf-8"))
        target = root / "Setup.exe"
        compile_to(target, "/resource:" + str(archive) + ",AIOcrPayload")
        target.replace(out)
    print(f"{out.name}: {len(files)} files, {out.stat().st_size:,} bytes, SHA-256 {sha256(out.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload", type=Path, default=HERE.parent / "payload")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--icon", type=Path, default=HERE.parent / "testbin" / "scan.ico")
    parser.add_argument("--version", default="1.0.0")
    opts = parser.parse_args()
    build(opts.payload, opts.output, opts.version, opts.icon)
