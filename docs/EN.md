# AIOcr · AI截图OCR

[简体中文](../README.md) · [Build](BUILD.md) · [PDF guide in Chinese](AIOcr/AI截图OCR-图文使用指南.pdf)

**AIOcr** is an OCR tool for Windows. Turn text in a chat image, a scanned page or a slide from a paused video into text you can copy and edit. You can capture part of the screen, use an image on the clipboard or open a local image file.

Say someone posts a picture of the library’s opening hours. You only need Saturday. In the standalone app, press **Ctrl + Alt + O** and draw a box around that row. Releasing the mouse sends the image to your configured vision service. By default, the recognized text goes straight to the clipboard. Check the hours, then paste “Saturday 09:30–17:00” into your calendar.

For a whole table, check the rows and columns against the original and copy the result as Markdown. For an equation, double-click to fix a subscript, then copy it as LaTeX or a Word equation. If you need several parts of the same screen, select each region in continuous capture mode and submit them together.

> Still have [API credits](https://developers.openai.com/api/docs/guides/chatgpt-api-credits) left from ChatGPT Pro this month? Try AIOcr on a table you’d usually retype by hand.

## From a screenshot to an editable Word equation

A missing minus sign turns decay into growth. In the example below, check `-t/5` in the source, return to the preview and choose the built-in Word equation format from the Copy menu.

<img src="images/demo.gif" alt="Checking the exponent and choosing Word equation format" width="740">

The recording uses the app’s own interface with a simulated model response. It shows format selection and generation of Word equation data. Actual editing in Word requires desktop Office. The MathType option also needs a working MathType installation.

## Choose one package

Version 1.0.0 is a candidate. No release has been published. Use [the build instructions](BUILD.md) to produce the packages. Both require 64-bit Windows 10 or 11, .NET Framework 4.8 and the Edge WebView2 Runtime.

- `AIOcr-Setup-x64.zip` includes the standalone installer and offline guides. Extract the archive, then run the installer.
- `AIOcr-Quicker-x64.zip` includes its own runtime. Extract to a permanent location, run `CopyAction.exe`, approve replacing your clipboard and paste into an empty Quicker 1.x slot. Configure shortcuts in Quicker. Reimport the action after moving the folder.

## First use

Enter your own endpoint, model ID and API key. Choose a vision model. Press Ctrl + Alt + O in the standalone app, or click the Quicker action. Releasing the selection sends the image to the configured service. Plain text is copied to the clipboard by default. Requests may incur charges. Test with public examples before using research material.

The executables are unsigned. Verify their origin and SHA-256 checksums before running them. The two editions store data separately. Removing the app can leave local history and settings behind.

[Privacy](../SECURITY.md) · [License](../LICENSE) · [Third-party components](../THIRD_PARTY_NOTICES.md) · [Report an issue](https://github.com/TaoQLab/AIOcr/issues/new)
