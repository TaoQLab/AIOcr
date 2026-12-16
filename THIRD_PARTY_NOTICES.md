# 第三方组件与分发范围

AIOcr 自有代码采用 [MIT](LICENSE)。下列组件保留其原有许可。请在转发安装包或动作包时保留随附的声明。

## 前端

| 组件 | 来源与版本 | 随附文件 |
|---|---|---|
| KaTeX（含样式与 WOFF2 字体） | [0.19.1](https://www.npmjs.com/package/katex/v/0.19.1) | [MIT](webview/assets/vendor/katex/LICENSE) |
| markdown-it | [15.0.3](https://www.npmjs.com/package/markdown-it/v/15.0.3)，浏览器 UMD 版 | [MIT](webview/assets/vendor/markdown-it-LICENSE) |
| markdown-it-texmath | [1.0.0](https://www.npmjs.com/package/markdown-it-texmath/v/1.0.0) | [MIT](webview/assets/vendor/texmath-LICENSE) |

源文件位于 `webview/assets/vendor`，安装或解压后位于程序目录的 `app/webui/vendor`。每项均附有上游许可。

## Windows 运行组件

构建脚本从 Python.org、PyPI 和 NuGet 取得固定版本，核对 SHA-256 后按文件清单提取。来源见[下载清单](standalone/runtime_build.py)。每套程序目录下的 `licenses/runtime-sources.json` 记录 URL 和下载包散列，同目录保存许可文本。Quicker 版的程序目录为 `engine`。

| 使用范围 | 组件及版本 | 许可和声明 |
|---|---|---|
| AI截图OCR | CPython 3.13.17 嵌入版 | PSF 与内含组件声明，CPython-LICENSE.txt |
| AI截图OCR | Microsoft.Web.WebView2 SDK 1.0.3650.58 | WebView2-LICENSE.txt、WebView2-NOTICE.txt。仅带 .NET 程序集和 x64 Loader |
| AI截图OCR | pywin32 312、psutil 7.2.2、urllib3 2.8.0 | pywin32、psutil 与 urllib3 各自的 LICENSE 文件 |
| AI截图OCR | Pillow 13.0.0 | Pillow-LICENSE.txt，含打包的图像库声明 |
| AI截图OCR | lxml 6.2.1 | lxml-LICENSE.txt、lxml-LICENSES.txt，含底层 XML 库说明 |
| AI截图OCR | markdown-it-py 2.2.0、mdurl 0.1.2 | markdown-it-py-LICENSE.txt、markdown-it-py-LICENSE.markdown-it.txt、mdurl-LICENSE.txt |

## 需要另行取得的组件

.NET Framework 和 Edge WebView2 Runtime 由系统提供或另行安装。使用可编辑 Office 公式或 MathType 时，按需调用本机已安装的 Office、MathType 组件。项目不提供它们的安装文件、模板或许可证。

Quicker 包是独立编写的本地组合动作。导入助手读取使用者已安装的 Quicker 1.x 程序集，使用原生动作剪贴板格式。包内不包含 Quicker 程序集、用户导出动作、动作库备份或第三方动作模板。名称及商标属于各自权利人。本项目与这些软件及模型服务商无隶属关系。

项目仅提供客户端。用户自行选择模型服务并遵循其使用条款。与开发相关的 Pillow、psutil 与 websocket-client 版本见 [requirements-dev.txt](requirements-dev.txt)，不从开发机复制到发布包。
