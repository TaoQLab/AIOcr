"""Exercise the actual bundle on a throwaway user root. All API traffic goes to a local fixture."""
from hashlib import sha256
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
import threading
import time
from urllib.request import build_opener, ProxyHandler
import psutil
from PIL import Image
from uuid import uuid4
import websocket

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "setup"))
from build import build
from build_app import PAYLOAD, BIN, ICO
opener = build_opener(ProxyHandler({}))
requests = []


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v1/chat/completions"
        assert payload["model"] == "local-mock"
        assert self.headers["Authorization"] == "Bearer fixture-only-key"
        requests.append(payload)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        content = payload['messages'][-1]['content']
        if isinstance(content, list) and any(item.get("type") == "image_url" for item in content):
            chunks = ("## 识别样本\n\n应力为 $\\sigma_x$。", "\n\n|物理量|符号|\n|---|---|\n|力|$F$|")
        else:
            import re
            markers = re.findall("QK[A-Za-z0-9]+?Z", str(content))
            chunks = ("Translated ", "result " + " ".join(markers))
        for part in chunks:
            data = {"choices": [{"delta": {"content": part}}]}
            self.wfile.write(("data: " + json.dumps(data) + "\n\n").encode())
            self.wfile.flush()
            time.sleep(.35)
        self.wfile.write(b"data: [DONE]\n\n")


def until(fn, timeout=150):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = fn()
        if result:
            return result
        time.sleep(.15)
    raise AssertionError("Timed out: " + str(fn))


class Tab:
    def __init__(self, info):
        self.id = info["id"]
        self.conn = websocket.create_connection(info["webSocketDebuggerUrl"], suppress_origin=True, timeout=20)
        self.n = 0

    def call(self, method, **params):
        self.n += 1
        self.conn.send(json.dumps(dict(method=method, params=params, id=self.n)))
        while True:
            reply = json.loads(self.conn.recv())
            if reply.get("id") == self.n:
                assert "error" not in reply, reply.get("error")
                return reply["result"]

    def js(self, expression):
        reply = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        assert "exceptionDetails" not in reply, str(reply.get("exceptionDetails"))[:180]
        return reply["result"].get("value")

    def close(self):
        self.conn.close()


