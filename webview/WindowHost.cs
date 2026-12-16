using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Shell;
using System.Windows.Threading;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;
using Microsoft.Win32;

internal sealed class HostCommand
{
    public string op { get; set; }
    public string window { get; set; }
    public string url { get; set; }
    public string anchor { get; set; }
    public string kind { get; set; }
    public string id { get; set; }
    public string action { get; set; }
    public string value { get; set; }
    public long seq { get; set; }
    public long sourceHandle { get; set; }
    public uint sourcePid { get; set; }
    public bool enabled { get; set; }
    public bool pinned { get; set; }
    public bool busy { get; set; }
    public bool hasDraft { get; set; }
    public bool overlay { get; set; }
    public bool inputReady { get; set; }
    public string background { get; set; }
    public string dialogue { get; set; }
    public object context { get; set; }
}

internal sealed class WindowHost
{
    [STAThread]
    private static int Main(string[] args)
    {
        Uri initial;
        if (args.Length != 7 || !Uri.TryCreate(args[0], UriKind.Absolute, out initial)
            || initial.Scheme != "http" || initial.Host != "127.0.0.1"
            || initial.Port < 1024 || initial.UserInfo.Length != 0)
            return 2;
        var app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        var host = new WindowHost(initial, args[1], args[4], args[5]);
        app.SessionEnding += (sender, e) => host.Exit("system");
#if OCR_APP
        host.Create(args[5], initial, args[2] == "1", args[3] == "hidden", null, args[6], true);
#else
        host.Create(args[5], initial, args[2] == "1", args[3] == "hidden", null, args[6], false);
#endif
        new Thread(host.Listen) { IsBackground = true }.Start();
        return app.Run();
    }

    private readonly Uri initialUri;
    private readonly string sharedPath;
    private readonly string browserData;
    private readonly string placement;
    private readonly Dictionary<string, ChatHost> windows = new Dictionary<string, ChatHost>();
    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 3000000 };
    private readonly StreamWriter output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
    private Task<CoreWebView2Environment> environment;
    private TaskCompletionSource<bool> browserExit;
    private bool updatePending;
    private readonly DispatcherTimer standbyTimer;
    private bool standbyTrimmed;
    private CancellationTokenSource standbyWork;
    [DllImport("kernel32.dll")] private static extern bool K32EmptyWorkingSet(IntPtr process);
    internal bool Exiting { get; private set; }
    internal bool Quiet { get; private set; }
    internal int Count { get { return windows.Count; } }
    internal int OcrCount { get { return Count - ChatCount; } }
    internal int ChatCount
    {
        get
        {
            int count = 0;
            foreach (var window in windows.Values) if (!window.IsOcr) count++;
            return count;
        }
    }
    internal string AppDirectory { get { return Path.GetDirectoryName(placement); } }
    internal string WindowMarker { get; private set; }

    private WindowHost(Uri initial, string browserData, string placement, string initialId)
    {
        initialUri = initial;
        sharedPath = initial.AbsolutePath.Substring(0, initial.AbsolutePath.Length - initialId.Length - 1);
        this.browserData = browserData;
        this.placement = placement;
        standbyTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(1500) };
        standbyTimer.Tick += (sender, args) =>
        {
            standbyTimer.Stop();
            if (Exiting || !CanReplaceWindows()) return;
            standbyTrimmed = true;
            var work = standbyWork = new CancellationTokenSource();
            Task.Run(() =>
            {
                if (work.IsCancellationRequested) return;
                GCSettings.LargeObjectHeapCompactionMode = GCLargeObjectHeapCompactionMode.CompactOnce;
                GC.Collect(2, GCCollectionMode.Optimized, true, true);
                GC.WaitForPendingFinalizers();
                if (!work.IsCancellationRequested)
                    using (var process = Process.GetCurrentProcess()) K32EmptyWorkingSet(process.Handle);
            });
        };
        using (var hash = SHA256.Create())
        {
            var path = Encoding.UTF8.GetBytes(Path.GetFullPath(AppDirectory).ToUpperInvariant());
            WindowMarker = "Quicker.AskAI.ChatWindow." + BitConverter.ToString(hash.ComputeHash(path), 0, 8).Replace("-", "");
        }
#if DEBUG
        Quiet = Environment.GetEnvironmentVariable("QUICKER_ASKAI_QUIET_TEST") == "1";
