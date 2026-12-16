"""Translate local Quicker chat requests into the providers' search APIs."""

from __future__ import annotations

import argparse
import base64
import binascii
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from http.client import RemoteDisconnected
import json
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
import re
import secrets
import socket
from threading import Event, Lock
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, getproxies, proxy_bypass

import urllib3
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

from model_profiles import BASES, Model, parse_row, protocol_for, profiles


BRIDGE_VERSION = 3
SEARCH_GUIDANCE = (
    "Use the built-in web search when the question needs current information, "
    "checking reliable sources, or the user requests a lookup. Answer questions "
    "that do not need a lookup directly. Cite sources you used for search-based claims."
)
SOURCE_HEADING = "\n\n### 来源\n\n"
GOOGLE_SOURCE_HEADING = "\n\n### 来源（Google 搜索）\n\n"
MAX_REQUEST = 12 * 1024 * 1024
MAX_IMAGE_DATA = 1_750_000
IMAGE_HEADERS = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
FALLBACK_PROXY = ""


class BridgeError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Stopped(Exception):
    pass


class Cancellation:
    def __init__(self):
        self.event = Event()
        self.lock = Lock()
        self.connection = None
        self.response = None

    def bind(self, connection):
        with self.lock:
            self.check()
            self.connection = connection

    def detach(self):
        with self.lock:
            self.connection = None
            self.response = None

    def bind_response(self, response):
        with self.lock:
            self.response = response
        if self.event.is_set():
            self.stop()
            raise Stopped

    def check(self):
        if self.event.is_set():
            raise Stopped

    def stop(self):
        self.event.set()
        with self.lock:
            conn, response = self.connection, self.response
        if conn is not None:
            with conn.askai_guard:
                if conn.askai_owner is self:
                    sock = conn.sock
                    if response is not None and response.connection is conn:
                        reader = getattr(getattr(response, "_fp", None), "fp", None)
                        raw_socket = getattr(getattr(reader, "raw", None), "_sock", None)
                        sock = raw_socket or sock
                    if sock is not None:
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass


_cancellation = ContextVar("upstream_cancellation", default=None)


class CancelAwarePool:
    def _validate_conn(self, conn):
        super()._validate_conn(conn)
        cancel = _cancellation.get()
        if cancel is not None:
            cancel.check()

    def _make_request(self, conn, method, url, *args, **kwargs):
        # urllib3 checks idle sockets before leasing them. Cover an EOF that
        # races with that check, limited to reused generation connections.
        path = urlsplit(url).path
        retry = conn.sock is not None and method == "POST" and (
            path.endswith(("/responses", "/chat/completions", ":generateContent", ":streamGenerateContent"))
        )
        cancel = _cancellation.get()
        if not hasattr(conn, "askai_guard"):
            conn.askai_guard = Lock()
        with conn.askai_guard:
            conn.askai_owner = cancel
            if cancel is not None:
                cancel.bind(conn)
        try:
            return super()._make_request(conn, method, url, *args, **kwargs)
        except RemoteDisconnected:
            if not retry:
                raise
            if cancel is not None:
                cancel.check()
            conn.close()
            return super()._make_request(conn, method, url, *args, **kwargs)


class UpstreamPool(CancelAwarePool, HTTPSConnectionPool):
    pass


class LocalUpstreamPool(CancelAwarePool, HTTPConnectionPool):
    pass


