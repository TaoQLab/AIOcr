using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;

internal static class WindowPlacement
{
    [StructLayout(LayoutKind.Sequential)]
    internal struct Rect
    {
        internal int Left, Top, Right, Bottom;
        internal int Width { get { return Right - Left; } }
        internal int Height { get { return Bottom - Top; } }
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MonitorInfo
    {
        internal int Size;
        internal Rect Monitor, Work;
        internal uint Flags;
    }

    internal sealed class Bounds
    {
        public int X { get; set; }
        public int Y { get; set; }
        public int Width { get; set; }
        public int Height { get; set; }
        public int Dpi { get; set; }
    }

    internal sealed class Screen
    {
        internal Rect Work;
        internal int Dpi;
        internal bool Primary;
    }

    private delegate bool MonitorCallback(IntPtr monitor, IntPtr dc, IntPtr rect, IntPtr data);

    [DllImport("user32.dll")]
    private static extern bool EnumDisplayMonitors(IntPtr dc, IntPtr clip, MonitorCallback callback, IntPtr data);

    [DllImport("user32.dll", EntryPoint = "GetMonitorInfoW")]
    private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);

    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr window, out Rect rect);

    [DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr window);

    [DllImport("shcore.dll")]
    private static extern int GetDpiForMonitor(IntPtr monitor, int type, out uint x, out uint y);

    internal static Bounds Read(IntPtr window)
    {
        Rect rect;
        if (!GetWindowRect(window, out rect) || rect.Width < 100 || rect.Height < 100)
            return null;
        var dpi = GetDpiForWindow(window);
        return new Bounds {
            X = rect.Left, Y = rect.Top, Width = rect.Width, Height = rect.Height,
            Dpi = dpi > 0 ? (int)dpi : 96
        };
    }

    internal static Bounds Load(string path)
    {
        if (String.IsNullOrEmpty(path) || !File.Exists(path))
            return null;
        try
        {
            var bounds = new JavaScriptSerializer().Deserialize<Bounds>(File.ReadAllText(path));
            if (bounds == null || bounds.Width < 100 || bounds.Width > 20000
                || bounds.Height < 100 || bounds.Height > 20000
                || Math.Abs((long)bounds.X) > 100000 || Math.Abs((long)bounds.Y) > 100000
                || bounds.Dpi < 48 || bounds.Dpi > 768)
                return null;
            return bounds;
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (InvalidOperationException) { }
        catch (ArgumentException) { }
        return null;
    }

    internal static void Save(string path, Bounds bounds)
    {
        if (String.IsNullOrEmpty(path) || bounds == null)
            return;
        string staged = path + "." + Guid.NewGuid().ToString("N");
        try
        {
            File.WriteAllText(staged, new JavaScriptSerializer().Serialize(bounds));
            if (File.Exists(path))
                File.Replace(staged, path, null);
            else
                File.Move(staged, path);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        finally
        {
            try { if (File.Exists(staged)) File.Delete(staged); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    internal static Bounds Fit(Bounds saved, List<Screen> screens)
    {
        if (saved == null || screens.Count == 0)
            return null;
        Screen screen = screens[0];
        int largest = 0;
        foreach (var option in screens)
        {
            var work = option.Work;
            int overlapWidth = Math.Max(0, Math.Min(saved.X + saved.Width, work.Right) - Math.Max(saved.X, work.Left));
            int overlapHeight = Math.Max(0, Math.Min(saved.Y + saved.Height, work.Bottom) - Math.Max(saved.Y, work.Top));
            int area = overlapWidth * overlapHeight;
            if (area > largest || (largest == 0 && option.Primary))
                screen = option;
            largest = Math.Max(largest, area);
        }
        var target = screen.Work;
        double factor = (double)screen.Dpi / saved.Dpi;
        int width = Math.Min(target.Width, (int)Math.Round(saved.Width * factor));
        int height = Math.Min(target.Height, (int)Math.Round(saved.Height * factor));
        return new Bounds {
            X = largest == 0 ? target.Left + (target.Width - width) / 2
                : Math.Max(target.Left, Math.Min(saved.X, target.Right - width)),
            Y = largest == 0 ? target.Top + (target.Height - height) / 2
                : Math.Max(target.Top, Math.Min(saved.Y, target.Bottom - height)),
            Width = width, Height = height, Dpi = screen.Dpi
        };
    }

    internal static Bounds FitToDesktop(Bounds saved)
    {
        if (saved == null)
            return null;
        var screens = new List<Screen>();
        EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (monitor, dc, rect, data) =>
        {
            var info = new MonitorInfo { Size = Marshal.SizeOf(typeof(MonitorInfo)) };
            if (GetMonitorInfo(monitor, ref info))
            {
                uint x, y;
                var dpi = GetDpiForMonitor(monitor, 0, out x, out y) == 0 && x > 0 ? (int)x : 96;
                screens.Add(new Screen { Work = info.Work, Dpi = dpi, Primary = (info.Flags & 1) != 0 });
            }
            return true;
        }, IntPtr.Zero);
        return Fit(saved, screens);
    }
}
