"""State and local operations for the OCR WebView surface."""

from collections import deque
from concurrent.futures import Future
from secrets import token_hex
from threading import Lock, Thread

from ai_ocr import (BACKGROUNDS, IDENTIFIER, MAX_VIEW_TEXT, OcrError, image_part, inference, make_bundle,
                    model_choices, model_response, prepare_captures, prompt_config, release_snapshot,
                    settings, text_value, translation_config, update_settings)
from launch_context import launch_record
from model_profiles import BASES
from search_bridge import Cancellation, Stopped


def presentation(root, prefs=None):
    if prefs is None:
        prefs = settings(root)
    color = prefs.get("background")
    return {"background": color if color in BACKGROUNDS else BACKGROUNDS[0], "pinned": prefs.get("pinned") is True}


class OcrSurface:
    def __init__(self, root, store, wake, snapshots=None):
        self.id, self.root, self.store, self.wake = token_hex(16), root, store, wake
        self.read_models = snapshots if snapshots is not None else store
        self.capture = ""
        self.warmup = None
        self.closed = False
        self.lock = Lock()
        self.images_lock = Lock()
        self.jobs = {}
        self.cancelled = deque(maxlen=64)
        self.current = None
        self.retired = set()

    def capture_for(self, identifier):
        with self.lock:
            if self.closed or identifier != self.capture:
                raise OcrError("截图已更新，请重试当前操作。")
            return self.capture

    def activate(self, capture, *, retain_capture=False):
        with self.lock:
            if capture == self.capture:
                return
            if self.capture and not retain_capture:
                self.retired.add(self.capture)
            previous = self.warmup
            self.capture = capture
            self.warmup = warmup = (Future(), Cancellation()) if capture else None
            self.current = None
            cancelled = list(self.jobs.values())
        for _, token in cancelled:
            token.stop()
        if previous:
            previous[1].stop()
        if warmup:
            Thread(target=self.prepare, args=(capture, *warmup), daemon=True).start()
        self.clean()

    def prepare(self, capture, future, cancel):
        try:
            with self.images_lock:
                cancel.check()
                images = prepare_captures(self.root, capture, cancel, memory=True)
            cancel.check()
            future.set_result((images, [image_part(name, data) for name, data in images]))
        except Exception as error:
            future.set_exception(error)

    def close(self, retain_capture=False):
        with self.lock:
            self.closed = True
        self.activate("", retain_capture=retain_capture)
        with self.lock:
            jobs = list(self.jobs.values())
        for _, token in jobs:
            token.stop()

    def clean(self):
        with self.lock:
            unused = self.retired - {session for session, _ in self.jobs.values()}
            self.retired.difference_update(unused)
        if unused:
            Thread(target=self.release, args=(unused,), daemon=True).start()

    def release(self, unused):
        with self.images_lock:
            for capture in unused:
                try:
                    release_snapshot(self.root, capture)
                except (OcrError, OSError):
                    pass

    def setup(self):
        prefs = settings(self.root)
        models, chosen = model_choices(self.read_models, prefs)
        return {"profiles": self.store.public(), "bases": BASES, "ocr": model_response(models, chosen, prefs),
                "prompts": prompt_config(prefs), "translation": translation_config(prefs),
                "appearance": presentation(self.root, prefs), "colors": BACKGROUNDS}

    def process(self, operation, payload, on_delta=None):
        identifier = payload.get("request_id")
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            raise OcrError("识别请求无效。")
        cancel = Cancellation()
        with self.lock:
            capture = self.capture
            warmup = self.warmup
            if self.closed or payload.get("session") != capture:
                raise OcrError("截图已更新，请重试当前操作。")
            if operation == "recognize" and not capture:
                raise OcrError("请先截图或选择本地图片。")
            if identifier in self.cancelled:
                return {"cancelled": True}
            if identifier in self.jobs:
                raise OcrError("识别请求重复。")
            previous = self.jobs.get(self.current)
            self.jobs[identifier] = (capture, cancel)
            self.current = identifier
        if previous:
            previous[1].stop()
        try:
            pictures = None
            if operation == "recognize":
                if warmup is None:
                    raise OcrError("本次截图已失效，请重新取图。")
                _, pictures = warmup[0].result()
            cancel.check()
            result = inference({**payload, "op": operation, "session": capture, "remember_mode": False}, self.root, self.read_models,
                               cancel=cancel, pictures=pictures, on_delta=on_delta)
            cancel.check()
            return result
        except Stopped:
            return {"cancelled": True}
        finally:
            with self.lock:
                self.jobs.pop(identifier, None)
                if self.current == identifier:
                    self.current = None
            self.clean()

    def cancel(self, identifier):
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            return {"cancelled": False}
        with self.lock:
            job = self.jobs.get(identifier)
            self.cancelled.append(identifier)
        if job:
            job[1].stop()
        return {"cancelled": bool(job)}

    def edit_model(self, payload):
        changes = payload
        if payload.get("action") == "edit" and isinstance(payload.get("model"), dict):
            # The shared chat options have no fields in the OCR form.
            with self.store.lock:
                old = next((model for model in self.store.snapshot()[1] if model.id == payload.get("id")), None)
                if old:
                    model = {**payload["model"], "search": old.search, "instructions": old.instructions}
                    model.pop("history_rounds", None)
                    changes = {**payload, "model": model}
                return self.store.edit(changes)
        return self.store.edit(changes)

    def request(self, path, payload):
        if path in {"recognize", "translate"}:
            return self.process(path, payload)
        if path == "cancel":
            return self.cancel(payload.get("request_id"))
        if path == "ocr-settings":
            update_settings(self.root, self.store, payload)
            return self.setup()
        if path == "ask-chat":
            capture = self.capture_for(payload.get("session"))
            text = text_value(payload, limit=MAX_VIEW_TEXT)
            if not text.strip() and payload.get("images") is not True:
                raise OcrError("当前没有可引用的文字。")
            record = {"quote": text, "intent": "new-window", "wake_id": token_hex(12)}
            if payload.get("images") is True:
                with self.lock:
                    warmup = self.warmup
                    if not capture or self.closed or capture != self.capture or warmup is None:
                        raise OcrError("没有可附加的原图。")
                try:
                    images, _ = warmup[0].result()
                except Stopped:
                    raise OcrError("本次截图已失效，请重新取图。") from None
                self.capture_for(capture)
                record["ocr_bundle"] = make_bundle(self.root, capture, images=images)
            self.wake(launch_record(record, "handoff"))
            return {"ok": True}
        if path == "copy":
            self.capture_for(payload.get("session"))
        return document_operation(path, payload)


