"""Normalize upstream SSE into text, images and structured citations."""

from collections import OrderedDict
from hashlib import sha256
import json
import re
from urllib.error import HTTPError, URLError

import urllib3

from chat_media import IMAGE_DATA
from search_bridge import BridgeError, provider_request, upstream_opener, valid_url


class PreviewText:
    """Keep inline data URIs out of plain streaming text, including split prefixes."""

    prefix = "data:image/"
    delimiter = re.compile(r"[^a-zA-Z0-9.+/=_:;,-]")

    def __init__(self):
        self.pending = ""
        self.masking = False

    def feed(self, chars="", final=False):
        chars, self.pending = self.pending + chars, ""
        result = []
        while chars:
            if self.masking:
                stop = self.delimiter.search(chars)
                if stop is None:
                    break
                self.masking = False
                chars = chars[stop.start():]
            start = chars.lower().find(self.prefix)
            if start != -1:
                result.append(chars[:start] + "［图片］")
                chars = chars[start + len(self.prefix):]
                self.masking = True
                continue
            if not final:
                lower = chars.lower()
                for size in range(min(len(chars), len(self.prefix) - 1), 0, -1):
                    if self.prefix.startswith(lower[-size:]):
                        self.pending, chars = chars[-size:], chars[:-size]
                        break
            result.append(chars)
            break
        return "".join(result)


def sse(response, cancel):
    pending = bytearray()
    lines = []
    while True:
        cancel.check()
        data = response.read1(65536)
        if not data:
            break
        pending.extend(data)
        while (end := pending.find(b"\n")) >= 0:
            line = bytes(pending[:end]).rstrip(b"\r")
            del pending[:end + 1]
            if line.startswith(b"data:"):
                lines.append(line[5:].removeprefix(b" "))
            elif not line and lines:
                body = b"\n".join(lines)
                lines.clear()
                if body == b"[DONE]":
                    yield None
                    return
                try:
                    item = json.loads(body)
                except ValueError:
                    raise BridgeError(502, "上游返回了无法解析的流事件。") from None
                if isinstance(item, dict):
                    yield item
        if len(pending) + sum(map(len, lines)) > 15 * 1024 * 1024:
            raise BridgeError(502, "上游流事件过大。")
    if lines:
        body = b"\n".join(lines)
        if body == b"[DONE]":
            yield None
        else:
            try:
                value = json.loads(body)
                if isinstance(value, dict):
                    yield value
            except ValueError:
                pass


