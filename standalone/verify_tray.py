"""Exercise the standalone OCR tray without capturing the user's desktop or clipboard.

A compiled fixture substitutes generated pixels for a frozen desktop. A disposable
mock pythonw checks the launcher arguments. All other instances use TRAY_TEST
to disable NotifyIcon, RegisterHotKey, startup registration, and balloon tips.
"""
import ctypes
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
from queue import Queue
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from direct_pipe import DirectPipe

CAPTURE_TEST = r"""
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

class RegionTest
{
    private static BindingFlags Hidden = BindingFlags.NonPublic | BindingFlags.Instance;
    static void Test(bool passed) { if (!passed) throw new Exception("capture invariant failed"); }
    static CaptureOverlay Overlay(Bitmap frame, bool multi)
    {
        return (CaptureOverlay)Activator.CreateInstance(typeof(CaptureOverlay), Hidden, null, new object[] {
            frame, new Rectangle(-2256, -1102, frame.Width, frame.Height), multi
        }, null);
    }
    static void Drag(CaptureOverlay form, int x, int y, int xx, int yy)
    {
        // Never take mouse capture in the test. Exercise the mouse-up path
        // against a pre-set origin and an invisible form.
        var type = typeof(CaptureOverlay);
        type.GetField("origin", Hidden).SetValue(form, new Point(x, y));
        type.GetField("dragging", Hidden).SetValue(form, true);
        type.GetMethod("OnMouseUp", Hidden).Invoke(form, new object[] {new MouseEventArgs(MouseButtons.Left,1,xx,yy,0)});
    }
    static void Key(CaptureOverlay form, Keys k)
    {
        typeof(CaptureOverlay).GetMethod("OnKeyDown", Hidden).Invoke(form, new object[] {new KeyEventArgs(k)});
    }
    [STAThread] static void Main()
    {
        CaptureOverlay.EnableDpi();
        string home = Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "AIOcr");
        string sessions = Path.Combine(home, "ocr-sessions");
        string session;
        using (var frame = new Bitmap(300,150))
        {
            using (var g = Graphics.FromImage(frame))
            {
                g.Clear(Color.FromArgb(77,107,254));
                g.FillRectangle(Brushes.Red, 0, 0, 150, 150);
            }
            Test(CaptureOverlay.DragBounds(new Point(40,49), new Point(-5,-9), frame.Size) == new Rectangle(0,0,41,50));
            using (var form = Overlay(frame, false))
            {
                Key(form, Keys.Escape);
                Test(form.DialogResult == DialogResult.Cancel);
            }
            using (var form = Overlay(frame, false))
            {
                Drag(form, 11,11,60,40);
                Test(form.DialogResult == DialogResult.OK);
            }
            using (var form = Overlay(frame, true))
            {
                Drag(form, 149,149,0,0);
                Drag(form, 159,0,222,34);
                Key(form, Keys.Back);
                Drag(form, 150,0,299,149);
                Test(form.DialogResult == DialogResult.None);
                Key(form, Keys.Escape);
                Test(form.DialogResult == DialogResult.OK);
                var selected = (List<Rectangle>)typeof(CaptureOverlay).GetField("regions", Hidden).GetValue(form);
                Test(selected.Count == 2);
                using (var batch = CaptureBatch.Snapshot(frame, selected.ToArray()))
                    session = batch.Stage(home);
            }
        }
        string folder = Path.Combine(sessions, session);
        string first = Path.Combine(folder, "01.capture"), second = Path.Combine(folder, "02.capture");
        using (var a = new Bitmap(first))
        using (var b = new Bitmap(second))
        {
            Test(a.Height == 150 && a.Width == 150 && a.GetPixel(66, 72).ToArgb() == Color.Red.ToArgb());
            Test(b.Width == 150 && b.GetPixel(62, 78).ToArgb() == Color.FromArgb(77,107,254).ToArgb());
        }
        string file = Path.Combine(home, "example.png");
        File.Copy(second, file);
        using (var batch = CaptureBatch.LocalFiles(new[] {file}))
        {
            string copy = batch.Stage(home);
            Test(File.Exists(Path.Combine(sessions, copy, "01.capture")));
            CaptureBatch.Discard(home, copy);
        }
        CaptureBatch.Discard(home, session);
        bool rejected = false;
        using (var frame = new Bitmap(47,23))
        {
            using (var g = Graphics.FromImage(frame)) g.Clear(Color.Black);
            using (var batch = CaptureBatch.Snapshot(frame,new[] {new Rectangle(Point.Empty,frame.Size)}))
                try { batch.Stage(home); } catch (CaptureError) { rejected = true; }
        }
        Test(rejected && Directory.GetDirectories(sessions).Length == 0);
        rejected = false;
        try { CaptureBatch.LocalFiles(new string[11]); } catch (CaptureError) { rejected = true; }
        Test(rejected);
        Console.WriteLine("Synthetic desktop: single, reverse, multi, undo, Esc, clipping, local, blank-screen rejection passed.");
    }
}
"""

