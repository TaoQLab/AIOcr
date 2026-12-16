// Bounded, single-frame region capture. Only selected rectangles are staged.
// No clipboard writes, synthetic input, background screenshots or global hooks.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

internal sealed class CaptureError : Exception
{
    internal CaptureError(string message) : base(message) { }
}

internal sealed class CaptureBatch : IDisposable
{
    internal const int Limit = 10;
    private const int Maximum = 12 * 1024 * 1024;
    private readonly Bitmap frame;
    private readonly Rectangle[] areas;
    private readonly string[] files;

    private CaptureBatch(Bitmap source, Rectangle[] selection, string[] paths)
    {
        frame = source;
        areas = selection;
        files = paths;
    }

    internal static CaptureBatch Snapshot(Bitmap source, Rectangle[] selection)
    {
        var bounds = new Rectangle(Point.Empty, source.Size);
        CheckCount(selection.Length);
        foreach (Rectangle area in selection)
            if (area.Width <= 0 || area.Height <= 0 || !bounds.Contains(area))
                throw new CaptureError("选区超出屏幕，请重新框选。");
        return new CaptureBatch(source, selection, null);
    }

    internal static CaptureBatch LocalFiles(string[] paths)
    {
        CheckCount(paths.Length);
        return new CaptureBatch(null, null, paths);
    }

    private static void CheckCount(int count)
    {
        if (count < 1 || count > Limit) throw new CaptureError("一次可识别 1 至 10 张图片。");
    }

    internal static CaptureBatch FromClipboard()
    {
        // Take a snapshot on the STA thread before queueing the disk write.
        if (Clipboard.ContainsFileDropList())
        {
            var names = Clipboard.GetFileDropList();
            var paths = new string[names.Count];
            names.CopyTo(paths, 0);
            return LocalFiles(paths);
        }
        if (Clipboard.ContainsImage())
        {
            using (var source = Clipboard.GetImage())
            {
                if (source != null && source.Width * (long)source.Height <= 75000000)
                    return Snapshot(new Bitmap(source), new[] { new Rectangle(Point.Empty, source.Size) });
            }
        }
        throw new CaptureError("剪贴板里没有可用的图片或图片文件。");
    }

    internal static CaptureBatch ChooseFiles()
    {
        using (var picker = new OpenFileDialog())
        {
            picker.Title = "选择本地图片 · AI截图OCR";
            picker.Filter = "图片文件|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif";
            picker.Multiselect = true;
            picker.RestoreDirectory = true;
            picker.CheckFileExists = true;
            return picker.ShowDialog() == DialogResult.OK ? LocalFiles(picker.FileNames) : null;
        }
    }

    private static void CheckSize(long size, ref long total)
    {
        total += size;
        if (size <= 0 || size > Maximum || total > 3L * Maximum)
            throw new CaptureError("图片每张最多 12 MiB，合计最多 36 MiB。请缩小范围或分批识别。");
    }