#endif
    }

    private void Create(string id, Uri url, bool pinned, bool hidden, ChatHost anchor, string background, bool ocr)
    {
        if (Exiting || windows.ContainsKey(id) || !IsWindowUrl(url, id))
        {
            Emit(new { @event = "window-closed", window = id });
            return;
        }
        var bounds = PlacementFor(anchor != null && anchor.IsOcr == ocr ? anchor : null, ocr);
        var view = new ChatHost(this, id, url, pinned, hidden, bounds, background, ocr);
        windows.Add(id, view);
        view.Start();
        if (!hidden && windows.ContainsKey(id))
            Emit(new { @event = "visible", window = id });
    }

    private WindowPlacement.Bounds PlacementFor(ChatHost anchor, bool ocr)
    {
        var bounds = anchor == null ? WindowPlacement.Load(ocr ? OcrPlacement : placement) : anchor.CopyPlacement();
        if (bounds != null && anchor != null)
        {
            int x = bounds.X, y = bounds.Y;
            int offset = (int)Math.Round(28.0 * bounds.Dpi / 96);
            bounds.X += offset;
            bounds.Y += offset;
            var fit = WindowPlacement.FitToDesktop(bounds);
            if (fit != null && fit.X == x && fit.Y == y)
            {
                bounds.X = x - offset;
                bounds.Y = y - offset;
            }
        }
        return bounds;
    }

    internal bool IsWindowUrl(Uri uri, string id)
    {
        return uri != null && uri.Scheme == initialUri.Scheme && uri.Host == initialUri.Host &&
            uri.Port == initialUri.Port && uri.UserInfo.Length == 0 &&
            uri.AbsolutePath == sharedPath + id + "/";
    }

    internal bool IsLocal(string destination, string id)
    {
        Uri uri;
        return Uri.TryCreate(destination, UriKind.Absolute, out uri) && IsWindowUrl(uri, id);
    }

    internal void Emit(object value)
    {
        try { output.WriteLine(json.Serialize(value)); }
        catch (IOException) { }
        catch (ObjectDisposedException) { }
    }

    private void Listen()
    {
        var readerJson = new JavaScriptSerializer { MaxJsonLength = 3000000 };
        try
        {
            using (var reader = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false)))
            {
                string line;
                while ((line = reader.ReadLine()) != null)
                {
                    HostCommand command;
                    try { command = readerJson.Deserialize<HostCommand>(line); }
                    catch (ArgumentException) { continue; }
                    catch (InvalidOperationException) { continue; }
                    if (command != null)
                        Application.Current.Dispatcher.BeginInvoke(new Action(() => Dispatch(command)));
                }
            }
        }
        catch (IOException) { }
        Application.Current.Dispatcher.BeginInvoke(new Action(() => Exit("parent")));
    }

    private void Dispatch(HostCommand command)
    {
        if (Exiting)
            return;
        ChatHost window;
        if (command.op == "create")
        {
            Uri uri;
            ChatHost anchor;
            windows.TryGetValue(command.anchor ?? "", out anchor);
            if (command.window != null && Uri.TryCreate(command.url, UriKind.Absolute, out uri))
                Create(command.window, uri, command.pinned, false, anchor, command.background, command.kind == "ocr");
        }
        else if (command.op == "update")
        {
            updatePending = true;
            CheckUpdate();
        }
#if STANDALONE
        else if (command.op == "tray-exit")
        {
            foreach (var child in windows.Values)
                if (!child.CanQuit) return;
            Exit("exit");
        }
#endif
        else if (command.op == "idle-exit")
        {
            if (CanReplaceWindows()) Exit("idle");
            else Emit(new { @event = "idle-deferred" });
        }
        else if (command.op == "settings-changed")
        {
            foreach (var item in windows.Values)
                item.SettingsChanged();
        }
        else if (windows.TryGetValue(command.window ?? "", out window))
        {
            window.Dispatch(command);
        }
    }

    internal Task<CoreWebView2Environment> EnvironmentForWindows()
    {
        if (environment == null)
            environment = CreateEnvironment();
        return environment;
    }

    private async Task<CoreWebView2Environment> CreateEnvironment()
    {
        Exception last = null;
        for (int i = 0; i < 3; i++)
        {
            if (i > 0)
                await Task.Delay(i == 1 ? 350 : 800);
            string dir = browserData;
            try
            {
#if DEBUG
                if (i == 0 && Environment.GetEnvironmentVariable("QUICKER_ASKAI_TEST_FIRST_START_FAILURE") == "1")
                    throw new COMException("Test fixture", unchecked((int)0x800700AA));
#endif
                Directory.CreateDirectory(dir);
                string data = Path.Combine(dir, "EBWebView");
                if (File.Exists(data))
                    throw new IOException("Data directory is occupied.");
                CheckWritable(dir);
                if (Directory.Exists(data)) CheckWritable(data);
                string arguments = "--disk-cache-size=4194304";
#if DEBUG
                int port;
                if (Quiet && Int32.TryParse(Environment.GetEnvironmentVariable("QUICKER_ASKAI_CDP_TEST_PORT"), out port)
                    && port >= 1024 && port <= 65535)
                    arguments += " --remote-debugging-address=127.0.0.1 --remote-debugging-port=" + port;
#endif
                var options = new CoreWebView2EnvironmentOptions(arguments);
                var result = await WithTimeout(CoreWebView2Environment.CreateAsync(null, dir, options));
                var exit = new TaskCompletionSource<bool>();
                browserExit = exit;
                result.BrowserProcessExited += (s, e) => exit.TrySetResult(true);
                return result;
            }
            catch (Exception error)
            {
                last = error;
                StartupLog("failed", i + 1, error);
                if (error is WebView2RuntimeNotFoundException)
                    break;
            }
        }
        throw last;
    }

    private static void CheckWritable(string directory)
    {
        string probe = Path.Combine(directory, ".write-" + Guid.NewGuid().ToString("N"));
        using (new FileStream(probe, FileMode.CreateNew, FileAccess.Write, FileShare.None, 4096, FileOptions.DeleteOnClose))
        {
        }
    }

    internal static async Task<T> WithTimeout<T>(Task<T> task)
    {
        await WithTimeout((Task)task);
        return task.Result;
    }

    internal static async Task WithTimeout(Task task)
    {
        if (await Task.WhenAny(task, Task.Delay(TimeSpan.FromSeconds(9))) != task)
        {
            ObserveFailure(task);
            throw new TimeoutException("WebView2 initialization timed out.");
        }
        await task;
    }

    private static void ObserveFailure(Task task)
    {
        task.ContinueWith(failed => GC.KeepAlive(failed.Exception),
            TaskContinuationOptions.OnlyOnFaulted | TaskContinuationOptions.ExecuteSynchronously);
    }

    internal void StartupLog(string phase, int attempt, Exception error = null)
    {
        string entry = DateTimeOffset.UtcNow.ToString("o") + " " + phase + " attempt=" + attempt;
        if (error != null)
            entry += " " + error.GetType().Name + " HRESULT=0x" + error.HResult.ToString("X8");
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(browserData));
            var log = new FileInfo(Path.Combine(Path.GetDirectoryName(browserData), "startup.log"));
            if (log.Exists && log.Length >= 65536)
                File.WriteAllText(log.FullName, entry + Environment.NewLine);
            else
                File.AppendAllText(log.FullName, entry + Environment.NewLine);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private string OcrPlacement { get { return Path.Combine(AppDirectory, "ocr-window-placement.json"); } }

    internal void SavePlacement(WindowPlacement.Bounds value, bool ocr)
    {
        WindowPlacement.Save(ocr ? OcrPlacement : placement, value);
    }

    internal void Closed(ChatHost window)
    {
        windows.Remove(window.Id);
        Emit(new { @event = "window-closed", window = window.Id });
        if (!Exiting && Count == 0)
            Exit("exit");
        else
            CheckUpdate();
    }

    internal void CheckUpdate()
    {
        if (!Exiting && updatePending && CanReplaceWindows()) Exit("update");
        else if (!Exiting && CanReplaceWindows())
        {
            if (!standbyTrimmed && !standbyTimer.IsEnabled) standbyTimer.Start();
        }
        else
        {
            standbyTimer.Stop();
            if (standbyWork != null) standbyWork.Cancel();
            standbyTrimmed = false;
        }
    }

    private bool CanReplaceWindows()
    {
        foreach (var window in windows.Values)
            if (!window.CanReplace)
                return false;
        return true;
    }

    internal async void Exit(string reason)
    {
        if (Exiting)
            return;
        Exiting = true;
        standbyTimer.Stop();
        if (standbyWork != null) standbyWork.Cancel();
        Emit(new { @event = "closing", reason });
        var exit = browserExit;
        foreach (var window in new List<ChatHost>(windows.Values))
            window.Close();
        bool clean = exit == null || await Task.WhenAny(exit.Task, Task.Delay(6000)) == exit.Task;
        Emit(new { @event = "released", clean });
        Application.Current.Shutdown();
    }
}

