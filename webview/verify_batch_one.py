"""Local providers and end-to-end verification for batch one."""

import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import secrets
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
from unittest.mock import patch
from urllib.request import Request, urlopen

from PIL import Image


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from desktop_chat import Conversation, ConversationManager
from desktop_entry import ChatWebServer
from generated_images import IMAGE_MODEL, GeneratedImages
from history_store import ArchiveStore
from model_profiles import BASES, ProfileStore, key_set
from profile_copy import read_profiles, save_profiles
from search_bridge import provider_request
import desktop_chat
import generated_images


def png(color="#196b62"):
    output = BytesIO()
    Image.new("RGB", (72, 48), color).save(output, "PNG")
    return output.getvalue()


def url_citation():
    return {"type": "url_citation", "url": "https://example.org/primary",
            "title": "Synthetic source", "start_index": 0, "end_index": 7}


class OfflineProvider(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path != "/fixture-picture.png":
            self.send_error(404)
            return
        picture = png("#7264d0")
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(picture)))
        self.end_headers()
        self.wfile.write(picture)

    def event(self, value):
        if value is None:
            data = b"[DONE]"
        else:
            data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.wfile.write(b"data: " + data + b"\n\n")
        self.wfile.flush()

    def short_reply(self, text, google, chat):
        if google:
            self.event({"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]})
        elif chat:
            self.event({"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]})
            self.event(None)
        else:
            self.event({"type": "response.output_text.delta", "delta": text})
            self.event({"type": "response.completed", "response": {"status": "completed"}})

    def media_fixture(self, label):
        source = f"http://127.0.0.1:{self.server.server_port}/fixture-picture.png"
        purple = base64.b64encode(png("#6b62d0")).decode()
        orange = base64.b64encode(png("#e48c3b")).decode()
        red = base64.b64encode(png("#e05367")).decode()
        if "markdown" in label:
            known = label.split("media-fixture markdown ", 1)[-1][:32]
            text = (f"## 普通回答中的图片\n\n![远程示例图]({source})\n\n"
                    f"![本地图](media/generated/{known})\n\n![失效示例图]({source}/missing)\n\n![内嵌编码图](dat")
            for part in (text, "a:image/png;base64," + red[:80], red[80:] + ")"):
                self.event({"type": "response.output_text.delta", "delta": part})
            self.event({"type": "response.completed", "response": {"status": "completed"}})
        elif "gemini" in label:
            parts = [{"inlineData": {"mimeType": "image/png", "data": purple}}]
            if "mixed" in label:
                parts = [{"text": "Gemini 图文混排"}, *parts, {"inline_data": {"mime_type": "image/png", "data": orange}}]
            self.event({"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}]})
        elif "responses" in label:
            image = {"type": "image_generation_call", "result": purple}
            self.event({"type": "response.output_item.done", "output_index": 0, "item": image})
            self.event({"type": "response.completed", "response": {"status": "completed", "output": [image,
                {"type": "message", "content": [{"type": "output_image", "image": {"data": orange}}]}]}})
        else:
            svg = ('## 模型绘制的图形\n\n'
                   '```svg\n<svg xmlns="http://www.w3.org/2000/svg" width="240" height="130" viewBox="0 0 240 130">\n'
                   '<rect width="240" height="130" rx="14" fill="#ebf1ff"/>\n'
                   '<path d="M25 104 L98 71 L147 85 L210 27" stroke="#4d6bfe" stroke-width="5" fill="none"/>\n'
                   '<circle cx="210" cy="27" r="6" fill="#4d6bfe"/>\n'
                   '<script>window.__fixtureUnsafe=true</script></svg>\n```')
            text = "DeepSeek 数组图文混排" if "deepseek" in label else svg
            self.event({"choices": [{"delta": {"content": [{"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": source}}], "images": [{"b64_json": orange}]}}]})
            self.event({"choices": [{"message": {"images": [{"type": "image", "data": red}]}, "finish_reason": "stop"}]})
            self.event(None)

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, payload))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        turns = payload.get("input") or payload.get("messages") or payload.get("contents")
        latest = turns[-1] if isinstance(turns, list) else turns
        last_data = json.dumps(latest, ensure_ascii=False)
        hold = "hold fixture" in last_data
        formatted = "formatted fixture" in last_data
        google = ":streamGenerateContent" in self.path
        chat = self.path.endswith("/chat/completions")
        try:
            title_limit = (payload.get("max_output_tokens") or payload.get("max_tokens") or
                           payload.get("generationConfig", {}).get("maxOutputTokens"))
            if title_limit:
                encoded = latest["parts"][0]["text"] if google else latest["content"]
                question = json.loads(encoded)["问题"]
                if "标题阻塞样例" in question:
                    self.server.title_requested.set()
                    self.server.title_release.wait(4)
                    text = "「标题：多轮上下文核验。」"
                elif "标题失败样例" in question:
                    return
                else:
                    text = question.splitlines()[0][:14] if question else "对话摘要"
                self.short_reply(text, google, chat)
                return
            if "media-fixture" in last_data or "趋势曲线渲染示例" in last_data:
                self.media_fixture(last_data)
                return
            if "memory-fixture" in last_data:
                found = [msg["content"] for msg in turns[:-1] if msg["role"] == "user" and
                         ("round=06 " in msg["content"] or "round=13 " in msg["content"])]
                self.short_reply(" / ".join(found) or "已收录", google, chat)
                return
            if google:
                self.event({"candidates": [{"content": {"parts": [{"text": "流式第一段。"}]},
                                           "groundingMetadata": {"groundingChunks": [
                                               {"web": {"uri": "https://example.org/primary", "title": "First"}}
                                           ]}}]})
            elif chat:
                self.event({"choices": [{"delta": {"content": "流式第一段。"}}]})
            else:
                self.event({"type": "response.output_text.delta", "delta": "流式第一段。"})
            if hold:
                self.connection.settimeout(5)
                try:
                    if self.connection.recv(1) == b"":
                        self.server.disconnected.set()
                except ConnectionResetError:
                    self.server.disconnected.set()
                except socket.timeout:
                    pass
                return
            time.sleep(0.45)
            if formatted and not google and not chat:
                fence = chr(96) * 3
                self.event({"type": "response.output_text.delta", "delta":
                            f"\n\n{fence}python\nprint('测试')\n{fence}\n\n| 名称 | 数值 |\n| --- | --- |\n| 样本 | 2 |\n\n公式 $x^2$ 可读。\n"
                            + "\n".join(f"\n检索段落 {i} 可读内容。" for i in range(12))})
                self.event({"type": "response.completed", "response": {"status": "completed"}})
                return
            if google:
                phrase = "随后到达。"
                self.event({"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": phrase}]},
                                           "groundingMetadata": {
                                               "groundingChunks": [{"web": {"uri": "https://example.net/final", "title": "Last"}}],
                                               "groundingSupports": [{"segment": {"partIndex": 0, "startIndex": 0,
                                                                                 "endIndex": len(phrase.encode()), "text": phrase},
                                                                      "groundingChunkIndices": [0, 1]}],
                                               "searchEntryPoint": {"renderedContent": "<div>Google suggestion fixture</div>"},
                                           }}]})
            elif chat:
                self.event({"choices": [{"delta": {"content": "随后到达。", "annotations": [url_citation()]},
                                         "finish_reason": "stop"}]})
                self.event(None)
            else:
                self.event({"type": "response.output_text.delta", "delta": "随后到达。"})
                self.event({"type": "response.output_text.annotation.added", "annotation": url_citation()})
                self.event({"type": "response.completed", "response": {"status": "completed"}})
        except (BrokenPipeError, ConnectionResetError):
            self.server.disconnected.set()


