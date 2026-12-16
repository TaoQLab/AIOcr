"""Local conversation state and official provider attachment requests."""

import base64
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from functools import cached_property
from io import BytesIO
import json
from pathlib import Path, PureWindowsPath
import re
import secrets
from threading import Event, Lock, RLock, Thread
from time import perf_counter_ns
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pywintypes

from launch_context import APP_DIR, PREFS
from performance import record
from model_profiles import ProfileError, find_effective_key, profiles
from generated_images import GeneratedImages, IMAGE_ID, generate_image, official_key
from chat_title import fallback_title, summarize_title
from streaming import stream_answer
from dialogue import Dialogue
from display_settings import appearance, shortcuts
from history_store import CHAT_ID, history
import search_bridge as provider


SETTINGS = APP_DIR.parent / "AskAISearch" / "settings.json"
MAX_ATTACHMENTS = 6
MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024
MAX_HISTORY_ATTACHMENT_BYTES = 13 * 1024 * 1024
MAX_TEXT_FILE = 2 * 1024 * 1024
MAX_PROMPT = 160_000
PREFERENCE_LOCK = RLock()
generated = GeneratedImages()

DOCUMENTS = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
IMAGES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
TEXT = frozenset({".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".yaml", ".yml",
                  ".log", ".ini", ".py", ".js", ".ts", ".css", ".c", ".h", ".cpp", ".java", ".cs",
                  ".rs", ".go", ".r", ".sql", ".tex"})


class ChatError(Exception):
    pass


@dataclass(frozen=True)
class Attachment:
    name: str
    mime: str
    data: bytes

    @cached_property
    def inline(self):
        return "data:" + self.mime + ";base64," + base64.b64encode(self.data).decode("ascii")


