"""Create a Word rich clipboard containing editable MathType OLE equations."""

from contextlib import contextmanager
from copy import deepcopy
import ctypes as c
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import UUID

from ocr_export import MATHML as MATHML_NS
from ocr_export import CopyError, as_plain, markdown, markup, mathml_documents, set_word_clipboard


PROG_ID = "Equation.DSMT4"
TEX, MATHML, MTEF = 1, 2, 3
RUN_FOR_CONVERSION = 2  # MathType's silent OLE verb.
COPY_LOCK = Lock()


def installation():
    import struct
    import winreg

    try:
        winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, PROG_ID + r"\CLSID")
    except OSError:
        raise CopyError("未找到已注册的 MathType 7，请先安装桌面版 MathType。") from None
    bits = struct.calcsize("P") * 8
    for name in ("ProgramFiles(x86)", "ProgramFiles"):
        if folder := os.environ.get(name):
            root = Path(folder) / "MathType"
            library = root / f"MathPage/{bits}/MathPage.wll"
            template = root / "Office Support/BlankEqn.doc"
            if library.is_file() and template.is_file():
                return library, root / f"System/{bits}", template
    raise CopyError("找不到 MathType 的 MathPage 或空白公式模板，请检查 MathType 7 安装。")


@contextmanager
def dispatch_pointer(obj):
    """Acquire a public pywin32 COM interface reference without inspecting Python object memory."""
    import pythoncom

    acquire = c.PyDLL(pythoncom.__file__).PyCom_InterfaceFromPyObject
    acquire.argtypes = (c.py_object, c.c_void_p, c.POINTER(c.c_void_p), c.c_int)
    acquire.restype = c.c_int
    iid = c.create_string_buffer(UUID(str(pythoncom.IID_IDispatch)).bytes_le)
    pointer = c.c_void_p()
    if not acquire(obj._oleobj_, iid, c.byref(pointer), False):
        raise CopyError("无法获取 MathType 公式的 OLE 接口。")
    try:
        yield pointer
    finally:
        methods = c.cast(pointer, c.POINTER(c.POINTER(c.c_void_p)))[0]
        c.WINFUNCTYPE(c.c_ulong, c.c_void_p)(methods[2])(pointer)


class MathType:
    def __init__(self, library, dependencies):
        with os.add_dll_directory(str(dependencies)):
            self.dll = c.WinDLL(str(library))
        signatures = {
            "MTInitAPI": (c.c_short, c.c_short),
            "MTTermAPI": (),
            "MTIsFullFunctionality": (c.c_short,),
            "MTSetEqnFromLangStr": (c.c_void_p, c.c_short, c.c_wchar_p, c.c_long),
            "MTGetLangBytesFromEqn": (c.c_void_p, c.c_short, c.c_void_p, c.POINTER(c.c_long)),
            "MTCloseOleObject": (c.c_long, c.c_void_p),
            "MTGetLastDimension": (c.c_short,),
        }
        for name, parameters in signatures.items():
            function = getattr(self.dll, name)
            function.argtypes = parameters
            function.restype = c.c_long

    def __enter__(self):
        if self.dll.MTInitAPI(0, 10) < 0:
            raise CopyError("MathType 后台接口未能启动，请重新打开 MathType 后重试。")
        if self.dll.MTIsFullFunctionality(False) != 1:
            self.dll.MTTermAPI()
            raise CopyError("MathType 处于未激活状态，无法生成可编辑公式。")
        return self

    def __exit__(self, *_):
        self.dll.MTTermAPI()

    def read_mtef(self, pointer):
        """Read the binary equation without invoking a text translation."""
        length = c.c_long()
        probe = c.create_string_buffer(11)
        read = self.dll.MTGetLangBytesFromEqn
        if read(pointer, MTEF, probe, c.byref(length)) or not 0 <= length.value < 262144:
            return None
        if not length.value:
            return b""
        data = c.create_string_buffer(length.value + 1)
        if read(pointer, MTEF, data, c.byref(length)) or not 0 <= length.value < len(data):
            return None
        return data.raw[:length.value]

    @contextmanager
    def activate(self, shape):
        ole = shape.OLEFormat
        if ole.ClassType.casefold() != PROG_ID.casefold():
            raise CopyError("Word 插入的对象不是 MathType 公式。")
        ole.DoVerb(RUN_FOR_CONVERSION)
        with dispatch_pointer(ole.Object) as pointer:
            try:
                yield pointer
            finally:
                if self.dll.MTCloseOleObject(1, pointer):
                    raise CopyError("MathType 无法保存并关闭公式对象。")

    def write(self, shape, formula, mathml):
        latex = re.sub(r"\\[dt]frac(?![a-zA-Z])", lambda _: r"\frac", formula.latex)
        latex = rf"\[{latex}\]" if formula.display else "$" + latex + "$"
        representations = [(MATHML, mathml), (TEX, latex)]
        with self.activate(shape) as pointer:
            blank_mtef = self.read_mtef(pointer)
            if blank_mtef is None:
                raise CopyError("无法读取空白 MathType 公式的二进制数据。")
            for language, value in representations:
                if not value:
                    continue
                length = len(value.encode("utf-16-le")) // 2
                if self.dll.MTSetEqnFromLangStr(pointer, language, value, length):
                    continue
                # The SDK reports baseline depth in 1/32-point units.
                baseline = self.dll.MTGetLastDimension(3) / 32
                current_mtef = self.read_mtef(pointer)
                if current_mtef and current_mtef != blank_mtef:
                    break
            else:
                raise CopyError("MathType 未能解析该公式。")
        return baseline