class UpstreamConnections:
    def __init__(self, *, tls_context=None):
        self.lock = Lock()
        self.managers = {}
        self.routes = {}
        self.tls_context = tls_context

    def route(self, host, fallback):
        key = (host, fallback)
        now = time.monotonic()
        if key in self.routes and self.routes[key][0] > now:
            return self.routes[key][1]
        proxy = ""
        ttl = 30
        if not proxy_bypass(host):
            proxies = getproxies()
            proxy = proxies.get("https", "") or proxies.get("all", "")
            if not proxy and fallback:
                address = urlsplit(fallback)
                try:
                    with socket.create_connection((address.hostname, address.port), timeout=0.25):
                        proxy = fallback
                except OSError:
                    ttl = 5
        self.routes[key] = (now + ttl, proxy)
        return proxy

    def manager_for(self, host, fallback, *, direct=False):
        with self.lock:
            proxy = "" if direct else self.route(host, fallback)
            if proxy not in self.managers:
                options = {"num_pools": 6, "maxsize": 4, "block": True}
                if self.tls_context is not None:
                    options["ssl_context"] = self.tls_context
                if proxy:
                    address = urlsplit(proxy)
                    if address.scheme not in {"http", "https"}:
                        raise URLError("Unsupported HTTPS proxy scheme.")
                    headers = {}
                    if address.username is not None:
                        auth = unquote(address.username) + ":" + unquote(address.password or "")
                        headers = urllib3.make_headers(proxy_basic_auth=auth)
                    manager = urllib3.ProxyManager(proxy, proxy_headers=headers, **options)
                else:
                    manager = urllib3.PoolManager(**options)
                manager.pool_classes_by_scheme = {"http": LocalUpstreamPool, "https": UpstreamPool}
                self.managers[proxy] = manager
            return self.managers[proxy]

    def request(self, request, timeout, *, fallback="", preload=True):
        url = request.full_url
        address = urlsplit(url)
        is_local = address.hostname in {"127.0.0.1", "localhost"} and address.port is not None
        if (address.scheme != "https" and not (address.scheme == "http" and is_local)
                or not address.hostname or address.username is not None):
            raise URLError("Invalid HTTPS upstream address.")
        manager = self.manager_for(address.hostname, fallback,
                                   direct=address.hostname in {"127.0.0.1", "localhost"})
        try:
            return manager.request(
                request.get_method(), url, body=request.data, headers=dict(request.header_items()),
                timeout=urllib3.Timeout(connect=min(10, timeout), read=timeout),
                pool_timeout=min(10, timeout), redirect=False, retries=False, preload_content=preload,
            )
        except (urllib3.exceptions.HTTPError, OSError) as error:
            cancel = _cancellation.get()
            if cancel is not None:
                cancel.check()
            raise URLError(error) from error

    def open(self, request, timeout, *, fallback=""):
        response = self.request(request, timeout, fallback=fallback)
        try:
            data = BytesIO(response.data)
            if not 200 <= response.status < 300:
                raise HTTPError(url, response.status, response.reason, response.headers, data)
            return data
        finally:
            response.release_conn()


_upstream = UpstreamConnections()


class UpstreamOpener:
    def open(self, request, timeout=110):
        return _upstream.open(request, timeout, fallback=FALLBACK_PROXY)

    @contextmanager
    def stream(self, request, cancel, timeout=135):
        token = _cancellation.set(cancel)
        response = None
        try:
            response = _upstream.request(request, timeout, fallback=FALLBACK_PROXY, preload=False)
            cancel.bind_response(response)
            if not 200 <= response.status < 300:
                data = BytesIO(response.read(65536))
                raise HTTPError(request.full_url, response.status, response.reason, response.headers, data)
            yield response
        finally:
            cancel.detach()
            if response is not None:
                response.close()
                response.release_conn()
            _cancellation.reset(token)


_opener = UpstreamOpener()


def json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def message_content(content, role):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise BridgeError(400, "无法识别消息内容。")
    parts = []
    for part in content:
        if not isinstance(part, dict):
            raise BridgeError(400, "无法识别消息内容。")
        kind = part.get("type")
        if kind in {"text", "input_text", "output_text"} and isinstance(part.get("text"), str):
            parts.append({"type": "input_text", "text": part["text"]})
        elif kind == "input_image" and role == "user":
            url = part.get("image_url")
            header, _, data = url.partition(",") if isinstance(url, str) else ("", "", "")
            mime = header.removeprefix("data:").removesuffix(";base64")
            if header != f"data:{mime};base64" or mime not in IMAGE_HEADERS or len(data) > MAX_IMAGE_DATA:
                raise BridgeError(400, "窗口截图应为 PNG 或 JPEG，且需符合请求体积上限。")
            try:
                if not base64.b64decode(data, validate=True).startswith(IMAGE_HEADERS[mime]):
                    raise ValueError("wrong image format")
            except (ValueError, binascii.Error):
                raise BridgeError(400, "无法识别窗口截图数据。") from None
            parts.append({"type": "input_image", "image_url": url, "detail": "auto"})
        else:
            raise BridgeError(400, "无法识别消息内容。")
    if any(part["type"] == "input_image" for part in parts):
        return parts
    return "\n".join(part["text"] for part in parts)


def normalize_messages(raw_messages, is_google: bool) -> list[dict]:
    if not isinstance(raw_messages, list) or not raw_messages:
        raise BridgeError(400, "缺少当前提问和消息上下文。")
    messages = []
    for message in raw_messages:
        if not isinstance(message, dict) or message.get("role") not in {
            "system", "developer", "user", "assistant"
        }:
            raise BridgeError(400, "收到无法识别的对话角色。")
        role = message["role"]
        content = message_content(message.get("content"), role)
        if role == "assistant":
            if GOOGLE_SOURCE_HEADING in content:
                if not is_google:
                    continue
                content = content.split(GOOGLE_SOURCE_HEADING, 1)[0]
            else:
                content = content.split(SOURCE_HEADING, 1)[0]
        if isinstance(content, str) and not content.strip():
            continue
        messages.append({"role": role, "content": content})
    if not any(message["role"] == "user" for message in messages):
        raise BridgeError(400, "提问内容为空。")
    return messages


