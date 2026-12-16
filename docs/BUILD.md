# 从源码构建 AIOcr

## 构建环境

本仓库支持独立构建，需准备 Windows 10 / 11 x64、64 位 CPython 3.13、.NET Framework 4.8（含 Framework64 下的 csc.exe 和 WPF 程序集）及 Edge WebView2 Runtime。建议将源码置于较短的目录路径下。构建过程无需模型密钥、Quicker 或系统 Node.js。

## 构建与打包

在仓库根目录打开 PowerShell，依次运行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B scripts/build.py
```

首次构建会从 python.org、files.pythonhosted.org 和 api.nuget.org 下载依赖，下载地址与 SHA-256 校验值见 [runtime_build.py](../standalone/runtime_build.py)。依赖缓存在 `standalone/downloads/`。如需使用 `--offline`，请预先安装虚拟环境依赖并确认缓存完整。校验失败时，请检查网络、文件来源与缓存，保留 Python 断言。

构建产物位于 `dist/`，包括独立安装程序、`AIOcr-Setup-x64.zip`、`AIOcr-Quicker-x64.zip` 和 `SHA256SUMS.txt`。构建脚本不会发布文件或写入 Quicker 面板。

## 本机测试

在具有交互式桌面的开发环境中运行以下命令。

```powershell
.\.venv\Scripts\python.exe -B scripts/build.py --test
```

测试在临时目录中安装并启动程序，期间可能短暂显示托盘图标。回环模拟服务用于验证图片请求、预览、表格、翻译及公式数据生成。测试在写入剪贴板前截取结果，不启动 Word 或 MathType。

如 Quicker 1.x 安装在默认路径，可追加 `--quicker-test`，检查原生动作类型、菜单命令及参数，并在临时目录中验证动作包程序的启动、再次唤醒与退出。测试使用内存中的剪贴板对象，不会将动作粘贴到面板。

在另一台电脑上验证时，需使用非敏感样例另行测试实际动作导入、菜单操作、显示缩放和真实模型服务，并检查在 Word 和 MathType 中的粘贴结果。

## 目录与脚本

- `standalone/` 包含托盘程序、启动入口、运行组件、安装程序及验证脚本。`Capture.cs` 负责屏幕框选。
- 根目录的 Python 模块负责模型管理、请求处理、进程通信和文档导出。`webview/` 包含 C# 窗口、界面和本地测试。OCR 追问功能使用仓库内的对话模块。
- `quicker/` 包含动作生成器和导入助手。动作包使用 `app/quicker.mode` 标记和独立的数据目录。
- `scripts/package.py` 校验安装清单及各文件后分别打包，并同步 ZIP 中的安装说明。重新编译会改变程序散列。如需更新仓库内的[安装手册](AIOcr/INSTALL.md)，运行 `python -B scripts/package.py --sync-docs` 后重新测试。

## 提交前检查

在 Git 工作区运行 `python -B scripts/check_tree.py`，并单独检查二进制文件、截图和压缩包。当前脚本会将 `demo.gif` 作为 UTF-8 文本读取，完整检查会在该文件处中断。

仓库的 [Windows 工作流](../.github/workflows/windows.yml) 仅支持手动启动，权限为只读，不上传附件或创建发行版。
