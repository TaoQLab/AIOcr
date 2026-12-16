"""Text transformations for OCR results. Protected spans retain their exact bytes."""

from dataclasses import dataclass
import re
from secrets import token_hex


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str


FENCE = re.compile(r"(?m)^ {0,3}(`{3,}|~{3,})[^\r\n]*")
INLINE = re.compile(r"`+|\\[([]|\$\$|\$")
CJK = r"\u2e80-\u9fff\uf900-\ufaff"
STRUCTURE = re.compile(r"^\s*(?:#{1,6}[ \t]|>|[-+*][ \t]|\d+[.)][ \t]|(?:[-*_][ \t]*){3,}$)")
INDENTED_CODE = re.compile(r"(?m)^(?: {4}|\t)[^\r\n]+")
TABLE_DELIMITER = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
CN = str.maketrans(",;:!?()", "，；：！？（）")
EN = str.maketrans("，；：！？（）。“”‘’、", ",;:!?().\"\"'',")
FORMAT_COMMANDS = {"paragraphs", "merge", "split", "spaces", "punct-auto", "punct-zh", "punct-en", "delimiters"}
BARE_BLOCK = re.compile(r"\\begin\{(align\*?|aligned|equation\*?|gather\*?|gathered|multline\*?|split|[bpvBV]?matrix|cases)\}.*?\\end\{\1\}", re.DOTALL)
REFERENCE = re.compile(r"\((?:\d+(?:[-–—.]\d+)*|[A-Za-z])\)")
HAN = rf"[{CJK}，。；：！？、（）【】“”‘’]"


def escaped(text, index):
    start = index
    while start > 0 and text[start - 1] == "\\":
        start -= 1
    return (index - start) % 2 != 0


def fenced_spans(text):
    offset = 0
    while opener := FENCE.search(text, offset):
        marker = opener[1]
        closing = re.compile(rf"(?m)^ {{0,3}}{marker[0]}{{{len(marker)},}}[ \t]*(?=\r?$)")
        match = closing.search(text, opener.end())
        offset = match.end() if match else len(text)
        yield Span(opener.start(), offset, "code")


def inline_spans(text, start, end):
    offset = start
    while opener := INLINE.search(text, offset, end):
        offset = opener.end()
        marker = opener[0]
        if escaped(text, opener.start()):
            continue
        if marker.startswith("`"):
            closer = re.compile(r"(?<!`)" + marker + r"(?!`)")
            kind = "code"
        elif marker in {"$", "$$"}:
            if marker == "$" and (offset == end or text[offset].isspace()):
                continue
            closer = re.compile(r"(?<!\$)" + re.escape(marker) + r"(?!\$)")
            kind = "display" if marker == "$$" else "math"
        else:
            closer = re.compile(re.escape(r"\)" if marker == "\\(" else r"\]"))
            kind = "math" if marker == "\\(" else "display"
        limit = end
        if marker == "$" or marker == "\\(":
            newline = text.find("\n", offset, end)
            if newline >= 0:
                limit = newline
        for match in closer.finditer(text, offset, limit):
            if escaped(text, match.start()) or (marker == "$" and text[match.start() - 1].isspace()):
                continue
            offset = match.end()
            yield Span(opener.start(), offset, kind)
            break


def protected(text):
    result = []
    offset = 0
    for block in list(fenced_spans(text)) + [Span(len(text), len(text), "end")]:
        candidates = list(inline_spans(text, offset, block.start)) + [
            Span(m.start(), m.end(), "code") for m in INDENTED_CODE.finditer(text, offset, block.start)]
        for span in sorted(candidates, key=lambda item: (item.start, -item.end)):
            if not result or result[-1].end <= span.start:
                result.append(span)
            elif result[-1].end < span.end:
                first = result.pop()
                result.append(Span(first.start, span.end, "code"))
        if block.kind == "code":
            result.append(block)
        offset = block.end
    return result


def table_rows(text):
    lines = list(re.finditer(r"(?m)^[^\r\n]+", text))
    for index, row in enumerate(lines):
        value = row[0].strip()
        if "|" not in value or not TABLE_DELIMITER.fullmatch(value) or index == 0:
            continue
        above = lines[index - 1]
        if "|" not in above[0] or text[above.end():row.start()] not in {"\n", "\r\n"}:
            continue
        last = row
        for candidate in lines[index + 1:]:
            if "|" not in candidate[0] or text[last.end():candidate.start()] not in {"\n", "\r\n"}:
                break
            last = candidate
        yield Span(above.start(), last.end(), "table")


def patch(text, spans, change, protect=lambda value, kind: value):
    result = []
    offset = 0
    for span in spans:
        result.extend((change(text[offset:span.start]), protect(text[span.start:span.end], span.kind)))
        offset = span.end
    result.append(change(text[offset:]))
    return "".join(result)


