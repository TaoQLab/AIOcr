<p align="center">
  <img src="images/banner.png" alt="AIOcr · Desktop OCR for Windows" width="100%">
</p>

<p align="center">
  <a href="../CHANGELOG.md"><img src="images/version.png" height="23" alt="1.0.0 release candidate"></a>
  <img src="images/windows.png" height="23" alt="Windows 10 and 11 x64">
  <a href="../LICENSE"><img src="images/license.png" height="23" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#examples"><b>Examples</b></a> · <a href="#editions"><b>Editions</b></a> · <a href="AIOcr/AI截图OCR-图文使用指南.pdf">PDF guide (Chinese)</a> · <a href="../quicker/README.md">Quicker action</a> · <a href="BUILD.md">Build</a> · <a href="../README.md">简体中文</a>
</p>

**AIOcr** is a Windows desktop OCR tool available as a standalone app or a Quicker 1.x action. It uses a vision model you configure to extract text, tables and equations from screenshots, clipboard images and local files. Edit results in the preview, export them in several formats, compare the translation with the original or ask follow-up questions in the app.

<p align="center">
  <img src="ui/star-en.svg" alt="I’m new to building AI tools. If you find AIOcr useful, please consider giving it a star on GitHub. Every star encourages me to keep improving it.">
</p>

## <img src="ui/features.svg" width="37" height="28" alt="" align="absmiddle">Features and everyday use

<img src="ui/feature-en-1.svg" height="27" alt="Single capture" align="absmiddle">　In the standalone app, press `Ctrl+Alt+O` to select part of a scan, webpage or slide. **Releasing the mouse sends the image to the selected service. By default, the app copies the recognized text to the clipboard as plain text.**

<img src="ui/feature-en-2.svg" height="27" alt="Continuous capture" align="absmiddle">　Select several regions on the same screen and press `Enter` to submit them together. This is useful for separate paragraphs, tables and equations.

<img src="ui/feature-en-3.svg" height="27" alt="Image sources" align="absmiddle">　Read an image from the clipboard or open a local file without taking another screenshot.

<img src="ui/feature-en-4.svg" height="27" alt="Recognition instructions" align="absmiddle">　Use a one-time prompt to retain equation numbers, for example. Save recurring formatting rules as persistent instructions.

<img src="ui/feature-en-5.svg" height="27" alt="Review and editing" align="absmiddle">　Edit text and check table rows and columns in the preview. Double-click an equation to edit its source and correct subscripts or exponents.

<img src="ui/feature-en-6.svg" height="27" alt="Copy and export" align="absmiddle">　Copy plain text, Markdown, LaTeX or native Word equations, or copy equations in batches for MathType.

<img src="ui/feature-en-7.svg" height="27" alt="Translation and follow-up questions" align="absmiddle">　Switch between the original, translation and bilingual views. Use **问AI** (Ask AI) to ask about a selection or the full text, optionally including the original image.

