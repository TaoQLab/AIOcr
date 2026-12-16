"""Build the OCR x64 runtime and supply the WPF host's WebView2 SDK.

Run on Windows with Python 3.11+ (the builder only uses the standard library).
All package bytes come from official, versioned archives. No site-packages,
system DLLs, installed Quicker files, local accounts or user data are copied.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


HERE = Path(__file__).resolve().parent
CACHE = HERE / "downloads"
OUTPUT = HERE / "payload"
RUNTIME = OUTPUT / "runtime"
HOST = OUTPUT / "app" / "host"
NOTICES = OUTPUT / "licenses"
PYPI = "https://files.pythonhosted.org/packages/"
SOURCES = {
    "CPython": (
        "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip",
        "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"),
    "WebView2": (
        "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.3650.58/microsoft.web.webview2.1.0.3650.58.nupkg",
        "911a472128c82ac8baa0c486c23342cc9dd6e7dc50d754e676726642ca065c60"),
    "pywin32": (
        PYPI + "ba/db/36a78e3403099d31d9746d13fdcde5accc43c1155f375a34d15983a479a7/pywin32-312-cp313-cp313-win_amd64.whl",
        "c53e878d15a1c44788082bfe712a905433473aa38f86375b7cf8b45e3acbaaf9"),
    "Pillow": (
        PYPI + "d7/ed/1b16fb66a37e1b9e41370b93b2c614c7da761a5b2a41dc333f7af4639962/pillow-13.0.0-cp313-cp313-win_amd64.whl",
        "9dda0788a9932776a75d8bcc020076edc308ce2508b51f6739a45e3158b3fc42"),
    "psutil": (
        PYPI + "b4/90/e2159492b5426be0c1fef7acba807a03511f97c5f86b3caeda6ad92351a7/psutil-7.2.2-cp37-abi3-win_amd64.whl",
        "eb7e81434c8d223ec4a219b5fc1c47d0417b12be7ea866e24fb5ad6e84b3d988"),
    "urllib3": (
        PYPI + "92/9d/c4e665119135114480843e7ab388fa94d8480650450e6f8e26b70d323a4c/urllib3-2.8.0-py3-none-any.whl",
        "0cf3cae568d36aa9576b28dfb35f11328f1cb974ca7647d9475ebb86c75ac6e3"),
    "lxml": (
        PYPI + "44/6b/c168017b37756c556810023f65fb3cb19ee7ec2fdf06dd40801d1e7c899a/lxml-6.2.1-cp313-cp313-win_amd64.whl",
        "312dcab1b25318de631490c7ba849bf4fcaa93715a3f79ac1ef05c4f2835a368"),
    "markdown-it-py": (
        PYPI + "bf/25/2d88e8feee8e055d015343f9b86e370a1ccbec546f2865c98397aaef24af/markdown_it_py-2.2.0-py3-none-any.whl",
        "5a35f8d1870171d9acc47b99612dc146129b631baf04970128b568f190d0cc30"),
    "mdurl": (
        PYPI + "b3/38/89ba8ad64ae25be8de66a6d463314cf1eb366222074cfda9ee839c56a4b4/mdurl-0.1.2-py3-none-any.whl",
        "84008a41e51615a49fc9966191ff91509e3c40b939176e643fd50a5c2196b8f8"),
}
SDK = ("lib/net462/Microsoft.Web.WebView2.Core.dll", "lib/net462/Microsoft.Web.WebView2.Wpf.dll",
       "runtimes/win-x64/native/WebView2Loader.dll")
WIN32 = (
    "pywin32_system32/pywintypes313.dll", "win32/lib/pywintypes.py", "win32/_win32sysloader.pyd",
    "win32/lib/winerror.py", "win32/lib/win32con.py", "win32/win32api.pyd", "win32/win32event.pyd",
    "win32/win32file.pyd", "win32/win32pipe.pyd", "win32/win32security.pyd", "win32/win32crypt.pyd",
    "win32/win32clipboard.pyd", "pywin32_system32/pythoncom313.dll", "pythoncom.py",
)


def archive(name, offline):
    url, expected = SOURCES[name]
    file = CACHE / url.rsplit("/", 1)[-1]
    if file.exists():
        data = file.read_bytes()
    elif not offline:
        with urlopen(url, timeout=90) as stream:
            data = stream.read(40_000_000)
    else:
        raise FileNotFoundError(file)
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError(f"Unexpected SHA-256 for {file.name}")
    if not file.exists():
        file.write_bytes(data)
    return file


def write(file, data):
    if not file.resolve().is_relative_to(OUTPUT.resolve()):
        raise ValueError("Unexpected package output path.")
    if not file.exists() or file.read_bytes() != data:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)


def extract(files):
    with ZipFile(files["WebView2"]) as package:
        for member in SDK:
            write(HOST / Path(member).name, package.read(member))
        for name in ("LICENSE.txt", "NOTICE.txt"):
            write(NOTICES / ("WebView2-" + name), package.read(name))
    with ZipFile(files["CPython"]) as package:
        for member in package.namelist():
            if member == "python313._pth":
                continue
            write(RUNTIME / member, package.read(member))
        write(NOTICES / "CPython-LICENSE.txt", package.read("LICENSE.txt"))
    # Do not enable import site or honor Python installations from the registry.
    write(RUNTIME / "python313._pth", b"python313.zip\r\n.\r\nocr-libs.zip\r\n..\\app\r\n")
    with ZipFile(files["pywin32"]) as package:
        for member in WIN32:
            write(RUNTIME / Path(member).name, package.read(member))
        write(NOTICES / "pywin32-LICENSE.txt", package.read("win32/License.txt"))
    # Keep COM's dynamic-dispatch helpers in a read-only zip: win32com's
    # gencache then avoids a shared, user-writable COM cache in %TEMP%.
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name, folder in (("pywin32", "win32com"), ("markdown-it-py", "markdown_it"), ("mdurl", "mdurl")):
            with ZipFile(files[name]) as package:
                for member in package.namelist():
                    path = PurePosixPath(member)
                    if ".dist-info/" in member and path.name.startswith("LICENSE"):
                        write(NOTICES / (name + "-" + path.name + ".txt"), package.read(member))
                    if not member.startswith(folder + "/") or path.suffix != ".py":
                        continue
                    if name == "pywin32" and member != "win32com/__init__.py" and not member.startswith("win32com/client/"):
                        continue
                    archive.writestr(ZipInfo(member), package.read(member), compress_type=ZIP_DEFLATED)
        archive.writestr(ZipInfo("win32com/gen_py/__init__.py"), b"")
    write(RUNTIME / "ocr-libs.zip", data.getvalue())
    with ZipFile(files["lxml"]) as package:
        for member in package.namelist():
            path = PurePosixPath(member)
            if ".dist-info/licenses/" in member:
                write(NOTICES / ("lxml-" + path.name), package.read(member))
            elif member in ("lxml/__init__.py", "lxml/_elementpath.cp313-win_amd64.pyd", "lxml/etree.cp313-win_amd64.pyd"):
                write(RUNTIME / path, package.read(member))
    for name, folder in (("Pillow", "PIL"), ("psutil", "psutil"), ("urllib3", "urllib3")):
        with ZipFile(files[name]) as package:
            for member in package.namelist():
                path = PurePosixPath(member)
                if path.name.lower() in {"license", "license.txt"} and ".dist-info/" in member:
                    write(NOTICES / (name + "-LICENSE.txt"), package.read(member))
                elif member.startswith(folder + "/") and path.suffix in {".py", ".pyd", ".dll"}:
                    if "tests" not in path.parts and not path.name.startswith("_imagingtk."):
                        write(RUNTIME / path, package.read(member))
    manifest = {name: {"source": url, "sha256": sha} for name, (url, sha) in SOURCES.items()}
    write(NOTICES / "runtime-sources.json", (json.dumps(manifest, indent=2) + "\n").encode())


CHECK = r'''
from pathlib import Path
import io, os, sys, sqlite3, ssl, _winapi, _multiprocessing, ctypes, importlib
import pywintypes, win32api, win32con, win32event, win32file, win32pipe, win32security, win32crypt, winerror
import urllib3, psutil
import pythoncom, win32clipboard, win32com, markdown_it, mdurl
from win32com.client import DispatchEx, GetActiveObject, gencache
from lxml import etree
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.filepost import encode_multipart_formdata
from PIL import Image, ImageOps
root = Path(sys.executable).resolve().parent
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
assert [Path(p).resolve() for p in sys.path] == [root/"python313.zip", root, root/"ocr-libs.zip", root.parent/"app"]
for module in pywintypes, win32crypt, urllib3, psutil, Image, win32clipboard, win32com, pythoncom, markdown_it, mdurl, etree:
    assert Path(module.__file__).resolve().is_relative_to(root), module.__name__
assert gencache.is_readonly
assert "<table>" in markdown_it.MarkdownIt("default", {"linkify":False}).render("|A|B|\n|---|---|\n|1|2|")
assert etree.fromstring(b"<math><mi>x</mi></math>").findtext("mi") == "x"
assert etree.XSLTAccessControl.DENY_ALL
dictionary = DispatchEx("Scripting.Dictionary")
dictionary.Add("probe", 2)
assert dictionary.Item("probe") == 2
del dictionary
assert psutil.Process().pid == os.getpid()
blob = win32crypt.CryptProtectData(b'Runtime test', None, None, None, None, 1)
assert win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1] == b'Runtime test'
db = sqlite3.connect(":memory:")
assert db.execute("select 123").fetchone()[0] == 123
db.close()
assert ssl.create_default_context().verify_mode == ssl.CERT_REQUIRED
for format in ("PNG", "JPEG", "WEBP"):
    data = io.BytesIO()
    Image.new("RGB", (10, 10), "blue").save(data, format)
    data.seek(0)
    with Image.open(data) as pic:
        pic.load()
        assert pic.size == (10, 10)
if sys.stdout:
    print("Standalone CPython", sys.version.split()[0], "SQLite", sqlite3.sqlite_version, ssl.OPENSSL_VERSION,
          "Pillow", Image.__version__, "urllib3", urllib3.__version__, "psutil", psutil.__version__)
'''


def isolated_environment():
    # Force both entry points to run with no other Python or Quicker installation on PATH.
    win = Path(os.environ["SystemRoot"])
    env = {key: value for key, value in os.environ.items() if key.upper() in
           {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE", "APPDATA"}}
    env["PATH"] = os.pathsep.join((str(win / "System32"), str(win)))
    return env


def verify():
    env = isolated_environment()
    for name in ("python.exe", "pythonw.exe"):
        probe = subprocess.run([str(RUNTIME / name), "-B", "-I", "-c", CHECK], env=env, cwd=CACHE,
                               creationflags=subprocess.CREATE_NO_WINDOW, timeout=90, capture_output=True)
        if probe.returncode != 0:
            raise RuntimeError(f"{name} failed with {probe.returncode}: {probe.stderr.decode(errors='replace')}")
        print(name, probe.stdout.decode(errors="replace").strip())


def verify_ocr_dependencies():
    """Exercise the OCR and Office bridges without opening Word or touching the clipboard."""
    check = r'''
import io, os, sys, json, shutil
from pathlib import Path
from PIL import Image
from win32com.client import DispatchEx
repo = Path.cwd().parent
app = Path(sys.executable).parent.parent / "app"
modules = ("ai_ocr", "ocr_export", "ocr_mathtype", "ocr_text", "ocr_ui", "desktop_entry")
staged = all((app / (name + ".py")).is_file() for name in modules)
if not staged:
    sys.path[:0] = [str(repo / "webview"), str(repo)]
assert not any(shutil.which(name) for name in ("node", "python", "Quicker"))
import ai_ocr, ocr_export, ocr_mathtype, ocr_text, ocr_ui, desktop_entry
if staged:
    for name in modules:
        assert Path(sys.modules[name].__file__).resolve().parent == app.resolve()
raw = io.BytesIO()
Image.new("RGB", (2304, 1240), "white").save(raw, "PNG")
_, extension, picture = ai_ocr.transcode_image(raw.getvalue())
assert extension in (".jpg", ".jpeg") and Image.open(io.BytesIO(picture)).width == 2048
text = r"## 文本" + "\n\n" + r"$\sigma_x = \frac{My}{I}$"
plan = ocr_ui.preview_plan(text, False)
assert plan["formulas"][0]["raw"] == text.splitlines()[-1]
assert ocr_export.plain_text(text) == "文本\nσ_x = (My)/I"
assert ocr_export.copy_result("latex", text)["text"] == r"\sigma_x = \frac{My}{I}"
sample = ocr_export.markup("正文 $x$\n\n| A | B |\n|---|---|\n| 1 | 2 |")
rendered = {'["x",false]': '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math>'}
formula = next(iter(sample.formulas.values()))
doc = ocr_export.mathml_documents([formula], pre_rendered=rendered)[formula]
assert "<mi>x</mi>" in ocr_mathtype.mathtype_mathml(doc)
with ocr_mathtype.dispatch_pointer(DispatchEx("Scripting.Dictionary")) as pointer:
    assert pointer.value
try:
    ocr_export.office_transform()
except ocr_export.CopyError:
    office = "optional Office stylesheet unavailable"
else:
    converted = ocr_export.word_formats(sample, pre_rendered=rendered)
    assert all(token in converted["HTML Format"] for token in (b"<table>", b"<m:oMath"))
    office = "Office XSLT produced table + editable OMML"
print(("payload" if staged else "workspace"), "OCR, JPEG, Unicode, MathML and COM passed;", office)
'''
    env = isolated_environment()
    for name in ("ProgramFiles", "ProgramFiles(x86)"):
        if name in os.environ:
            env[name] = os.environ[name]
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=CACHE) as isolation:
        env.update(LOCALAPPDATA=isolation, APPDATA=isolation, TEMP=isolation, TMP=isolation)
        subprocess.run([str(RUNTIME / "python.exe"), "-B", "-I", "-X", "utf8", "-c", check],
                       check=True, env=env, cwd=HERE, timeout=120)


def verify_chat_dependencies():
    """Run the project's loopback fixtures against the newly staged dependencies."""
    check = r'''
import os, sys, tempfile
from pathlib import Path
repo = Path.cwd().parent
sys.path[:0] = [str(repo / "webview"), str(repo)]
with tempfile.TemporaryDirectory(dir=Path.cwd() / "downloads") as isolation:
    os.environ["LOCALAPPDATA"] = isolation
    os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    import verify_batch_one as fixture
    import verify_second_batch as history
    fixture.TemporaryDirectory = lambda **kw: tempfile.TemporaryDirectory(dir=isolation)
    with fixture.offline() as (harness, image_store):
        fixture.check(harness, image_store)
    with fixture.offline() as (harness, _):
        history.check(harness)
'''
    subprocess.run([str(RUNTIME / "python.exe"), "-B", "-I", "-c", check],
                   check=True, env=isolated_environment(), cwd=HERE, timeout=120)


def build(offline=False):
    CACHE.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(max_workers=4) as threads:
        files = dict(zip(SOURCES, threads.map(lambda name: archive(name, offline), SOURCES)))
    extract(files)
    verify()
    print("Runtime files:", sum(p.stat().st_size for p in RUNTIME.rglob("*") if p.is_file()), "bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Verify and use the downloaded packages only.")
    parser.add_argument("--check-chat", action="store_true", help="Also validate the chat source using local test providers.")
    parser.add_argument("--check-ocr", action="store_true", help="Check OCR, MathML, OLE and optional Office transforms.")
    args = parser.parse_args()
    build(args.offline)
    if args.check_chat:
        verify_chat_dependencies()
    if args.check_ocr:
        verify_ocr_dependencies()
