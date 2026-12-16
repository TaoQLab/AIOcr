"""OCR-first resident. Imported only inside the independent AIOcr bundle."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from dataclasses import replace
import hashlib
import os
from pathlib import Path

from ai_ocr import inference, model_choices, prune_snapshots, release_snapshot, settings
from launch_context import APP_DIR
from ocr_ui import presentation
from resident import Resident


def notify(code):
    """Only a result code crosses the tray boundary. No image or text in messages."""
    program = Path(__file__).resolve().parents[1]
    label = (str(program) + os.sep + "|" + str(APP_DIR)).upper()
    caption = "AIOcr.Tray." + hashlib.sha256(label.encode()).hexdigest()[:16].upper()
    user = ctypes.windll.user32
    user.FindWindowExW.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
    user.FindWindowExW.restype = wintypes.HWND
    hwnd = user.FindWindowExW(-3, 0, None, caption)
    if hwnd:
        user.PostMessageW(wintypes.HWND(hwnd), 0x8000 + 74, code, 0)


class OcrResident(Resident):
    def initial_window(self, hidden):
        # On every cold launch start just the OCR view, even if the tray is
        # prewarming. The host queues incoming wakes until its ready handshake.
        self.primary = None
        self.silent = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr-copy")
        self.silent_captures = set()
        self.silent.submit(prune_snapshots, APP_DIR)
        self.initial_ocr = self.ocr_web.open_ocr(self.queue.put).id
        self.ocr_active.append(self.initial_ocr)
        self.ocr_standby.add(self.initial_ocr)
        prefs = presentation(APP_DIR)
        return self.initial_ocr, prefs["pinned"], prefs["background"], True

    def retirable_ocr(self):
        # This is the primary surface. When all windows are idle the normal
        # idle timer releases the entire renderer, leaving only the tray.
        return ()

    def new_window(self, anchor):
        window = super().new_window(anchor)
        if self.primary is None:
            self.primary = window
        return window

    def wake(self, context, *, first=False, target=None):
        if context.intent == "tray-exit" and self.silent_captures:
            return
        if context.intent in {"", "translate", "settings"} and self.primary is None:
            context = replace(context, intent="ocr-settings")
        if context.intent == "new-window" and not self.visible and self.primary in self.active:
            context = replace(context, intent="")
        super().wake(context, first=first, target=target)

    def wake_ocr(self, context):
        capture = context.ocr_session
        if capture and capture in self.silent_captures:
            return
        if context.intent == "ocr" and capture:
            prefs = settings(APP_DIR)
            if prefs.get("show_window") is False:
                _, chosen = model_choices(self.ocr.store, prefs)
                if chosen and (chosen[1] or chosen[0].scope()[2] in {"localhost", "127.0.0.1"}):
                    if self.idle_requested:
                        self.deferred.append(context)
                        return
                    if context.wake_id:
                        self.recent_wakes.append(context.wake_id)
                    self.silent_captures.add(capture)
                    self.silent.submit(self.copy_in_background, capture, chosen[0].id)
                    return
                notify(4)
        super().wake_ocr(context)

    def copy_in_background(self, capture, model_id):
        from ocr_export import plain_text, set_word_clipboard

        code = 2
        try:
            result = inference({"op": "recognize", "session": capture, "model": model_id,
                                "remember_mode": False}, APP_DIR, self.ocr.store)
            if result.get("text"):
                text = plain_text(result["text"], pure=result.get("mode") == "latex")
                if text.strip():
                    code = 3
                    set_word_clipboard({"CF_UNICODETEXT": text})
                    code = 1
        finally:
            try:
                release_snapshot(APP_DIR, capture)
                notify(code)
            finally:
                self.queue.put({"event": "silent-finished", "capture": capture})

    def next_idle_timeout(self):
        if self.silent_captures:
            self.idle_deadline = None
            return None
        return super().next_idle_timeout()

    def host_event(self, event):
        if event.get("event") == "silent-finished":
            self.silent_captures.discard(event["capture"])
            return
        super().host_event(event)
        if event.get("event") == "idle-deferred" and self.deferred and not self.close_reason:
            waiting, self.deferred = self.deferred, []
            for context in waiting:
                self.wake(context)
