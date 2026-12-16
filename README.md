<p align="center">
  <img src="docs/images/banner.png" alt="AI截图OCR · AIOcr　Windows 桌面 OCR 识别工具" width="100%">
</p>

<p align="center">
  <a href="CHANGELOG.md"><img src="docs/images/version.png" height="23" alt="1.0.0 候选版"></a>
  <img src="docs/images/windows.png" height="23" alt="Windows 10 和 11 x64">
  <a href="LICENSE"><img src="docs/images/license.png" height="23" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#应用案例"><b>应用案例</b></a>　·　<a href="#版本选择"><b>版本选择</b></a>　·　<a href="docs/AIOcr/AI截图OCR-图文使用指南.pdf">图文指南</a>　·　<a href="quicker/README.md">Quicker 动作</a>　·　<a href="docs/BUILD.md">源码构建</a>　·　<a href="docs/EN.md">English</a>
</p>

**AI截图OCR** 是一款 Windows 桌面 OCR 识别工具，提供独立安装版和 Quicker 1.x 动作版。用户配置视觉模型后，可识别屏幕截图、剪贴板图片或本地图片中的文字、表格与数学公式。识别结果可在预览中直接编辑，支持多格式导出、双语翻译和内置追问。

<p align="center">
  <img src="docs/ui/star-zh.svg" alt="我刚开始开发 AI 工具。如果这个项目对你有帮助，欢迎给它一颗 Star。你的支持是我持续改进的动力。">
</p>

## <img src="docs/ui/features.svg" width="37" height="28" alt="" align="absmiddle">核心功能与日常场景

<img src="docs/ui/feature-zh-1.svg" height="27" alt="单次截图" align="absmiddle">　独立版按 `Ctrl+Alt+O` 框选扫描件、网页或幻灯片中的内容。**松开鼠标即向所选服务提交截图，识别完成后默认将纯文本复制到剪贴板。**

<img src="docs/ui/feature-zh-2.svg" height="27" alt="连续截图" align="absmiddle">　在同一画面依次框选多处内容，按 `Enter` 一并提交，适用于分散的段落、表格和公式。

<img src="docs/ui/feature-zh-3.svg" height="27" alt="图片识别" align="absmiddle">　直接读取剪贴板图片或打开本地图片，无需重新截图。

<img src="docs/ui/feature-zh-4.svg" height="27" alt="识别提示词" align="absmiddle">　用临时提示词指定本次识别要求，如保留公式编号。固定的排版规则可写入「长期附加提示词」。

<img src="docs/ui/feature-zh-5.svg" height="27" alt="预览与校对" align="absmiddle">　在预览中直接修改文字、核对表格行列，双击公式可编辑源码并修正上下标。

<img src="docs/ui/feature-zh-6.svg" height="27" alt="复制与导出" align="absmiddle">　支持纯文本、Markdown、LaTeX、Word 内置公式和 MathType 批量复制，适用于笔记整理和文档排版。

<img src="docs/ui/feature-zh-7.svg" height="27" alt="翻译与追问" align="absmiddle">　支持原文、译文和双语对照视图。通过「问AI」可针对选区、全文或附带的原图继续提问。

> 符合条件的 ChatGPT Pro 用户可按月领取 [OpenAI API 额度](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)。配置关联组织的项目 API Key 后，可将额度用于识别截图中的文字、表格和公式。

## <img src="docs/ui/example.svg" width="37" height="28" alt="" align="absmiddle">应用案例

<sub>动图录自程序界面，框选过程为示意。识别结果、译文和回答由本地模拟服务提供。</sub>

### 提取通知文字并校对

按 `Ctrl+Alt+O` 框选会议通知。对照原图，将预览中误识别的 `B306` 改为 `B305`，再单击「复制」更新剪贴板。

<p align="center">
  <img src="docs/images/notice.gif" width="740" alt="提取通知文字并校对">
</p>

<details>
<summary><strong>将图片中的表格复制为 Markdown</strong></summary>

识别阅读室开放时间表，核对日期、开放时间和楼层。切换至「编辑源码」查看表格结构，再从「复制」菜单选择「复制 Markdown」。

<p align="center">
  <img src="docs/images/table.gif" width="740" alt="将图片中的表格复制为 Markdown">
</p>

</details>

<details>
<summary><strong>连续框选同一画面的多个区域</strong></summary>

选择「连续截图」，依次框选报名截止时间和报到地点，按 `Enter` 一并提交。核对顺序后复制到笔记中。

<p align="center">
  <img src="docs/images/regions.gif" width="740" alt="连续框选同一画面的多个区域">
</p>

</details>

<details>
<summary><strong>用临时提示词提取指定列</strong></summary>

选择「带临时提示词截图」（Quicker 版为「带提示词截图」），框选报名表，输入「只提取课程名称，每行一项。」即可获得课程清单。

<p align="center">
  <img src="docs/images/prompt.gif" width="740" alt="用临时提示词提取指定列">
</p>

</details>

<details>
<summary><strong>翻译英文通知并对照原文</strong></summary>

识别英文报到说明后，单击「翻译」，再切换至「双语」，对照原文核对到场时间和签到要求。

<p align="center">
  <img src="docs/images/bilingual.gif" width="740" alt="翻译英文通知并对照原文">