class StreamResult:
    def __init__(self, image_store=None):
        self.parts = OrderedDict()
        self.raw_citations = []
        self.web_chunks = []
        self.supports = []
        self.suggestion = ""
        self.complete = False
        self.image_store = image_store
        self.images = {}
        self.decoded = {}

    def append(self, index, text):
        if not isinstance(text, str) or not text:
            return ""
        separator = "\n\n" if self.parts and index not in self.parts else ""
        self.parts[index] = self.parts.get(index, "") + text
        return separator + text

    def citation(self, block, annotation):
        if not isinstance(annotation, dict):
            return
        item = annotation.get("url_citation") or annotation
        url = valid_url(item.get("url"))
        if not url or annotation.get("type", "url_citation") != "url_citation":
            return
        entry = (block, url, source_title(item.get("title"), url), item.get("end_index"))
        if entry not in self.raw_citations:
            self.raw_citations.append(entry)

    def media(self, value, *, encoded=False, depth=0):
        if isinstance(value, dict) and depth < 3:
            mime = value.get("mimeType") or value.get("mime_type") or value.get("media_type")
            data = value.get("data") or value.get("base64")
            if mime == "image/svg+xml" and isinstance(data, str):
                return self.media("data:image/svg+xml;base64," + data, depth=depth + 1)
            for key in ("image_url", "url", "image", "output_image", "inlineData", "inline_data", "source",
                        "result", "b64_json", "data", "base64"):
                if element := value.get(key):
                    if source := self.media(element, encoded=key in {"result", "b64_json", "data", "base64"}, depth=depth + 1):
                        return source
            return ""
        if not isinstance(value, str) or not value or self.image_store is None:
            return ""
        if value in self.images:
            return value
        if match := IMAGE_DATA.fullmatch(value):
            if match[1].lower() == "image/svg+xml":
                source = value if len(value) <= 220_000 else ""
            else:
                source = self.media(match[2], encoded=True, depth=depth + 1)
        elif len(value) <= 4000 and (url := valid_url(value)):
            source = url
        elif encoded and len(value) <= 44_000_000:
            digest = sha256(value.encode("utf-8")).digest()
            if digest not in self.decoded and len(self.decoded) < 32:
                try:
                    self.decoded[digest] = self.image_store.save(value) if len(self.images) < 24 else ""
                except BridgeError:
                    self.decoded[digest] = ""
            source = self.decoded.get(digest, "")
        else:
            source = ""
        if source and (source in self.images or len(self.images) < 24):
            self.images[source] = None
            return source
        return ""

    def response_item(self, index, item):
        if not isinstance(item, dict):
            return
        if item.get("type") in {"image_generation_call", "output_image", "image_url", "image"}:
            self.media(item)
        blocks = item.get("content")
        for content_index, content in enumerate(blocks if isinstance(blocks, list) else ()):
            if not isinstance(content, dict):
                continue
            block = (index, content_index)
            if content.get("type") in {"output_image", "image_url", "image"}:
                self.media(content)
            text = content.get("text") or content.get("refusal")
            if isinstance(text, str) and text.startswith(self.parts.get(block, "")):
                self.parts[block] = text
            for annotation in content.get("annotations") or ():
                self.citation(block, annotation)

    def chat_content(self, packet):
        images = packet.get("images")
        for image in images if isinstance(images, list) else ():
            self.media(image, encoded=isinstance(image, str))
        content = packet.get("content")
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            return ""
        text = []
        for part in content:
            if not isinstance(part, dict):
                continue
            kind = part.get("type", "text")
            if kind in {"text", "output_text", "input_text"} and isinstance(part.get("text"), str):
                text.append(part["text"])
            elif kind in {"image_url", "image", "output_image", "inline_data", "image_generation_call"}:
                self.media(part)
        return "".join(text)

    def output(self):
        starts = {}
        text = ""
        for block, value in self.parts.items():
            if text:
                text += "\n\n"
            starts[block] = len(text)
            text += value
        sources = OrderedDict()
        marks = []

        def cite(url, title, end):
            if not url:
                return
            if url not in sources:
                sources[url] = {"id": len(sources) + 1, "url": url, "title": title}
            if end is not None:
                mark = {"id": sources[url]["id"], "end": end}
                if mark not in marks:
                    marks.append(mark)

        for block, url, title, end in self.raw_citations:
            position = starts[block] + end if block in starts and type(end) is int and 0 < end <= len(self.parts[block]) else None
            cite(url, title, position)
        for chunk in self.web_chunks:
            web = chunk.get("web") or {}
            url = valid_url(web.get("uri"))
            cite(url, source_title(web.get("title"), url), None)
        for part_index, local_parts, support in self.supports:
            segment = support.get("segment") or {}
            local = local_parts.get(segment.get("partIndex", 0))
            end = google_end(segment, local, text, starts.get(part_index, 0))
            for index in support.get("groundingChunkIndices") or ():
                if type(index) is int and 0 <= index < len(self.web_chunks):
                    web = self.web_chunks[index].get("web") or {}
                    url = valid_url(web.get("uri"))
                    cite(url, source_title(web.get("title"), url), end)
        replacements = []

        def replace_image(match):
            reference = self.media(match[0])
            if reference.startswith("data:"):
                return reference
            replacement = "media/generated/" + reference if reference else "#image-unavailable"
            replacements.append((match.start(), match.end(), len(replacement) - len(match[0])))
            return replacement

        normalized = IMAGE_DATA.sub(replace_image, text)
        if replacements:
            marks = [{**mark, "end": mark["end"] + sum(change for _, end, change in replacements if end <= mark["end"])}
                     for mark in marks if not any(start < mark["end"] < end for start, end, _ in replacements)]
        return {"text": normalized, "images": list(self.images), "sources": list(sources.values()),
                "citations": marks, "suggestion_html": self.suggestion, "complete": self.complete}


def source_title(value, url):
    return " ".join(value.split())[:250] if isinstance(value, str) and value.strip() else url


def google_end(segment, local, text, offset):
    start, end, phrase = segment.get("startIndex", 0), segment.get("endIndex"), segment.get("text")
    if local and type(start) is int and type(end) is int:
        local_offset, part = local
        binary = part.encode("utf-8")
        if 0 <= start < end <= len(binary):
            try:
                snippet = binary[start:end].decode("utf-8")
                if not phrase or snippet == phrase:
                    return offset + local_offset + len(binary[:end].decode("utf-8"))
            except UnicodeDecodeError:
                pass
    if isinstance(phrase, str) and phrase and text.count(phrase) == 1:
        return text.index(phrase) + len(phrase)
    return None