class Harness:
    def __init__(self, folder):
        self.folder = folder
        self.path = folder / "profiles.dpapi"
        legacy = {"$var:AI_config": json.dumps([
            {"name": name, "model": name, "key": "fixture-" + str(i)}
            for i, name in enumerate(("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6-luna", "gemini-4-carbon",
                                      "gemini-4-neon", "deepseek-flash"))
        ]), "$var:AI_system_prompt": "保留的系统提示词 fixture"}
        save_profiles(legacy, self.path)
        self.store = ProfileStore(self.path)
        self.original = self.path.read_bytes()
        self.keys = key_set(legacy)
        self.backup, count = self.store.migrate()
        assert count == 6 and self.backup.read_bytes() == self.original
        assert key_set(read_profiles(self.path)) == self.keys
        assert self.store.public()["instructions"] == legacy["$var:AI_system_prompt"]
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), OfflineProvider)
        self.upstream.requests = []
        self.upstream.disconnected = Event()
        self.upstream.title_requested = Event()
        self.upstream.title_release = Event()
        Thread(target=self.upstream.serve_forever, daemon=True).start()
        self.provider_url = f"http://127.0.0.1:{self.upstream.server_port}"
        self.ids = {protocol: self.change("add", model=self.fields(protocol))["models"][-1]["id"]
                    for protocol in BASES}
        self.archive = ArchiveStore(folder / "history.db")
        self.manager = ConversationManager(lambda: Conversation(self.store, archive=self.archive))
        self.web = ChatWebServer(HERE / "assets", self.manager, self.store)
        self.ids_windows = [self.manager.add(), self.manager.add()]
        self.urls = [self.web.window_url(identifier) for identifier in self.ids_windows]
        Thread(target=self.web.serve_forever, daemon=True).start()

    def fields(self, protocol, **overrides):
        return {"name": "Local " + protocol, "model": "test", "protocol": protocol, "base_url": self.provider_url,
                "key": "mock-local", "vision": True, "search": True, "minimum": "none", **overrides}

    def change(self, action, **fields):
        return self.store.edit({"action": action, "revision": self.store.public()["revision"], **fields})

    def post(self, method, payload, window=0):
        return urlopen(Request(self.urls[window] + "api/" + method, json.dumps(payload).encode(),
                               {"X-AskAI-UI": "1", "Content-Type": "application/json"}), timeout=8)

    def ask(self, protocol, prompt, *, window=0, **extra):
        identifier = secrets.token_hex(16)
        reply = self.post("ask", {"request_id": identifier, "model": self.ids[protocol], "question": prompt, **extra}, window)
        return identifier, reply

    def close(self):
        self.upstream.title_release.set()
        self.manager.close()
        self.web.shutdown()
        self.web.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()
        self.archive.shutdown()