internal sealed class ChatHost : Window
{
    private const double CompactHeight = 24;
    private const double MinimumWindowWidth = 320;
    private const double MinimumWindowHeight = 355;
    private const string DefaultTitle = "AI小窗";
    private static readonly Thickness ResizeBorder = new Thickness(6);
    private static readonly Thickness ResizeInset = new Thickness(4);

    [DllImport("user32.dll")]
    private static extern bool SetWindowPos(IntPtr window, IntPtr insertAfter, int x, int y,
        int width, int height, uint flags);

    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("user32.dll")] private static extern bool ReleaseCapture();
    [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out CursorPoint point);
    [DllImport("user32.dll")] private static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern bool SetProp(IntPtr window, string name, IntPtr value);
    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    [StructLayout(LayoutKind.Sequential)]
    private struct CursorPoint { internal int X, Y; }

    private readonly WindowHost host;
    private readonly Uri url;
    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 3000000 };
    private readonly SortedDictionary<long, HostCommand> pendingWakes = new SortedDictionary<long, HostCommand>();
    private WindowPlacement.Bounds placement;
    private WebView2 browser;
    private readonly WindowChrome chrome;
    private bool closing, pinned, presented, pageReady, busy, hasDraft, hasOverlay, collapsed;
    private bool savingText, retiring;
    private bool waitForPresentedInput = true;
    private System.Drawing.Color background;
