"""Package reviewed files from the verified installer. No release or network calls."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED
import argparse
import json
import os
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "quicker"))
from actions import action

OUT = ROOT / "dist"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
TARGETS = [("AIOcr", "AI截图OCR", "standalone", "scan")]


def digest(data):
    return sha256(data).hexdigest()


def checked_files(raw, app, name):
    end = raw.rindex(b"PK\x05\x06") + 22
    with ZipFile(BytesIO(raw[:end])) as files:
        inventory = "." + name.lower() + "-installed"
        manifest = files.read(inventory)
        records = dict(line.split("\t")[::-1] for line in manifest.decode().splitlines()[1:])
        if len(records) + 1 != len(files.namelist()) or set(records) | {inventory} != set(files.namelist()):
            raise ValueError("Installer contents do not match the manifest")
        data = {}
        for path, expected in records.items():
            content = files.read(path)
            if (digest(content) != expected or path.startswith(("/", ".")) or "\\" in path
                    or ":" in path or ".." in Path(path).parts):
                raise ValueError(path)
            if path == "Uninstall.exe":
                continue
            if content != (app / "payload" / path).read_bytes():
                raise ValueError("Stale build " + path)
            if path == "使用说明.txt":
                continue
            if not (path.startswith(("app/", "runtime/", "licenses/")) or path == name + ".exe"):
                raise ValueError(path)
            data[path] = content
        return data, manifest


def manual(doc, exe, inventory):
    text = (doc / "INSTALL.md").read_text("utf-8-sig")
    header = json.loads(text.split("```json", 1)[1].split("```", 1)[0])
    text = text.replace(header["installer"]["sha256"], digest(exe))
    text = text.replace(str(header["installer"]["bytes"]), str(len(exe)))
    if "inventory_sha256" in header:
        text = text.replace(header["inventory_sha256"], digest(inventory))
        text = text.replace('"inventory_entries": ' + str(header["inventory_entries"]),
                            '"inventory_entries": ' + str(len(inventory.splitlines())-1))
    return text.encode("utf-8")


def archive(label, items):
    out = OUT / (label + ".zip")
    with ZipFile(out, "w", ZIP_DEFLATED, compresslevel=7) as pack:
        for path, data in sorted(items.items()):
            pack.writestr(label + "/" + path, data)
    with ZipFile(out) as pack:
        if pack.testzip() is not None or len(pack.namelist()) != len(items):
            raise ValueError("Damaged archive")
    print(out.name, len(items), "files")
    return out


def bundle(name, title, folder, art, update=False):
    app, doc = ROOT / folder, ROOT / "docs" / name
    installer = OUT / (title + "-独立版安装程序.exe")
    exe = installer.read_bytes()
    engine, inventory = checked_files(exe, app, name)
    readme = manual(doc, exe, inventory)
    if update:
        (doc / "INSTALL.md").write_bytes(readme)
    notices = {n: (ROOT / n).read_bytes() for n in ("LICENSE", "THIRD_PARTY_NOTICES.md")}
    guides = {p.name: p.read_bytes() for p in doc.glob("*指南.*") if p.suffix in {".html", ".pdf"}}
    if len(guides) != 2:
        raise ValueError("Missing manuals")
    setup = archive(name + "-Setup-x64", {installer.name: exe, "README.md": readme, **guides, **notices})
    template = json.dumps(action(name), ensure_ascii=False, indent=2).encode("utf-8")
    with TemporaryDirectory(dir=OUT) as t:
        tmp = Path(t)
        (tmp / "Action.json").write_bytes(template)
        subprocess.run([str(CSC), "/nologo", "/target:winexe", "/optimize+", "/platform:x64",
                        "/codepage:65001", "/reference:System.Windows.Forms.dll", "/reference:System.Web.Extensions.dll", "/reference:Microsoft.CSharp.dll",
                        "/win32icon:" + str(app / "testbin" / (art + ".ico")),
                        "/resource:Action.json,Action.json", "/out:CopyAction.exe",
                        str(ROOT / "quicker" / "CopyAction.cs")], cwd=tmp, check=True)
        helper = (tmp / "CopyAction.exe").read_bytes()
    engine["app/quicker.mode"] = b"TaoQTools\n"
    quicker = archive(name + "-Quicker-x64", {
        "CopyAction.exe": helper, "Action.json": template,
        "icon.png": (app / "testbin" / (art + ".png")).read_bytes(),
        "README.md": (ROOT / "quicker/README.md").read_bytes(),
        "使用说明.txt": b"\xef\xbb\xbf" + (ROOT / "quicker/README.md").read_bytes(),
        **{"docs/" + key: val for key, val in guides.items()},
        **{"engine/" + key: val for key, val in engine.items()}, **notices})
    return [setup, quicker]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sync-docs", action="store_true", help="Refresh installer hashes in INSTALL.md")
    opts = parser.parse_args()
    archives = [f for target in TARGETS for f in bundle(*target, update=opts.sync_docs)]
    (OUT / "SHA256SUMS.txt").write_text("".join(
        digest(p.read_bytes()) + "  " + p.name + "\n" for p in sorted(archives)), encoding="ascii", newline="\n")


if __name__ == "__main__":
    main()
