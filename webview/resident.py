"""Coordinate per-window sessions with the single resident WPF host."""

from collections import deque
from dataclasses import asdict
import ctypes
import gc
import json
import math
import os
from queue import Empty
import subprocess
import sys
from threading import Thread
from time import monotonic, perf_counter_ns, sleep

from desktop_chat import Attachment, generated, read_preferences
from launch_context import APP_DIR, OCR_INTENTS, STANDALONE, CheckForUpdate, LaunchContext
from performance import record
from retired_releases import CLEANUP_PENDING


DEFAULT_IDLE_SECONDS = 30 * 60


def idle_timeout():
    try:
        seconds = float(os.environ.get("ASKAI_IDLE_TIMEOUT_SEC", DEFAULT_IDLE_SECONDS))
    except ValueError:
        return DEFAULT_IDLE_SECONDS
    return seconds if math.isfinite(seconds) and .1 <= seconds <= 86400 else DEFAULT_IDLE_SECONDS


def clean_after_handoff():
    from retired_releases import reap_retired

    for delay in (0, .4, 1, 2):
        if delay:
            sleep(delay)
        if reap_retired(APP_DIR):
            return


class Resident:
    def __init__(self, release, inbox, manager, window_url):
        self.release, self.inbox, self.manager, self.window_url = release, inbox, manager, window_url
        self.queue = inbox.queue
        self.sequence = 0
        self.timings = {}
        self.pending_wakes = {}
        self.recent_wakes = deque(maxlen=128)
        self.ready = set()
        self.close_reason = None
        self.deferred = []
        self.active = []
        self.visible = set()
        self.busy = set()
        self.drafts = set()
        self.overlays = set()
        self.booted_ns = perf_counter_ns()
        self.window_started = {}
        self.idle_seconds = idle_timeout()
        self.idle_deadline = None
        self.trim_deadline = None
        self.idle_requested = False
        self.ocr = None
        self.ocr_web = None
        self.ocr_visible = set()
        self.ocr_active = []
        self.ocr_standby = set()
        self.ocr_retiring = set()
        self.ocr_wakes = {}

    def initial_window(self, hidden):
        self.primary = self.manager.add()
        self.active = [self.primary]
        settings = read_preferences()
        return self.primary, settings["topmost"], settings["appearance"]["background"], hidden

    def run(self, contexts, hidden):
        host = self.release / "host"
        browser_data = APP_DIR / "webview-profile" / "data"
        first_window, pinned, background, hidden = self.initial_window(hidden)
        args = [
            str(host / "AskAiHost.exe"), self.window_url(first_window), str(browser_data),
            "1" if pinned else "0",
            "hidden" if hidden else "show", str(APP_DIR / "window-placement.json"), first_window,
            background,
        ]
        self.process = subprocess.Popen(args, cwd=host, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        Thread(target=self.receive_host, daemon=True).start()
        for index, context in enumerate(contexts):
            self.wake(context, first=index == 0)
        self.check_update()
        while True:
            try:
                event = self.queue.get(timeout=self.next_idle_timeout())
            except Empty:
                if self.idle_deadline is not None and monotonic() < self.idle_deadline:
                    continue
                if self.ocr is not None and not self.ocr.pause_if_idle():
                    self.idle_deadline = None
                    continue
                self.idle_requested = True
                self.send("idle-exit")
                continue
            if event is None:
                break
            if isinstance(event, LaunchContext):
                self.idle_deadline = None
                self.wake(event)
            elif isinstance(event, CheckForUpdate):
                self.check_update()
            else:
                self.host_event(event)
        self.process.wait()
        self.inbox.close()
        while True:
            try:
                event = self.queue.get_nowait()
            except Empty:
                break
            if isinstance(event, LaunchContext):
                self.deferred.append(event)
        pending = list(self.pending_wakes.values()) + self.deferred
        if self.close_reason == "update" or (self.close_reason in {"exit", "idle"} and pending):
            return pending
        return None

    def next_idle_timeout(self):
        if (not self.ready or self.visible or any(w not in self.ocr_standby for w in self.ocr_active)
                or self.busy or self.drafts or self.overlays
                or self.pending_wakes or self.idle_requested or self.close_reason
                or self.ocr is not None and self.ocr.busy()):
            self.idle_deadline = None
            return None
        now = monotonic()
        if self.idle_deadline is None:
            self.idle_deadline = now + self.idle_seconds
            self.trim_deadline = now + 1.5
        if self.trim_deadline is not None and now >= self.trim_deadline:
            self.trim_deadline = None
            # A just-closed OCR view can be reused during a burst. On genuine
            # standby keep only the primary chat renderer. Order retirement
            # with wakes on this queue so no wake targets a disposed view.
            for window in self.retirable_ocr():
                if self.send("retire-ocr", window=window):
                    self.ocr_retiring.add(window)
            gc.collect()
            ctypes.windll.kernel32.K32EmptyWorkingSet(ctypes.c_void_p(-1))
        return max(0, min(self.idle_deadline, self.trim_deadline or self.idle_deadline) - monotonic())

    def retirable_ocr(self):
        return self.ocr_standby - self.ocr_retiring

    def send(self, op, **fields):
        try:
            self.process.stdin.write((json.dumps({"op": op, **fields}, ensure_ascii=False) + "\n").encode("utf-8"))
            self.process.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def receive_host(self):
        try:
            with self.process.stdout as pipe:
                for line in pipe:
                    try:
                        event = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(event, dict):
                        self.queue.put(event)
        finally:
            self.queue.put(None)

    def settings_changed(self):
        self.queue.put({"event": "settings-changed"})

    def title_changed(self, window, dialogue, title):
        self.queue.put({"event": "title", "window": window, "dialogue": dialogue, "value": title})

    def remember(self, window):
        if window in self.active:
            self.active.remove(window)
        self.active.append(window)

    def chosen(self):
        return next((identifier for identifier in reversed(self.active) if identifier in self.visible),
                    self.primary)

    def new_window(self, anchor):
        window = self.manager.add()
        self.window_started[window] = perf_counter_ns()
        self.remember(window)
        self.send("create", window=window, url=self.window_url(window), anchor=anchor,
                  background=read_preferences()["appearance"]["background"])
        self.visible.add(window)
        return window

    def ocr_attachments(self, context, session):
        from ai_ocr import OcrError, model_images

        if session is None:
            return []
        try:
            pictures = model_images(APP_DIR, context.ocr_bundle, "ocr-wake")[:6]
            images = [Attachment(f"OCR原图-{index}{path.suffix}",
                                 "image/png" if path.suffix == ".png" else "image/jpeg", path.read_bytes())
                      for index, path in enumerate(pictures, 1)]
        except (OcrError, OSError):
            images = []
        return [session.attachments.add(image) for image in images]

    def wake(self, context, *, first=False, target=None):
        if STANDALONE and context.intent == "tray-exit":
            self.send("tray-exit")
            return
        if self.close_reason:
            self.deferred.append(context)
            return
        if target is None and context.wake_id and context.wake_id in self.recent_wakes:
            return
        if context.intent in OCR_INTENTS:
            self.wake_ocr(context)
            return
        window = target or self.chosen()
        fresh = False
        if target is None and not first and context.intent != "settings":
            session = self.manager.get(window)
            if (self.visible or context.intent == "new-window" or window in self.busy
                    or (session is not None and session.lock.locked())):
                window = self.new_window(window)
            else:
                fresh = True
        self.sequence += 1
        seq = self.sequence
        mode = "hot" if window in self.ready else "cold"
        started = context.started_ns or perf_counter_ns()
        data = {
            "quote": context.quote, "question": context.question, "intent": context.intent,
            "notice": context.notice, "newConversation": fresh,
        }
        if context.ocr_bundle:
            data["attachments"] = self.ocr_attachments(context, self.manager.get(window))
            if not data["attachments"] and not data["notice"]:
                data["notice"] = "OCR 原图已不可用。"
        if not self.send("wake", window=window, seq=seq, context=data,
                         sourceHandle=context.handle, sourcePid=context.pid):
            for item in data.get("attachments", []):
                self.manager.get(window).attachments.drop(item["id"])
            self.deferred.append(context)
            return
        self.visible.add(window)
        self.remember(window)
        if target is None and context.wake_id:
            self.recent_wakes.append(context.wake_id)
        self.timings[seq] = (started, mode)
        self.pending_wakes[seq] = context
        record("wake_delivery", started, sequence=seq, mode=mode)

    def wake_ocr(self, context):
        from ocr_ui import presentation

        if self.ocr_web is None:
            return
        anchor = next((item for item in reversed(self.ocr_active) if item in self.ocr_visible), None)
        surfaces = self.ocr_web.ocr_surfaces
        surface = (surfaces.get(anchor) if context.intent == "ocr-settings" else
                   next((item for item in surfaces.values() if item.capture and item.capture == context.ocr_session), None))
        reuse_capture = surface is not None and context.intent != "ocr-settings"
        if surface is None:
            surface = next((surfaces[w] for w in self.ocr_standby - self.ocr_retiring
                            if w in surfaces and (w in self.ready or w == getattr(self, "initial_ocr", None))), None)
        creating = surface is None
        if creating:
            surface = self.ocr_web.open_ocr(self.queue.put)
        window = surface.id
        if creating and not self.send("create", window=window, kind="ocr", url=self.window_url(window), anchor=anchor,
                                      **presentation(APP_DIR)):
            self.ocr_web.close_ocr(window)
            self.deferred.append(context)
            return
        if not reuse_capture and context.ocr_session:
            surface.activate(context.ocr_session)
        self.sequence += 1
        seq = self.sequence
        if not self.send("wake", window=window, seq=seq,
                         context={"intent": context.intent, "session": surface.capture,
                                  "reuse": reuse_capture}):
            if creating:
                self.ocr_web.close_ocr(window, retain_capture=True)
            self.deferred.append(context)
            return
        self.remember_ocr(window)
        if context.wake_id:
            self.recent_wakes.append(context.wake_id)
        mode = "hot" if window in self.ready else "cold"
        started = context.started_ns or perf_counter_ns()
        self.timings[seq] = (started, mode)
        self.pending_wakes[seq] = context
        self.ocr_wakes[seq] = window
        record("ocr_wake_delivery", started, sequence=seq, mode=mode)

    def check_update(self):
        if STANDALONE:
            return
        if self.ocr is not None and self.ocr.busy():
            return
        try:
            current = (APP_DIR / "current-release").read_text(encoding="ascii").strip()
        except OSError:
            return
        if current != self.release.name:
            self.send("update")

    def remember_ocr(self, window):
        self.ocr_standby.discard(window)
        if window in self.ocr_active:
            self.ocr_active.remove(window)
        self.ocr_active.append(window)
        self.ocr_visible.add(window)

    def host_event(self, event):
        kind, window, seq = event.get("event"), event.get("window"), event.get("seq")
        ocr = self.ocr_web.ocr_surfaces.get(window) if self.ocr_web is not None else None
        if ocr is not None:
            if kind == "retire-deferred":
                self.ocr_retiring.discard(window)
                return
            if kind in {"activated", "visible"}:
                self.remember_ocr(window)
                return
            if kind == "hidden":
                self.ocr_visible.discard(window)
                if event.get("cleared"):
                    self.ocr_standby.add(window)
                    ocr.activate("")
                    for number, owner in list(self.ocr_wakes.items()):
                        if owner == window:
                            self.ocr_wakes.pop(number)
                            self.pending_wakes.pop(number, None)
                            self.timings.pop(number, None)
                return
            if kind == "window-closed":
                self.ocr_retiring.discard(window)
                self.ocr_visible.discard(window)
                self.ocr_standby.discard(window)
                if window in self.ocr_active:
                    self.ocr_active.remove(window)
                self.ready.discard(window)
                resuming = self.close_reason in {"update", "idle", "exit"}
                for number, owner in list(self.ocr_wakes.items()):
                    if owner == window:
                        self.ocr_wakes.pop(number)
                        if not resuming:
                            self.pending_wakes.pop(number, None)
                            self.timings.pop(number, None)
                keep = resuming and bool(ocr.capture) and any(
                    wake.ocr_session == ocr.capture for wake in list(self.pending_wakes.values()) + self.deferred)
                self.ocr_web.close_ocr(window, keep)
                return
        if kind == "ready":
            first = not self.ready
            self.ready.add(window)
            if first:
                record("resident_ready", self.booted_ns)
                if not STANDALONE and (APP_DIR / CLEANUP_PENDING).exists():
                    Thread(target=clean_after_handoff, name="retired-cleanup", daemon=True).start()
        elif kind == "presented-ready":
            started = self.window_started.pop(window, None)
            if started is not None:
                record("window_ready", started, outcome="input_ready" if event.get("inputReady") else "shown")
        elif kind in {"activated", "visible"} and window in self.active:
            self.visible.add(window)
            self.idle_deadline = None
            self.remember(window)
            if seq in self.timings:
                started, mode = self.timings[seq]
                record("window_visible", started, mode=mode, sequence=seq,
                       outcome="focused" if event.get("focused") else "shown")
        elif kind == "hidden":
            self.visible.discard(window)
        elif kind == "window-closed":
            self.visible.discard(window)
            self.busy.discard(window)
            self.drafts.discard(window)
            self.overlays.discard(window)
            self.ready.discard(window)
            if window in self.active:
                self.active.remove(window)
            self.manager.remove(window)
            if window == self.primary and self.active:
                self.primary = self.active[0]
        elif kind == "new-window" and not self.close_reason:
            self.new_window(window)
        elif kind == "settings-changed":
            self.send("settings-changed")
        elif kind == "state" and window in self.active:
            for state, name in ((self.busy, "busy"), (self.drafts, "hasDraft"), (self.overlays, "overlay")):
                if event.get(name):
                    state.add(window)
                else:
                    state.discard(window)
        elif kind == "idle-deferred":
            self.idle_requested = False
            if self.ocr is not None:
                self.ocr.resume()
        elif kind == "ocr-state":
            self.idle_deadline = None
            self.check_update()
        elif kind == "title" and window in self.active:
            self.send("title", window=window, dialogue=event["dialogue"], value=event["value"])
        elif kind == "fork-wake" and seq in self.pending_wakes:
            context = self.pending_wakes.pop(seq)
            self.timings.pop(seq, None)
            if self.close_reason:
                self.deferred.append(context)
            else:
                self.wake(context, target=self.new_window(window))
        elif kind == "image-action":
            identifier = event.get("id")
            session = self.manager.get(window)
            path = generated.path(identifier) if session and isinstance(identifier, str) and identifier in session.image_ids else None
            self.send("image-action", window=window, value=str(path) if path else "",
                      action=event.get("action"))
        elif kind == "applied" and seq in self.timings:
            self.ocr_wakes.pop(seq, None)
            started, mode = self.timings.pop(seq)
            context = self.pending_wakes.pop(seq, None)
            if context and context.ocr_bundle:
                from ai_ocr import OcrError, release_snapshot

                try:
                    release_snapshot(APP_DIR, context.ocr_bundle, "ocr-wake")
                except (OcrError, OSError):
                    pass
            kind = "ocr_input_ready" if context and context.intent in OCR_INTENTS else (
                "input_ready" if event.get("inputReady") else "draft_applied")
            record(kind, started, mode=mode, sequence=seq)
        elif kind == "closing":
            self.close_reason = event.get("reason")
        elif kind == "released":
            record("window_released", self.booted_ns, outcome="clean" if event.get("clean") else "timeout")


def resume_resident(contexts):
    if STANDALONE:
        from pathlib import Path
        args = [sys.executable, "-B", "-I", str(Path(__file__).with_name("start.py")), "--resident"]
    else:
        args = [sys.executable, "-B", "-E", "-s", str(APP_DIR / "chat_window.py"), "--resident"]
    if contexts:
        args.append("--resume")
    process = subprocess.Popen(args, cwd=APP_DIR, stdin=subprocess.PIPE)
    with process.stdin as stream:
        if contexts:
            stream.write(json.dumps([asdict(context) for context in contexts], ensure_ascii=False).encode("utf-8"))