@contextmanager
def hidden_document():
    from pywintypes import com_error
    from win32com.client import DispatchEx, GetActiveObject

    try:
        app = GetActiveObject("Word.Application")
        owned = False
    except com_error as error:
        if error.hresult != -2147221021:  # MK_E_UNAVAILABLE, no running object.
            raise
        app = None
    if app is None or not app.Visible:
        try:
            app = DispatchEx("Word.Application")
        except com_error:
            raise CopyError("无法启动桌面版 Microsoft Word。请检查 Word 安装。") from None
        owned = True
    try:
        if owned:
            app.Visible = False
            app.DisplayAlerts = 0
            app.ScreenUpdating = False
        document = app.Documents.Add(Visible=False)
        try:
            document.ShowSpellingErrors = False
            document.ShowGrammaticalErrors = False
            yield document
        finally:
            document.Close(False)
    finally:
        if owned:
            app.Quit(False)


def stop_orphan_rpc_helpers(executable):
    from ctypes import wintypes
    import psutil

    user = c.WinDLL("user32", use_last_error=True)
    callback = c.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumThreadWindows.argtypes = (wintypes.DWORD, callback, wintypes.LPARAM)
    user.IsWindowVisible.argtypes = (wintypes.HWND,)

    def has_visible_window(process):
        visible = False

        @callback
        def collect(hwnd, _):
            nonlocal visible
            visible = visible or bool(user.IsWindowVisible(hwnd))
            return not visible

        for thread in process.threads():
            c.set_last_error(0)
            enumerated = user.EnumThreadWindows(thread.id, collect, 0)
            if visible or (not enumerated and c.get_last_error()):
                return True
        return False

    executable = executable.resolve()
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").casefold() != "mathtype.exe":
            continue
        try:
            # The caller has already confirmed a DCOM server startup failure.
            # Both helper modes can outlive a failed activation.
            if (Path(process.exe()).resolve() == executable
                    and tuple(arg.casefold() for arg in process.cmdline()[1:]) in {("-embedding",), ("-mtrpc",)}
                    and not has_visible_window(process)):
                process.terminate()
                process.wait(4)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired, OSError):
            continue


def start_ole_server(executable):
    import pythoncom

    try:
        return pythoncom.CoCreateInstance(PROG_ID, None, pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IUnknown)
    except pythoncom.com_error as error:
        if error.hresult != -2146959355:  # CO_E_SERVER_EXEC_FAILURE
            raise
        stop_orphan_rpc_helpers(executable)
        return pythoncom.CoCreateInstance(PROG_ID, None, pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IUnknown)


