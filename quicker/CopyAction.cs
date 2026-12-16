// Materialise the absolute path only on the recipient PC. No calls into the
// user's Quicker database or action panel. --check never touches the clipboard.
using System;
using System.IO;
using System.Text;
using System.Reflection;
using System.Web.Script.Serialization;
using System.Windows.Forms;

static class CopyAction
{
    static string install;
    static readonly string root = AppDomain.CurrentDomain.BaseDirectory;
    static readonly JavaScriptSerializer json = new JavaScriptSerializer();
    static Assembly Library(string name) {
        return Assembly.LoadFrom(Path.Combine(install, name));
    }
    static bool Valid(string dir) {
        return File.Exists(Path.Combine(dir, "Quicker.exe")) &&
               File.Exists(Path.Combine(dir, "Newtonsoft.Json.dll")) &&
               File.Exists(Path.Combine(dir, "Quicker.Common.dll"));
    }

    static void Verify(Assembly client, dynamic model) {
        var registry = client.GetType("Quicker.Domain.Actions.X.StepRunners.StepRunnerRegistry", true);
        var lookup = registry.GetMethod("GetRunner", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
        int routes = 0;
        foreach (var branch in model.Steps) {
            if (branch.StepRunnerKey != "sys:simpleIf") throw new InvalidDataException();
            var steps = new System.Collections.Generic.List<object> {branch};
            foreach (var part in branch.IfSteps) steps.Add(part);
            foreach (dynamic part in steps) {
                dynamic runner = lookup.Invoke(null, new object[]{part.StepRunnerKey});
                if (runner == null) throw new InvalidDataException("Unknown step: " + part.StepRunnerKey);
                var keys = new System.Collections.Generic.HashSet<string>();
                foreach (var param in runner.InputParams) keys.Add(param.Key);
                foreach (string key in part.InputParams.Keys)
                    if (!keys.Contains(key)) throw new InvalidDataException("Unknown input: " + key);
            }
            ++routes;
        }
        if (routes != 6) throw new InvalidDataException("Missing OCR command");
    }

    [STAThread]
    static int Main(string[] args) {
        bool check = args.Length == 1 && args[0] == "--check";
        if (args.Length != 0 && !check) return 2;
        try {
            install = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Quicker");
            if (!Valid(install) && !check) {
                using (var prompt = new FolderBrowserDialog()) {
                    prompt.Description = "请选择已安装的 Quicker 1.x 目录（包含 Quicker.exe）";
                    if (prompt.ShowDialog() != DialogResult.OK) return 1;
                    install = prompt.SelectedPath;
                }
            }
            if (!Valid(install)) throw new IOException("未找到 Quicker 1.x，请先安装。");
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs evt) {
                string name = new AssemblyName(evt.Name).Name;
                if (Path.GetFileName(name) != name) return null;
                string path = Path.Combine(install, name + ".dll");
                return File.Exists(path) ? Assembly.LoadFrom(path) : null;
            };
            var conv = Library("Newtonsoft.Json.dll").GetType("Newtonsoft.Json.JsonConvert", true);
            var read = conv.GetMethod("DeserializeObject", new Type[]{typeof(string),typeof(Type)});
            var type = Library("Quicker.Common.dll").GetType("Quicker.Common.ActionItem", true);
            string action;
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("Action.json"))
            using (var reader = new StreamReader(stream, Encoding.UTF8)) action = reader.ReadToEnd();
            string engine = "AIOcr.exe";
            string target = Path.Combine(root, "engine", engine);
            string icon = Path.Combine(root, "icon.png");
            foreach (string file in new[]{target, icon, Path.Combine(root, "engine", "app", "quicker.mode"),
                    Path.Combine(root, "engine", "runtime", "pythonw.exe")})
                if (!File.Exists(file)) throw new IOException("请先完整解压动作包，保留所有文件。");
            var shape = json.Deserialize<System.Collections.Generic.Dictionary<string, object>>(action);
            shape["Data"] = ((string)shape["Data"]).Replace("\"@ENGINE@\"", json.Serialize(target));
            shape["Icon"] = "previmg:" + icon;
            shape["Id"] = Guid.NewGuid().ToString();
            shape["CreateTimeUtc"] = shape["LastEditTimeUtc"] = DateTime.UtcNow.ToString("o");
            object item = read.Invoke(null, new object[]{json.Serialize(shape),type});
            string program = (string)type.GetProperty("Data").GetValue(item, null);
            if (program != (string)shape["Data"] || program.Contains("@ENGINE@"))
                throw new InvalidDataException("动作数据不完整。");
            if (check) {
                var client = Library("Quicker.exe");
                var x = client.GetType("Quicker.Domain.Actions.X.XAction", true);
                object model = read.Invoke(null, new object[]{program,x});
                if (model == null || !type.IsSerializable) throw new InvalidDataException();
                var preview = new DataObject();
                preview.SetData("quicker-action-item", false, item);
                if (!preview.GetDataPresent("quicker-action-item")) throw new InvalidDataException();
                Verify(client, model);
                Console.WriteLine("Quicker 1.x ActionItem and XAction loaded. No clipboard access.");
                return 0;
            }
            if (MessageBox.Show("复制「" + shape["Title"] + "」动作将替换当前剪贴板内容。继续吗？",
                "AI截图OCR", MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK) return 1;
            var data = new DataObject();
            data.SetData("quicker-action-item", false, item);
            Clipboard.SetDataObject(data, true, 8, 100);
            MessageBox.Show("已复制动作。请在 Quicker 面板空白处右键粘贴。请保留当前目录，移动后需重新导入。",
                            "AI截图OCR");
            return 0;
        }
        catch (Exception e) {
            string error = e.GetBaseException().Message;
            if (check) Console.Error.WriteLine(e.ToString());
            else MessageBox.Show(error, "导入失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 3;
        }
    }
}
