"""Project the editable OCR source onto plain text, LaTeX, and Word clipboard formats."""

from dataclasses import dataclass
from functools import lru_cache
from html import escape
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import shutil
import subprocess
from time import sleep
import unicodedata

from ocr_text import protected


class CopyError(ValueError):
    pass


@dataclass(frozen=True)
class Formula:
    latex: str
    display: bool
    tag: str = ""
    original: str = ""

    @property
    def source(self):
        return self.original or self.latex


MATHML = "http://www.w3.org/1998/Math/MathML"
OMML = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WORD_HTML_MATH = "http://schemas.microsoft.com/office/2004/12/omml"
TEX_FENCE = re.compile(r"\s*(`{3,}|~{3,})(?:latex|tex|math)?[ \t]*\r?\n(.*?)\r?\n\1\s*", re.DOTALL | re.IGNORECASE)
MATH_ENVIRONMENT = re.compile(r"\\begin\{(align\*?|aligned|equation\*?|gather\*?|gathered|multline\*?|split|[bpvBV]?matrix|cases)\}.*?\\end\{\1\}", re.DOTALL)
MATH_OPERATORS = re.compile(r"[=^_±×÷≤≥≠∑∫√]|\\(?:frac|dfrac|tfrac|sqrt|sum|prod|int|lim|binom|nabla|partial)\b")
FUNCTIONS = {"sin", "cos", "tan", "cot", "sec", "csc", "sinh", "cosh", "tanh", "exp", "log", "ln", "lim", "min", "max"}
TAG_TOKENS = re.compile(r"\\[A-Za-z]+|\\[\s\S]|[{}]")
TAG_ARGUMENT = re.compile(r"\*?\s*\{([^{}]+)\}")
KATEX_PROGRAM = r"""
const fs = require('fs');
const katex = require(process.argv[1]);
const formulas = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(formulas.map(({latex, display}) => {
  try {
    return katex.renderToString(latex, {output: 'mathml', displayMode: display,
      throwOnError: true, trust: false, strict: 'ignore', maxExpand: 1000});
  } catch (_) { return null; }
})));
"""


@dataclass
class Markup:
    source: str
    formulas: dict[str, Formula]
    ranges: dict[str, tuple[int, int]]

    def expand(self, text, formatter):
        if not self.formulas:
            return text
        prefix = next(iter(self.formulas)).split("M", 1)[0]
        return re.sub(prefix + r"M\d+Z", lambda match: formatter(self.formulas[match[0]])
                      if match[0] in self.formulas else match[0], text)


def equation_body(text):
    trimmed = text.strip()
    outer = re.fullmatch(r"\\begin\{equation\*?\}(.*?)\\end\{equation\*?\}", trimmed, re.DOTALL)
    return outer[1].strip() if outer else trimmed


def make_formula(body, display):
    depth = 0
    for token in TAG_TOKENS.finditer(body):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
        elif not depth and token[0] == r"\tag" and (match := TAG_ARGUMENT.match(body, token.end())):
            label = match[1].strip()
            if label:
                tag = label if label.startswith("(") and label.endswith(")") else f"({label})"
                return Formula((body[:token.start()] + body[match.end():]).strip(), display, tag, body)
    return Formula(body, display)


def bare_equation(text):
    if not MATH_OPERATORS.search(text) or re.search(r"(?m)^\s*(?:#|>|[-*] )|```|\*\*|https?:", text):
        return False
    without_labels = re.sub(r"\\(?:text|mathrm|mathsf|mathbf|operatorname)\{[^{}]*\}", "", text)
    without_commands = re.sub(r"\\[a-zA-Z]+", "", without_labels)
    words = set(re.findall(r"[A-Za-z]{3,}", without_commands))
    return words <= FUNCTIONS and not re.search(r"[\u2e80-\u9fff]|[!?]", without_commands)