def insert_equation(document, target, formula, mathml, template, api, cached):
    from pywintypes import com_error

    start = target.Start
    target.Text = ""
    target = document.Range(start, start)
    if formula.display:
        paragraph = target.Paragraphs.Item(1)
        if paragraph.Range.Start < start:
            document.Range(start, start).InsertBefore("\r")
            start += 1
        if document.Range(start, start).Paragraphs.Item(1).Range.End > start + 1:
            document.Range(start, start).InsertBefore("\r")
        document.Range(start, start).InsertBefore("\t")
        start += 1
        if formula.tag:
            document.Range(start, start).InsertAfter("\t" + formula.tag)
        target = document.Range(start, start)

    shape = None
    if cached is not None:
        original, baseline = cached
        end = document.Content.End
        try:
            target.FormattedText = original.Range.FormattedText
            inserted = document.Content.End - end
            shapes = document.Range(start, start + inserted).InlineShapes
            if inserted > 0 and shapes.Count == 1 and shapes.Item(1).OLEFormat.ClassType.casefold() == PROG_ID.casefold():
                shape = shapes.Item(1)
        except com_error:
            pass
        if shape is None:
            inserted = document.Content.End - end
            if inserted > 0:
                document.Range(start, start + inserted).Delete()
    cloned = shape is not None
    if not cloned:
        end = document.Content.End
        document.Range(start, start).InsertFile(str(template), "MTBlankEqn", False, False, False)
        if document.Bookmarks.Exists("MTBlankEqn"):
            document.Bookmarks.Item("MTBlankEqn").Delete()
        shapes = document.Range(start, start + document.Content.End - end).InlineShapes
        if shapes.Count != 1:
            raise CopyError("Word 未能插入空白 MathType 公式。")
        shape = shapes.Item(1)
        baseline = api.write(shape, formula, mathml)
    if 0 < baseline <= shape.Height:
        # Align the mathematical baseline with the surrounding text or right-hand label.
        shape.Range.Font.Position = -baseline
    if formula.display:
        paragraph = shape.Range.ParagraphFormat
        paragraph.Alignment = 0
        paragraph.LeftIndent = paragraph.RightIndent = paragraph.FirstLineIndent = 0
        paragraph.TabStops.ClearAll()
        page = shape.Range.Sections.Item(1).PageSetup
        width = page.PageWidth - page.LeftMargin - page.RightMargin - page.Gutter
        if shape.Range.Information(12):  # wdWithInTable
            cell = shape.Range.Cells.Item(1)
            width = cell.Width - cell.LeftPadding - cell.RightPadding
        paragraph.TabStops.Add(width / 2, 1)
        paragraph.TabStops.Add(width, 2)
    return (shape, baseline), cloned


def mathtype_mathml(source):
    from lxml import etree

    math = f"{{{MATHML_NS}}}"
    over, under, operator = (math + tag for tag in ("mover", "munder", "mo"))
    accents = {over: {"\u02c9": "\u00af", "\u203e": "\u00af", "\u00a8": "\u0308"},
               under: {"\u203e": "\u00af", "\u0332": "\u00af"}}
    xml = deepcopy(source)
    for wrapper in xml.iter(over, under):
        if len(wrapper) == 2 and wrapper[1].tag == operator and not len(wrapper[1]):
            accent = wrapper[1]
            accent.text = accents[wrapper.tag].get(accent.text, accent.text)
    return etree.tostring(xml, encoding="unicode")


def publish(content, pre_rendered=None):
    from pywintypes import com_error

    library, dependencies, template = installation()
    if not content.formulas:
        raise CopyError("当前内容没有可转换的数学公式。")
    operation = "准备 MathML"
    try:
        unique = list(dict.fromkeys(content.formulas.values()))
        mathml = {formula: mathtype_mathml(xml) if xml is not None else None
                  for formula, xml in mathml_documents(unique, pre_rendered).items()}
        with TemporaryDirectory(prefix="ask-ai-ocr-word-") as folder:
            html = Path(folder) / "ocr.html"
            html.write_text('<html><head><meta charset="utf-8"></head><body>'
                            + markdown().render(content.source) + '</body></html>', encoding="utf-8-sig")
            operation = "启动 MathType OLE 服务"
            start_ole_server(template.parents[1] / "MathType.exe")
            operation = "写入 Word 草稿"
            with MathType(library, dependencies) as api:
                return publish_document(content, html, mathml, template, api)
    except (OSError, com_error) as error:
        code = f"（0x{error.hresult & 0xffffffff:08X}）" if isinstance(error, com_error) else ""
        raise CopyError(f"{operation}失败{code}。请确认 Word 和 MathType 可以正常打开后重试。") from error


