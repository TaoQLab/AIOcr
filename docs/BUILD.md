# 从源码构建 AIOcr

这个仓库可以单独构建。准备 Windows 10 / 11 x64、64 位 CPython 3.13、.NET Framework 4.8（含 Framework64 下的 csc.exe 和 WPF 程序集）以及 Edge WebView2 Runtime。建议把源码放在短路径下。构建不需要模型密钥、Quicker 或系统 Node.js。

在仓库根目录打开 PowerShell，运行

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B scripts/build.py
```

第一次构建会从 python.org、files.pythonhosted.org 和 api.nuget.org 取回依赖。下载地址和 SHA-256 见 [runtime_build.py](../standalone/runtime_build.py)。缓存位于 `standalone/downloads/`。缓存完整后可加 `--offline`，虚拟环境所需的依赖也要提前装好。校验失败时请先核对网络、文件来源和缓存，保留 Python 断言。

在 `dist/` 里可以找到 `AIOcr-Setup-x64.zip`、`AIOcr-Quicker-x64.zip` 和 `SHA256SUMS.txt`，还有独立安装程序。脚本不发布文件，不写入 Quicker 面板。

## 本机测试

在有交互桌面的开发环境里运行

```powershell
.\.venv\Scripts\python.exe -B scripts/build.py --test
```

测试会在临时目录安装和启动程序，可能短暂出现托盘图标。回环模拟服务用于检查图片请求、预览、表格、翻译及公式数据生成。测试在写入剪贴板之前截取结果，不会启动 Word 或 MathType。

本机安装了 Quicker 1.x 且使用默认安装路径时，可追加 `--quicker-test`。它检查原生动作类型、菜单命令和参数，在临时目录启动、再次唤醒并退出动作包程序。测试使用内存中的剪贴板对象，不会把动作粘贴到面板。

换一台电脑试用时，另行检查真实动作导入、菜单操作、显示缩放、实际服务及 Word 和 MathType 粘贴。不要用私密材料做测试。

## 文件分工

- `standalone/` 提供托盘、启动入口、运行组件、安装程序及验证脚本。Capture.cs 处理框选。
- 根目录的 Python 模块负责模型、请求、进程通信和文档导出。`webview/` 包含 C# 窗口、界面和本地测试。OCR 的追问功能使用仓库内的对话模块。
- `quicker/` 包含动作生成器和导入助手。动作包使用 `app/quicker.mode` 标记和独立的数据目录。
- `scripts/package.py` 校验安装清单和每个文件，再分别打包。重新编译会改变程序散列。打包时会同步 ZIP 中的安装说明，需要更新仓库内的 [安装手册](AIOcr/INSTALL.md) 时，可运行 `python -B scripts/package.py --sync-docs`，随后重新测试。

提交前在 Git 工作区运行 `python -B scripts/check_tree.py`，另行检查二进制文件、截图和压缩包。仓库的 [Windows 工作流](../.github/workflows/windows.yml) 仅能手动启动，权限只读，不上传附件或创建发行版。