#if DEBUG
    private bool keepTestPlacement;
#endif
    private double normalHeight;
    private WindowState normalState;
    private WindowPlacement.Bounds normalPlacement;
    private IntPtr sourceWindow;
    private uint sourcePid;

    internal string Id { get; private set; }
    internal bool IsOcr { get; private set; }
    internal IntPtr Handle { get { return new WindowInteropHelper(this).Handle; } }
    internal bool CanQuit
    {
        get { return pageReady && !busy && !hasDraft && !hasOverlay && pendingWakes.Count == 0; }
    }
    internal bool CanReplace
    {
        get { return CanQuit && (!presented || (!IsOcr && WindowState == WindowState.Minimized)); }
    }

    internal ChatHost(WindowHost host, string id, Uri url, bool pinned, bool hidden, WindowPlacement.Bounds bounds, string color, bool ocr)
    {
        this.host = host;
        Id = id;
        IsOcr = ocr;
        this.url = url;
        this.pinned = pinned;
        int width = ocr ? 760 : 468, height = ocr ? 540 : 570;
        placement = bounds ?? new WindowPlacement.Bounds { X = 100000, Y = 100000, Width = width, Height = height, Dpi = 96 };
        presented = !hidden;
        UpdateTitle(null);
        Width = width;
        Height = height;
        MinWidth = ocr ? 510 : MinimumWindowWidth;
        MinHeight = ocr ? 395 : MinimumWindowHeight;
        WindowStyle = WindowStyle.None;
        AllowsTransparency = false;
        chrome = new WindowChrome { CaptionHeight = 0, ResizeBorderThickness = ResizeBorder,
            CornerRadius = new CornerRadius(0), GlassFrameThickness = new Thickness(0), UseAeroCaptionButtons = false };
        WindowChrome.SetWindowChrome(this, chrome);
        Topmost = pinned && !host.Quiet;
        SetBackground("#F8FAFF");
        SetBackground(color);
        UseLayoutRounding = true;
        ShowActivated = !hidden && !host.Quiet;
        ShowInTaskbar = !hidden && !host.Quiet;
        WindowStartupLocation = WindowStartupLocation.Manual;
        Content = new TextBlock {
            Text = ocr ? "正在打开 AI截图OCR…" : "正在打开AI小窗…", Foreground = Brushes.DimGray, FontSize = 14,
            HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
        };
        SourceInitialized += (sender, args) =>
        {
#if OCR_APP
            SetProp(Handle, host.WindowMarker, new IntPtr(1));
#else
            if (!IsOcr) SetProp(Handle, host.WindowMarker, new IntPtr(1));
#endif
            int round = 2;
            try { DwmSetWindowAttribute(Handle, 33, ref round, sizeof(int)); }
            catch (EntryPointNotFoundException) { }
            RestorePlacement();
        };
        Activated += (sender, args) =>
        {
            if (pinned) ApplyPin();
            if (presented && WindowState != WindowState.Minimized) host.Emit(new { @event = "activated", window = Id });
        };
        LocationChanged += (sender, args) => ReadPlacement();
        SizeChanged += (sender, args) => ReadPlacement();
        StateChanged += (sender, args) =>
        {
            bool minimized = WindowState == WindowState.Minimized;
            UpdateBrowserMargin();
            SetMemoryTarget(!presented || minimized);
            if (IsOcr) Post(new { op = "window-state", maximized = WindowState == WindowState.Maximized });
            if (presented) host.Emit(new { @event = minimized ? "hidden" : "visible", window = Id });
            host.CheckUpdate();
        };
        Closing += BeforeClosing;
        Closed += AfterClosed;
    }

    internal void Start()
    {
        // Standard WebView2 needs a laid-out child HWND to initialize. An unseen
        // startup is briefly laid out off-screen and hidden as soon as it attaches.
        Show();
        Dispatcher.BeginInvoke(new Action(LoadChat));
    }

    private void RestorePlacement()
    {
        placement = WindowPlacement.FitToDesktop(placement) ?? placement;
        bool offScreen = !presented;
#if DEBUG
        offScreen |= host.Quiet && !keepTestPlacement;
#endif
        int x = offScreen ? -30000 + placement.X % 4000 : placement.X;
        int y = offScreen ? -30000 + placement.Y % 4000 : placement.Y;
        SetWindowPos(Handle, IntPtr.Zero, x, y, placement.Width, placement.Height, 0x0004 | 0x0010);
    }

    internal WindowPlacement.Bounds CopyPlacement()
    {
        ReadPlacement();
        return new WindowPlacement.Bounds { X = placement.X, Y = placement.Y, Width = placement.Width,
            Height = placement.Height, Dpi = placement.Dpi };
    }

    private bool HasResizeFrame { get { return !collapsed && WindowState == WindowState.Normal; } }

    private void UpdateBrowserMargin()
    {
        // Leave the WPF host exposed around the child HWND so it receives the edge hit tests.
        if (browser != null) browser.Margin = HasResizeFrame ? ResizeInset : new Thickness(0);
    }

    private void BeginNonClientDrag(int hitTest)
    {
        CursorPoint cursor;
        if (!presented || Handle == IntPtr.Zero || GetAsyncKeyState(0x01) >= 0 || !GetCursorPos(out cursor))
            return;
        int screenPoint = (cursor.X & 0xffff) | ((cursor.Y & 0xffff) << 16);
        ReleaseCapture();
        SendMessage(Handle, 0x00A1, new IntPtr(hitTest), new IntPtr(screenPoint)); // WM_NCLBUTTONDOWN
    }

    private void BeginWindowResize(string edge)
    {
        if (!HasResizeFrame || (ResizeMode != ResizeMode.CanResize && ResizeMode != ResizeMode.CanResizeWithGrip))
            return;
        int hitTest;
        switch (edge)
        {
            case "w": hitTest = 10; break; // HTLEFT
            case "e": hitTest = 11; break;
            case "n": hitTest = 12; break;
            case "nw": hitTest = 13; break;
            case "ne": hitTest = 14; break;
            case "s": hitTest = 15; break;
            case "sw": hitTest = 16; break;
            case "se": hitTest = 17; break; // HTBOTTOMRIGHT
            default: return;
        }
        BeginNonClientDrag(hitTest);
    }

    private void UpdateTitle(string value)
    {
        string clean = value == null ? "" : value.Trim();
        if (clean.Length > 60 || clean.IndexOfAny(new[] { '\r', '\n', '\0' }) >= 0)
            return;
        string name = IsOcr ? "AI截图OCR" : DefaultTitle;
        string identity = host.Quiet ? name + " · 隔离测试" : name;
        Title = clean.Length == 0 || clean == name ? identity : clean + " · " + identity;
    }

    private void ReadPlacement()
    {
#if DEBUG
        if (host.Quiet && !keepTestPlacement) return;
#endif
        if (!collapsed && presented && IsVisible && WindowState == WindowState.Normal && Handle != IntPtr.Zero)
            placement = WindowPlacement.Read(Handle) ?? placement;
    }

    private void RememberPlacement()
    {
        ReadPlacement();
        host.SavePlacement(placement, IsOcr);
    }

    private void BeforeClosing(object sender, CancelEventArgs args)
    {
        if (!host.Exiting && !retiring && (IsOcr ? host.OcrCount == 1 : host.ChatCount == 1) && (pageReady || !IsOcr))
        {
            args.Cancel = true;
            HideChat();
        }
        else if (!retiring)
            RememberPlacement();
    }

    private void AfterClosed(object sender, EventArgs args)
    {
        closing = true;
        if (browser != null)
            browser.Dispose();
        browser = null;
        host.Closed(this);
    }

    private void HideChat()
    {
        if (!presented)
            return;
        RememberPlacement();
        bool returnFocus = !host.Quiet && GetForegroundWindow() == Handle;
        presented = false;
        if (IsOcr) pendingWakes.Clear();
        Post(new { op = "hidden" });
        // Publish the logical transition before IsWindowVisible goes false.
        // A fast repeat wake can arrive while the low-memory call is running.
        host.Emit(new { @event = "hidden", window = Id, cleared = IsOcr });
        Hide();
        SetMemoryTarget(true);
        SetCollapsed(false);
        uint pid;
        if (returnFocus && sourceWindow != IntPtr.Zero && IsWindowVisible(sourceWindow)
            && GetWindowThreadProcessId(sourceWindow, out pid) != 0 && pid == sourcePid)
            SetForegroundWindow(sourceWindow);
        host.CheckUpdate();
    }

    private void Present(HostCommand command)
    {
        bool reopening = !presented;
        if (reopening || collapsed)
            SetCollapsed(false);
        sourceWindow = new IntPtr(command.sourceHandle);
        sourcePid = command.sourcePid;
        presented = true;
        host.CheckUpdate();
        SetMemoryTarget(false);
        if (WindowState == WindowState.Minimized)
            WindowState = WindowState.Normal;
        if (reopening && WindowState == WindowState.Normal) RestorePlacement();
        if (!IsVisible) Show();
        if (!host.Quiet)
        {
            ShowInTaskbar = true;
            Activate();
            if (browser != null)
                browser.Focus();
        }
        NotifyPresentedInput();
        host.Emit(new { @event = "visible", window = Id, seq = command.seq,
            focused = !host.Quiet && GetForegroundWindow() == Handle });
    }

    private void SetCollapsed(bool value)
    {
        if (value != collapsed)
        {
            if (value)
            {
                ReadPlacement();
                normalPlacement = placement;
                normalState = WindowState;
                if (WindowState == WindowState.Maximized)
                    WindowState = WindowState.Normal;
                normalHeight = Height;
                double width = ActualWidth > 0 ? ActualWidth : Width;
                collapsed = true;
                ResizeMode = ResizeMode.NoResize;
                chrome.ResizeBorderThickness = new Thickness(0);
                MinWidth = MaxWidth = width;
                MinHeight = MaxHeight = CompactHeight;
                Height = CompactHeight;
            }
            else
            {
                MaxWidth = MaxHeight = Double.PositiveInfinity;
                MinWidth = MinimumWindowWidth;
                MinHeight = MinimumWindowHeight;
                ResizeMode = ResizeMode.CanResize;
                chrome.ResizeBorderThickness = ResizeBorder;
                Height = normalHeight;
                if (normalState == WindowState.Maximized)
                    WindowState = normalState;
                placement = normalPlacement ?? placement;
                collapsed = false;
                ReadPlacement();
            }
            UpdateBrowserMargin();
        }
        Post(new { op = "collapsed", enabled = collapsed });
    }

    private void SetBackground(string value)
    {
        int rgb;
        if (value == null || value.Length != 7 || value[0] != '#' ||
            !Int32.TryParse(value.Substring(1), System.Globalization.NumberStyles.HexNumber, null, out rgb))
            return;
        background = System.Drawing.Color.FromArgb(255, (rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255);
        Background = new SolidColorBrush(Color.FromRgb(background.R, background.G, background.B));
        if (browser != null) browser.DefaultBackgroundColor = background;
    }

    private void SetMemoryTarget(bool hidden)
    {
        if (browser == null || browser.CoreWebView2 == null) return;
        try
        {
            browser.CoreWebView2.MemoryUsageTargetLevel = hidden ? CoreWebView2MemoryUsageTargetLevel.Low
                                                                  : CoreWebView2MemoryUsageTargetLevel.Normal;
        }
        catch (NotImplementedException) { }
        catch (InvalidOperationException) { }
        catch (COMException) { }
    }

    private void NotifyPresentedInput()
    {
        if (presented && pageReady && waitForPresentedInput)
        {
            waitForPresentedInput = false;
            Post(new { op = "presented" });
        }
    }

    private void ApplyPin()
    {
        if (host.Quiet)
            return;
        Topmost = pinned;
        if (Handle != IntPtr.Zero)
            SetWindowPos(Handle, new IntPtr(pinned ? -1 : -2), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010);
    }

    private async void LoadChat()
    {
        try
        {
            var environment = await host.EnvironmentForWindows();
            if (closing)
                return;
            var view = new WebView2 { DefaultBackgroundColor = background };
            browser = view;
            UpdateBrowserMargin();
            Content = view;
            await WindowHost.WithTimeout(view.EnsureCoreWebView2Async(environment));
            if (closing)
                return;
            if (!presented) Hide();
            var core = view.CoreWebView2;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultScriptDialogsEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            core.Settings.AreBrowserAcceleratorKeysEnabled = false;
            core.Settings.IsZoomControlEnabled = false;
            core.NavigationStarting += (s, e) =>
            {
                e.Cancel = !host.IsLocal(e.Uri, Id);
                if (!e.Cancel)
                    pageReady = false;
            };
            core.NewWindowRequested += (s, e) =>
            {
                e.Handled = true;
                Uri destination;
                if (e.IsUserInitiated && Uri.TryCreate(e.Uri, UriKind.Absolute, out destination)
                    && destination.Scheme == "https" && (destination.Host == "www.google.com" || destination.Host == "google.com"))
                    OpenExternal(destination.AbsoluteUri);
            };
            core.FrameNavigationStarting += (s, e) =>
            {
                Uri target;
                bool valid = Uri.TryCreate(e.Uri, UriKind.Absolute, out target);
                string suggestions = url.AbsolutePath + "suggestions/";
                e.Cancel = !valid || target.Scheme != url.Scheme || target.Host != url.Host
                    || target.Port != url.Port || !target.AbsolutePath.StartsWith(suggestions, StringComparison.Ordinal);
                if (e.Cancel && valid && e.IsUserInitiated && target.Scheme == "https"
                    && (target.Host == "www.google.com" || target.Host == "google.com"))
                    OpenExternal(target.AbsoluteUri);
            };
            core.DownloadStarting += (s, e) => e.Cancel = true;
            core.PermissionRequested += (s, e) => e.State = CoreWebView2PermissionState.Deny;
            core.WebMessageReceived += OnMessage;
            core.NavigationCompleted += (s, e) => host.StartupLog(e.IsSuccess ? "ready" : "navigation-failed", 1);
            core.Navigate(url.AbsoluteUri);
        }
        catch (Exception error)
        {
            if (closing)
                return;
            host.StartupLog("window-error", 1, error);
#if DEBUG
            if (host.Quiet) File.WriteAllText(Path.Combine(host.AppDirectory, "fixture-window-error.txt"), error.ToString());
#endif
            if (!host.Quiet && presented)
                MessageBox.Show(this, "窗口界面启动失败。错误代码 0x" + error.HResult.ToString("X8") + "。",
                    IsOcr ? "AI截图OCR" : DefaultTitle, MessageBoxButton.OK, MessageBoxImage.Error);
            if (host.Count == 1)
                host.Exit("failed");
            else
                Close();
        }
    }

    internal void Dispatch(HostCommand command)
    {
        if (closing)
            return;
        if (command.op == "wake")
        {
            pendingWakes[command.seq] = command;
            Present(command);
            Post(new { op = "wake", command.seq, command.context });
        }
        else if (command.op == "retire-ocr" && IsOcr)
        {
            if (!presented && CanReplace && !savingText)
            {
                retiring = true;
                Close();
            }
            else host.Emit(new { @event = "retire-deferred", window = Id });
        }
        else if (command.op == "image-action")
            UseImage(command.value, command.action);
        else if (command.op == "title")
            Post(new { op = "title", command.dialogue, command.value });
    }

    internal void SettingsChanged()
    {
        Post(new { op = "settings-changed" });
    }

    private void Post(object message)
    {
        if (pageReady && browser != null && host.IsLocal(browser.CoreWebView2.Source, Id))
            browser.CoreWebView2.PostWebMessageAsJson(json.Serialize(message));
    }

    private void OnMessage(object sender, CoreWebView2WebMessageReceivedEventArgs args)
    {
        if (closing || !host.IsLocal(args.Source, Id))
            return;
        HostCommand command;
        try { command = json.Deserialize<HostCommand>(args.WebMessageAsJson); }
        catch (ArgumentException) { return; }
        catch (InvalidOperationException) { return; }
        if (command == null)
            return;
        switch (command.op)
        {
            case "ready":
            case "state":
            case "applied":
                ApplyPageState(command);
                break;
            case "pin":
                pinned = command.enabled;
                ApplyPin();
                break;
            case "hide":
                if (!busy && !pinned)
                {
                    if (!IsOcr && host.ChatCount > 1 && !hasDraft && !hasOverlay && pendingWakes.Count == 0)
                        Close();
                    else HideChat();
                }
                break;
            case "collapse":
                if (presented) SetCollapsed(command.enabled);
                break;
            case "drag-window":
                BeginNonClientDrag(2); // HTCAPTION
                break;
            case "resize-window":
                BeginWindowResize(command.value);
                break;
            case "close":
                Close();
                break;
            case "minimize":
                if (IsOcr) WindowState = WindowState.Minimized;
                break;
            case "maximize":
                if (IsOcr) WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;
                break;
            case "save-text":
                if (IsOcr) Dispatcher.BeginInvoke(new Action(() => SaveText(command)));
                break;
            case "title":
                UpdateTitle(command.value);
                break;
            case "fork-wake":
                if (pendingWakes.Remove(command.seq))
                    host.Emit(new { @event = "fork-wake", window = Id, command.seq });
                break;
            case "appearance":
                SetBackground(command.background);
                break;
#if DEBUG
            case "fixture-show":
                if (host.Quiet)
                {
                    keepTestPlacement = command.enabled;
                    if (!command.enabled) RestorePlacement();
                }
                break;
            case "fixture-geometry":
                if (host.Quiet)
                {
                    var actual = browser.DefaultBackgroundColor;
                    Post(new { op = "fixture-geometry", width = ActualWidth, height = ActualHeight, hwnd = Handle.ToInt64(),
                        x = placement.X, y = placement.Y,
                        resize = ResizeMode.ToString(), minWidth = MinWidth, maxWidth = Double.IsInfinity(MaxWidth) ? -1 : MaxWidth,
                        margin = browser.Margin.Left, resizeBorder = chrome.ResizeBorderThickness.Left,
                        background = String.Format("#{0:X2}{1:X2}{2:X2}", actual.R, actual.G, actual.B),
                        memory = browser.CoreWebView2.MemoryUsageTargetLevel.ToString(),
                        browserPid = browser.CoreWebView2.BrowserProcessId });
                }
                break;
#endif
            case "exit":
                host.Exit("exit");
                break;
            case "new-window":
                host.Emit(new { @event = "new-window", window = Id });
                break;
            case "presented-ready":
                host.Emit(new { @event = "presented-ready", window = Id, command.inputReady });
                break;
            case "copy":
                if (!host.Quiet && !String.IsNullOrEmpty(command.value))
                {
                    try { Clipboard.SetText(command.value); }
                    catch (ExternalException) { }
                }
                break;
            case "source":
                OpenExternal(command.value);
                break;
            case "image-action":
                if (command.action == "copy" || command.action == "save")
                    host.Emit(new { @event = "image-action", window = Id, command.id, command.action });
                break;
        }
    }

    private void ApplyPageState(HostCommand command)
    {
        if (busy != command.busy || hasDraft != command.hasDraft || hasOverlay != command.overlay)
            host.Emit(new { @event = "state", window = Id, command.busy, command.hasDraft, command.overlay });
        busy = command.busy;
        hasDraft = command.hasDraft;
        hasOverlay = command.overlay;
        if (command.op == "ready")
        {
            pageReady = true;
            if (!presented) Hide();
            SetMemoryTarget(!presented || WindowState == WindowState.Minimized);
            Post(new { op = "window", pinned });
            if (IsOcr) Post(new { op = "window-state", maximized = WindowState == WindowState.Maximized });
            host.Emit(new { @event = "ready", window = Id });
            foreach (var wake in pendingWakes.Values)
                Post(new { op = "wake", wake.seq, wake.context });
            NotifyPresentedInput();
        }
        if (command.op == "applied")
        {
            pendingWakes.Remove(command.seq);
            host.Emit(new { @event = "applied", window = Id, command.seq, command.inputReady });
        }
        host.CheckUpdate();
    }

    private void OpenExternal(string value)
    {
        if (host.Quiet)
            return;
        Uri uri;
        if (Uri.TryCreate(value, UriKind.Absolute, out uri) && (uri.Scheme == "https" || uri.Scheme == "http")
            && uri.UserInfo.Length == 0 && !String.IsNullOrEmpty(uri.Host))
        {
            try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); }
            catch (Win32Exception) { }
        }
    }

    private void SaveText(HostCommand command)
    {
        string extension = command.action;
        if (closing || savingText || (extension != "md" && extension != "txt") || command.value == null || command.value.Length > 650000)
            return;
        savingText = true;
        try
        {
            string file;
#if DEBUG
            if (host.Quiet && !File.Exists(Path.Combine(host.AppDirectory, "fixture-native-save")))
                file = Path.Combine(host.AppDirectory, "fixture-save-" + Id + "." + extension);
            else
#endif
            {
                var save = new SaveFileDialog { Title = "保存 OCR 结果", AddExtension = true, DefaultExt = "." + extension,
                    FileName = "AI截图OCR", Filter = extension == "md" ? "Markdown 文档|*.md" : "纯文本|*.txt" };
                if (save.ShowDialog(this) != true)
                {
                    Post(new { op = "save-result", cancelled = true });
                    return;
                }
                file = save.FileName;
            }
            File.WriteAllText(file, command.value, new UTF8Encoding(false));
            Post(new { op = "save-result", ok = true, name = Path.GetFileName(file) });
        }
        catch (IOException) { Post(new { op = "save-result", ok = false }); }
        catch (UnauthorizedAccessException) { Post(new { op = "save-result", ok = false }); }
        catch (InvalidOperationException) { Post(new { op = "save-result", ok = false }); }
        catch (Win32Exception) { Post(new { op = "save-result", ok = false }); }
        finally { savingText = false; }
    }

    private void UseImage(string path, string action)
    {
        try
        {
            if (String.IsNullOrEmpty(path))
                throw new FileNotFoundException();
            path = Path.GetFullPath(path);
            if (!String.Equals(Path.GetDirectoryName(path), Path.Combine(host.AppDirectory, "generated"), StringComparison.OrdinalIgnoreCase)
                || !String.Equals(Path.GetExtension(path), ".png", StringComparison.OrdinalIgnoreCase))
                throw new IOException();
            if (action == "copy")
            {
                var image = new BitmapImage();
                image.BeginInit();
                image.CacheOption = BitmapCacheOption.OnLoad;
                image.UriSource = new Uri(path);
                image.EndInit();
                if (host.Quiet)
                {
                    var encoder = new PngBitmapEncoder();
                    encoder.Frames.Add(BitmapFrame.Create(image));
                    using (var output = File.Create(Path.Combine(host.AppDirectory, "fixture-clipboard.png")))
                        encoder.Save(output);
                }
                else
                    Clipboard.SetImage(image);
                Post(new { op = "notice", text = "已复制图片" });
            }
            else if (action == "save")
            {
                string destination;
                if (host.Quiet)
                    destination = Path.Combine(host.AppDirectory, "fixture-save.png");
                else
                {
                    var picker = new SaveFileDialog {
                        DefaultExt = ".png", AddExtension = true, OverwritePrompt = true,
                        Filter = "PNG 图片 (*.png)|*.png", FileName = "AI小窗-图片.png",
                    };
                    if (picker.ShowDialog(this) != true)
                        return;
                    destination = picker.FileName;
                }
                File.Copy(path, destination, true);
                Post(new { op = "notice", text = "已保存图片" });
            }
        }
        catch (Exception)
        {
            Post(new { op = "notice", text = "图片已清理或操作失败。", error = true });
        }
    }
}