def responses_step(result, item):
    kind = item.get("type", "")
    if kind in {"error", "response.failed"}:
        raise BridgeError(502, "上游生成失败，请稍后重试。")
    block = (item.get("output_index", 0), item.get("content_index", 0))
    if kind in {"response.output_text.delta", "response.refusal.delta"}:
        return result.append(block, item.get("delta"))
    if kind == "response.output_text.annotation.added" and isinstance(item.get("annotation"), dict):
        result.citation(block, item["annotation"])
    if kind in {"response.output_item.added", "response.output_item.done"}:
        result.response_item(block[0], item.get("item"))
    if kind in {"response.content_part.added", "response.content_part.done"}:
        part = item.get("part") or {}
        if part.get("type") in {"output_image", "image_url", "image"}:
            result.media(part)
    if kind == "response.image_generation_call.completed":
        result.media(item)
    if kind in {"response.completed", "response.incomplete"}:
        for index, output in enumerate((item.get("response") or {}).get("output") or ()):
            result.response_item(index, output)
        result.complete = kind == "response.completed"
    return ""


def chat_step(result, item):
    if item is None:
        result.complete = True
        return ""
    if item.get("error"):
        raise BridgeError(502, "兼容接口生成失败。")
    choices = item.get("choices") or ()
    if not choices:
        return ""
    choice = choices[0]
    delta = choice.get("delta") or {}
    message = choice.get("message") or {}
    for block in (delta, message):
        for annotation in block.get("annotations") or ():
            result.citation((0, 0), annotation)
    if choice.get("finish_reason") not in {None, "length", "content_filter"}:
        result.complete = True
    incremental = result.chat_content(delta)
    snapshot = result.chat_content(message)
    existing = result.parts.get((0, 0), "")
    return result.append((0, 0), incremental or (snapshot[len(existing):] if snapshot.startswith(existing) else ""))


def gemini_step(result, item):
    if item.get("error"):
        raise BridgeError(502, "Gemini 返回了流式生成错误。")
    candidates = item.get("candidates") or ()
    if not candidates:
        return ""
    candidate = candidates[0]
    block = (0, 0)
    assembled = result.parts.get(block, "")
    offset = len(assembled)
    local = {}
    batch = ""
    for index, part in enumerate((candidate.get("content") or {}).get("parts") or ()):
        if not isinstance(part, dict) or part.get("thought"):
            continue
        inline = part.get("inlineData") or part.get("inline_data") or {}
        if isinstance(inline, dict) and str(inline.get("mimeType") or inline.get("mime_type") or "").startswith("image/"):
            result.media(inline)
        value = part.get("text")
        if isinstance(value, str):
            local[index] = (offset + len(batch), value)
            batch += value
    grounding = candidate.get("groundingMetadata") or {}
    result.web_chunks.extend(grounding.get("groundingChunks") or ())
    result.supports.extend((block, local, support) for support in grounding.get("groundingSupports") or ())
    widget = (grounding.get("searchEntryPoint") or {}).get("renderedContent")
    if isinstance(widget, str) and len(widget) <= 250_000:
        result.suggestion = widget
    if candidate.get("finishReason") == "STOP":
        result.complete = True
    return result.append(block, batch)


def stream_answer(model, messages, key, cancel, *, instructions, web_search, strength, max_output=None, timeout=135,
                  image_store=None):
    _, request = provider_request(model, messages, key, instructions=instructions, web_search=web_search,
                                  strength=strength, stream=True, max_output=max_output)
    result, preview = StreamResult(image_store), PreviewText()
    parse = {"gemini": gemini_step, "openai_chat": chat_step}.get(model.protocol, responses_step)
    try:
        with upstream_opener().stream(request, cancel, timeout=timeout) as response:
            for item in sse(response, cancel):
                chat_shape = model.protocol == "deepseek" and (item is None or "choices" in item)
                if item is None and not (chat_shape or model.protocol == "openai_chat"):
                    continue
                delta = (chat_step if chat_shape else parse)(result, item)
                if text := preview.feed(delta):
                    yield "delta", {"text": text}
            cancel.check()
    except HTTPError as error:
        raise BridgeError(error.code, f"模型接口返回 HTTP {error.code}。") from None
    except (OSError, URLError, urllib3.exceptions.HTTPError):
        cancel.check()
        if not (result.parts or result.images):
            raise BridgeError(502, "未能连接模型服务，或上游响应中断。") from None
    if text := preview.feed(final=True):
        yield "delta", {"text": text}
    output = result.output()
    if not (output["text"] or output["images"]):
        raise BridgeError(502, "模型未返回可显示的内容。")
    yield "finish", output
