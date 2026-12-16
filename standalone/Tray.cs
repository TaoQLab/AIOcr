// AI截图OCR · standalone WinForms tray. No private model credentials in this process.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

internal sealed class Tray : NativeWindow, IDisposable
{
    private enum Command { Capture, Multi, Prompt, Clipboard, File, Settings, Background, Exit }
    private const int WakeMessage = 0x8000 + 73, HotKeyMessage = 0x0312;
    private const int NoticeMessage = 0x8000 + 74;
    private const string AutoRun = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string AutoRunName = "AIOcr";
    private static readonly IntPtr MessageOnly = new IntPtr(-3);
    private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
    private static readonly string Install = AppDomain.CurrentDomain.BaseDirectory;
    // A Quicker bundle stays portable, with its own data and no extra key bindings.
    private static readonly bool QuickerBundle = File.Exists(Path.Combine(Install, "app", "quicker.mode"));
    private static readonly string Home = Path.Combine(
        Path.GetFullPath(Environment.GetEnvironmentVariable("LOCALAPPDATA") ??
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)), QuickerBundle ? "TaoQTools-AIOcr-Quicker" : "AIOcr");
    private static readonly string NoKeys = Path.Combine(Home, "tray-hotkeys.off");
    private static readonly string Identity = "AIOcr.Tray." + Hash(Install + "|" + Home);
    private static readonly string Marker = "Quicker.AskAI.ChatWindow." + Hash(Home);
    private static readonly string StartupCommand = "\"" + Application.ExecutablePath + "\" --background";
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    private static readonly List<int> Children = new List<int>();
    private readonly SynchronizationContext ui;
    private readonly ContextMenuStrip menu = new ContextMenuStrip();
    private readonly NotifyIcon icon = new NotifyIcon();
#if !TRAY_TEST
    private ToolStripMenuItem keys, startup, openItem, exitItem;
    private long lastClick;