def provider_request(model, messages: list[dict], key: str, *, web_search=True,
                     stream=False, strength=None, instructions="", max_output=None) -> tuple[str, Request]:
    if isinstance(model, str):
        model = parse_row({"model": model, "key": key}, 0)
        strength = strength or ("low" if web_search and model.model == "gpt-6-luna" else model.minimum)
    strength = strength or model.strength
    if strength == "none" and model.minimum == "low":
        strength = "low"
    web_search = web_search and model.search
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if stream:
        headers["Accept"] = "text/event-stream"
    if model.protocol in {"openai_responses", "deepseek"}:
        if model.protocol == "deepseek":
            provider = "DeepSeek"
            search_tool = "deepseek_web_search"
            strength = {"medium": "high", "high": "max"}.get(strength, strength)
        else:
            provider = "OpenAI"
            search_tool = "web_search"
        endpoint = model.endpoint("/responses")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body = {
            "model": model.model,
            "input": messages,
            "reasoning": {"effort": strength},
            "store": False,
        }
        guidance = [text for text in (instructions, SEARCH_GUIDANCE if web_search else "") if text]
        if guidance:
            body["instructions"] = "\n\n".join(guidance)
        if web_search:
            body.update(tools=[{"type": search_tool}], tool_choice="auto")
        if stream:
            body["stream"] = True
        if max_output is not None:
            body["max_output_tokens"] = max_output
    elif model.protocol == "openai_chat":
        provider = "兼容接口"
        endpoint = model.endpoint("/chat/completions")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        chat = [{"role": "system", "content": instructions}] if instructions else []
        for message in messages:
            role, content = message["role"], message["content"]
            if isinstance(content, list):
                parts = []
                for part in content:
                    if part["type"] == "input_text":
                        parts.append({"type": "text", "text": part["text"]})
                    elif part["type"] == "input_image":
                        parts.append({"type": "image_url", "image_url": {"url": part["image_url"]}})
                    elif part["type"] == "input_file":
                        parts.append({"type": "file", "file": {
                            "filename": part["filename"], "file_data": part["file_data"],
                        }})
                content = parts
            chat.append({"role": role, "content": content})
        body = {"model": model.model, "messages": chat, "stream": stream}
        if model.chat_effort:
            body["reasoning_effort"] = strength
        if web_search:
            body["web_search_options"] = {}
        if max_output is not None:
            field = "max_completion_tokens" if model.scope()[2] == "api.openai.com" else "max_tokens"
            body[field] = max_output
    else:
        provider = "Gemini"
        method = "streamGenerateContent?alt=sse" if stream else "generateContent"
        endpoint = model.endpoint(f"/models/{quote(model.model, safe='-._')}:") + method
        if key:
            headers["x-goog-api-key"] = key
        instructions = [text for text in (instructions, SEARCH_GUIDANCE if web_search else "") if text]
        contents = []
        for message in messages:
            role, content = message["role"], message["content"]
            if role in {"system", "developer"}:
                instructions.append(content)
                continue
            gemini_role = "model" if role == "assistant" else "user"
            if not contents and gemini_role == "model":
                contents.append({"role": "user", "parts": [{"text": "以下是本轮之前保留的对话。"}]})
            parts = []
            if isinstance(content, str):
                parts.append({"text": content})
            else:
                for part in content:
                    if part["type"] == "input_text":
                        parts.append({"text": part["text"]})
                    else:
                        field = "file_data" if part["type"] == "input_file" else "image_url"
                        prefix, data = part[field].split(",", 1)
                        mime = prefix.removeprefix("data:").removesuffix(";base64")
                        parts.append({"inlineData": {"mimeType": mime, "data": data}})
            if contents and contents[-1]["role"] == gemini_role:
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": gemini_role, "parts": parts})
        body = {
            "contents": contents,
            "generationConfig": {"thinkingConfig": {"thinkingLevel": strength.upper()}},
        }
        if instructions:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(instructions)}]}
        if web_search:
            body["tools"] = [{"google_search": {}}]
        if max_output is not None:
            body["generationConfig"]["maxOutputTokens"] = max_output
    return provider, Request(endpoint, data=json_bytes(body), headers=headers, method="POST")