> Eligible ChatGPT Pro subscribers can claim monthly [OpenAI API credits](https://developers.openai.com/api/docs/guides/chatgpt-api-credits). Use a project API key from the linked organization for text, table and equation recognition in screenshots.

## <img src="ui/example.svg" width="37" height="28" alt="" align="absmiddle">Examples

<sub>The recordings use the Chinese app interface. Capture regions are illustrated. A local mock service provides the OCR results, translations and answers.</sub>

### Extract and correct text from a notice

Press `Ctrl+Alt+O` and select the meeting notice. Check the room number against the image, correct `B306` to `B305` in the preview and select **复制** (Copy) to update the clipboard.

<p align="center">
  <img src="images/notice.gif" width="740" alt="Extract and correct text from a notice">
</p>

<details>
<summary><strong>Copy a table as Markdown</strong></summary>

Check the days, opening hours and floors in the reading room schedule. Select **编辑源码** (Edit source) to inspect the table, then choose **复制 Markdown** (Copy Markdown) from the copy menu.

<p align="center">
  <img src="images/table.gif" width="740" alt="Copy a table as Markdown">
</p>

</details>

<details>
<summary><strong>Capture multiple regions on one screen</strong></summary>

Choose **连续截图** (Capture multiple regions), select the registration deadline and the check-in location, then press `Enter`. Check the order before copying both sections.

<p align="center">
  <img src="images/regions.gif" width="740" alt="Capture multiple regions on one screen">
</p>

</details>

<details>
<summary><strong>Extract one column with a one-time instruction</strong></summary>

Select **带临时提示词截图** (**带提示词截图** in Quicker) and capture the registration table. Ask for course names only, one per line.

<p align="center">
  <img src="images/prompt.gif" width="740" alt="Extract one column with a one-time instruction">
</p>

</details>

<details>
<summary><strong>Compare a translation with the original</strong></summary>

Recognize the English check-in instructions and select **翻译** (Translate). Switch to **双语** (Bilingual) to compare the arrival time and check-in requirements.

<p align="center">
  <img src="images/bilingual.gif" width="740" alt="Compare a translation with the original">
</p>

</details>

<details>
<summary><strong>Ask a question about recognized text</strong></summary>

Select **问AI → 引用当前文本** (Ask AI → Quote current text) and ask how much teaching time remains after the break. The 150-minute session includes a 15-minute break, leaving 135 minutes of instruction.

<p align="center">
  <img src="images/ask.gif" width="740" alt="Ask a question about recognized text">
</p>

</details>

<details>
<summary><strong>Convert a screenshot into an editable Word equation</strong></summary>

As a PhD student, I often transfer equations from papers to my notes in Word.

Select **编辑源码** (Edit source) and check the minus sign in `-t/5`. Return to the preview and choose **复制 Word 格式（内置公式）** (Copy as a native Word equation). The recording ends when the app generates the equation data.

<p align="center">
  <img src="images/demo.gif" width="740" alt="Convert a screenshot into an editable Word equation">
</p>

</details>

<details>
<summary>View a sample result with equations and a table</summary>

<img src="images/ocr.png" alt="Recognized equations and a table in AIOcr" width="800">

</details>

## <img src="ui/editions.svg" width="37" height="28" alt="" align="absmiddle">Editions

Both editions require 64-bit Windows 10 or 11, .NET Framework 4.8 and the Microsoft Edge WebView2 Runtime.

| Edition | Package | Installation |
| --- | --- | --- |
| Standalone | `AIOcr-Setup-x64.zip` | Extract the archive and run `AI截图OCR-独立版安装程序.exe`. |
| Quicker 1.x | `AIOcr-Quicker-x64.zip` | Extract the entire archive to a permanent folder, run `CopyAction.exe`, confirm and paste the action into an empty slot. |

The standalone app runs without Quicker. The [Quicker action](../quicker/README.md) includes its own runtime and uses shortcuts configured in Quicker. Importing the action replaces the clipboard contents. Reimport it after moving the folder. The editions store data separately and may retain local data after removal.

**[Download the 1.0.0 release candidate](https://github.com/TaoQLab/AIOcr/releases/tag/v1.0.0-rc.1)** GitHub’s **Code → Download ZIP** contains source code. See the [build instructions](BUILD.md) to generate the packages. The executables are unsigned. [Verify the source and SHA-256 checksums](../SECURITY.md) before running them.

## <img src="ui/start.svg" width="37" height="28" alt="" align="absmiddle">Quick start

1. Under **设置 → AI 模型管理** (Settings → AI models), enter the endpoint, model ID and API key. Select a vision model, enable **支持图片识别（Vision）** and save the settings.
2. Press `Ctrl+Alt+O` or click the Quicker action and select a region. Check the text, table layout, subscripts and exponents against the original image.
3. Press `Ctrl+Shift+C` to copy Markdown, or choose LaTeX, native Word equations or another format from the copy menu.

| Image source or task | Instructions |
| --- | --- |
| Clipboard or local file | Right-click the tray icon or Quicker action and choose the clipboard or local image command. |
| Several regions on one screen | Choose continuous capture, select the regions and press `Enter` to submit. Press `Backspace` to undo the last selection or right-click to cancel. |
| One-time or persistent instructions | Choose capture with a prompt for one task. For recurring rules, open **设置 → 识别与提示词** (Settings → Recognition and prompts). |

## <img src="ui/faq.svg" width="37" height="28" alt="" align="absmiddle">FAQ

**Using AIOcr without Office**  
Recognition, editing and copying as plain text, Markdown or LaTeX work without Office. Native Word equations require the equation conversion component in desktop Office. MathType batch conversion also requires Word and MathType 7.

**Correcting recognition errors**  
Double-click an equation or edit its source. For errors throughout the document, save any edits, check image support and switch models if necessary. Select **重识** (Recognize again) to replace the current result and translation.

**Image and text processing**  
The recognition service receives the selected image. The translation service receives the document text. Charges may apply. Before processing sensitive material, check confidentiality requirements and the service endpoint, including whether a local endpoint forwards data to the cloud.

## <img src="ui/docs.svg" width="37" height="28" alt="" align="absmiddle">Documentation and feedback

[PDF guide (13 pages, Chinese)](AIOcr/AI截图OCR-图文使用指南.pdf) · [Offline HTML](AIOcr/AI截图OCR-图文使用指南.html) · [Installation and removal](AIOcr/INSTALL.md) · [Privacy and local storage](../SECURITY.md) · [Changelog](../CHANGELOG.md)

When [reporting an issue](https://github.com/TaoQLab/AIOcr/issues/new), include the Windows version, edition and steps to reproduce. Remove API keys, raw logs, private conversations and unpublished material.

[Build and tests](BUILD.md) · [Contributing](../CONTRIBUTING.md) · [MIT license](../LICENSE) · [Third-party components](../THIRD_PARTY_NOTICES.md)

Maintained by [TaoQ](https://github.com/TaoQLab).