def events(reply):
    event = None
    for line in reply:
        if line.startswith(b"event:"):
            event = line.partition(b":")[2].strip().decode()
        elif line.startswith(b"data:"):
            yield event, json.loads(line.partition(b":")[2])


@contextmanager
def offline():
    with TemporaryDirectory(dir=HERE) as temp:
        folder = Path(temp)
        fake_images = GeneratedImages(folder / "generated")
        with patch.object(desktop_chat, "generated", fake_images), patch.object(desktop_chat, "record"), \
                patch.object(desktop_chat, "PREFS", folder / "preferences.json"):
            harness = Harness(folder)
            try:
                yield harness, fake_images
            finally:
                harness.close()


def check(harness, fake_images):
    for protocol in BASES:
        _, reply = harness.ask(protocol, "ordinary fixture", web_search=True)
        with reply:
            chunks = events(reply)
            first = next(item for item in chunks if item[0] != "turn")
            assert first == ("delta", {"text": "流式第一段。"}), first
            remaining = list(chunks)
        assert remaining[0][0] == "delta"
        kind, finish = remaining[-1]
        assert kind == "finish" and finish["complete"] and finish["text"] == "流式第一段。随后到达。", finish
        assert finish["citations"] and finish["sources"]
        if protocol == "gemini":
            assert len(finish["sources"]) == 2 and finish["suggestions"]

    identifier, reply = harness.ask("openai_responses", "hold fixture", window=0)
    with reply:
        chunks = events(reply)
        assert next(item for item in chunks if item[0] != "turn")[0] == "delta"
        _, parallel = harness.ask("gemini", "parallel response", window=1)
        with parallel:
            assert next(item for item in events(parallel) if item[0] != "turn")[0] == "delta"
        with harness.post("stop", {"request_id": identifier}, 0) as stop:
            assert json.load(stop)["stopped"]
        assert harness.upstream.disconnected.wait(2), "cancel did not close the upstream socket"
        assert list(chunks)[-1][0] == "stopped"
    session = harness.manager.get(harness.ids_windows[0])
    assert any(node["result"].get("stopped") and not node["result"]["complete"]
               for node in session.view() if node["role"] == "assistant")

    harness.change("instructions", text="全局指令 fixture", enabled=True)
    edit_id = harness.ids["openai_chat"]
    harness.change("edit", id=edit_id, model=harness.fields("openai_chat", instructions="单模型 fixture", key=""))
    state, models = harness.store.snapshot()
    chat = next(item for item in models if item.id == edit_id)
    assert chat.key == "mock-local"
    _, reply = harness.ask("openai_chat", "instruction fixture")
    with reply:
        list(events(reply))
    received = next(body for _, body in reversed(harness.upstream.requests)
                    if body.get("messages", [{}])[-1].get("content") == "instruction fixture")
    assert received["messages"][0] == {
        "role": "system", "content": "全局指令 fixture\n\n单模型 fixture",
    }
    harness.change("move", id=edit_id, direction=-1)
    assert any(item["id"] == edit_id for item in harness.store.public()["models"])
    harness.change("delete", id=edit_id)
    assert all(item["id"] != edit_id for item in harness.store.public()["models"])
    assert harness.keys <= key_set(read_profiles(harness.path))
    for item in models[:6]:
        for strength in ("none", "low", "medium", "high"):
            _, request = provider_request(item, [{"role": "user", "content": "fixture"}], "local-key",
                                          strength=strength, stream=True, web_search=False)
            body = json.loads(request.data)
            expected = "low" if strength == "none" and item.minimum == "low" else strength
            if item.protocol == "gemini":
                assert body["generationConfig"]["thinkingConfig"]["thinkingLevel"] == expected.upper()
            else:
                if item.protocol == "deepseek":
                    expected = {"medium": "high", "high": "max"}.get(expected, expected)
                assert body["reasoning"]["effort"] == expected

    img = base64.b64encode(png()).decode()
    image_requests = []
    class ImageFixture:
        @contextmanager
        def stream(self, request, _cancel, **_):
            image_requests.append(request)
            yield BytesIO(json.dumps({"data": [{"b64_json": img}]}).encode())

    with patch.object(generated_images, "upstream_opener", return_value=ImageFixture()):
        upload = Request(harness.urls[0] + "api/attachments", png(), {
            "X-AskAI-UI": "1", "Content-Type": "application/octet-stream", "X-AskAI-Filename": "reference.png"})
        with urlopen(upload, timeout=5) as reply:
            attachment = json.load(reply)
        for attached in ([], [attachment["id"]]):
            _, reply = harness.ask("openai_responses", "create fixture image", mode="image", attachments=attached)
            with reply:
                finish = list(events(reply))[-1][1]
            path = fake_images.path(finish["image"])
            assert path and path.read_bytes() == png()
    assert image_requests[0].full_url == "https://api.openai.com/v1/images/generations"
    assert json.loads(image_requests[0].data)["model"] == IMAGE_MODEL
    assert image_requests[1].full_url == "https://api.openai.com/v1/images/edits"
    assert b'name="image[]"' in image_requests[1].data
    print("Four true SSE formats, stop/connection closure, per-session concurrency, profiles, prompts, thinking levels and image routes passed.")


if __name__ == "__main__":
    with offline() as (harness, image_store):
        if "--serve-ui" in sys.argv:
            print(json.dumps({"urls": harness.urls, "models": harness.ids}), flush=True)
            Event().wait()
        else:
            check(harness, image_store)
