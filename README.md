<p align="center">
  <img src="docs/images/banner.png" alt="AI截图OCR · AIOcr　把截图里的公式复制到 Word" width="100%">
</p>

<p align="center">
  <a href="CHANGELOG.md"><img src="docs/images/version.png" height="23" alt="1.0.0 候选版"></a>
  <img src="docs/images/windows.png" height="23" alt="Windows 10 和 11 x64">
  <a href="LICENSE"><img src="docs/images/license.png" height="23" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#版本选择"><b>版本选择</b></a>　·　<a href="docs/AIOcr/AI截图OCR-图文使用指南.pdf">图文指南</a>　·　<a href="quicker/README.md">Quicker 动作</a>　·　<a href="docs/BUILD.md">源码构建</a>　·　<a href="docs/EN.md">English</a>
</p>

读论文做笔记时，往 Word 里贴张截图很方便，想改一个下标就麻烦了。我在读博，写这个小工具就是想少敲几遍公式。用 **AI截图OCR** 框住公式，可以核对、修改，再把它复制成能编辑的 Word 公式。

> 这个月从 ChatGPT Pro 领的 [API 额度](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)还没用完？不妨试试 AI截图OCR，把论文里的公式截下来，粘进 Word 接着改。

## 核对公式

拿指数衰减公式举个例子。少一个负号，衰减就变成了增长。点「编辑源码」可以检查 `-t/5`，回到预览后，点「复制」右边的小箭头，选「复制 Word 格式（内置公式）」。

<p align="center">
  <img src="docs/images/demo.gif" width="740" alt="预览指数衰减公式，切换到源码核对负号，再选 Word 内置公式格式">
</p>

<sub>动图录自程序界面，识别结果由本地模拟服务提供。演示到生成 Word 格式为止。双击预览里的公式也可以编辑。</sub>

## 版本选择

两种用法选一种就好。都需要 Windows 10 / 11 x64、.NET Framework 4.8 和 Edge WebView2 Runtime。

| 使用习惯 | 选择的文件 | 解压后怎么做 |
| --- | --- | --- |
| 从托盘或快捷键打开 | `AIOcr-Setup-x64.zip` | 双击 `AI截图OCR-独立版安装程序.exe` |
| 从 Quicker 1.x 面板打开 | `AIOcr-Quicker-x64.zip` | 保留整个文件夹，运行 `CopyAction.exe`，确认后粘贴到空白格 |

**1.0.0 还在试用，暂未发布。** GitHub 的 Code → Download ZIP 下载的是源码。想自己打包，可以按[构建说明](docs/BUILD.md)生成上面两个文件。程序未签名，请先[核对来源和校验值](SECURITY.md)。

独立版不需要 Quicker。动作包自带运行组件，快捷键在 Quicker 里设。导入动作会替换剪贴板内容。移动文件夹后要[重新导入](quicker/README.md)。

## 第一次识别

1. 打开「设置 → AI 模型管理」。填入接口地址、实际可用的模型 ID 和自己的密钥，选支持图片输入的模型，勾选「视觉识图」。
2. 独立版按 <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>O</kbd> 框选，Quicker 版单击动作。**松开鼠标就会把图发给选定的服务，识别完成后默认把纯文本写进剪贴板。** 首次试用可以截上方横幅里的公式。
3. 先核对上下标和表格的行列。如果要放进笔记，用 <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>C</kbd> 复制 Markdown。要写进论文，从「复制」菜单选 LaTeX 或 Word 格式。

| 图在什么地方 | 怎么取图 |
| --- | --- |
| 剪贴板或本地文件 | 右键托盘图标或 Quicker 动作，直接选图片来源 |
| 同一页有多处公式 | 选择「连续截图」，依次框选后按 Enter 提交。退格撤回上一个选区，右键取消 |
| 有特殊排版要求 | 选择「带提示词截图」，写下本次要求，例如「保留原来的公式编号」 |

<details>
<summary>看一张公式和表格混排的例子</summary>

![识别结果中的复数公式和表格，内容为示例](docs/images/ocr.png)

</details>

## 常见问题

**没有装 Office 能用吗？**  
可以识别、校对、复制纯文本、Markdown 和 LaTeX。复制 Word 内置公式需要桌面版 Office 的公式转换组件，MathType 批量格式还需要本机装好相应组件。

**识别出来的公式有误怎么办？**  
双击公式修改，或切到源码编辑。若整段内容都不对，检查模型是否支持图片，换一个模型后点「重识」，不用再截一次图。

**图片会发到哪里？**  
图片交给你配置的服务处理，可能产生费用。请先确认材料是否适合上传。未公开的数据、审稿材料和个人信息尤其需要留意。使用本机接口时也请确认它是否转发到云端。

## 文档与反馈

[图文指南（PDF，13 页）](docs/AIOcr/AI截图OCR-图文使用指南.pdf) · [离线 HTML](docs/AIOcr/AI截图OCR-图文使用指南.html) · [安装与卸载](docs/AIOcr/INSTALL.md) · [数据保存位置](SECURITY.md) · [更新记录](CHANGELOG.md)

遇到问题时，请说明 Windows 版本、用的是哪个包、在哪一步遇到问题。[提交问题](https://github.com/TaoQLab/AIOcr/issues/new)时，请把密钥、原始记录和未公开的材料删掉。

[构建与测试](docs/BUILD.md) · [参与开发](CONTRIBUTING.md) · [MIT 许可证](LICENSE) · [第三方组件](THIRD_PARTY_NOTICES.md)

感谢 [Umi-OCR](https://github.com/hiroi-sora/Umi-OCR) 和 [Pot](https://github.com/pot-app/pot-desktop) 项目。这里的文档导航和操作演示参考了它们的首页。

[TaoQ](https://github.com/TaoQLab) 维护
