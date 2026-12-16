using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class Setup
{
    const string Name = "AI截图OCR";
    const string Inventory = ".aiocr-installed";
    const string ProductKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\AIOcr.Desktop";
    const string Startup = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const string Engine = @"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    static readonly StringComparer Same = StringComparer.OrdinalIgnoreCase;
#if TEST_INSTALL
    static readonly string Local = Path.Combine(Package.TestPath, "Local");
    static readonly string Temp = Path.Combine(Package.TestPath, "Temp");
    static readonly string[] Folders = { Path.Combine(Package.TestPath, "Desktop"), Path.Combine(Package.TestPath, "Menu") };
#else
    static readonly string Local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
    static readonly string Temp = Path.GetTempPath();
    static readonly string[] Folders = {
        Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
        Environment.GetFolderPath(Environment.SpecialFolder.Programs)
    };
#endif
    static readonly string Parent = Path.Combine(Local, "Programs");
    static readonly string Home = Path.Combine(Parent, "AIOcr");
    static readonly string App = Path.Combine(Home, "AIOcr.exe");
    static readonly string Remove = Path.Combine(Home, "Uninstall.exe");
    static bool quiet;

    static bool Ask(string message)
    {
        return quiet || MessageBox.Show(message, Name, MessageBoxButtons.YesNo, MessageBoxIcon.Question) == DialogResult.Yes;
    }

    static int Fail(string message)
    {
#if TEST_INSTALL
        File.WriteAllText(Path.Combine(Package.TestPath, "error.txt"), message);
#endif
        if (!quiet) MessageBox.Show(message, Name, MessageBoxButtons.OK, MessageBoxIcon.Warning);
        return 1;
    }

    static bool Require(bool ok, string name, string url)
    {
        if (ok) return true;
        if (!quiet && Ask("安装 AI截图OCR 需要 " + name + "。\n\n要打开微软官方下载页吗？完成后请重新运行本安装包。"))
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        return false;
    }

    static bool Ready()
    {
        bool web = false;
        foreach (string prefix in new[] { @"HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node\", @"HKEY_CURRENT_USER\Software\" })
        {
            Version version;
            if (Version.TryParse(Registry.GetValue(prefix + Engine, "pv", "") as string, out version)
                && version.Major > 0) web = true;
        }
#if TEST_INSTALL
        if (File.Exists(Path.Combine(Package.TestPath, "missing-runtime"))) web = false;
#endif
        int net = Convert.ToInt32(Registry.GetValue(
            @"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full", "Release", 0));
        return Require(net >= 528040, ".NET Framework 4.8", "https://dotnet.microsoft.com/download/dotnet-framework/net48")
            && Require(web, "Microsoft Edge WebView2 Runtime", "https://developer.microsoft.com/microsoft-edge/webview2/#download");
    }

    static string ComputeHash(string path)
    {
        using (var sha = SHA256.Create())
        using (var input = File.OpenRead(path))
            return BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
    }

    static void NoLink(string path)
    {
        try
        {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("程序目录中存在重定向，操作已取消。\n" + path);
        }
        catch (FileNotFoundException) { }
        catch (DirectoryNotFoundException) { }
    }

    static string Under(string root, string name)
    {
        string path = root;
        foreach (string piece in name.Split('/'))
        {
            if (String.IsNullOrWhiteSpace(piece) || piece.EndsWith(".") || piece.EndsWith(" ") ||
                piece.IndexOfAny(Path.GetInvalidFileNameChars()) != -1)
                throw new InvalidDataException("程序文件名无效。");
            path = Path.Combine(path, piece);
            NoLink(path);
        }
        if (!Path.GetFullPath(path).StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("程序文件位置超出安装目录。");
        return path;
    }

    static Dictionary<string, string> Manifest(string folder)
    {
        var records = new Dictionary<string, string>(Same);
        var path = Under(folder, Inventory);
        if (!File.Exists(path))
        {
            if (Directory.Exists(folder) && Directory.EnumerateFileSystemEntries(folder).Any())
                throw new IOException("已有同名目录，未找到安装清单。为保留原文件，操作已取消。\n" + folder);
            return records;
        }
        var lines = File.ReadAllLines(path);
        if (lines.Length < 3 || lines[0] != "AIOcr-v1")
            throw new InvalidDataException("安装清单无效。");
        foreach (var line in lines.Skip(1))
        {
            if (line.Length < 66 || line[64] != '\t' || !Regex.IsMatch(line.Substring(0,64), "^[0-9a-f]{64}$"))
                throw new InvalidDataException("安装清单已损坏。");
            string name = line.Substring(65);
            Under(folder, name);
            records.Add(name, line.Substring(0, 64));
        }
        if (!records.ContainsKey("AIOcr.exe") || !records.ContainsKey("Uninstall.exe"))
            throw new InvalidDataException("安装清单不完整。");
        records.Add(Inventory, ComputeHash(path));
        return records;
    }

    static bool Running()
    {
        foreach (string name in new[] { "AIOcr", "pythonw", "AskAiHost" })
            foreach (var process in Process.GetProcessesByName(name))
                using (process)
                {
                    try
                    {
                        if (process.MainModule.FileName.StartsWith(Home + "\\", StringComparison.OrdinalIgnoreCase))
                            return true;
                    }
                    catch (InvalidOperationException) { }
                    catch (System.ComponentModel.Win32Exception) { }
                }
        return false;
    }

    static void Stop(Dictionary<string, string> previous)
    {
        if (!Running()) return;
        bool stopped = false;
        if (previous.ContainsKey("AIOcr.exe") && File.Exists(App) && ComputeHash(App) == previous["AIOcr.exe"])
            using (var process = Process.Start(new ProcessStartInfo(App, "--exit")
                { WorkingDirectory = Home, UseShellExecute = false, CreateNoWindow = true }))
                stopped = process.WaitForExit(13000) && process.ExitCode == 0;
        if (stopped)
            for (int i = 0; i < 30 && Running(); i++) Thread.Sleep(100);
        if (Running())
            throw new IOException("AI截图OCR 仍在运行。请先保存正在编辑的识别结果，关闭工具窗口并退出托盘后重试。");
    }

    static void Move(string source, string destination, string name)
    {
        string from = Under(source, name), to = Under(destination, name);
        Directory.CreateDirectory(Path.GetDirectoryName(to));
        File.Move(from, to);
    }

    static void Prune(string folder, string name)
    {
        var path = Path.GetDirectoryName(Under(folder, name));
        while (!Same.Equals(path, folder))
        {
            if (!Directory.Exists(path) || Directory.EnumerateFileSystemEntries(path).Any()) break;
            Directory.Delete(path);
            path = Path.GetDirectoryName(path);
        }
    }

    static void EmptyFolder(string folder)
    {
        if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
    }

    static void Shortcut(bool install)
    {
        foreach (string folder in Folders)
        {
            if (String.IsNullOrEmpty(folder)) continue;
            var path = Path.Combine(folder, Name + ".lnk");
            if (!install && !File.Exists(path)) continue;
            if (install) Directory.CreateDirectory(folder);
            NoLink(path);
            dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell", true));
            dynamic shortcut = shell.CreateShortcut(path);
            if (File.Exists(path) && !Same.Equals((string)shortcut.TargetPath, App)) continue;
            if (!install) File.Delete(path);
            else
            {
                shortcut.TargetPath = App;
                shortcut.WorkingDirectory = Home;
                shortcut.Arguments = "";
                shortcut.Description = Name;
                shortcut.IconLocation = App + ",0";
                shortcut.Save();
            }
        }
    }

    static void Register(bool install, int size)
    {
        var autorun = "\"" + App + "\" --background";
#if TEST_INSTALL
        var marker = Path.Combine(Package.TestPath, "installed.txt");
        var run = Path.Combine(Package.TestPath, "startup.txt");
        if (install) File.WriteAllText(marker, Package.Version);
        else
        {
            File.Delete(marker);
            if (File.Exists(run) && Same.Equals(File.ReadAllText(run), autorun)) File.Delete(run);
        }
#else
        if (install)
            using (var key = Registry.CurrentUser.CreateSubKey(ProductKey))
            {
                key.SetValue("DisplayName", Name);
                key.SetValue("DisplayVersion", Package.Version);
                key.SetValue("DisplayIcon", App);
                key.SetValue("InstallLocation", Home);
                key.SetValue("UninstallString", "\"" + Remove + "\"");
                key.SetValue("QuietUninstallString", "\"" + Remove + "\" --quiet");
                key.SetValue("NoModify", 1);
                key.SetValue("NoRepair", 1);
                key.SetValue("EstimatedSize", size);
            }
        else
        {
            using (var run = Registry.CurrentUser.OpenSubKey(Startup, true))
                if (run != null && Same.Equals(run.GetValue("AIOcr") as string, autorun))
                    run.DeleteValue("AIOcr", false);
            if (Same.Equals(Registry.GetValue("HKEY_CURRENT_USER\\" + ProductKey, "InstallLocation", null) as string, Home))
                Registry.CurrentUser.DeleteSubKey(ProductKey, false);
        }
#endif
    }

    // Only files matching the old inventory are moved. Changes can roll back
    // without deleting unknown or user-modified files in the program folder.
    static void Replace(string stage)
    {
        bool install = stage != null;
        var old = Manifest(Home);
        if (!install && old.Count == 0) return;
        var incoming = install ? Manifest(stage) : new Dictionary<string, string>(Same);
        var owned = old.Keys.Where(k => File.Exists(Under(Home, k)) && ComputeHash(Under(Home, k)) == old[k]).ToList();
        var safe = new HashSet<string>(owned, Same);
        long size = 0;
        foreach (var item in incoming)
        {
            var path = Under(Home, item.Key);
            if (Directory.Exists(path) || (File.Exists(path) && !safe.Contains(item.Key)))
                throw new IOException("检测到同名文件或本地修改，已保留原文件。请移走该文件后重试。\n" + path);
            var source = Under(stage, item.Key);
            if (ComputeHash(source) != item.Value) throw new InvalidDataException("安装包校验失败。");
            size += new FileInfo(source).Length;
        }
        Stop(old);
        var backup = Path.Combine(Parent, "AIOcr-backup-" + Guid.NewGuid().ToString("N"));
        var moved = new List<string>();
        var added = new List<string>();
        Directory.CreateDirectory(backup);
        try
        {
            foreach (string name in owned)
            {
                Move(Home, backup, name);
                moved.Add(name);
            }
            foreach (string name in incoming.Keys)
            {
                Move(stage, Home, name);
                added.Add(name);
            }
            Register(install, (int)(size / 1024));
        }
        catch
        {
            foreach (string name in added) Move(Home, stage, name);
            foreach (string name in moved) Move(backup, Home, name);
            EmptyFolder(backup);
            throw;
        }
        foreach (string name in moved)
        {
            File.Delete(Under(backup, name));
            Prune(backup, name);
            Prune(Home, name);
        }
        EmptyFolder(backup);
        EmptyFolder(Home);
        try { Shortcut(install); }
        catch (Exception)
        {
            if (!quiet) MessageBox.Show("快捷方式更新失败，请手动检查桌面和开始菜单。\n" + App, Name);
        }
    }

#if UNINSTALL
    static int Uninstall(string[] args)
    {
        if (Same.Equals(Application.ExecutablePath, Remove))
        {
            if (!Ask("要卸载 AI截图OCR 吗？\n\n本机的模型设置、加密密钥、OCR 偏好和个人数据将保留。")) return 0;
            // A running Windows executable cannot delete itself. Launch the
            // removal phase from the current user's temporary directory.
            Directory.CreateDirectory(Temp);
            var helper = Path.Combine(Temp, "AIOcr-remove-" + Guid.NewGuid().ToString("N") + ".exe");
            File.Copy(Remove, helper);
            string command = "--remove " + Process.GetCurrentProcess().Id + (quiet ? " --quiet" : "");
            Process.Start(new ProcessStartInfo(helper, command)
                { WorkingDirectory = Temp, UseShellExecute = false, CreateNoWindow = true });
            return 0;
        }
        int owner;
        if (args.Length < 2 || args[0] != "--remove" || !Int32.TryParse(args[1], out owner)) return 2;
        try
        {
            using (var process = Process.GetProcessById(owner))
                if (!process.WaitForExit(10000)) throw new IOException("卸载准备超时，请重试。");
        }
        catch (ArgumentException) { }
        using (var gate = new Mutex(false, @"Local\AIOcr.Desktop.Setup"))
        {
            if (!gate.WaitOne(0)) return Fail("安装或卸载正在进行。");
            try { Replace(null); } finally { gate.ReleaseMutex(); }
        }
        if (!quiet) MessageBox.Show("AI截图OCR 已卸载。个人数据已保留。", Name);
        return 0;
    }
#else
    static void Install()
    {
        var stage = Path.Combine(Parent, "AIOcr-setup-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        var names = new List<string>();
        try
        {
            using (var blob = Assembly.GetExecutingAssembly().GetManifestResourceStream("AIOcrPayload"))
            using (var archive = new ZipArchive(blob, ZipArchiveMode.Read))
                foreach (var entry in archive.Entries)
                {
                    string file = Under(stage, entry.FullName);
                    Directory.CreateDirectory(Path.GetDirectoryName(file));
                    using (var stream = new FileStream(file, FileMode.CreateNew, FileAccess.Write))
                    {
                        names.Add(entry.FullName);
                        using (var input = entry.Open()) input.CopyTo(stream);
                    }
                }
            Replace(stage);
        }
        finally
        {
            foreach (var name in names)
            {
                string staged = Under(stage, name);
                if (File.Exists(staged)) File.Delete(staged);
                Prune(stage, name);
            }
            EmptyFolder(stage);
        }
    }
#endif

    [STAThread]
    static int Main(string[] args)
    {
        quiet = args.Contains("--quiet");
#if TEST_INSTALL
        quiet = true;
#endif
        try
        {
            if (!Path.IsPathRooted(Local)) throw new IOException("找不到本地应用目录。");
            NoLink(Parent);
            NoLink(Home);
#if UNINSTALL
            return Uninstall(args);
#else
            if (Environment.OSVersion.Version.Major < 10) return Fail("请在 Windows 10 或 Windows 11 上安装。");
            if (!Ready()) return 3;
            if (!Ask("为当前账户安装 AI截图OCR？\n\n安装位置\n" + Home +
                     "\n\n将在桌面和开始菜单创建快捷方式。已有的模型、OCR 偏好和个人数据会保留。")) return 0;
            using (var gate = new Mutex(false, @"Local\AIOcr.Desktop.Setup"))
            {
                if (!gate.WaitOne(0)) return Fail("安装或卸载正在进行。");
                try { Install(); } finally { gate.ReleaseMutex(); }
            }
            if (!quiet && Ask("已安装 AI截图OCR。\n\n首次使用请配置支持图片输入的模型与自己的 API Key。\n现在打开 AI截图OCR 的设置吗？"))
                Process.Start(new ProcessStartInfo(App, "--settings") { WorkingDirectory = Home, UseShellExecute = false });
            return 0;
#endif
        }
        catch (Exception ex) { return Fail("未能完成操作。\n\n" + ex.Message); }
    }
}