def markup(text, before="", after="", *, pure=False):
    """Mask equations before Markdown parsing, including selection inside an equation."""
    document = before + text + after
    start, end = len(before), len(before) + len(text)
    spans = protected(document)
    formulas = []
    for span in spans:
        if span.kind not in {"math", "display"} or span.end <= start or span.start >= end:
            continue
        delimiter = 1 if document[span.start:span.start + 1] == "$" and span.kind == "math" else 2
        body = equation_body(document[max(start, span.start + delimiter):min(end, span.end - delimiter)])
        if body:
            formulas.append((max(start, span.start) - start, min(end, span.end) - start,
                             make_formula(body, span.kind == "display")))
    for match in MATH_ENVIRONMENT.finditer(document, start, end):
        if not any(span.start < match.end() and match.start() < span.end for span in spans):
            formulas.append((match.start() - start, match.end() - start, make_formula(equation_body(match[0]), True)))

    if not formulas and text.strip():
        fence = TEX_FENCE.fullmatch(text)
        if fence and (pure or re.match(r"\s*(?:`{3,}|~{3,})(?:latex|tex|math)\b", text, re.IGNORECASE)):
            return markup(fence[2], pure=True)
        if not fence and (pure or bare_equation(text)):
            lines = list(re.finditer(r"[^\r\n]+", text))
            if len(lines) > 1 and all(bare_equation(line[0]) and line[0].count("{") == line[0].count("}")
                                      and "\\\\" not in line[0] for line in lines):
                formulas = [(line.start(), line.end(), make_formula(equation_body(line[0]), True)) for line in lines]
            else:
                formulas = [(0, len(text), make_formula(equation_body(text), True))]

    prefix = f"QK{token_hex(10).upper()}M"
    items, fragments, ranges = {}, [], {}
    cursor = 0
    for first, last, formula in sorted(formulas, key=lambda item: item[0]):
        marker = f"{prefix}{len(items)}Z"
        items[marker] = formula
        ranges[marker] = (first, last)
        fragments.extend((text[cursor:first], marker))
        cursor = last
    fragments.append(text[cursor:])
    return Markup("".join(fragments), items, ranges)


@lru_cache(maxsize=1)
def markdown():
    from markdown_it import MarkdownIt

    parser = MarkdownIt("default", {"html": False, "linkify": False, "breaks": True})
    parser.enable("table")

    def image_alt(renderer, tokens, index, options, env):
        return escape(renderer.renderInlineAsText(tokens[index].children or [], options, env))

    parser.add_render_rule("image", image_alt)
    return parser


def inline_text(tokens):
    result = []
    for token in tokens:
        if token.type in {"text", "code_inline"}:
            result.append(token.content)
        elif token.type in {"softbreak", "hardbreak"}:
            result.append("\n")
        elif token.type == "image":
            result.append(inline_text(token.children or []))
    return "".join(result)


FORMULA_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "θ", "iota": "ι", "kappa": "κ", "lambda": "λ",
    "mu": "μ", "nu": "ν", "xi": "ξ", "omicron": "ο", "pi": "π", "varpi": "π", "rho": "ρ", "varrho": "ρ",
    "sigma": "σ", "varsigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ",
    "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "infty": "∞", "partial": "∂", "nabla": "∇", "hbar": "ℏ", "ell": "ℓ", "emptyset": "∅", "varnothing": "∅",
    "forall": "∀", "exists": "∃", "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆", "supset": "⊃",
    "supseteq": "⊇", "cup": "∪", "cap": "∩", "pm": "±", "mp": "∓", "times": "×", "cdot": "·", "div": "÷",
    "oplus": "⊕", "otimes": "⊗", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠",
    "approx": "≈", "equiv": "≡", "sim": "∼", "simeq": "≃", "cong": "≅", "propto": "∝", "ll": "≪", "gg": "≫",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔", "Rightarrow": "⇒", "Leftarrow": "⇐",
    "Leftrightarrow": "⇔", "iff": "⇔", "mapsto": "↦", "sum": "∑", "prod": "∏", "int": "∫", "iint": "∬",
    "iiint": "∭", "oint": "∮", "dots": "...", "ldots": "...", "cdots": "⋯", "circ": "∘", "degree": "°",
    "prime": "′", "perp": "⊥", "parallel": "∥", "angle": "∠", "triangle": "△", "|": "‖", "Vert": "‖",
    "lVert": "‖", "rVert": "‖", "langle": "⟨", "rangle": "⟩", "{": "{", "}": "}", "&": "&", "%": "%",
    "#": "#", "_": "_", "$": "$", ",": " ", ";": " ", ":": " ", "quad": " ", "qquad": " ", " ": " ",
    "!": "", "\\": "\n",
}
FORMULA_WRAPPERS = {"text", "mathrm", "mathbf", "mathit", "mathsf", "mathcal", "mathbb", "bm", "boldsymbol", "operatorname"}
FORMULA_FUNCTIONS = FUNCTIONS | {"arcsin", "arccos", "arctan", "liminf", "limsup", "sup", "inf", "det", "ker", "deg", "dim", "gcd"}
FORMULA_ACCENTS = {
    "hat": ("hat", "\u0302"), "bar": ("bar", "\u0304"), "overline": ("bar", "\u0304"), "vec": ("vec", "\u20d7"),
    "dot": ("dot", "\u0307"), "ddot": ("ddot", "\u0308"), "tilde": ("tilde", "\u0303"),
}
MATRIX_DELIMITERS = {"matrix": "[]", "bmatrix": "[]", "pmatrix": "()", "Bmatrix": "{}", "vmatrix": "||", "Vmatrix": "‖‖"}
LINE_ENVIRONMENTS = {"aligned", "align", "align*", "gathered", "gather", "gather*", "equation", "equation*", "multline", "multline*", "split", "cases"}
FORMULA_TOKEN = re.compile(r"\\(?:[a-zA-Z]+|[\s\S])|[{}\[\]_^&\\]|[^{}\[\]_^&\\]+")
FORMULA_SPACE = re.compile(r"\s*")
FORMULA_DEGREE = re.compile(r"\s*\\(?:circ|degree)(?![a-zA-Z])")
ROW_SPACING = re.compile(r"\s*\[\s*[+-]?(?:\d+(?:\.\d+)?|\.\d+)\s*(?:pt|em|ex|mm|cm|in|mu)\s*\]")
FORMULA_ATOM = re.compile(r"(?:\d+(?:\.\d+)?|[^\W\d_][\u0300-\u036f\u20d0-\u20ff]*|[∞∂∇])(?:[_^][^\W_]+|[°′'])*\Z")
SCRIPT_IDENTIFIER = re.compile(r"[^\W_]+\Z")


