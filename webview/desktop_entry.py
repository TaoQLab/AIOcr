"""Loopback WebView routes. Each window has its own capability path and state."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import re
import secrets
from threading import Thread
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.error import HTTPError, URLError

import pywintypes

from desktop_chat import (
    ChatError, ConversationManager, DOCUMENTS, IMAGES, TEXT, MAX_ATTACHMENTS,
    MAX_ATTACHMENT_BYTES, configure_network, read_attachment, read_preferences,
    update_preferences,
)
from chat_media import fetch_public_image
from launch_context import WINDOW_TITLE, STANDALONE, OCR_APP, OCR_ENABLED
from model_profiles import ProfileError, checked_model, find_effective_key, profiles
from resident import Resident, resume_resident
from search_bridge import Cancellation, BridgeError, upstream_opener
from streaming import stream_answer
from history_store import CHAT_ID, history
REQUEST_ERRORS = (ChatError, ProfileError)
if OCR_ENABLED:
    from ai_ocr import OcrError
    from ocr_ui import OcrSurface
    REQUEST_ERRORS += (OcrError,)


TITLE = WINDOW_TITLE
HOST = "127.0.0.1"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
       "img-src 'self' data: blob: https: http:; connect-src 'self'; frame-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
SUGGESTION_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                  "base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox allow-popups allow-popups-to-escape-sandbox")


class ChatWebServer(ThreadingHTTPServer):
    # Simultaneous cold launches fetch scripts, styles and settings in parallel.
    request_queue_size = 48

    def __init__(self, assets, manager=None, profile_store=profiles):
        self.assets = assets.resolve()
        self.manager = manager or ConversationManager()
        self.profiles = profile_store
        self.prefix = "/" + secrets.token_urlsafe(24) + "/"
        self.settings_changed = lambda: None
        self.ocr = None
        self.ocr_surfaces = {}
        super().__init__((HOST, 0), ChatWebPage)
        self.origin = f"http://{HOST}:{self.server_port}"

    def window_url(self, identifier):
        return self.origin + self.prefix + identifier + "/"

    def open_ocr(self, wake):
        from launch_context import APP_DIR

        surface = OcrSurface(APP_DIR, self.profiles, wake, snapshots=getattr(self.ocr, "store", None))
        self.ocr_surfaces[surface.id] = surface
        return surface

    def close_ocr(self, identifier, retain_capture=False):
        surface = self.ocr_surfaces.pop(identifier, None)
        if surface is not None:
            surface.close(retain_capture)

    def handle_error(self, request, client_address):
        # Never print request data, including when a window disconnects mid-stream.
        pass


class ChatWebPage(BaseHTTPRequestHandler):
    def log_message(self, _fmt, *_args):
        pass

    def headers_for(self, media, status=200, *, length=None, policy=CSP):
        self.send_response(status)
        self.send_header("Content-Type", media)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()

    def bytes_response(self, data, media, status=200, *, policy=CSP):
        self.headers_for(media, status, length=len(data), policy=policy)
        self.wfile.write(data)

    def json(self, result, status=200):
        data = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.bytes_response(data, "application/json; charset=utf-8", status)

    def resolve(self):
        path = urlsplit(self.path).path
        if self.headers.get("Host") != f"{HOST}:{self.server.server_port}" or not path.startswith(self.server.prefix):
            return None, None
        identifier, slash, rest = path[len(self.server.prefix):].partition("/")
        session = self.server.manager.get(identifier) if slash else None
        if session is None and slash:
            session = self.server.ocr_surfaces.get(identifier)
        return session, rest

    def from_chat_ui(self):
        return (self.headers.get("X-AskAI-UI") == "1"
                and self.headers.get("Origin") in {None, self.server.origin})

    def do_GET(self):
        session, path = self.resolve()
        if session is None:
            self.json({"error": "此小窗已关闭。"}, 404)
            return
        if OCR_ENABLED and isinstance(session, OcrSurface):
            if path in {"api/setup", "api/settings"} and self.from_chat_ui():
                try:
                    self.json(session.setup() if path == "api/setup" else self.server.profiles.public())
                except (OSError, ProfileError, ValueError, pywintypes.error):
                    self.json({"error": "无法读取 OCR 或模型配置。"}, 500)
            elif not path or path.startswith("vendor/") or path in {"ocr.css", "ocr.js", "ocr_settings.js", "ocr_render.js"}:
                self.asset(path or "ocr.html")
            else:
                self.json({"error": "页面不存在。"}, 404)
            return
        if path.startswith("media/"):
            self.media(session, path.partition("/")[2])
        elif path.startswith("suggestions/"):
            suggestion = session.suggestions.get(path.partition("/")[2])
            if suggestion is None:
                self.json({"error": "搜索建议不存在。"}, 404)
            else:
                self.bytes_response(suggestion.encode("utf-8"), "text/html; charset=utf-8", policy=SUGGESTION_CSP)
        elif path.startswith("api/"):
            if not self.from_chat_ui():
                self.json({"error": "请求来源无效。"}, 403)
                return
            try:
                if path == "api/setup":
                    config = self.server.profiles.public()
                    self.json({
                        "profiles": config, "preferences": read_preferences(),
                        "extensions": sorted(IMAGES | TEXT | DOCUMENTS.keys()), "images": sorted(IMAGES),
                        "limit": MAX_ATTACHMENT_BYTES, "count": MAX_ATTACHMENTS,
                        **session.identity(),
                    })
                elif path == "api/settings":
                    self.json(self.server.profiles.public())
                elif path == "api/preferences":
                    self.json(read_preferences())
                elif path == "api/history":
                    params = parse_qs(urlsplit(self.path).query)
                    query = params.get("q", [""])[0][:250]
                    offset = min(20000, max(0, int(params.get("offset", ["0"])[0])))
                    rows = session.archive.search(query, offset)
                    self.json({"rows": rows, "more": len(rows) == 60})
                elif path == "api/conversation":
                    self.json({"path": session.view(), **session.identity()})
                elif path.startswith("api/attachment-text/"):
                    item = session.attachments.get(path.rsplit("/", 1)[-1])
                    if item is None or item.mime != "text/plain":
                        self.json({"error": "文本附件不可用。"}, 404)
                    else:
                        self.json({"text": item.data.decode("utf-8")})
                else:
                    self.json({"error": "页面不存在。"}, 404)
            except (ProfileError, OSError, ValueError, KeyError, TypeError, pywintypes.error):
                self.json({"error": "无法读取小窗配置。"}, 500)
        else:
            self.asset(path or "index.html")

    def asset(self, path):
        file = (self.server.assets / path).resolve()
        if not file.is_relative_to(self.server.assets) or not file.is_file():
            self.json({"error": "页面不存在。"}, 404)
            return
        # Avoid initializing the Windows MIME registry during startup.
        media = {".html": "text/html", ".css": "text/css", ".js": "text/javascript",
                 ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf"
                 }.get(file.suffix) or mimetypes.guess_type(file.name)[0]
        self.bytes_response(file.read_bytes(), media or "application/octet-stream")

    def media(self, session, path):
        origin, _, identifier = path.partition("/")
        if origin == "attachment":
            item = session.attachments.get(identifier)
            if item and item.mime in {"image/png", "image/jpeg"}:
                self.bytes_response(item.data, item.mime)
                return
        if origin == "history":
            item = session.stored_media(identifier)
            if item and item.mime in {"image/png", "image/jpeg"}:
                self.bytes_response(item.data, item.mime)
                return
        if origin == "generated" and identifier in session.image_ids:
            from desktop_chat import generated
            file = generated.path(identifier)
            if file:
                try:
                    payload = file.read_bytes()
                except OSError:
                    pass
                else:
                    self.bytes_response(payload, "image/png")
                    return
        self.json({"error": "图片已清理或不可用。"}, 404)

    def do_POST(self):
        if self.server.ocr is not None and self.path == self.server.ocr.path:
            self.server.ocr.serve(self)
            return
        session, path = self.resolve()
        if not session or not self.from_chat_ui():
            self.json({"error": "请求来源无效或此小窗已关闭。"}, 403)
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
            if OCR_ENABLED and isinstance(session, OcrSurface):
                self.post_ocr(session, path, length)
                return
            if not 0 < length <= MAX_ATTACHMENT_BYTES:
                raise ChatError("消息或附件太大。")
            self.connection.settimeout(20)
            data = self.rfile.read(length)
            if path == "api/attachments" and self.headers.get_content_type() == "application/octet-stream":
                name = unquote(self.headers.get("X-AskAI-Filename", ""))
                self.json(session.attachments.add(read_attachment(name, data)))
                return
            if path == "api/image-import" and self.headers.get_content_type() == "image/png":
                self.json({"id": session.import_image(data)})
                return
            if self.headers.get_content_type() != "application/json" or length > 1_500_000:
                raise ChatError("消息格式无效。")
            payload = json.loads(data)
            if not isinstance(payload, dict):
                raise ChatError("无法读取请求。")
            if path == "api/ask":
                self.stream_reply(session, payload)
            elif path == "api/image-import":
                picture, mime = fetch_public_image(payload.get("url"))
                if mime == "image/svg+xml" and len(picture) <= 220_000:
                    self.json({"svg": picture.decode("utf-8-sig")})
                else:
                    self.json({"id": session.import_image(picture)})
            elif path == "api/stop":
                self.json({"stopped": session.stop(payload.get("request_id"))})
            elif path == "api/reset":
                session.clear()
                self.json(session.identity())
            elif path in {"api/history/load", "api/history/delete", "api/branch"}:
                identifier = payload.get("id")
                if not isinstance(identifier, str) or not CHAT_ID.fullmatch(identifier):
                    raise ChatError("会话或分支标识无效。")
                if path == "api/history/load":
                    self.json({"path": session.load_history(identifier), **session.identity()})
                elif path == "api/branch":
                    self.json({"path": session.switch(identifier)})
                else:
                    session.archive.delete(identifier)
                    self.json({})
            elif path == "api/history/clear":
                if payload.get("confirmed") is not True:
                    raise ChatError("请确认清空全部历史。")
                session.archive.clear()
                self.json({})
            elif path == "api/drop-attachment":
                identifier = payload.get("id")
                if isinstance(identifier, str):
                    session.attachments.drop(identifier)
                self.json({})
            elif path == "api/preferences":
                name = payload.get("name")
                self.json(update_preferences(name, payload.get("value"), previous=payload.get("previous")))
                if name in {"appearance", "shortcuts"}:
                    self.server.settings_changed()
            elif path == "api/settings":
                result = self.server.profiles.edit(payload)
                self.server.settings_changed()
                self.json(result)
            elif path == "api/test-connection":
                self.test_connection(payload)
            else:
                self.json({"error": "操作不存在。"}, 404)
        except REQUEST_ERRORS as error:
            self.json({"error": str(error)}, 400)
        except BridgeError as error:
            self.json({"error": str(error)}, error.status)
        except (OSError, ValueError, KeyError, TypeError, pywintypes.error):
            self.json({"error": "处理请求时遇到问题，请重试。"}, 500)

    def post_ocr(self, session, path, length):
        limit = 16_000_000 if path == "api/copy" else 3_500_000
        if not 0 < length <= limit or self.headers.get_content_type() != "application/json":
            raise OcrError("OCR 请求体积或格式无效。")
        self.connection.settimeout(20)
        payload = json.loads(self.rfile.read(length))
        if not isinstance(payload, dict) or not path.startswith("api/"):
            raise OcrError("OCR 请求无效。")
        if length > 3_500_000 and (payload.get("action") not in {"word", "mathtype"} or not isinstance(payload.get("mathml"), dict)):
            raise OcrError("OCR 请求体积或格式无效。")
        if path == "api/settings":
            response = session.edit_model(payload)
            self.server.settings_changed()
            self.json(response)
        elif path == "api/test-connection":
            self.test_connection(payload)
        elif path in {"api/recognize", "api/translate"} and self.headers.get("Accept") == "text/event-stream":
            self.stream_ocr(session, path[4:], payload)
        else:
            response = session.request(path[4:], payload)
            if path == "api/ocr-settings" and payload.get("action") in {"recognition", "translation"}:
                self.server.settings_changed()
            self.json(response)

    def begin_stream(self):
        self.headers_for("text/event-stream; charset=utf-8")
        self.close_connection = True

        def event(kind, value):
            data = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            self.wfile.write(f"event: {kind}\ndata: {data}\n\n".encode("utf-8"))
            self.wfile.flush()
        return event

    def stream_ocr(self, session, operation, payload):
        event = self.begin_stream()
        try:
            try:
                result = session.process(operation, payload, on_delta=lambda text: event("delta", {"text": text}))
                event("error" if result.get("error") else "finish", result)
            except OcrError as error:
                event("error", {"error": str(error)})
            except OSError:
                raise
            except Exception:
                event("error", {"error": "处理 OCR 回复时遇到问题，请重试。"})
        except OSError:
            pass

    def stream_reply(self, session, payload):
        event = self.begin_stream()

        stream = session.stream(payload)
        try:
            try:
                for kind, value in stream:
                    event(kind, value)
            except ChatError as error:
                event("error", {"error": str(error)})
            except Exception:
                event("error", {"error": "处理回复时遇到问题，请重试。"})
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            stream.close()

    def test_connection(self, payload):
        state, models = self.server.profiles.snapshot()
        old = next((item for item in models if item.id == payload.get("id")), None)
        model = checked_model(payload.get("model"), old)
        key = find_effective_key(model, models, state)
        if not key and model.protocol != "openai_chat":
            raise ChatError("请先填写该接口的 API Key。")
        from search_bridge import provider_request, json_bytes
        from urllib.request import Request
        _, request = provider_request(model, [{"role": "user", "content": "Reply OK."}], key,
                                      web_search=False, strength=model.minimum)
        body = json.loads(request.data)
        if model.protocol == "gemini":
            body["generationConfig"]["maxOutputTokens"] = 32
        elif model.protocol == "openai_chat":
            body["max_tokens"] = 2
        else:
            body["max_output_tokens"] = 16
        request = Request(request.full_url, json_bytes(body), dict(request.header_items()), method="POST")
        try:
            with upstream_opener().stream(request, Cancellation(), timeout=22) as reply:
                reply.read(65536)
        except HTTPError as error:
            raise ChatError(f"连接测试失败，接口返回 HTTP {error.code}。") from None
        except (OSError, URLError, TimeoutError, BridgeError):
            raise ChatError("连接测试超时或地址不可达。") from None
        self.json({"ok": True})


def attach_ocr(web, resident, inbox):
    from ai_ocr import ResidentOCR
    from launch_context import APP_DIR

    resident.ocr_web = web
    web.ocr = resident.ocr = ResidentOCR(APP_DIR, web.server_port, inbox.secret, web.profiles,
                                         lambda: resident.queue.put({"event": "ocr-state"}))
    if OCR_APP:
        # There is no external headless Quicker action for this installation.
        return
    try:
        web.ocr.publish()
    except OSError:
        # The text-window action can still use its own headless client.
        pass


def run_resident(release, inbox, contexts, *, hidden):
    if not STANDALONE:
        configure_network()
    manager = ConversationManager()
    try:
        with ChatWebServer(release / "webui", manager) as web:
            Thread(target=web.serve_forever, daemon=True).start()
            if OCR_APP:
                from ocr_app import OcrResident as ResidentClass
            else:
                ResidentClass = Resident
            resident = ResidentClass(release, inbox, manager, web.window_url)
            if OCR_ENABLED:
                attach_ocr(web, resident, inbox)
            web.settings_changed = resident.settings_changed
            manager.title_changed = resident.title_changed
            try:
                pending = resident.run(contexts, hidden)
            finally:
                inbox.close()
                for identifier in list(web.ocr_surfaces):
                    web.close_ocr(identifier)
                if web.ocr is not None:
                    web.ocr.retire()
                web.shutdown()
        if pending is not None:
            resume_resident(pending)
    finally:
        manager.close()
        history.shutdown()