def preview_plan(text, pure):
    from ocr_export import TEX_FENCE, markup

    parsed = markup(text, pure=pure)
    fence = TEX_FENCE.fullmatch(text)
    offset = fence.start(2) if fence and parsed.formulas and not parsed.source.startswith(fence[1]) else 0
    formulas = []
    for marker, formula in parsed.formulas.items():
        start, end = parsed.ranges[marker]
        start, end = start + offset, end + offset
        formulas.append({"marker": marker, "latex": formula.source, "display": formula.display,
                         "raw": text[start:end],
                         "start": len(text[:start].encode("utf-16-le")) // 2,
                         "end": len(text[:end].encode("utf-16-le")) // 2})
    return {"markdown": parsed.source, "formulas": formulas}


def document_operation(path, payload):
    from ocr_export import CopyError, copy_result, plain_text, set_word_clipboard
    from ocr_text import format_text, protected

    text = text_value(payload, limit=MAX_VIEW_TEXT)
    pure = payload.get("mode") == "latex"
    if path == "preview":
        return preview_plan(text, pure)
    before, after = (text_value(payload, field, MAX_VIEW_TEXT) for field in ("before", "after"))
    action = payload.get("action")
    try:
        if path == "format":
            updated = text if pure and action != "delimiters" else format_text(action, text, before, after)
            result = {"text": updated, "changed": updated != text}
            if action == "delimiters" and updated != text:
                spans = [s for s in protected(updated) if s.kind in {"math", "display"}]
                styles = {updated[s.start] for s in spans}
                result.update(count=len(spans), style=("brackets" if styles == {"\\"}
                                                       else "dollars" if styles == {"$"} else "mixed"))
            return result
        if path == "copy":
            result = copy_result(action, text, before, after, pure=pure, pre_rendered=payload.get("mathml"))
            if action not in {"word", "mathtype"}:
                if not result["text"]:
                    raise OcrError("当前没有可复制的内容。")
                set_word_clipboard({"CF_UNICODETEXT": result["text"]})
            return {"ok": True, **result}
        if path == "export" and action in {"md", "txt"}:
            return {"text": plain_text(text, pure=pure) if action == "txt" else text}
    except (CopyError, ValueError) as error:
        raise OcrError(str(error)) from None
    raise OcrError("操作不存在。")