def publish_document(content, html, mathml, template, api):
    import win32clipboard
    from pywintypes import com_error, error

    with hidden_document() as document:
        document.Range(0, 0).InsertFile(str(html), "", False, False, False)
        templates = {}
        writes = 0
        for index, (marker, formula) in enumerate(content.formulas.items(), 1):
            target = document.Content
            found = target.Find.Execute(FindText=marker, MatchCase=True, MatchWildcards=False, Wrap=0)
            if not found:
                raise CopyError(f"Word 未找到第 {index} 个公式的位置。")
            try:
                key = (formula.latex, formula.display)
                result, cloned = insert_equation(document, target, formula, mathml[formula], template, api, templates.get(key))
                if not cloned:
                    templates[key] = result
                    writes += 1
            except (CopyError, com_error) as error:
                message = str(error) if isinstance(error, CopyError) else f"本地接口错误 0x{error.hresult & 0xffffffff:08X}。"
                raise CopyError(f"第 {index} 个公式转换失败。{message}") from None
        if document.InlineShapes.Count != len(content.formulas):
            raise CopyError("MathType 公式数量核对失败，未发布到剪贴板。")
        # Materialize only the rich format we need. Flushing all delayed formats
        # can fail on Word's OLE/private clipboard formats.
        document.Content.Copy()
        try:
            win32clipboard.OpenClipboard()
            try:
                rich = win32clipboard.GetClipboardData(win32clipboard.RegisterClipboardFormat("Rich Text Format"))
            finally:
                win32clipboard.CloseClipboard()
        except error:
            rich = b""
        if not complete_rtf(rich, len(content.formulas)):
            file = html.with_suffix(".rtf")
            document.SaveAs2(str(file), FileFormat=6, AddToRecentFiles=False)
            rich = file.read_bytes()
        if not complete_rtf(rich, len(content.formulas)):
            raise CopyError("Word 的富文本未保留全部 MathType 对象。")
        set_word_clipboard({"Rich Text Format": rich.rstrip(b"\0") + b"\0", "CF_UNICODETEXT": as_plain(content)})
    return {"formulas": len(content.formulas), "writes": writes}


def complete_rtf(rich, expected):
    return (isinstance(rich, bytes) and rich.startswith(rb"{\rtf")
            and rich.count(rb"\objdata") == expected and rich.count(PROG_ID.encode("ascii")) >= expected)


def copy_mathtype(text, before, after, pure, *, pre_rendered=None):
    if not COPY_LOCK.acquire(blocking=False):
        raise CopyError("正在转换 MathType 公式，请等本次复制完成。")
    try:
        request = json.dumps({"text": text, "before": before, "after": after, "pure": pure,
                              "pre_rendered": pre_rendered}, ensure_ascii=False)
        try:
            result = subprocess.run([sys.executable, "-B", "-E", "-s", str(Path(__file__).resolve())],
                                    input=request.encode("utf-8"), capture_output=True,
                                    creationflags=subprocess.CREATE_NO_WINDOW, timeout=90)
            response = json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            raise CopyError("等待 Word 或 MathType 响应超时。请关闭两者中的弹窗，确认 MathType 可编辑后重试。") from None
        except (OSError, ValueError):
            raise CopyError("MathType 转换进程未能完成，请检查 Word 和 MathType 后重试。") from None
        if response.get("error"):
            raise CopyError(response["error"])
        return response
    finally:
        COPY_LOCK.release()


if __name__ == "__main__":
    import pythoncom

    pythoncom.OleInitialize()
    try:
        try:
            request = json.load(sys.stdin.buffer)
            pre_rendered = request.pop("pre_rendered", None)
            result = publish(markup(**request), pre_rendered)
        except CopyError as error:
            result = {"error": str(error)}
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    finally:
        c.windll.ole32.OleUninitialize()