    private static void StageFile(string path, string target, ref long total)
    {
        string full = Path.GetFullPath(path);
        if (!Path.IsPathRooted(path) || full.Length < 4 || full[1] != ':' ||
            new DriveInfo(full.Substring(0, 3)).DriveType == DriveType.Network ||
            (File.GetAttributes(full) & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0)
            throw new CaptureError("请选择本地图片文件，网络路径或快捷方式不受支持。");
        switch (Path.GetExtension(full).ToLowerInvariant())
        {
            case ".png": case ".jpg": case ".jpeg": case ".webp": case ".bmp": case ".gif":
                break;
            default:
                throw new CaptureError("支持 PNG、JPEG、WebP、BMP 和 GIF 图片。");
        }
        using (var input = File.OpenRead(full))
        {
            CheckSize(input.Length, ref total);
            using (var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                input.CopyTo(output);
        }
    }

    private static bool Blank(Bitmap image)
    {
        // Scan the full raster only for nearly blank captures. A dark theme or
        // very small text must not be misclassified as a protected black frame.
        for (int y = 0; y < image.Height; y += Math.Max(1, image.Height / 12))
            for (int x = 0; x < image.Width; x += Math.Max(1, image.Width / 12))
                if ((image.GetPixel(x, y).ToArgb() & 0xffffff) != 0) return false;
        var data = image.LockBits(new Rectangle(Point.Empty, image.Size), ImageLockMode.ReadOnly, PixelFormat.Format24bppRgb);
        try
        {
            var row = new byte[3 * image.Width];
            for (int y = 0; y < image.Height; y++)
            {
                Marshal.Copy(IntPtr.Add(data.Scan0, y * data.Stride), row, 0, row.Length);
                for (int i = 0; i < row.Length; i++) if (row[i] != 0) return false;
            }
            return true;
        }
        finally { image.UnlockBits(data); }
    }

    private void StageArea(Rectangle area, string target, ref long total)
    {
        // For very large rectangles the service would reduce the long side to
        // 2048 anyway. Bound the primary PNG before serializing it to disk.
        double zoom = area.Width * (long)area.Height > 3900000 ? 2048.0 / Math.Max(area.Width, area.Height) : 1;
        zoom = Math.Min(1, zoom);
        var size = new Size(Math.Max(1, (int)Math.Round(area.Width * zoom)), Math.Max(1, (int)Math.Round(area.Height * zoom)));
        using (var image = new Bitmap(size.Width, size.Height, PixelFormat.Format24bppRgb))
        {
            using (var g = Graphics.FromImage(image))
            {
                g.Clear(Color.White);
                if (zoom < 1)
                {
                    g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                    g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                }
                g.DrawImage(frame, new Rectangle(Point.Empty, size), area, GraphicsUnit.Pixel);
            }
            if (Blank(image)) throw new CaptureError("选区为全黑，可能受到屏幕保护。请重新截图或改用本地图片。");
            using (var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                image.Save(output, ImageFormat.Png);
                CheckSize(output.Length, ref total);
            }
        }
    }

    internal string Stage(string home)
    {
        string sessions = Path.Combine(home, "ocr-sessions");
        Directory.CreateDirectory(sessions);
        if ((File.GetAttributes(sessions) & FileAttributes.ReparsePoint) != 0)
            throw new CaptureError("截图缓存目录不可用，请检查目录权限。");
        string id = Guid.NewGuid().ToString("N");
        string folder = Path.Combine(sessions, id);
        Directory.CreateDirectory(folder);
        try
        {
            long total = 0;
            int count = files != null ? files.Length : areas.Length;
            for (int i = 0; i < count; ++i)
            {
                string target = Path.Combine(folder, (i + 1).ToString("00") + ".capture");
                if (files != null) StageFile(files[i], target, ref total);
                else StageArea(areas[i], target, ref total);
            }
            return id;
        }
        catch { Discard(home, id); throw; }
    }

    internal static void Discard(string home, string id)
    {
        Guid parsed;
        if (!Guid.TryParseExact(id, "N", out parsed)) return;
        try
        {
            string sessions = Path.Combine(home, "ocr-sessions");
            string folder = Path.Combine(sessions, id);
            if ((File.GetAttributes(sessions) & FileAttributes.ReparsePoint) != 0 ||
                (File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0) return;
            for (int i = 1; i <= Limit; ++i) File.Delete(Path.Combine(folder, i.ToString("00") + ".capture"));
            Directory.Delete(folder, false);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    public void Dispose() { if (frame != null) frame.Dispose(); }
}

internal sealed class CaptureOverlay : Form
{
    private readonly Rectangle desktop;
    private readonly Bitmap frame;
    private readonly bool multiple;
    private readonly List<Rectangle> regions = new List<Rectangle>();
    private readonly int scale;
    private readonly Font uiFont;
    private readonly Rectangle activeScreen;
    private Point origin;
    private Rectangle selection;
    private bool dragging;
    private static readonly Color Blue = Color.FromArgb(77, 107, 254);

    [DllImport("user32.dll")] private static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] private static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int w, int h, uint flags);
    [DllImport("dwmapi.dll")] private static extern int DwmFlush();
    [DllImport("user32.dll")] private static extern IntPtr MonitorFromPoint(Point point, uint flag);
    [DllImport("shcore.dll")] private static extern int GetDpiForMonitor(IntPtr mon, int mode, out uint x, out uint y);

    internal static void EnableDpi()
    {
        try { if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetProcessDPIAware(); }
        catch (EntryPointNotFoundException) { SetProcessDPIAware(); }
    }

    internal static CaptureBatch SelectArea(bool multiple)
    {
        var bounds = SystemInformation.VirtualScreen;
        if (bounds.Width <= 0 || bounds.Height <= 0 || bounds.Width * (long)bounds.Height > 75000000)
            throw new CaptureError("桌面尺寸不适合框选，请改用系统截图后从剪贴板识别。");
        // Close the tray menu and let the compositor paint the unobstructed desktop.
        DwmFlush();
        var image = new Bitmap(bounds.Width, bounds.Height, PixelFormat.Format32bppRgb);
        bool transferred = false;
        try
        {
            using (var g = Graphics.FromImage(image))
                g.CopyFromScreen(bounds.Location, Point.Empty, bounds.Size, CopyPixelOperation.SourceCopy);
            using (var form = new CaptureOverlay(image, bounds, multiple))
            {
                if (form.ShowDialog() != DialogResult.OK || form.regions.Count == 0) return null;
                var batch = CaptureBatch.Snapshot(image, form.regions.ToArray());
                transferred = true;
                return batch;
            }
        }
        finally { if (!transferred) image.Dispose(); }
    }

    private CaptureOverlay(Bitmap image, Rectangle bounds, bool continuous)
    {
        desktop = bounds;
        frame = image;
        multiple = continuous;
        StartPosition = FormStartPosition.Manual;
        FormBorderStyle = FormBorderStyle.None;
        AutoScaleMode = AutoScaleMode.None;
        ShowInTaskbar = false;
        TopMost = true;
        Text = "AI截图OCR · 区域选择";
        Cursor = Cursors.Cross;
        KeyPreview = true;
        var point = Cursor.Position;
        activeScreen = Screen.FromPoint(point).Bounds;
        activeScreen.Offset(-desktop.Left, -desktop.Top);
        uint x, y;
        scale = GetDpiForMonitor(MonitorFromPoint(point, 2), 0, out x, out y) == 0 && x >= 144 ? 2 : 1;
        uiFont = new Font("Microsoft YaHei UI", 13 * scale, FontStyle.Regular, GraphicsUnit.Pixel);
        SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
        Bounds = bounds;
    }

    protected override void OnShown(EventArgs e)
    {
        // Use physical virtual-screen coordinates even when the monitor nearest
        // the top-left corner has a different DPI from the primary monitor.
        base.OnShown(e);
        SetWindowPos(Handle, new IntPtr(-1), desktop.X, desktop.Y, desktop.Width, desktop.Height, 0x0040);
        if (Bounds != desktop)
        {
            DialogResult = DialogResult.Cancel;
            return;
        }
        Activate();
        Focus();
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == 0x02E0) return; // Do not scale the frozen, physical-pixel frame.
        if (m.Msg == 0x007E) { DialogResult = DialogResult.Cancel; return; }
        base.WndProc(ref m);
    }

    protected override void OnDeactivate(EventArgs e)
    {
        if (Visible && DialogResult == DialogResult.None) DialogResult = DialogResult.Cancel;
        base.OnDeactivate(e);
    }

    internal static Rectangle DragBounds(Point a, Point b, Size size)
    {
        return Rectangle.Intersect(new Rectangle(Point.Empty, size),
            Rectangle.FromLTRB(Math.Min(a.X, b.X), Math.Min(a.Y, b.Y), Math.Max(a.X, b.X) + 1, Math.Max(a.Y, b.Y) + 1));
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        if (e.Button == MouseButtons.Right) { DialogResult = DialogResult.Cancel; return; }
        if (e.Button != MouseButtons.Left) return;
        dragging = true;
        origin = e.Location;
        Capture = true;
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (!dragging) return;
        var current = DragBounds(origin, e.Location, frame.Size);
        var damage = selection.IsEmpty ? current : Rectangle.Union(current, selection);
        selection = current;
        Invalidate(Rectangle.Inflate(damage, 5, 5));
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        if (e.Button != MouseButtons.Left || !dragging) return;
        dragging = false;
        Capture = false;
        var current = DragBounds(origin, e.Location, frame.Size);
        selection = Rectangle.Empty;
        if (current.Width >= 3 && current.Height >= 3)
        {
            regions.Add(current);
            if (!multiple || regions.Count >= CaptureBatch.Limit) DialogResult = DialogResult.OK;
        }
        Invalidate();
    }

    protected override void OnKeyDown(KeyEventArgs e)
    {
        if (e.KeyCode == Keys.Escape || e.KeyCode == Keys.Enter)
            DialogResult = multiple && regions.Count > 0 ? DialogResult.OK : DialogResult.Cancel;
        else if (e.KeyCode == Keys.Back && !dragging && regions.Count > 0)
        {
            regions.RemoveAt(regions.Count - 1);
            Invalidate();
        }
        else { base.OnKeyDown(e); return; }
        e.Handled = e.SuppressKeyPress = true;
    }

    protected override void OnPaintBackground(PaintEventArgs e) { }

    protected override void OnPaint(PaintEventArgs e)
    {
        var g = e.Graphics;
        var clip = Rectangle.Intersect(e.ClipRectangle, new Rectangle(Point.Empty, frame.Size));
        if (clip.IsEmpty) return;
        g.DrawImage(frame, clip, clip, GraphicsUnit.Pixel);
        using (var dim = new SolidBrush(Color.FromArgb(95, 9, 19, 42)))
            g.FillRectangle(dim, clip);
        using (var edge = new Pen(Blue, 2 * scale))
        using (var fill = new SolidBrush(Blue))
        {
            for (int i = 0; i <= regions.Count; ++i)
            {
                var rect = i == regions.Count ? selection : regions[i];
                if (rect.Width <= 0 || rect.Height <= 0 || !rect.IntersectsWith(clip)) continue;
                g.DrawImage(frame, rect, rect, GraphicsUnit.Pixel);
                g.DrawRectangle(edge, rect);
                if (multiple && i < regions.Count)
                {
                    var badge = new Rectangle(rect.X, rect.Y, 21 * scale, 21 * scale);
                    g.FillRectangle(fill, badge);
                    TextRenderer.DrawText(g, (i + 1).ToString(), uiFont, badge, Color.White,
                        TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
                }
            }
        }
        if (dragging || !selection.IsEmpty) return;
        string hint = multiple ? "连续框选  " + regions.Count + "/10     退格撤回     Esc 完成     右键取消" : "拖动框选识别区域     Esc 取消";
        var label = TextRenderer.MeasureText(g, hint, uiFont);
        var pill = new Rectangle(activeScreen.Left + (activeScreen.Width - label.Width) / 2 - 10 * scale,
            activeScreen.Top + 28 * scale, label.Width + 20 * scale, label.Height + 12 * scale);
        using (var brush = new SolidBrush(Color.FromArgb(234, 15, 23, 42)))
            g.FillRectangle(brush, pill);
        TextRenderer.DrawText(g, hint, uiFont, pill, Color.White,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing && uiFont != null) uiFont.Dispose();
        base.Dispose(disposing);
    }
}