def read_preferences():
    with PREFERENCE_LOCK:
        try:
            values = json.loads(PREFS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            values = {}
    if not isinstance(values, dict):
        values = {}
    return {
        "topmost": values.get("topmost") is True,
        "web_search": values.get("web_search") is not False,
        "appearance": appearance(values.get("appearance")),
        "shortcuts": shortcuts(values.get("shortcuts")),
    }


def update_preferences(name, enabled, *, previous=None):
    if name == "appearance" and isinstance(enabled, dict):
        enabled = appearance(enabled)
    elif name == "shortcuts" and isinstance(enabled, list):
        enabled = shortcuts(enabled)
    elif name not in {"topmost", "web_search"} or not isinstance(enabled, bool):
        raise ChatError("设置项无效。")
    with PREFERENCE_LOCK:
        values = read_preferences()
        if name == "shortcuts" and previous is not None and previous != values[name]:
            raise ChatError("快捷指令已在其他窗口修改，请重新打开设置后再保存。")
        values[name] = enabled
        temp = PREFS.with_name("." + PREFS.name + "." + secrets.token_hex(6))
        try:
            temp.write_text(json.dumps(values), encoding="utf-8")
            temp.replace(PREFS)
        finally:
            temp.unlink(missing_ok=True)
    return values


def configure_network():
    bridge_config = json.loads(SETTINGS.read_text(encoding="utf-8-sig"))
    proxy = bridge_config.get("fallback_proxy", "")
    if proxy and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{2,5}", proxy):
        provider.FALLBACK_PROXY = proxy


def read_image(name, data):
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(BytesIO(data)) as image:
            if image.width * image.height > 75_000_000:
                raise ChatError(f"「{name}」的像素过多，请缩小尺寸后重试。")
            image = ImageOps.exif_transpose(image)
            image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
            buffer = BytesIO()
            preserve_alpha = "A" in image.getbands() or "transparency" in image.info
            image.convert("RGBA" if preserve_alpha else "RGB").save(buffer, "PNG")
            if buffer.tell() <= 2_000_000:
                return Attachment(name, "image/png", buffer.getvalue())
            if preserve_alpha:
                rgba = image.convert("RGBA")
                white = Image.new("RGB", rgba.size, "white")
                white.paste(rgba, mask=rgba.getchannel("A"))
                image = white
            buffer = BytesIO()
            image.convert("RGB").save(buffer, "JPEG", quality=92, optimize=True, subsampling=0)
            return Attachment(name, "image/jpeg", buffer.getvalue())
    except (UnidentifiedImageError, Image.DecompressionBombError, ValueError, OSError):
        raise ChatError(f"无法读取图片「{name}」。") from None


def read_text(name, data):
    encodings = ("utf-16",) if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            if "\0" not in text:
                return text
        except UnicodeError:
            pass
    raise ChatError(f"无法识别「{name}」的文本编码。")


def read_attachment(name, raw):
    name = PureWindowsPath(name).name
    ext = Path(name).suffix.lower()
    if not name or len(name) > 200 or re.search(r"[\x00-\x1f]", name):
        raise ChatError("附件名称不受支持。")
    if not raw:
        raise ChatError(f"「{name}」是空文件。")
    if len(raw) > MAX_ATTACHMENT_BYTES:
        raise ChatError("附件最多 12 MB。")
    if ext in IMAGES:
        return read_image(name, raw)
    if ext in DOCUMENTS:
        return Attachment(name, DOCUMENTS[ext], raw)
    if ext in TEXT:
        if len(raw) > MAX_TEXT_FILE:
            raise ChatError(f"文本文件「{name}」最大可发送 2 MB。")
        return Attachment(name, "text/plain", read_text(name, raw).encode("utf-8"))
    raise ChatError(f"目前不支持「{name}」的文件类型。")


class Attachments:
    def __init__(self):
        self.items = OrderedDict()
        self.lock = Lock()

    def add(self, attachment):
        identifier = secrets.token_hex(16)
        with self.lock:
            self.items[identifier] = attachment
            size = sum(len(item.data) for item in self.items.values())
            while len(self.items) > 30 or size > 45 * 1024 * 1024:
                _, removed = self.items.popitem(last=False)
                size -= len(removed.data)
        return {"id": identifier, "name": attachment.name, "size": len(attachment.data),
                "image": attachment.mime.startswith("image/"), "text": attachment.mime == "text/plain"}

    def get(self, identifier):
        with self.lock:
            return self.items.get(identifier)

    def drop(self, identifier):
        with self.lock:
            self.items.pop(identifier, None)

    def resolve(self, identifiers):
        if (not isinstance(identifiers, list) or len(identifiers) > MAX_ATTACHMENTS
                or not all(isinstance(item, str) for item in identifiers)):
            raise ChatError(f"每条消息最多可附 {MAX_ATTACHMENTS} 个附件。")
        with self.lock:
            result = tuple(self.items.get(item) for item in identifiers)
        if any(item is None for item in result):
            raise ChatError("附件已过期，请重新添加。")
        if sum(len(item.data) for item in result) > MAX_ATTACHMENT_BYTES:
            raise ChatError("每条消息的附件总大小最多 12 MB。")
        return result


class DeepSeekFiles:
    """Keep file IDs for the current chat and clean up only uploads made here."""

    def __init__(self):
        self.uploaded = {}

    def file_id(self, attachment, key, endpoint, cancel):
        cache_key = (key, endpoint, sha256(attachment.data).digest(), attachment.mime)
        if cache_key in self.uploaded:
            return self.uploaded[cache_key]
        boundary = "askai-" + secrets.token_hex(24)
        purpose = "user_data" if Path(attachment.name).suffix.lower() in {".xlsx", ".xls"} else "rich_layout_recognition"
        filename = attachment.name.replace('"', "_")
        request = Request(
            endpoint,
            data=(
                f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\n{purpose}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f"Content-Type: {attachment.mime}\r\n\r\n"
            ).encode("utf-8") + attachment.data + f"\r\n--{boundary}--\r\n".encode("ascii"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with provider.upstream_opener().stream(request, cancel, timeout=135) as response:
                file_id = json.load(response)["id"]
        except HTTPError as error:
            raise ChatError(f"DeepSeek 未能处理「{attachment.name}」（HTTP {error.code}）。") from None
        except (URLError, TimeoutError, OSError, ValueError, KeyError):
            raise ChatError(f"DeepSeek 上传「{attachment.name}」失败，请重试。") from None
        if not isinstance(file_id, str) or not re.fullmatch(r"file-[A-Za-z0-9_-]{8,140}", file_id):
            raise ChatError("DeepSeek 未返回有效的附件标识。")
        self.uploaded[cache_key] = file_id
        return file_id

    def take_uploads(self):
        files = tuple((key, endpoint, file_id) for (key, endpoint, _digest, _mime), file_id in self.uploaded.items())
        self.uploaded.clear()
        return files

    @staticmethod
    def delete_uploads(files):
        for key, endpoint, file_id in files:
            request = Request(
                endpoint + "/" + file_id,
                headers={"Authorization": f"Bearer {key}"}, method="DELETE",
            )
            try:
                with provider.upstream_opener().open(request, timeout=6):
                    pass
            except (HTTPError, URLError, TimeoutError, OSError):
                pass


class Conversation:
    def __init__(self, settings=profiles, ask=stream_answer, archive=history):
        self.settings = settings
        self.ask = ask
        self.archive = archive
        self.dialogue = Dialogue()
        self.archive_epoch = archive.epoch
        self.blobs = OrderedDict()
        self.files = DeepSeekFiles()
        self.attachments = Attachments()
        self.image_ids = set()
        self.suggestions = OrderedDict()
        self.lock = Lock()
        self.title_lock = Lock()
        self.title_changed = lambda dialogue, title: None
        self.request_lock = Lock()
        self.active = None
        self.cancelled = deque(maxlen=16)
        self.cleanup_threads = []
        self.closed = Event()

    def view(self):
        return self.dialogue.view()

    @staticmethod
    def result_ids(result):
        images = result.get("images")
        candidates = images if isinstance(images, list) else []
        return {value for value in [result.get("image"), *candidates]
                if isinstance(value, str) and IMAGE_ID.fullmatch(value)}

    def import_image(self, data):
        identifier = generated.save_bytes(data)
        self.image_ids.add(identifier)
        return identifier

    def identity(self):
        with self.title_lock:
            return {"dialogue": self.dialogue.id, "title": self.dialogue.title}

    def describe(self, attachments):
        result = []
        for item in attachments:
            digest = sha256(item.data).hexdigest()
            self.blobs[digest] = item
            self.blobs.move_to_end(digest)
            result.append({"digest": digest, "name": item.name, "mime": item.mime, "size": len(item.data)})
        return result

    def stored_media(self, digest):
        if not any(item["digest"] == digest for node in self.dialogue.nodes.values()
                   for item in node.get("attachments", ())):
            return None
        item = self.blobs.get(digest)
        if item:
            return item
        raw = self.archive.get_media(digest)
        if raw is not None:
            for node in self.dialogue.nodes.values():
                for meta in node.get("attachments", ()):
                    if meta["digest"] == digest:
                        return Attachment(meta["name"], meta["mime"], raw)
        return None

    def restore_assets(self, node):
        loaded = tuple(self.stored_media(item["digest"]) for item in node.get("attachments", ()))
        if any(item is None for item in loaded):
            raise ChatError("这轮的本地附件已清理，请重新添加。")
        return loaded

    def archive_result(self, attachments=()):
        if not self.dialogue.nodes:
            return
        assets = {sha256(item.data).hexdigest(): item.data for item in attachments}
        with self.title_lock:
            # Search widget HTML is ephemeral. Historical sources use structured links.
            document = self.dialogue.snapshot()
            for identifier, node in document["nodes"].items():
                if node.get("result", {}).get("suggestions"):
                    document["nodes"][identifier] = {**node, "result": {
                        key: value for key, value in node["result"].items() if key != "suggestions"
                    }}
            self.archive.archive(document, self.archive_epoch, assets)
        while sum(len(item.data) for item in self.blobs.values()) > 40 * 1024 * 1024:
            self.blobs.popitem(last=False)

    def load_history(self, identifier):
        with self.idle():
            document = self.archive.load(identifier)
            if document is None:
                raise ChatError("这条历史已删除。")
            with self.title_lock:
                self.archive.release(self.dialogue.id, self)
                self.dialogue = Dialogue(document)
                self.dialogue.id, _ = self.archive.claim(identifier, self)
                self.archive_epoch = self.archive.epoch
            self.blobs.clear()
            self.image_ids = {identifier for node in self.dialogue.nodes.values()
                              for identifier in self.result_ids(node.get("result", {}))}
            self.suggestions.clear()
            return self.view()

    def switch(self, identifier):
        with self.idle():
            if identifier not in self.dialogue.nodes:
                raise ChatError("这个分支已不可用。")
            self.dialogue.select(identifier)
            self.archive_result()
            return self.view()

    def request_title(self, model, key, user, answer):
        if self.dialogue.title_requested:
            return
        self.dialogue.title_requested = True
        chat, epoch = self.dialogue.id, self.archive_epoch
        fallback = fallback_title(user["question"], user["quote"])

        def run():
            title = summarize_title(self.ask, model, key, user["question"], user["quote"], answer, fallback)
            with self.title_lock:
                self.archive.retitle(chat, epoch, title)
                if self.dialogue.id != chat or self.closed.is_set():
                    return
                self.dialogue.title = title
            self.title_changed(chat, title)

        Thread(target=run, name="askai-title", daemon=True).start()

    @contextmanager
    def idle(self):
        if not self.lock.acquire(blocking=False):
            raise ChatError("请等待当前回复完成。")
        try:
            yield
        finally:
            self.lock.release()

    def user_content(self, model, key, text, attachments, cancel):
        if not attachments:
            return text
        parts = [{"type": "input_text", "text": text}]
        for attachment in attachments:
            cancel.check()
            if attachment.mime.startswith("image/"):
                parts.append({"type": "input_image", "image_url": attachment.inline, "detail": "auto"})
            elif attachment.mime == "text/plain":
                parts.append({"type": "input_text", "text":
                              f"附件「{attachment.name}」的内容\n\n{attachment.data.decode('utf-8')}"})
            elif model.protocol == "deepseek":
                parts.append({"type": "input_file", "file_id": self.files.file_id(
                    attachment, key, model.endpoint("/files"), cancel,
                )})
            else:
                parts.append({"type": "input_file", "filename": attachment.name, "file_data": attachment.inline})
        return parts

    def stop(self, request_id):
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9-]{16,64}", request_id):
            raise ChatError("请求标识无效。")
        with self.request_lock:
            if self.active is not None and self.active[0] == request_id:
                self.active[1].stop()
                return True
            self.cancelled.append(request_id)
        return False

    def stream(self, payload):
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9-]{16,64}", request_id):
            raise ChatError("请求标识无效。")
        if not self.lock.acquire(blocking=False):
            raise ChatError("上一条消息仍在等待回复。")
        cancel = provider.Cancellation()
        try:
            if self.closed.is_set():
                raise ChatError("这个会话已关闭。")
            with self.request_lock:
                self.active = (request_id, cancel)
                if request_id in self.cancelled or self.closed.is_set():
                    cancel.stop()
            cancel.check()
            yield from self.send_locked(payload, cancel)
        except provider.Stopped:
            yield "stopped", {}
        finally:
            with self.request_lock:
                self.active = None
            self.lock.release()

    def send_locked(self, payload, cancel):
        model_id = payload.get("model")
        prompt, selection = payload.get("question", ""), payload.get("quote", "")
        if not isinstance(model_id, str) or not isinstance(prompt, str) or not isinstance(selection, str):
            raise ChatError("无法读取问题或模型。")
        if len(prompt) + len(selection) > MAX_PROMPT:
            raise ChatError("问题和引用的总长度超出限制。")
        web_search = payload.get("web_search")
        if web_search is None:
            web_search = payload.get("intent") != "translate" and read_preferences()["web_search"]
        elif not isinstance(web_search, bool):
            raise ChatError("网页搜索设置无效。")
        edit_id, retry_id = payload.get("edit"), payload.get("retry")
        branch = bool(edit_id or retry_id)
        path = list(self.dialogue.path())
        target = None
        if branch:
            identifier = edit_id or retry_id
            if (edit_id and retry_id) or not isinstance(identifier, str) or not CHAT_ID.fullmatch(identifier):
                raise ChatError("会话或分支标识无效。")
            target = self.dialogue.nodes.get(identifier)
            if not target or target["role"] != "user" or target not in path:
                raise ChatError("请先切换到要编辑或重答的分支。")
            attachments = self.restore_assets(target)
            selection = target["quote"]
            parent = target["parent"]
            payload = {**payload, "mode": target["mode"]}
            if retry_id:
                prompt = target["question"]
            if len(prompt) + len(selection) > MAX_PROMPT:
                raise ChatError("问题和引用的总长度超出限制。")
        else:
            attachments = self.attachments.resolve(payload.get("attachments", []))
            parent = path[-1]["id"] if path else ""
        prompt = prompt.strip()
        if not prompt:
            if not attachments:
                raise ChatError("请输入问题。")
            prompt = ("参考图片的主体与风格生成一张新图片。" if payload.get("mode") == "image"
                      else "请概述这些附件的主要内容。")
        try:
            state, models = self.settings.snapshot()
        except (KeyError, ValueError, TypeError, AttributeError, OSError, pywintypes.error, ProfileError):
            raise ChatError("无法读取模型配置，请打开「设置」检查。") from None
        model = next((item for item in models if item.id == model_id), None)
        if model is None:
            raise ChatError("所选模型已删除，请重新选择。")
        image_mode = payload.get("mode") == "image"
        if not image_mode and not model.vision and any(item.mime.startswith("image/") for item in attachments):
            raise ChatError("当前模型的图片输入已关闭，请在设置中调整。")
        key = find_effective_key(model, models, state)
        if not image_mode and not key and model.protocol != "openai_chat":
            raise ChatError("请在「设置」里填写该模型的 Key。")
        strength = payload.get("strength", model.strength)
        if strength not in {"none", "low", "medium", "high"}:
            raise ChatError("思考强度无效。")
        user = target if retry_id else self.dialogue.append(
            parent, "user", question=prompt, quote=selection, attachments=self.describe(attachments),
            mode="image" if image_mode else "chat",
        )
        if target:
            self.dialogue.select(user["id"])
        assistant = self.dialogue.append(user["id"], "assistant", model=model.id,
                                         name="OpenAI 生图" if image_mode else model.name, result={})
        self.dialogue.title = self.dialogue.title or fallback_title(prompt, selection)
        self.dialogue.model = assistant["name"]
        if not path:
            self.archive.claim(self.dialogue.id, self)
        partial = []
        result = None
        try:
            yield "turn", {"user": {**user, "branch": self.dialogue.branches(user)},
                           "assistant": {**assistant, "branch": self.dialogue.branches(assistant)},
                           "path": self.view() if branch else None}
            if image_mode:
                stream = self.draw(model, models, state, self.question(user), attachments, cancel)
            else:
                stream = self.run_answer(payload, user, model, key, state, attachments, web_search, strength, cancel)
            for event, data in stream:
                if event == "delta":
                    partial.append(data["text"])
                if event == "finish":
                    result = data
                    self.image_ids.update(self.result_ids(data))
                yield event, data
        finally:
            if result is None:
                result = {"text": "".join(partial), "complete": False, "stopped": cancel.event.is_set()}
            self.dialogue.answer(assistant, result)
            self.archive_result(attachments)
            if result.get("complete"):
                self.request_title(model, key, user, result.get("text", "") if not image_mode else "")

    @staticmethod
    def question(node):
        text = node["question"]
        if node["quote"].strip():
            quoted = "\n".join("> " + line for line in node["quote"].splitlines())
            text = f"参考引用\n{quoted}\n\n用户的问题\n{text}"
        if node["attachments"]:
            text += "\n\n附件：" + "、".join(item["name"] for item in node["attachments"])
        return text

    def run_answer(self, payload, user, model, key, state, attachments, web_search, strength, cancel):
        system = (state.get("$var:AI_system_prompt", "") or "") if state.get("$var:AI_system_prompt_enabled", True) else ""
        instructions = "\n\n".join(text.strip() for text in (system, model.instructions) if text.strip())
        limit = model.history_num // 2 if model.use_history else 0
        prefix = self.dialogue.prefix(user["parent"])
        pairs = [(left, right) for left, right in zip(prefix[::2], prefix[1::2])
                 if right["result"].get("complete") and any(right["result"].get(field) for field in ("text", "images", "image"))]
        prior = pairs[-limit:] if limit else ()
        remaining = MAX_HISTORY_ATTACHMENT_BYTES - sum(len(item.data) for item in attachments)
        old_attachments = []
        for question, reply in reversed(prior):
            size = sum(item["size"] for item in question["attachments"])
            include = model.vision and reply["model"] == model.id and size <= remaining
            # Historical media may have been cleared while another window was open.
            loaded = tuple(filter(None, (self.stored_media(item["digest"]) for item in question["attachments"]))) if include else ()
            old_attachments.append(loaded)
            if include:
                remaining -= size
        messages = []
        for (question, reply), assets in zip(prior, reversed(old_attachments)):
            messages.append({"role": "user", "content": self.user_content(model, key, self.question(question), assets, cancel)})
            messages.append({"role": "assistant", "content": reply["result"].get("text") or "（返回了图片）"})
        messages.append({"role": "user", "content": self.user_content(model, key, self.question(user), attachments, cancel)})
        started = perf_counter_ns()
        outcome = "error"
        try:
            for event, data in self.ask(model, messages, key, cancel, web_search=web_search,
                                        strength=strength, instructions=instructions, image_store=generated):
                cancel.check()
                if event == "finish":
                    html = data.pop("suggestion_html", "")
                    if html:
                        suggestion = secrets.token_hex(16)
                        self.suggestions[suggestion] = html
                        while len(self.suggestions) > 24:
                            self.suggestions.popitem(last=False)
                        data["suggestions"] = suggestion
                    outcome = "ok" if data["complete"] else "incomplete"
                yield event, data
        except provider.Stopped:
            outcome = "stopped"
            raise
        except provider.BridgeError as error:
            raise friendly_error(error, key) from None
        finally:
            record("upstream_request", started, mode="search" if web_search and model.search else "no_search", outcome=outcome)

    def draw(self, model, models, state, prompt, attachments, cancel):
        if any(not item.mime.startswith("image/") for item in attachments):
            raise ChatError("生图模式可附参考图片。请先移除其他文件。")
        key = official_key(models, model.id, state)
        if not key:
            raise ChatError("生图需要设置中保存一项 OpenAI 官方 API Key。")
        started = perf_counter_ns()
        outcome = "error"
        try:
            identifier = generate_image(prompt, attachments, key, cancel, generated)
            cancel.check()
        except provider.Stopped:
            outcome = "stopped"
            raise
        except provider.BridgeError as error:
            raise friendly_error(error, key) from None
        else:
            outcome = "ok"
            yield "finish", {"text": "", "sources": [], "citations": [], "image": identifier,
                             "images": [identifier], "complete": True}
        finally:
            record("upstream_request", started, mode="image", outcome=outcome)

    def clear(self):
        with self.idle():
            with self.title_lock:
                self.archive.release(self.dialogue.id, self)
                self.dialogue = Dialogue()
                self.archive_epoch = self.archive.epoch
            self.blobs.clear()
            self.suggestions.clear()
            self.image_ids.clear()
            uploads = self.files.take_uploads()
            self.cleanup_threads = [thread for thread in self.cleanup_threads if thread.is_alive()]
            if uploads:
                cleanup = Thread(target=self.files.delete_uploads, args=(uploads,), daemon=True)
                self.cleanup_threads.append(cleanup)
                cleanup.start()

    def close(self):
        self.closed.set()
        with self.request_lock:
            if self.active is not None:
                self.active[1].stop()
        with self.lock:
            self.archive.release(self.dialogue.id, self)
            self.blobs.clear()
            uploads = self.files.take_uploads()
        self.files.delete_uploads(uploads)
        for cleanup in self.cleanup_threads:
            cleanup.join(timeout=7)


def friendly_error(error, key=""):
    if error.status in {401, 403}:
        return ChatError("接口拒绝了请求，请检查 API Key 和模型权限。")
    if error.status == 429:
        return ChatError("请求达到接口限额，请稍后重试。")
    detail = str(error).replace(key, "[已隐藏]") if key else str(error)
    return ChatError(" ".join(detail.split())[:250])


class ConversationManager:
    def __init__(self, create=Conversation):
        self.lock = Lock()
        self.create = create
        self.windows = {}
        self.title_changed = lambda window, dialogue, title: None

    def add(self):
        with self.lock:
            identifier = secrets.token_hex(16)
            session = self.create()
            session.title_changed = lambda dialogue, title: self.title_changed(identifier, dialogue, title)
            self.windows[identifier] = session
            return identifier

    def get(self, identifier):
        with self.lock:
            return self.windows.get(identifier)

    def remove(self, identifier):
        with self.lock:
            conversation = self.windows.pop(identifier, None)
        if conversation:
            Thread(target=conversation.close, daemon=True).start()

    def close(self):
        with self.lock:
            conversations = list(self.windows.values())
            self.windows.clear()
        for conversation in conversations:
            conversation.close()