#endif
    private bool hot = false, quitting, disposed, selecting;
    private int queued;
    private Task work = Task.FromResult(0);

    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] private static extern bool AllowSetForegroundWindow(uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr GetProp(IntPtr hwnd, string name);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string cls, string title);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr SendMessageTimeout(IntPtr target, int msg, IntPtr wp, IntPtr lp, uint flags, uint timeout, out IntPtr answer);
    [DllImport("user32.dll")] private static extern bool RegisterHotKey(IntPtr hwnd, int id, uint modifiers, uint key);
    [DllImport("user32.dll")] private static extern bool UnregisterHotKey(IntPtr hwnd, int id);
    private delegate bool WindowCallback(IntPtr hwnd, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumWindows(WindowCallback callback, IntPtr data);

    private static string Hex(byte[] bytes, int length)
    {
        return BitConverter.ToString(bytes, 0, length).Replace("-", "").ToLowerInvariant();
    }

    private static string Hash(string value)
    {
        using (var sha = SHA256.Create())
            return Hex(sha.ComputeHash(Utf8.GetBytes(value.ToUpperInvariant())), 8).ToUpperInvariant();
    }

    private static long Clock()
    {
        return (long)(Stopwatch.GetTimestamp() * (1000000000.0 / Stopwatch.Frequency));
    }

    [STAThread]
    private static int Main(string[] args)
    {
        CaptureOverlay.EnableDpi();
        string flag = args.Length == 0 ? "" : args[0];
#if TRAY_TEST
        if (flag == "--probe") return Probe();
#endif
        Command action;
        switch (flag)
        {
            case "": action = File.Exists(Path.Combine(Home, "profiles.dpapi")) ? Command.Capture : Command.Settings; break;
            case "--capture": action = Command.Capture; break;
            case "--multi": action = Command.Multi; break;
            case "--prompt": action = Command.Prompt; break;
            case "--clipboard": action = Command.Clipboard; break;
            case "--file": action = Command.File; break;
            case "--settings": action = Command.Settings; break;
            case "--background": action = Command.Background; break;
            case "--exit": action = Command.Exit; break;
            default: return 1;
        }
        try
        {
            bool owner;
            using (var guard = new Mutex(true, @"Local\" + Identity, out owner))
            {
                if (!owner) return Forward(guard, action);
                try
                {
                    if (action == Command.Exit) return StopResident() ? 0 : 2;
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    using (var tray = new Tray())
                    {
                        tray.Schedule(action);
                        Application.Run();
                    }
                    return 0;
                }
                finally { guard.ReleaseMutex(); }
            }
        }
        catch (Exception)
        {
#if !TRAY_TEST
            if (action != Command.Exit && action != Command.Background)
                MessageBox.Show("无法启动托盘。请确认安装文件完整，且可写入本机用户目录。", "AI截图OCR",
                    MessageBoxButtons.OK, MessageBoxIcon.Warning);
#endif
            return action == Command.Exit ? 2 : 1;
        }
    }

    private static int Forward(Mutex guard, Command command)
    {
        if (command == Command.Background) return 0;
        var timer = Stopwatch.StartNew();
        IntPtr hwnd;
        while ((hwnd = FindWindowEx(MessageOnly, IntPtr.Zero, null, Identity)) == IntPtr.Zero)
        {
            if (timer.ElapsedMilliseconds > 3000) return 2;
            Thread.Sleep(35);
        }
        uint pid;
        GetWindowThreadProcessId(hwnd, out pid);
        if (!SameProgram((int)pid, Application.ExecutablePath)) return 2;
        if (command != Command.Exit) AllowSetForegroundWindow(pid);
        IntPtr answer;
        if (SendMessageTimeout(hwnd, WakeMessage, new IntPtr((int)command), IntPtr.Zero, 2, 1500, out answer) == IntPtr.Zero
            || answer != new IntPtr(1)) return 2;
        if (command != Command.Exit) return 0;
        try { if (!guard.WaitOne(Math.Max(0, 8000 - (int)timer.ElapsedMilliseconds))) return 2; }
        catch (AbandonedMutexException) { }
        guard.ReleaseMutex();
        return HostPid() == 0 ? 0 : 2;
    }

    private Tray()
    {
        CreateHandle(new CreateParams { Caption = Identity, Parent = MessageOnly });
        ui = new WindowsFormsSynchronizationContext();
#if !TRAY_TEST
        Directory.CreateDirectory(Home);
        if ((File.GetAttributes(Home) & FileAttributes.ReparsePoint) != 0) throw new IOException();
        openItem = new ToolStripMenuItem("截图识别", null, (s, e) => Schedule(Command.Capture));
        menu.Items.Add(openItem);
        menu.Items.Add("连续截图（Esc 完成）", null, (s, e) => Schedule(Command.Multi));
        menu.Items.Add("带临时提示词截图", null, (s, e) => Schedule(Command.Prompt));
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("识别剪贴板图片", null, (s, e) => Schedule(Command.Clipboard));
        menu.Items.Add("打开本地图片…", null, (s, e) => Schedule(Command.File));
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("设置（模型、提示词、翻译）", null, (s, e) => Schedule(Command.Settings));
        menu.Items.Add(new ToolStripSeparator());
        keys = new ToolStripMenuItem("启用全局快捷键", null, (s, e) => ToggleKeys());
        startup = new ToolStripMenuItem("登录时自动启动", null, (s, e) => ToggleStartup());
        if (!QuickerBundle) menu.Items.Add(keys);
        if (!QuickerBundle) menu.Items.Add(startup);
        menu.Items.Add(new ToolStripSeparator());
        exitItem = new ToolStripMenuItem("退出 AI截图OCR", null, (s, e) => Schedule(Command.Exit));
        menu.Items.Add(exitItem);
        icon.ContextMenuStrip = menu;
        icon.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath) ?? SystemIcons.Application;
        icon.Text = "AI截图OCR";
        if (QuickerBundle) icon.Text += " (Quicker)";
        icon.MouseClick += (sender, e) =>
        {
            if (e.Button != MouseButtons.Left) return;
            long now = Clock();
            if (now - lastClick < 1000000L * SystemInformation.DoubleClickTime) return;
            lastClick = now;
            Schedule(Command.Capture);
        };
        icon.Visible = true;
        try { startup.Checked = IsStartup(); } catch { startup.Enabled = false; }
        if (!QuickerBundle) BindKeys(!File.Exists(NoKeys));
#endif
    }

    protected override void WndProc(ref Message msg)
    {
        if (msg.Msg == WakeMessage && msg.WParam.ToInt64() >= 0 && msg.WParam.ToInt64() <= (int)Command.Exit)
        {
            var command = (Command)msg.WParam.ToInt32();
            if (!selecting && (!quitting || command == Command.Exit))
            {
                Schedule(command);
                msg.Result = new IntPtr(1);
            }
            return;
        }
        if (msg.Msg == HotKeyMessage)
        {
            if (hot && msg.WParam.ToInt32() == 1) Schedule(Command.Capture);
            return;
        }
        if (msg.Msg == NoticeMessage)
        {
            switch (msg.WParam.ToInt64())
            {
                case 1: Note("识别完成，已复制纯文本。"); break;
                case 2: Note("识别失败，请检查网络和模型设置后重试。"); break;
                case 3: Note("已识别，但无法写入剪贴板。请启用识别结果窗口后重试。"); break;
                case 4: Note("请在设置中为识图模型配置 API Key。"); break;
            }
            return;
        }
        base.WndProc(ref msg);
    }

    private void Note(string message)
    {
#if !TRAY_TEST
        if (!disposed) icon.ShowBalloonTip(3500, "AI截图OCR", message, ToolTipIcon.Info);
#endif
    }

#if !TRAY_TEST
    private static bool IsStartup()
    {
        using (var key = Registry.CurrentUser.OpenSubKey(AutoRun))
            return key != null && String.Equals(key.GetValue(AutoRunName) as string, StartupCommand, StringComparison.OrdinalIgnoreCase);
    }

    private void ToggleStartup()
    {
        try
        {
            using (var key = Registry.CurrentUser.CreateSubKey(AutoRun))
            {
                if (IsStartup()) key.DeleteValue(AutoRunName, false);
                else if (key.GetValue(AutoRunName) == null) key.SetValue(AutoRunName, StartupCommand);
                else Note("系统中已有同名启动项。请先在启动应用中检查。");
            }
            startup.Checked = IsStartup();
        }
        catch { Note("系统未允许更改登录启动项。"); }
    }

    private void ToggleKeys()
    {
        try
        {
            if (keys.Checked) File.WriteAllText(NoKeys, "");
            else File.Delete(NoKeys);
            BindKeys(!keys.Checked);
        }
        catch { Note("不能保存快捷键偏好。请检查本地目录权限。"); }
    }

    private void BindKeys(bool enabled)
    {
        if (hot) UnregisterHotKey(Handle, 1);
        const uint modifiers = 0x4003; // MOD_NOREPEAT | MOD_CONTROL | MOD_ALT
        hot = enabled && RegisterHotKey(Handle, 1, modifiers, (uint)Keys.O);
        openItem.ShortcutKeyDisplayString = !enabled ? "" : hot ? "Ctrl+Alt+O" : "Ctrl+Alt+O（已占用）";
        icon.Text = "AI截图OCR" + (hot ? " · Ctrl+Alt+O 框选" : " · 点击框选");
        keys.Checked = enabled;
        keys.Text = "启用全局快捷键";
        if (enabled && !hot)
        {
            keys.Text += "（已占用）";
            Note("Ctrl+Alt+O 已被占用，可点击托盘图标截图。");
        }
    }
#endif

    private void Schedule(Command command)
    {
        if (quitting || selecting) return;
        if (command == Command.Exit || command == Command.Background || command == Command.Settings)
        {
            Dispatch(command, null);
            return;
        }
        if (Interlocked.CompareExchange(ref queued, 0, 0) >= 2)
        {
            Note("上一组截图仍在处理，请稍后再试。");
            return;
        }
        selecting = true;
        // Defer until after the tray click callback. Otherwise a context menu
        // may be included in the captured frame or steal focus from the selector.
        ui.Post(_ =>
        {
            CaptureBatch batch = null;
            try
            {
                if (command == Command.Clipboard) batch = CaptureBatch.FromClipboard();
                else if (command == Command.File) batch = CaptureBatch.ChooseFiles();
                else batch = CaptureOverlay.SelectArea(command == Command.Multi);
                if (batch != null)
                {
                    Dispatch(command, batch);
                    batch = null;
                }
            }
            catch (CaptureError error) { Note(error.Message); }
            catch (Exception)
            {
                Note(command == Command.Clipboard ? "暂时无法读取剪贴板，请稍后重试。" :
                    "无法获取图片，请尝试系统截图后从剪贴板识别。");
            }
            finally
            {
                if (batch != null) batch.Dispose();
                selecting = false;
            }
        }, null);
    }

    private void Dispatch(Command command, CaptureBatch batch)
    {
        quitting = command == Command.Exit;
#if !TRAY_TEST
        exitItem.Text = quitting ? "正在安全退出…" : "退出 AI截图OCR";
        exitItem.Enabled = !quitting;
#endif
        long start = Clock();
        if (batch != null) Interlocked.Increment(ref queued);
        work = work.ContinueWith(ignored =>
        {
            bool ok = false;
            string message = "无法打开识别窗口，请检查安装文件和用户目录权限。";
            string session = "";
            try
            {
                if (command == Command.Exit) ok = StopResident();
                else
                {
                    if (batch != null)
                    {
                        try { session = batch.Stage(Home); }
                        finally { batch.Dispose(); }
                    }
                    string mode = command == Command.Prompt ? "ocr-prompt" : command == Command.Settings ? "ocr-settings" :
                        command == Command.Background ? "background" : "ocr";
                    int launched;
                    Wake(mode, session, start, out launched);
                    ok = true;
                }
            }
            catch (CaptureError error) { message = error.Message; }
            catch (Exception) { }
            finally
            {
                if (!ok && session.Length != 0) CaptureBatch.Discard(Home, session);
                if (batch != null) Interlocked.Decrement(ref queued);
            }
            if (command != Command.Exit && ok) return;
            ui.Post(state =>
            {
                if (disposed) return;
                if (command != Command.Exit) Note(message);
                else if (ok) Application.ExitThread();
                else
                {
                    quitting = false;
#if !TRAY_TEST
                    exitItem.Text = "重试退出";
                    exitItem.Enabled = true;
#endif
                    Note("请先处理正在识别的任务、编辑窗口或未发送的草稿，再退出。");
                }
            }, null);
        }, TaskScheduler.Default);
    }

    private static bool SameProgram(int pid, string path)
    {
        try
        {
            using (var process = Process.GetProcessById(pid))
                return String.Equals(process.MainModule.FileName, path, StringComparison.OrdinalIgnoreCase);
        }
        catch { return false; }
    }

    private static uint HostPid()
    {
        uint result = 0;
        EnumWindows((hwnd, ignored) =>
        {
            if (GetProp(hwnd, Marker) == IntPtr.Zero) return true;
            uint pid;
            GetWindowThreadProcessId(hwnd, out pid);
            if (!SameProgram((int)pid, Path.Combine(Install, "app", "host", "AskAiHost.exe"))) return true;
            result = pid;
            return false;
        }, IntPtr.Zero);
        return result;
    }

    private static bool TryDirect(string data, bool exiting)
    {
        try
        {
            byte[] key = File.ReadAllBytes(Path.Combine(Home, "instance.key"));
            if (key.Length != 32) return false;
            string name = "QuickerAskAI-" + Hex(key, 12) + "-direct";
            string token;
            using (var mac = new HMACSHA256(key))
                token = Hex(mac.ComputeHash(Encoding.ASCII.GetBytes("QuickerAskAI/direct-wake/v1")), 32);
            byte[] frame = Utf8.GetBytes("{\"token\":\"" + token + "\"," + data.Substring(1) + "\n");
            // Enumerating top-level windows can be slow on a busy desktop. Do
            // that before connecting, outside the server's one-second read budget.
            if (!exiting)
            {
                uint pid = HostPid();
                if (pid != 0) AllowSetForegroundWindow(pid);
            }
            using (var pipe = new NamedPipeClientStream(".", name, PipeDirection.InOut, PipeOptions.Asynchronous))
            {
                pipe.Connect(40);
                var ack = new byte[3];
                var read = pipe.ReadAsync(ack, 0, ack.Length);
                if (!pipe.WriteAsync(frame, 0, frame.Length).Wait(500)) return false;
                var timer = Stopwatch.StartNew();
                for (int offset = 0; offset < ack.Length;)
                {
                    if (!read.Wait(Math.Max(0, 500 - (int)timer.ElapsedMilliseconds)) || read.Result == 0) return false;
                    offset += read.Result;
                    if (offset < ack.Length) read = pipe.ReadAsync(ack, offset, ack.Length - offset);
                }
                return ack[0] == 'o' && ack[1] == 'k' && ack[2] == '\n';
            }
        }
        catch (IOException) { return false; }
        catch (TimeoutException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (AggregateException) { return false; }
    }

    private static string Python { get { return Path.Combine(Install, "runtime", "pythonw.exe"); } }

    private static string Wake(string mode, string session, long start, out int launched)
    {
        launched = 0;
        string activation = Guid.NewGuid().ToString("N");
        string args = "--resident";
        string file = null;
        bool exiting = mode == "tray-exit";
        if (mode != "background")
        {
            string payload = Json.Serialize(new {
                quote = "", ocr_session = session, started_ns = start,
                wake_id = activation.Substring(0, 24), intent = mode
            });
            if (TryDirect(payload, exiting)) return "direct";
            if (exiting) return "absent";

            string inbox = Path.Combine(Home, "inbox");
            Directory.CreateDirectory(inbox);
            if ((File.GetAttributes(inbox) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("AI截图OCR收件目录不可用。");
            file = Path.Combine(inbox, activation + ".json");
            using (var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var writer = new StreamWriter(output, Utf8)) writer.Write(payload);
            args = "--handoff \"" + file + "\"";
        }
        try
        {
            var native = new ProcessStartInfo(Python, "-B -I \"" + Path.Combine(Install, "app", "start.py") + "\" " + args)
            {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Install
            };
            using (Process child = Process.Start(native))
            {
                launched = child.Id;
                Children.RemoveAll(id => !SameProgram(id, Python));
                Children.Add(launched);
                AllowSetForegroundWindow((uint)launched);
            }
            return "spawn";
        }
        catch
        {
            if (file != null) File.Delete(file);
            throw;
        }
    }

    private static bool StopResident()
    {
        var timer = Stopwatch.StartNew();
        bool notified = false;
        do
        {
            Children.RemoveAll(id => !SameProgram(id, Python));
            if (HostPid() == 0 && Children.Count == 0) return true;
            if (!notified)
            {
                int launched;
                notified = Wake("tray-exit", "", Clock(), out launched) == "direct";
            }
            Thread.Sleep(160);
        } while (timer.ElapsedMilliseconds < 7300);
        return false;
    }

    public void Dispose()
    {
        disposed = true;
        if (hot) UnregisterHotKey(Handle, 1);
        icon.Visible = false;
        icon.Dispose();
        menu.Dispose();
        DestroyHandle();
    }

#if TRAY_TEST
    private static int Probe()
    {
        Console.InputEncoding = Console.OutputEncoding = Utf8;
        string line;
        while ((line = Console.ReadLine()) != null)
        {
            var timer = Stopwatch.StartNew();
            int pid = 0;
            string route;
            try
            {
                var req = Json.Deserialize<Dictionary<string, string>>(line);
                string mode, session;
                req.TryGetValue("mode", out mode);
                req.TryGetValue("ocr_session", out session);
                route = Wake(mode ?? "", session ?? "", Clock(), out pid);
            }
            catch { route = "error"; }
            Console.WriteLine(Json.Serialize(new { route, pid, ms = timer.Elapsed.TotalMilliseconds }));
        }
        return 0;
    }
#endif
}