def exercise(root, upstream):
    program = root / "Local/Programs/AIOcr"
    profile = root / "Local/AIOcr"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"SYSTEMROOT", "WINDIR", "USERPROFILE", "USERNAME", "USERDOMAIN", "COMSPEC", "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PUBLIC"}}
    env.update(PATH=os.environ["SystemRoot"] + r"\System32;" + os.environ["SystemRoot"],
               TEMP=str(root / "Temp"), TMP=str(root / "Temp"), LOCALAPPDATA=str(root / "Local"),
               APPDATA=str(root / "Roaming"), NO_PROXY="127.0.0.1,localhost",
               QUICKER_ASKAI_QUIET_TEST="1", QUICKER_ASKAI_CDP_TEST_PORT=str(port), ASKAI_IDLE_TIMEOUT_SEC="240")
    (root / "Temp").mkdir()
    (root / "Roaming").mkdir()
    installer = root / "Setup.exe"
    build(PAYLOAD, installer, "1.0.0", ICO, fixture=root)
    sp.run([installer], env=env, cwd=root, check=True, timeout=120)
    for item in PAYLOAD.rglob("*"):
        if item.is_file():
            assert (program / item.relative_to(PAYLOAD)).read_bytes() == item.read_bytes()
    print("Installation in isolated user root passed, payload bytes match.", flush=True)
    assert not profile.exists()
    assert not (root / "Local/Quicker").exists()
    shutil.copyfile(BIN / "AIOcr.exe", program / "AIOcr.exe")
    shutil.copyfile(BIN / "AskAiHost.exe", program / "app/host/AskAiHost.exe")
    # Spy only at the final write boundary. The fixture cannot overwrite the user's clipboard.
    with (program / "app/ocr_export.py").open("a", encoding="utf8") as spy:
        spy.write('''
def set_word_clipboard(formats):
    from launch_context import APP_DIR
    (APP_DIR / "probe-copy.json").write_text(json.dumps({
        "text": formats.get("CF_UNICODETEXT"), "equations": formats.get("HTML Format",b"").count(b"</m:oMath>")
    }),encoding="utf-8")
''')
    tray = sp.Popen([program / "AIOcr.exe", "--probe"], cwd=program, env=env,
                    stdin=sp.PIPE, stdout=sp.PIPE, encoding="utf-8", errors="strict")

    def wake(mode, text=""):
        tray.stdin.write(json.dumps(dict(mode=mode, ocr_session=text)) + "\n")
        tray.stdin.flush()
        response = json.loads(tray.stdout.readline())
        print("Tray", mode, response, flush=True)
        return response

    def tabs():
        try:
            with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=3) as reply:
                return [i for i in json.load(reply) if i["type"] == "page" and i["url"].startswith("http://127.0.0.1:")]
        except (OSError, TimeoutError):
            return []

    def log():
        f = profile / "performance.jsonl"
        return [json.loads(i) for i in f.read_text().splitlines() if i.endswith("}")] if f.exists() else []

    def ready():
        if not backend.is_running():
            raise RuntimeError("Backend exited during startup")
        return any(item["stage"] == "resident_ready" for item in log())

    def check_modules(p):
        paths = [m.path.lower() for m in p.memory_maps()]
        assert not any("\\program files\\quicker\\" in item or "\\anaconda" in item for item in paths)
        return paths

    try:
        proc = wake("background")
        assert proc["route"] == "spawn"
        backend = psutil.Process(proc["pid"])
        until(ready)
        assert not (profile / "history.db").exists()
        app_path = str(program).lower()
        assert any(p.startswith(app_path) and p.endswith("python313.dll") for p in check_modules(backend))
        host = next(child for child in backend.children() if child.name().lower() == "askaihost.exe")
        assert any(p.startswith(app_path) and p.endswith("webview2loader.dll") for p in check_modules(host))
        first = Tab(until(tabs)[0])
        assert len(tabs()) == 1
        until(lambda: first.js("document.title === 'AI截图OCR' && document.querySelector('#ocr-model')?.options.length"))
        assert not (profile/"history.db").exists()
        assert wake("ocr-settings")["route"]=="direct"
        until(lambda: first.js("document.getElementById('settings').open"))
        assert first.js("document.querySelector('#first-setup').offsetHeight>0")
        assert not requests
        assert first.js("""(async()=>{const data=await (await fetch('api/setup',{headers:{'X-AskAI-UI':'1'}})).json();
            return data.profiles.models.length===6 && data.profiles.models.every(m=>!m.has_key) && !data.profiles.instructions})()""")
        print("Only the OCR renderer is prewarmed. Setup is visible and all templates are key-free.",flush=True)
        first.js("""(() => {
            document.querySelector('#add-model').click();
            const form=document.querySelector('#model-form'), f=form.elements;
            f.name.value='Isolated OCR'; f.model.value='local-mock';
            f.protocol.value='openai_chat';f.protocol.dispatchEvent(new Event('change'));
            f.base_url.value='http://127.0.0.1:PORT/v1';f.minimum.value='none';
            f.key.value='fixture-only-key'; f.vision.checked=true;
            form.requestSubmit()
        })()""".replace("PORT", str(upstream.server_port)))
        until(lambda:first.js("document.querySelector('#model-form').hidden && document.querySelector('#first-setup').hidden"),20)
        assert first.js("document.querySelector('#ocr-model').selectedOptions[0].text==='Isolated OCR'")
        first.js("document.querySelector('#close-settings').click();document.querySelector('#close-window').click()")
        time.sleep(.6)
        def capture(number=1,mode="ocr"):
            sid=uuid4().hex
            folder=profile/"ocr-sessions"/sid
            folder.mkdir(parents=True)
            for n in range(1,number+1):
                Image.new("RGB",(120,45),(42,n*45,217)).save(folder/f"{n:02d}.capture","PNG")
            assert wake(mode,sid)["route"]=="direct"
            return folder
        def copied():
            try:return json.loads((profile/"probe-copy.json").read_text(encoding="utf8"))
            except (ValueError,OSError):return {}
        original = capture(2)
        until(lambda:first.js("document.querySelector('#preview .katex')!==null && document.querySelector('#preview table')!==null"))
        until(lambda: "σ_x" in copied().get("text",""))
        assert not first.js("document.querySelector('#settings').open")
        assert len(requests)==1 and sum(i.get('type')=='image_url' for i in requests[0]['messages'][-1]['content'])==2
        assert not requests[0].get("tools")
        print("Processed and copied two images, rendered equations and table.",log()[-2:],flush=True)
        first.js("document.querySelector('[data-copy=word]').click()")
        until(lambda:copied().get("equations",0)>=2,20)
        assert not any(p.name().lower()=="node.exe" for p in backend.children(recursive=True))
        first.js("document.querySelector('#translate').click()")
        until(lambda:first.js("document.querySelector('#preview').textContent.includes('Translated result') && document.querySelector('#job').hidden"))
        assert first.js("document.querySelectorAll('#preview .katex').length>=2")
        print("Word OMML clipboard payload and translation preserved both formulas.",flush=True)
        other=capture(1,"ocr-prompt")
        second=Tab(until(lambda:next((d for d in tabs() if d["id"]!=first.id),None)))
        until(lambda:second.js("document.getElementById('temporary')?.open"))
        second.js("document.getElementById('temporary-text').value='probe-only';document.querySelector('#temporary-form').requestSubmit()")
        until(lambda:second.js("document.querySelector('#preview table')!==null && document.querySelector('#job').hidden"))
        assert "probe-only" in str(requests[-1])
        assert first.js("document.querySelector('#preview').textContent.includes('Translated result')")
        second.js("document.querySelector('#close-window').click()")
        second.close()
        until(lambda:len(tabs())==1 and not other.exists())
        first.js("document.querySelector('[data-ask=images]').click()")
        chat=Tab(until(lambda:next((d for d in tabs() if d["id"]!=first.id),None)))
        until(lambda:chat.js("typeof added!=='undefined' && added.length===2 && quotes.length===1"))
        assert len(requests)==3
        chat.js("added.splice(0).forEach(dropAttachment);quotes.length=0;renderDrafts();reportState();document.querySelector('#close-window').click()")
        chat.close()
        print("Independent OCR windows, temporary prompt and local ask-chat draft passed.",flush=True)
        first.js("""(()=>{document.querySelector('#settings-button').click();document.querySelector('#tab-recognition').click();
            const f=document.querySelector('#panel-recognition'); f.elements.show_window.click(); f.requestSubmit()})()""")
        until(lambda: (profile/"ocr_settings.json").is_file() and json.loads((profile/"ocr_settings.json").read_text(encoding="utf8")).get("show_window") is False)
        until(lambda:first.js("!document.querySelector('#close-settings').disabled"))
        first.js("document.querySelector('#close-settings').click();document.querySelector('#close-window').click()")
        until(lambda:not original.exists())
        (profile/"probe-copy.json").unlink(missing_ok=True)
        count=len(log())
        silent=capture()
        until(lambda:not silent.exists() and "σ_x" in copied().get("text",""))
        assert not any(evt["stage"]=="ocr_input_ready" for evt in log()[count:])
        assert len(requests)==4
        assert not (root/"Local/AIWindow").exists() and not (root/"Local/Quicker").exists()
        print("Silent OCR copied plain text, dropped the capture and opened no view.",flush=True)
        first.close()
        assert wake("tray-exit")["route"] == "direct"
        backend.wait(35)
        assert not host.is_running()
        assert not (root / "Local/Quicker").exists()
        print("Settings wake and protected exit passed.", log()[-5:], flush=True)
        tray.stdin.close()
        tray.wait(15)
        for name in ("AIOcr.exe", "app/host/AskAiHost.exe"):
            shutil.copyfile(PAYLOAD / name, program / name)
        shutil.copyfile(PAYLOAD/"app/ocr_export.py",program/"app/ocr_export.py")
        env.pop("QUICKER_ASKAI_CDP_TEST_PORT")
        env.pop("QUICKER_ASKAI_QUIET_TEST")
        saved = sha256((profile / "profiles.dpapi").read_bytes()).digest()
        total = len(log())
        env["ASKAI_IDLE_TIMEOUT_SEC"] = "2"
        sp.run([program / "runtime/pythonw.exe", "-B", "-I", program / "app/start.py", "--resident"],
               cwd=program, env=env, check=True, timeout=120)
        assert any(x["stage"] == "resident_ready" for x in log()[total:])
        assert sha256((profile / "profiles.dpapi").read_bytes()).digest() == saved
        print("Production hidden relaunch, idle release and profile preservation passed.", log()[total:], flush=True)
        sp.run([program / "Uninstall.exe", "--quiet"], cwd=root, env=env, check=True, timeout=60)
        until(lambda: not (program / "AIOcr.exe").exists(), 30)
        assert sha256((profile / "profiles.dpapi").read_bytes()).digest() == saved
        assert (profile / "ocr_settings.json").is_file()
        print("Uninstall preserved model and OCR settings.", flush=True)
    except Exception:
        print("Test log",log()[-4:], "requests",len(requests), "clipboard", copied() if "copied" in locals() else "-",flush=True)
        if "first" in locals():
            try:print(first.js("document.body.innerText.slice(-330)"))
            except Exception:pass
        raise
    finally:
        # Never locate by image name alone or touch a live user installation.
        if tray.poll() is None:
            tray.terminate()
            tray.wait(10)
        for proc in psutil.process_iter(["exe"]):
            if proc.info.get("exe") and Path(proc.info["exe"]).is_relative_to(program):
                try:
                    proc.terminate()
                    proc.wait(35)
                except psutil.NoSuchProcess:
                    pass
        time.sleep(2)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="独立版 test-", dir=HERE / "setup", ignore_cleanup_errors=True) as test:
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as http:
            threading.Thread(target=http.serve_forever, daemon=True).start()
            try:
                exercise(Path(test), http)
            finally:
                http.shutdown()