def enclosing_parentheses(text):
    if not text.startswith("(") or not text.endswith(")"):
        return False
    depth = 0
    for index, character in enumerate(text):
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return index == len(text) - 1
    return False


def fraction_term(text, *, numerator=False):
    operand = text.strip()
    if FORMULA_ATOM.fullmatch(operand) or enclosing_parentheses(operand):
        return operand
    if numerator:
        if operand.startswith(("√", "∛")) and (FORMULA_ATOM.fullmatch(operand[1:]) or enclosing_parentheses(operand[1:])):
            return operand
        function, _, arguments = operand.partition("(")
        if (function in FORMULA_FUNCTIONS or len(function) == 1 and function.isalpha()) and enclosing_parentheses("(" + arguments):
            return operand
    return f"({operand})"


class IncompleteFormula(ValueError):
    pass


class FormulaReader:
    """Render the readable subset while respecting groups and nested environments."""

    def __init__(self, latex):
        self.latex = latex
        self.position = 0

    def take(self, text):
        if self.latex.startswith(text, self.position):
            self.position += len(text)
            return True
        return False

    def delimited(self, closing):
        value = self.read((closing,))
        if not self.take(closing):
            raise IncompleteFormula
        return value

    def group(self, opening="{", closing="}"):
        start = FORMULA_SPACE.match(self.latex, self.position).end()
        if self.latex.startswith(opening, start):
            self.position = start + 1
            return self.delimited(closing)
        return None

    def read(self, stops=()):
        output = []
        while self.position < len(self.latex) and not self.latex.startswith(stops, self.position):
            token = FORMULA_TOKEN.match(self.latex, self.position)
            item = token[0]
            self.position = token.end()
            if item.startswith("\\") and len(item) > 1:
                item = self.command(item[1:])
            elif item == "{":
                item = "{" + self.delimited("}") + "}"
            elif item == "[" and "]" in stops:
                item = "[" + self.delimited("]") + "]"
            elif item in {"_", "^"}:
                item = self.script(item)
            output.append(item)
        return "".join(output)

    def script(self, marker):
        if marker == "^" and (degree := FORMULA_DEGREE.match(self.latex, self.position)):
            self.position = degree.end()
            return "°"
        group = self.group()
        if group is None:
            return marker
        group = group.strip()
        if marker == "^" and group in {"∘", "°"}:
            return "°"
        return marker + (group if SCRIPT_IDENTIFIER.fullmatch(group) or enclosing_parentheses(group) else f"({group})")

    def script_base(self, value):
        following = FORMULA_SPACE.match(self.latex, self.position).end()
        return f"({value})" if self.latex[following:following + 1] in {"_", "^"} else value

    def command(self, name):
        if name in FORMULA_SYMBOLS:
            return FORMULA_SYMBOLS[name]
        if name in FORMULA_FUNCTIONS:
            return name
        if name in {"left", "right"}:
            self.position = FORMULA_SPACE.match(self.latex, self.position).end()
            self.take(".")  # TeX's invisible delimiter.
            return ""

        start = self.position
        if name in {"frac", "dfrac", "tfrac"}:
            numerator = self.group()
            if numerator is not None and (denominator := self.group()) is not None:
                return self.script_base(fraction_term(numerator, numerator=True) + "/" + fraction_term(denominator))
        elif name == "sqrt":
            index = self.group("[", "]")
            if (base := self.group()) is not None:
                if index is not None and (index := index.strip()) not in {"", "2", "3"}:
                    return f"root({index}, {base.strip()})"
                operand = fraction_term(base)
                if "^" in operand and not enclosing_parentheses(operand):
                    operand = f"({operand})"
                return self.script_base(("∛" if index == "3" else "√") + operand)
        elif name in FORMULA_WRAPPERS:
            if (value := self.group()) is not None:
                return value
        elif name in FORMULA_ACCENTS:
            if (value := self.group()) is not None:
                label, mark = FORMULA_ACCENTS[name]
                value = value.strip()
                if value and all(unicodedata.combining(character) for character in value[1:]):
                    return unicodedata.normalize("NFC", value + mark)
                return f"{label}({value})"
        elif name == "begin":
            kind = self.group()
            if kind in MATRIX_DELIMITERS or kind in LINE_ENVIRONMENTS:
                return self.environment(kind)
        self.position = start
        return "\\" + name

    def environment(self, kind):
        closing = r"\end{" + kind + "}"
        rows, cells = [], []
        while True:
            cells.append(self.read(("&", r"\\", closing)))
            if self.take("&"):
                continue
            rows.append(cells)
            if self.take(closing):
                break
            if not self.take(r"\\"):
                raise IncompleteFormula
            self.take("*")
            if spacing := ROW_SPACING.match(self.latex, self.position):
                self.position = spacing.end()
            cells = []

        if rows and len(rows[-1]) == 1 and not rows[-1][0].strip():
            rows.pop()  # A trailing row break need not produce an empty line.
        if kind in MATRIX_DELIMITERS:
            left, right = MATRIX_DELIMITERS[kind]
            return left + "; ".join(", ".join(cell.strip() for cell in row) for row in rows) + right
        if kind == "cases":
            return "{" + "\n ".join(", ".join(cell.strip() for cell in row if cell.strip()) for row in rows) + "}"
        return "\n".join("".join(row).strip() for row in rows)