def valid_url(url) -> str:
    if not isinstance(url, str) or not url or re.search(r"[\s<>\\]", url):
        return ""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
            return ""
    except ValueError:
        return ""
    return url


def link(label, url: str) -> str:
    label = " ".join(str(label or urlsplit(url).hostname).split())
    label = re.sub(r"([\\\[\]`<>])", r"\\\1", label)
    return f"[{label}](<{url}>)"


class SearchSuggestions(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = {}
        self.active_url = ""
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href") or ""
            self.active_url = valid_url(urljoin("https://www.google.com/", href)) if href else ""
            self.label = []

    def handle_data(self, data):
        if self.active_url:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.active_url:
            host = urlsplit(self.active_url).hostname or ""
            label = " ".join("".join(self.label).split())
            if label and (host == "google.com" or host.endswith(".google.com")):
                self.links.setdefault(self.active_url, label)
            self.active_url = ""


def append_sources(text: str, sources: dict, heading: str) -> str:
    if not sources:
        return text
    return text + heading + "\n".join(f"- {link(title, url)}" for url, title in sources.items())


def responses_answer(response: dict, provider: str) -> str:
    if response.get("status") in {"failed", "cancelled"}:
        raise BridgeError(502, f"{provider} 未完成本次回答。")
    blocks = []
    sources: dict[str, str] = {}
    for item in response.get("output", []):
        if item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if part.get("type") == "refusal" and part.get("refusal"):
                blocks.append(part["refusal"])
            if part.get("type") != "output_text" or not isinstance(part.get("text"), str):
                continue
            text = part["text"]
            marks: dict[int, list[str]] = defaultdict(list)
            for citation in part.get("annotations", []):
                if citation.get("type") != "url_citation":
                    continue
                url = valid_url(citation.get("url"))
                if not url:
                    continue
                sources.setdefault(url, citation.get("title") or urlsplit(url).hostname)
                position = citation.get("end_index")
                if not isinstance(position, int) or position < 1 or position > len(text):
                    position = len(text)
                marker = link(citation.get("title") or "来源", url)
                if marker not in marks[position]:
                    marks[position].append(marker)
            for position in sorted(marks, reverse=True):
                text = text[:position] + " " + " ".join(marks[position]) + text[position:]
            blocks.append(text)
    return append_sources("\n\n".join(blocks), sources, SOURCE_HEADING) if blocks else ""


def gemini_answer(response: dict) -> str:
    candidates = response.get("candidates", [])
    if not candidates:
        return ""
    candidate = candidates[0]
    text = "".join(part.get("text", "") for part in candidate.get("content", {}).get("parts", [])
                   if not part.get("thought") and isinstance(part.get("text"), str))
    if not text:
        return ""
    metadata = candidate.get("groundingMetadata") or {}
    sources = {}
    for chunk in metadata.get("groundingChunks", []):
        source = chunk.get("web") or {}
        url = valid_url(source.get("uri"))
        if url:
            sources.setdefault(url, source.get("title") or urlsplit(url).hostname)
    widget = metadata.get("searchEntryPoint") or {}
    suggestions = SearchSuggestions()
    if isinstance(widget.get("renderedContent"), str):
        suggestions.feed(widget["renderedContent"])
    if sources or suggestions.links or metadata.get("webSearchQueries"):
        text = append_sources(text, sources, GOOGLE_SOURCE_HEADING)
        if not sources:
            text += GOOGLE_SOURCE_HEADING + "本次搜索未返回可点击的来源。"
        if suggestions.links:
            text = append_sources(text, suggestions.links, "\n\n### Google 搜索建议\n\n")
    return text


def upstream_opener():
    return _opener


def ask_provider(model: str, messages: list[dict], key: str, *, web_search=True) -> str:
    provider, request = provider_request(model, messages, key, web_search=web_search)
    try:
        with upstream_opener().open(request, timeout=110) as response:
            result = json.load(response)
    except HTTPError as error:
        message = f"{provider} 官方接口返回 HTTP {error.code}。"
        try:
            detail = json.loads(error.read(65536)).get("error", {}).get("message", "")
            if error.code not in {401, 403} and isinstance(detail, str) and detail:
                message += detail.replace(key, "[已隐藏]")[:350]
        except (ValueError, OSError, AttributeError):
            pass
        raise BridgeError(error.code if 400 <= error.code <= 599 else 502, message) from None
    except (TimeoutError, URLError, OSError):
        raise BridgeError(502, f"未能连接 {provider} 官方接口，或请求超时。") from None
    except ValueError:
        raise BridgeError(502, f"{provider} 官方接口返回了无法解析的数据。") from None
    answer = gemini_answer(result) if provider == "Gemini" else responses_answer(result, provider)
    if not answer.strip():
        raise BridgeError(502, f"{provider} 官方接口未返回可显示的回答。")
    return answer


class BridgeServer(ThreadingHTTPServer):
    def __init__(self, port: int, route: str):
        self.route = route
        super().__init__(("127.0.0.1", port), BridgeHandler)

    def handle_error(self, request, client_address):
        # Do not record prompts or authentication headers from request failures.
        pass


class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def send_body(self, status: int, body: bytes, content_type: str = "application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(body)

    def reject(self, error: BridgeError):
        self.send_body(error.status, json_bytes({"error": {"message": str(error), "type": "quicker_search"}}))

    def allowed(self, suffix: str) -> bool:
        return (self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
                and not self.headers.get("Origin")
                and self.path == f"/{self.server.route}/{suffix}")

    def do_GET(self):
        if not self.allowed("health"):
            return self.reject(BridgeError(404, "入口不存在。"))
        self.send_body(200, json_bytes({
            "status": "ok", "service": "quicker-ask-ai-search", "version": BRIDGE_VERSION,
        }))

    def do_POST(self):
        try:
            if not self.allowed("v1/chat/completions"):
                raise BridgeError(404, "入口不存在。")
            if self.headers.get_content_type() != "application/json":
                raise BridgeError(415, "仅接受 Quicker 的 JSON 请求。")
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                raise BridgeError(400, "无法读取 Quicker 请求长度。") from None
            if not 0 < length <= MAX_REQUEST:
                raise BridgeError(413, "提问或历史消息体积超出请求上限。")
            self.connection.settimeout(15)
            try:
                payload = json.loads(self.rfile.read(length))
            except (UnicodeDecodeError, ValueError):
                raise BridgeError(400, "Quicker 请求正文不是有效 JSON。") from None
            if not isinstance(payload, dict):
                raise BridgeError(400, "Quicker 请求正文不是一个对象。")
            key_type, _, key = self.headers.get("Authorization", "").strip().partition(" ")
            key = key.strip()
            if key_type.lower() != "bearer" or not key or not key.isascii() or any(c.isspace() for c in key):
                raise BridgeError(401, "请先在「问AI」设置填写该服务商的 API Key。")
            model_id = payload.get("model")
            _, configured = profiles.snapshot()
            model = next((item for item in configured if item.model == model_id), None)
            if model is None:
                raise BridgeError(400, "此模型没有配置到联网入口。")
            messages = normalize_messages(payload.get("messages"), model.protocol == "gemini")
            answer = ask_provider(model, messages, key)
        except BridgeError as error:
            return self.reject(error)
        except TimeoutError:
            return self.reject(BridgeError(408, "读取 Quicker 请求超时。"))
        except (KeyError, TypeError, AttributeError, ValueError):
            return self.reject(BridgeError(502, "模型返回的数据格式当前无法显示。"))

        common = {"id": "chatcmpl-" + secrets.token_hex(12), "created": int(time.time()), "model": model}
        if payload.get("stream") is True:
            def chunk(delta: dict, finish):
                return {**common, "object": "chat.completion.chunk", "choices": [
                    {"index": 0, "delta": delta, "finish_reason": finish}
                ]}
            chunks = [chunk({"role": "assistant", "content": answer}, None), chunk({}, "stop")]
            content = b"".join(b"data: " + json_bytes(item) + b"\n\n" for item in chunks)
            self.send_body(200, content + b"data: [DONE]\n\n", "text/event-stream")
        else:
            result = {**common, "object": "chat.completion", "choices": [
                {"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}
            ]}
            self.send_body(200, json_bytes(result))


def main():
    global FALLBACK_PROXY
    parser = argparse.ArgumentParser()
    parser.add_argument("settings", type=Path)
    args = parser.parse_args()
    config = json.loads(args.settings.read_text(encoding="utf-8"))
    route = config["route"]
    if not re.fullmatch(r"askai-[a-f0-9]{32}", route) or not 1024 <= config["port"] <= 65535:
        raise ValueError("Invalid local listener settings.")
    FALLBACK_PROXY = config.get("fallback_proxy", "")
    if FALLBACK_PROXY and not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{2,5}", FALLBACK_PROXY):
        raise ValueError("Invalid local proxy settings.")
    with BridgeServer(config["port"], route) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