MOCK = r"""
using System;
using System.IO;
class Mock {
    static int Main(string[] args) {
        if (args.Length < 4 || args[0] != "-B" || args[1] != "-I" ||
            args[2] != Path.Combine(Environment.CurrentDirectory,"app","start.py")) return 8;
        string result = args[3] == "--resident" ? "resident" : File.ReadAllText(args[4]);
        if (args[3] == "--handoff") File.Delete(args[4]);
        File.WriteAllText("snapshot.tmp",result);
        File.Move("snapshot.tmp","snapshot.txt");
        var clock = System.Diagnostics.Stopwatch.StartNew();
        while (File.Exists("editable") && clock.ElapsedMilliseconds < 65000) System.Threading.Thread.Sleep(60);
        return 0;
    }
}
"""


def check(folder):
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    compiler = [str(csc), "/nologo", "/codepage:65001", "/platform:x64", "/optimize+"]
    refs = ["/r:System.dll", "/r:System.Core.dll", "/r:System.Drawing.dll",
            "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll"]
    sources = [str(HERE / f) for f in ("Tray.cs", "Capture.cs")]
    (folder / "RegionTest.cs").write_text(CAPTURE_TEST, encoding="utf-8")
    (folder / "Mock.cs").write_text(MOCK, encoding="utf-8")
    (folder / "runtime").mkdir()
    root = folder / "Local/AIOcr"
    root.mkdir(parents=True)
    env = {**os.environ, "LOCALAPPDATA": str(root.parent)}
    params = dict(env=env, cwd=folder, creationflags=subprocess.CREATE_NO_WINDOW)
    for args in [
        ["/target:winexe","/out:Release.exe", *refs, *sources],
        ["/target:exe","/out:AIOcr.exe","/define:TRAY_TEST", *refs, *sources],
        ["/target:exe","/out:RegionTest.exe","/main:RegionTest", *refs, *sources, "RegionTest.cs"],
        ["/target:winexe","/out:runtime/pythonw.exe","Mock.cs"],
    ]:
        subprocess.run([*compiler, *args], check=True, timeout=75, **params)
    subprocess.run([str(folder / "RegionTest.exe")], check=True, timeout=40, **params)
    exe = str(folder / "AIOcr.exe")
    receipt = folder / "snapshot.txt"

    def run(*args):
        return subprocess.run([exe, *args], timeout=30, **params).returncode

    def received():
        deadline = monotonic() + 30
        while monotonic() < deadline:
            if receipt.exists():
                result = receipt.read_text(encoding="utf-8-sig")
                receipt.unlink()
                return result
            sleep(.05)
        raise TimeoutError("did not get handoff")

    assert run("--exit") == 0 and not receipt.exists()
    proc = subprocess.Popen([exe, "--probe"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, encoding="utf-8", **params)
    key = secrets.token_bytes(32)
    name = r"\\.\pipe\QuickerAskAI-" + key[:12].hex() + "-direct"
    token = hmac.new(key, b"QuickerAskAI/direct-wake/v1", sha256).hexdigest()
    events = Queue()

    def accept(payload):
        row = json.loads(payload)
        assert hmac.compare_digest(row.pop("token"), token)
        events.put(row)
        return True

    def send(mode, session=""):
        proc.stdin.write(json.dumps({"mode":mode, "ocr_session":session}) + "\n")
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())

    try:
        session = secrets.token_hex(16)
        assert send("ocr", session)["route"] == "spawn"
        cold = json.loads(received())
        assert cold["intent"] == "ocr" and cold["ocr_session"] == session and "token" not in cold
        assert send("tray-exit")["route"] == "absent"
        (root / "instance.key").write_bytes(key)
        pipe = DirectPipe(name, accept)
        try:
            for mode in ("ocr", "ocr-prompt", "ocr-settings", "tray-exit"):
                value = session if mode in ("ocr", "ocr-prompt") else ""
                reply = send(mode, value)
                assert reply["route"] == "direct" and reply["pid"] == 0, reply
                event = events.get(timeout=5)
                assert event["intent"] == mode and event["ocr_session"] == value and len(event["wake_id"]) == 24
            assert not receipt.exists()
        finally:
            pipe.close()
    finally:
        proc.stdin.close()
        proc.wait(timeout=18)
        proc.stdout.close()
    editable = folder / "editable"
    editable.touch()
    tray = subprocess.Popen([exe, "--background"], **params)
    try:
        assert received() == "resident"
        pipe = DirectPipe(name, accept)
        try:
            assert run("--settings") == 0 and events.get(timeout=7)["intent"] == "ocr-settings"
            name_hash = sha256((str(folder) + "\\|" + str(root)).upper().encode("utf-8")).hexdigest()[:16].upper()
            user = ctypes.windll.user32
            user.FindWindowExW.restype = ctypes.c_void_p
            hwnd = user.FindWindowExW(ctypes.c_void_p(-3), 0, None, "AIOcr.Tray." + name_hash)
            assert hwnd and user.PostMessageW(ctypes.c_void_p(hwnd), 0x8000 + 74, 1, 0)
            assert run("--exit") == 2 and tray.poll() is None
            assert events.get(timeout=5)["intent"] == "tray-exit"
            editable.unlink()
            sleep(.6)
            assert run("--exit") == 0
            assert tray.wait(timeout=15) == 0
        finally:
            pipe.close()
    finally:
        editable.unlink(missing_ok=True)
        if tray.poll() is None:
            run("--exit")
            tray.wait(timeout=30)
    print("TRAY_TEST: isolated home, cold handoff, authenticated wake, settings, single instance, notification and busy-exit guard passed.")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="ocr-tray-check-", dir=HERE) as tmp:
        check(Path(tmp))