def readable_formula(latex: str) -> str:
    """Convert LaTeX for plain-text export without starting any external process."""
    try:
        value = FormulaReader(latex).read()
    except (IncompleteFormula, RecursionError):
        return latex
    return re.sub(r"[ \t]+", " ", value).strip()


def as_plain(content):
    """Keep Markdown content and list order, flatten table cells to TSV."""
    output, lists = [], []
    cells = None
    prefix = ""
    for token in markdown().parse(content.source):
        kind = token.type
        if kind == "inline":
            value = content.expand(inline_text(token.children or []),
                                   lambda formula: readable_formula(formula.latex) + (f" {formula.tag}" if formula.tag else ""))
            if cells is not None:
                cells.append(re.sub(r"[\t\r\n]+", " ", value).strip())
            else:
                output.append(prefix + value)
                prefix = ""
        elif kind in {"fence", "code_block"}:
            output.append(prefix + token.content.rstrip("\n"))
            prefix = ""
        elif kind == "tr_open":
            cells = []
        elif kind == "tr_close":
            output.append("\t".join(cells))
            cells = None
        elif kind == "ordered_list_open":
            lists.append(int(token.attrGet("start") or 1))
        elif kind == "bullet_list_open":
            lists.append(None)
        elif kind in {"ordered_list_close", "bullet_list_close"}:
            lists.pop()
        elif kind == "list_item_open":
            ordinal = lists[-1]
            prefix = "  " * (len(lists) - 1) + (f"{ordinal}. " if ordinal is not None else "• ")
            if ordinal is not None:
                lists[-1] += 1
        elif kind == "list_item_close":
            prefix = ""
    return "\n".join(output).strip("\n")


def plain_text(text, *, pure=False):
    return as_plain(markup(text, pure=pure))