def cover_lines(text, spans):
    blocks = sorted([(text.rfind("\n", 0, span.start) + 1, text.find("\n", span.end))
                     for span in spans])
    merged = []
    for start, stop in blocks:
        end = len(text) if stop < 0 else stop
        if merged and start < merged[-1].end:
            start = merged.pop().start
        merged.append(Span(start, end, "block"))
    return merged


def combine_lines(text, *, smart):
    lines = re.split(r"(\r?\n[ \t]*(?:\r?\n[ \t]*)*)", text)
    result = [lines[0].strip(" \t")]
    for index in range(1, len(lines), 2):
        separator, right = lines[index:index + 2]
        left, right = result[-1], right.strip(" \t")
        structural = STRUCTURE.match(lines[index - 1]) or STRUCTURE.match(lines[index + 1])
        ended = re.search(r"[。！？；：.!?:]$", left)
        if not left or not right or structural or left.endswith("\\") or (smart and (ended or separator.count("\n") > 1)):
            newline = "\r\n" if separator.startswith("\r\n") else "\n"
            result.extend((newline * min(separator.count("\n"), 2), right))
            continue
        space = "" if (re.search(HAN + "$", left) and re.match(HAN, right)) or re.match(r"[,.;:!?，。；：！？、)）]", right) else " "
        result[-1] = left + space + right
    return "".join(result)


def convert_delimiter(value, kind):
    if kind not in {"math", "display"}:
        return value
    for opener, closer, new_open, new_close in (("$$", "$$", "\\[", "\\]"), ("$", "$", "\\(", "\\)"),
                                               ("\\[", "\\]", "$$", "$$"), ("\\(", "\\)", "$", "$")):
        if value.startswith(opener):
            return new_open + value[len(opener):-len(closer)] + new_close
    return value


def format_text(command, text, before="", after=""):
    start, end = len(before), len(before) + len(text)
    document = before + text + after
    guards = protected(document)
    for match in BARE_BLOCK.finditer(document):
        if not any(span.start < match.end() and match.start() < span.end for span in guards):
            guards.append(Span(match.start(), match.end(), "environment"))
    guards.sort(key=lambda span: span.start)
    tables = list(table_rows(document))
    if any(span.start < start < span.end or span.start < end < span.end for span in guards + tables):
        raise ValueError("选区从公式、代码或表格内部截断，请选中完整内容后再试。")
    if command == "delimiters":
        return patch(text, [Span(s.start - start, s.end - start, s.kind) for s in guards
                            if start <= s.start and s.end <= end], lambda value: value, convert_delimiter)
    if command in {"paragraphs", "merge", "split", "spaces"}:
        block_spans = cover_lines(document, [span for span in guards if span.kind != "math"] + tables)
        guards = block_spans + [s for s in guards if s.kind == "math"
                                and not any(b.start <= s.start < b.end for b in block_spans)]
    spans = sorted((Span(max(0, s.start - start), min(len(text), s.end - start), s.kind) for s in guards
                    if s.start < end and start < s.end), key=lambda item: item.start)
    if command in {"paragraphs", "merge", "split", "spaces"}:
        def transform(part, masker):
            if command in {"paragraphs", "merge"}:
                return combine_lines(part, smart=command == "paragraphs")
            if command == "split":
                boundary = rf"[。！？；;!?]|(?<!\.)\.(?=[ \t]|[{CJK}])"
                return re.sub(r"(" + boundary + r")[ \t]*(?=[^\s])", r"\1\n\n", part)
            part = re.sub(r"(?m)^[ \t]+|[ \t]+(?=\r?$)", "", part)
            part = re.sub(r"[ \t]{2,}", " ", part)
            formula = re.escape(masker.prefix) + r"\d+Z"
            return re.sub(rf"({HAN}) (?=[A-Za-z0-9]|{HAN})|({formula}|[A-Za-z0-9]) (?={HAN})",
                          lambda hit: hit[1] or hit[2], part)

        # Inline math is temporarily opaque so paragraphs can flow through it.
        items = [s for s in spans if s.kind == "math"]
        blockers = [s for s in spans if s.kind != "math"]
        output, index = [], 0
        for block in blockers + [Span(len(text), len(text), "end")]:
            masks = [Span(s.start - index, s.end - index, s.kind) for s in items if index <= s.start < block.start]
            masker = Mask(text[index:block.start], masks)
            formatted = transform(masker.text, masker)
            output.extend((masker.restore(formatted), text[block.start:block.end]))
            index = block.end
        return "".join(output)
    if command in {"punct-auto", "punct-zh", "punct-en"}:
        natural = patch(text, spans, lambda value: value, lambda _value, _kind: "")
        to_chinese = command == "punct-zh" or (command == "punct-auto" and re.search(rf"[{CJK}]", natural))
        if not to_chinese:
            return patch(text, spans, lambda part: part.translate(EN))

        def to_zh(part):
            def convert(value):
                value = re.sub(r'(?<!\\)"([^"\r\n]+)"', r"“\1”", value)
                value = re.sub(r"(?<![\w\\])'([^'\r\n]+)'(?!\w)", r"‘\1’", value)
                value = re.sub(r"(?<=\d)[,:](?=\d)|[,;:!?()]", lambda m: (
                    m[0] if m.start() and m.end() < len(value) and value[m.start()-1].isdigit()
                    and value[m.end()].isdigit() and m[0] in ",:" else m[0].translate(CN)), value)
                return re.sub(rf"(?<!\.|\s)\.(?!\d|\.)(?=[{CJK}\s，；：！？）”’]|$)", "。", value)
            return "".join(chunk if REFERENCE.fullmatch(chunk) else convert(chunk)
                           for chunk in re.split("(" + REFERENCE.pattern + ")", part))
        # Quotes can surround inline math. Convert the pair while keeping its
        # contents opaque, then restore the exact equation or code.
        masker = Mask(text, spans)
        return masker.restore(to_zh(masker.text))
    raise ValueError("未知排版操作。")