</p>

</details>

<details>
<summary><strong>根据识别结果追问</strong></summary>

识别课程安排后，选择「问AI → 引用当前文本」，询问扣除休息时间后的授课时长。示例中课程共 150 分钟，扣除 15 分钟休息时间，实际授课 135 分钟。

<p align="center">
  <img src="docs/images/ask.gif" width="740" alt="根据识别结果追问">
</p>

</details>

<details>
<summary><strong>将论文截图转换为 Word 内置公式</strong></summary>

我是一名在读博士生，整理文献笔记时经常需要将论文中的公式录入 Word。

识别截图后，单击「编辑源码」，核对指数 `-t/5` 中的负号。返回预览，在「复制」菜单中选择「复制 Word 格式（内置公式）」。动图演示到生成公式数据为止。

<p align="center">
  <img src="docs/images/demo.gif" width="740" alt="将论文截图转换为 Word 内置公式">
</p>

</details>

<details>
<summary>查看公式与表格混排识别示例</summary>

<img src="docs/images/ocr.png" alt="识别结果中的复数公式和表格" width="800">

</details>

## <img src="docs/ui/editions.svg" width="37" height="28" alt="" align="absmiddle">版本选择

两个版本均需 Windows 10/11 x64、.NET Framework 4.8 和 Microsoft Edge WebView2 Runtime。

| 使用方式 | 分发包 | 安装方式 |
| --- | --- | --- |
| 独立安装版 | `AIOcr-Setup-x64.zip` | 解压后运行 `AI截图OCR-独立版安装程序.exe`。 |
| Quicker 1.x 动作版 | `AIOcr-Quicker-x64.zip` | 完整解压至固定目录，运行 `CopyAction.exe`，确认复制后将动作粘贴至面板空白格。 |

独立版无需安装 Quicker。[Quicker 动作版](quicker/README.md)自带运行组件，快捷键在 Quicker 中配置。导入动作会替换剪贴板内容，移动目录后需重新导入。两个版本的数据目录相互独立，卸载后本地数据可能保留。

**[下载 1.0.0 候选版](https://github.com/TaoQLab/AIOcr/releases/tag/v1.0.0-rc.1)** GitHub 的「Code → Download ZIP」提供源码，分发包可按[构建说明](docs/BUILD.md)生成。程序尚未签名，运行前请[核对来源和 SHA-256 校验值](SECURITY.md)。

## <img src="docs/ui/start.svg" width="37" height="28" alt="" align="absmiddle">快速开始

1. 在「设置 → AI 模型管理」中填写接口地址、模型 ID 和 API Key，选择支持图片输入的模型，勾选「支持图片识别（Vision）」并保存。
2. 按 `Ctrl+Alt+O` 或单击 Quicker 动作，框选目标区域。识别后对照原图核查文字、表格行列和公式上下标。
3. 按 `Ctrl+Shift+C` 复制 Markdown，或从「复制」菜单选择 LaTeX、Word 内置公式等格式。

| 图片来源或需求 | 操作方式 |
| --- | --- |
| 剪贴板或本地图片 | 右键单击托盘图标或 Quicker 动作，选择「识别剪贴板图片」或「打开本地图片」。 |
| 同一画面的多个区域 | 选择「连续截图」，逐块框选后按 `Enter` 提交。`Backspace` 撤回上一选区，右键取消。 |
| 单次或长期识别要求 | 本次识别在独立版托盘选择「带临时提示词截图」（Quicker 版选择「带提示词截图」）。长期规则在「设置 → 识别与提示词」中配置。 |

## <img src="docs/ui/faq.svg" width="37" height="28" alt="" align="absmiddle">常见问题

**未安装 Office 时的可用功能**  
识别、校对及纯文本、Markdown、LaTeX 复制均可使用。Word 内置公式转换需要桌面版 Office 的公式转换组件，MathType 批量复制还需要可用的 Word 和 MathType 7。

**识别结果修正**  
单个公式有误时，可双击公式或切换至「编辑源码」。整段识别有误时，先保存修改稿，再检查模型的图片输入权限，必要时更换模型并单击「重识」。重新识别会覆盖当前结果和译文。

**图片与文本的处理范围**  
识别服务接收所选图片，翻译服务接收文稿正文，调用可能产生费用。处理敏感材料前，请确认服务地址、保密要求及本机接口是否向云端转发数据。

## <img src="docs/ui/docs.svg" width="37" height="28" alt="" align="absmiddle">文档与反馈

[图文指南（PDF，13 页）](docs/AIOcr/AI截图OCR-图文使用指南.pdf) · [离线 HTML](docs/AIOcr/AI截图OCR-图文使用指南.html) · [安装与卸载](docs/AIOcr/INSTALL.md) · [隐私与本地存储](SECURITY.md) · [更新记录](CHANGELOG.md)

[提交问题](https://github.com/TaoQLab/AIOcr/issues/new)时，请注明 Windows 版本、安装方式及复现步骤，并移除密钥、原始日志、私人对话和未公开材料。

[构建与测试](docs/BUILD.md) · [参与开发](CONTRIBUTING.md) · [MIT 许可证](LICENSE) · [第三方组件](THIRD_PARTY_NOTICES.md)

由 [TaoQ](https://github.com/TaoQLab) 维护。