def katex_asset():
    folder = Path(__file__).resolve().parent
    for path in (folder / "webui/vendor/katex/katex.min.js", folder / "webview/assets/vendor/katex/katex.min.js"):
        if path.is_file():
            return path
    raise CopyError("找不到离线公式组件，请重新安装 AI截图OCR 后端。")


def office_transform():
    from lxml import etree

    for root in dict.fromkeys(os.environ.get(name, "") for name in ("ProgramFiles", "ProgramFiles(x86)")):
        if not root:
            continue
        for folder in ("Microsoft Office/root/Office16", "Microsoft Office/Office16"):
            stylesheet = Path(root) / folder / "MML2OMML.XSL"
            if stylesheet.is_file():
                return etree.XSLT(etree.parse(str(stylesheet)), access_control=etree.XSLTAccessControl.DENY_ALL)
    raise CopyError("找不到 Word 的 MML2OMML.XSL 公式转换组件。")


def mathml_documents(formulas, pre_rendered=None):
    """Parse KaTeX output from the WebView or the offline CLI renderer."""
    from lxml import etree

    if not formulas:
        return {}
    if pre_rendered is None:
        node = shutil.which("node.exe") or Path(os.environ.get("ProgramFiles", "")) / "nodejs/node.exe"
        if not Path(node).is_file():
            raise CopyError("复制 Word 公式需要本机的 Node.js。")
        values = [{"latex": formula.latex, "display": formula.display} for formula in formulas]
        try:
            worker = subprocess.run([str(node), "-e", KATEX_PROGRAM, str(katex_asset())],
                                    input=json.dumps(values, ensure_ascii=False).encode("utf-8"),
                                    capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15, check=True)
            rendered = json.loads(worker.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            raise CopyError("离线公式转换失败，请重试。") from None
    else:
        if not isinstance(pre_rendered, dict):
            raise CopyError("无法读取预览公式。")
        rendered = [pre_rendered.get(json.dumps([formula.latex, formula.display], ensure_ascii=False, separators=(",", ":")))
                    for formula in formulas]
    result = {}
    math = f"{{{MATHML}}}"
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    for formula, entry in zip(formulas, rendered, strict=True):
        result[formula] = None
        if not isinstance(entry, str) or not entry:
            continue
        try:
            parsed = etree.fromstring(entry.encode("utf-8"), parser=parser)
        except (UnicodeError, etree.XMLSyntaxError):
            continue
        xml = parsed if parsed.tag == math + "math" else parsed.find(f".//{math}math")
        if xml is None or parsed.getroottree().docinfo.doctype or any(
                not isinstance(node.tag, str) or not node.tag.startswith(math) for node in xml.iter()):
            continue
        for annotation in xml.findall(f".//{math}annotation"):
            annotation.getparent().remove(annotation)
        for operator in xml.findall(f".//{math}mo"):
            if operator.text in {"\u2061", "\u2062", "\u2063", "\u2064"} and len(operator) == 0:
                operator.getparent().remove(operator)
        for cell in xml.findall(f".//{math}mtd"):
            if "".join(cell.itertext()).strip() or any(
                    node.tag not in {math + "mrow", math + "mstyle", math + "mspace"}
                    for node in cell.iterdescendants()):
                continue
            if cell.get("width") is not None:
                cell.getparent().remove(cell)
            else:
                # A real matrix can contain an intentional blank. Keep its column.
                cell.clear()
                etree.SubElement(cell, math + "mtext").text = "\u00a0"
        result[formula] = xml
    return result


def word_math(formulas, pre_rendered=None):
    from lxml import etree

    documents = mathml_documents(formulas, pre_rendered)
    transform = office_transform()
    omml = f"{{{OMML}}}"
    result = {}
    for index, (formula, xml) in enumerate(documents.items(), 1):
        if xml is None:
            raise CopyError(f"第 {index} 个公式无法生成可编辑的 Word 公式。请检查该公式的 LaTeX 语法。")
        try:
            mathml = etree.tostring(xml, encoding="ascii", xml_declaration=False, with_tail=False).decode("ascii")
            equation = transform(xml).getroot()
            if equation is None or equation.tag != omml + "oMath" or len(equation) == 0:
                raise ValueError("invalid OMML")
            for expression in equation.iter(omml + "e"):
                if len(expression) == 0 and not expression.text:
                    etree.SubElement(etree.SubElement(expression, omml + "r"), omml + "t").text = "\u00a0"
            if formula.display:
                paragraph = etree.Element(omml + "oMathPara", nsmap={"m": OMML})
                paragraph.append(equation)
                equation = paragraph
            html_xml = etree.tostring(equation, encoding="unicode", with_tail=False).replace(OMML, WORD_HTML_MATH)
            result[formula] = (mathml, "<!--[if gte mso 12]>" + html_xml + "<![endif]-->")
        except (ValueError, etree.LxmlError):
            raise CopyError(f"第 {index} 个公式未能转换为 Word 原生公式。") from None
    return result


def cf_html(fragment):
    before = (f'<html xmlns:m="{WORD_HTML_MATH}"><head><meta charset="utf-8"></head>'
              '<body><!--StartFragment-->').encode("ascii")
    body = fragment.encode("utf-8")
    after = b"<!--EndFragment--></body></html>"
    header = "Version:1.0\r\nStartHTML:{:010d}\r\nEndHTML:{:010d}\r\nStartFragment:{:010d}\r\nEndFragment:{:010d}\r\n"
    start = len(header.format(0, 0, 0, 0))
    first, last = start + len(before), start + len(before) + len(body)
    return header.format(start, last + len(after), first, last).encode("ascii") + before + body + after + b"\0"


def word_formats(content, pre_rendered=None):
    formulas = list(dict.fromkeys(content.formulas.values()))
    equations = word_math(formulas, pre_rendered) if formulas else {}
    rendered = markdown().render(content.source)
    for marker, formula in content.formulas.items():
        if not formula.display or not formula.tag:
            continue
        table = numbered_equation_html(equations[formula][1], formula.tag)
        rendered = rendered.replace(f"<p>{marker}</p>", table)
    html = "".join(part if part.startswith("<") else content.expand(
        part, lambda formula: equations[formula][1] + (f" {escape(formula.tag)}" if formula.tag else ""))
        for part in re.split(r"(<[^>]+>)", rendered))
    result = {"HTML Format": cf_html(html), "CF_UNICODETEXT": as_plain(content)}
    only = content.formulas.get(content.source.strip())
    if only is not None and not only.tag:
        mathml = equations[only][0]
        native = mathml.encode("utf-16-le") + b"\0\0"
        result.update({"MathML": native, "MathML Presentation": native, "CF_UNICODETEXT": mathml})
    return result


def numbered_equation_html(equation, tag):
    cell = 'vertical-align:middle;border:none'
    return ('<table width="100%" border="0" cellspacing="0" cellpadding="0" '
            'style="width:100%;border:none;border-collapse:collapse"><tr>'
            f'<td width="15%" style="width:15%;{cell}">&nbsp;</td>'
            f'<td width="70%" align="center" style="width:70%;text-align:center;{cell}">'
            f'<p style="text-align:center">{equation}</p></td>'
            f'<td width="15%" align="right" style="width:15%;text-align:right;{cell}">'
            f'<p style="text-align:right">{escape(tag)}</p></td></tr></table>\n')


def set_word_clipboard(formats):
    import win32clipboard
    import win32con
    from pywintypes import error

    indexed = [(win32con.CF_UNICODETEXT if name == "CF_UNICODETEXT" else win32clipboard.RegisterClipboardFormat(name), value)
               for name, value in formats.items()]
    for attempt in range(20):
        try:
            win32clipboard.OpenClipboard()
            break
        except error:
            if attempt == 19:
                raise CopyError("剪贴板正在被其他应用占用，请稍后重试。") from None
            sleep(.025)
    try:
        win32clipboard.EmptyClipboard()
        for identifier, value in indexed:
            win32clipboard.SetClipboardData(identifier, value)
    finally:
        win32clipboard.CloseClipboard()


def copy_result(action, text, before="", after="", *, pure=False, pre_rendered=None):
    if action == "markdown":
        return {"text": text}
    if action == "mathtype":
        from ocr_mathtype import copy_mathtype

        return copy_mathtype(text, before, after, pure, pre_rendered=pre_rendered)
    content = markup(text, before, after, pure=pure)
    if action == "plain":
        return {"text": as_plain(content)}
    if action == "latex":
        if not content.formulas:
            raise CopyError("当前内容没有识别出 LaTeX 公式。")
        return {"text": "\n".join(formula.source for formula in content.formulas.values())}
    if action == "word":
        if not text.strip():
            raise CopyError("当前没有可复制的内容。")
        set_word_clipboard(word_formats(content, pre_rendered))
        return {"formulas": len(content.formulas)}
    raise CopyError("未知复制格式。")
