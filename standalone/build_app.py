"""Assemble a clean Windows x64 app. First run runtime_build.py."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
from PIL import Image

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
WEB = SOURCE / "webview"
OUT = SOURCE / "dist"
PAYLOAD = HERE / "payload"
APP = PAYLOAD / "app"
HOST = APP / "host"
BIN = HERE / "testbin"
ICO = BIN / "scan.ico"
FRAMEWORK = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
WPF = FRAMEWORK / "WPF"
sys.path.insert(0, str(SOURCE))
from icons import render_icon


def compile_exes(debug):
    args = [str(FRAMEWORK / "csc.exe"), "/nologo", "/optimize+", "/platform:x64", "/codepage:65001",
            "/win32icon:" + str(ICO), "/reference:System.Web.Extensions.dll", "/reference:System.Drawing.dll",
            "/reference:" + str(WPF / "WindowsBase.dll")]
    subprocess.run([*args, "/target:winexe", "/win32manifest:" + str(BIN / "host.manifest"),
                    "/define:STANDALONE;OCR_APP" + (";DEBUG" if debug else ""),
                    "/out:" + str((BIN if debug else HOST) / "AskAiHost.exe"),
                    "/reference:" + str(FRAMEWORK / "System.Xaml.dll"),
                    "/reference:" + str(WPF / "PresentationCore.dll"),
                    "/reference:" + str(WPF / "PresentationFramework.dll"),
                    "/reference:" + str(HOST / "Microsoft.Web.WebView2.Core.dll"),
                    "/reference:" + str(HOST / "Microsoft.Web.WebView2.Wpf.dll"),
                    str(BIN / "Assembly.cs"), str(WEB / "WindowHost.cs"), str(WEB / "WindowPlacement.cs")], check=True)
    subprocess.run([*args, *(["/target:exe", "/define:TRAY_TEST"] if debug else ["/target:winexe"]),
                    "/out:" + str((BIN if debug else PAYLOAD) / "AIOcr.exe"),
                    "/reference:System.Windows.Forms.dll",
                    "/win32manifest:" + str(BIN / "tray.manifest"), str(HERE / "Capture.cs"), str(BIN / "Assembly.cs"), str(HERE / "Tray.cs")], check=True)


def prepare():
    assert (PAYLOAD / "runtime/pythonw.exe").exists() and (HOST / "WebView2Loader.dll").exists()
    BIN.mkdir(exist_ok=True)
    render_icon(BIN / "scan.png")
    with Image.open(BIN / "scan.png") as icon:
        icon.save(ICO, "ICO", sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128)])
    (BIN / "Assembly.cs").write_text(
        'using System.Reflection;\n[assembly: AssemblyTitle("AI截图OCR")]\n'
        '[assembly: AssemblyProduct("AI截图OCR")]\n[assembly: AssemblyVersion("1.0.0.0")]\n', encoding="utf-8")
    (BIN / "host.manifest").write_text((WEB / "window.manifest").read_text(encoding="utf-8")
                                        .replace("Quicker.AskAiHost", "AIOcr.Host"), encoding="utf-8")
    (BIN / "tray.manifest").write_text((BIN / "host.manifest").read_text(encoding="utf-8")
                                       .replace("AIOcr.Host", "AIOcr.Tray"), encoding="utf-8")
    compile_exes(False)
    compile_exes(True)
    files = {"start.py": HERE / "start.py", "ocr_app.py": HERE / "ocr_app.py"}
    for module in ("desktop_entry desktop_chat performance resident streaming generated_images history_store "
                   "dialogue display_settings chat_title chat_media ocr_ui retired_releases").split():
        files[module + ".py"] = WEB / (module + ".py")
    for module in "launch_context search_bridge model_profiles profile_copy direct_pipe ai_ocr ocr_text ocr_export ocr_mathtype".split():
        files[module + ".py"] = SOURCE / (module + ".py")
    for name in ["chat.js", "interaction.js", "reply_media.js", "ocr_render.js", "ocr_settings.js"]:
        files["webui/" + name] = WEB / name

    vendor = WEB / "assets/vendor"
    for name in ["markdown-it.min.js", "markdown-it-LICENSE", "texmath.js", "texmath-LICENSE",
                 "katex/katex.min.js", "katex/katex.min.css", "katex/LICENSE"]:
        files["webui/vendor/" + name] = vendor / name
    for font in (vendor / "katex/fonts").glob("*.woff2"):
        files["webui/vendor/katex/fonts/" + font.name] = font
    for rel, path in files.items():
        target = APP / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    ui = APP / "webui"
    def asset(name, changes=(), append=""):
        text = (WEB / name).read_text(encoding="utf-8")
        for needle, value in changes:
            if text.count(needle) != 1:
                raise ValueError("Review UI integration for " + name + " " + needle)
            text = text.replace(needle, value)
        (ui / name).write_text(text + append, encoding="utf-8")

    asset("index.html", [("输入问题，或从 Quicker 划词提问", "输入问题，或从识别结果中引用文字与图片"),
                        ("退出全部小窗", "关闭全部小窗（保留托盘）")])
    asset("chat.css")
    hint = ("拖动框选后自动识别，也可右击托盘导入图片。")
    asset("ocr.html", [("从 Quicker 取图开始识别", hint),
        ('<div id="model-list-view">', '<div id="model-list-view">'
         '<div id="first-setup" hidden><strong>先接入一个视觉模型</strong>'
         '<p>在下方修改模板或新增模型，核对模型 ID、接口和密钥，勾选「视觉识图」后保存。'
         '截图将发送到所选服务，可能产生费用。</p>'
         '<p>左击托盘图标或按 <kbd>Ctrl + Alt + O</kbd> 框选。已有截图可直接点「重识」。</p></div>')])
    asset("ocr.css", append="""
#first-setup { border: 1px solid #cfddff; background:#f3f6ff; color:#293e6e;
  border-radius:10px; padding:10px 13px; margin:0 0 12px; line-height:1.6; font-size:12px; }
#first-setup strong { font-size:13px; color:#294cde; }
#first-setup p { margin:3px 0 0; }
#first-setup kbd { font:600 11px 'Segoe UI'; background:white; border:1px solid #d8e2fa;
  border-radius:4px; padding:1px 5px; }
""")
    asset("ocr.js", [("从 Quicker 取图开始识别", hint)])
    allowed = set(files) | {"webui/index.html", "webui/chat.css", "webui/ocr.html", "webui/ocr.js", "webui/ocr.css",
                           "host/AskAiHost.exe", "host/WebView2Loader.dll", "host/Microsoft.Web.WebView2.Wpf.dll",
                           "host/Microsoft.Web.WebView2.Core.dll"}
    assert {p.relative_to(APP).as_posix() for p in APP.rglob("*") if p.is_file()} == allowed
    assert len(allowed) > 45
    (PAYLOAD / "使用说明.txt").write_text((HERE / "使用说明.txt").read_text(encoding="utf-8"), encoding="utf-8-sig")
    assert {p.name for p in PAYLOAD.iterdir()} == {"AIOcr.exe", "app", "runtime", "licenses", "使用说明.txt"}
    print("Built host and tray, copied", len(allowed), "application files.")


if __name__ == "__main__":
    prepare()
    if "--release" in sys.argv:
        subprocess.run([sys.executable, "-B", str(HERE / "setup/build.py")], check=True)
        shutil.copyfile(PAYLOAD / "使用说明.txt", OUT / "AI截图OCR-独立版使用说明.txt")