class Mask:
    def __init__(self, text, spans):
        self.prefix = f"QK{token_hex(6).upper()}P"
        self.values = []

        def replace(value, _kind):
            marker = f"{self.prefix}{len(self.values):04d}Z"
            self.values.append((marker, value))
            return marker
        self.text = patch(text, spans, lambda part: part, replace)

    def restore(self, output):
        words = re.findall(re.escape(self.prefix) + r"\d+Z", output)
        if words != [marker for marker, _ in self.values]:
            raise ValueError("译文未完整保留公式或 Markdown 标记，请重试或切换模型。")
        lookup = dict(self.values)
        return re.sub(re.escape(self.prefix) + r"\d+Z", lambda match: lookup[match[0]], output)


class TranslationMask(Mask):
    def __init__(self, text, spans):
        super().__init__(text, spans)
        self.lookup = dict(self.values)
        nonce = re.escape(self.prefix[:-1])
        # A malformed token must not consume the next marker.
        self.marker = re.compile(nonce + rf"(?:P([0-9]+)Z|(?:(?!{nonce})[A-Za-z0-9_])*)",
                                 re.IGNORECASE | re.ASCII)
        self.nonce_prefixes = [self.prefix[:size] for size in range(len(self.prefix) - 1, 0, -1)]

    def partial_length(self, output):
        tail = output[-len(self.prefix):].upper()
        return next((len(prefix) for prefix in self.nonce_prefixes if tail.endswith(prefix)), 0)

    def natural_text(self):
        return self.marker.sub(" ", self.text) if self.lookup else self.text

    def restore_translation(self, output):
        """Keep a usable translation even if the provider loses a placeholder."""
        if not self.lookup:
            return output, False
        seen = set()
        tail = self.partial_length(output)
        damaged = tail >= 8  # A short suffix such as Q or QK can be ordinary text.
        if damaged:
            output = output[:-tail]

        def replace(match):
            nonlocal damaged
            key = match[0].upper()
            if key in self.lookup:
                seen.add(key)
                return self.lookup[key]
            damaged = True
            return ""

        restored = self.marker.sub(replace, output)
        missing = any(key not in seen and value not in restored for key, value in self.values)
        return restored, damaged or missing

    def stream(self, emit):
        if not self.lookup:
            return emit
        buffered = ""

        def feed(delta):
            nonlocal buffered
            value = buffered + delta
            end = len(value) - self.partial_length(value)
            for match in self.marker.finditer(value):
                if match.end() == len(value) and match[1] is None:
                    end = match.start()
            buffered = value[end:]
            if visible := self.marker.sub(lambda match: self.lookup.get(match[0].upper(), ""), value[:end]):
                emit(visible)

        return feed


def translation_mask(text, *, pure=False):
    from ocr_export import TEX_FENCE, markup

    spans = protected(text)
    # Fenced content is already protected. Markup's ranges for a standalone
    # LaTeX fence are relative to its body, not to the surrounding document.
    if not TEX_FENCE.fullmatch(text):
        spans += [Span(first, last, "math") for first, last in markup(text, pure=pure).ranges.values()]
    spans.sort(key=lambda item: (item.start, -item.end))
    disjoint = []
    for span in spans:
        if not disjoint or disjoint[-1].end <= span.start:
            disjoint.append(span)

    return TranslationMask(text, disjoint)
