"""Receive the selected text and exact source window from the Quicker action."""

import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass
from hashlib import sha256
import hmac
import json
from multiprocessing import AuthenticationError
from multiprocessing.connection import Listener, PipeConnection, answer_challenge, deliver_challenge
import os
from pathlib import Path
from queue import Queue
import re
from threading import Event, Thread
from time import monotonic, perf_counter_ns, sleep
import _winapi


# Only the self-contained distribution has a sibling start.py. Never import
# credentials or launch events from a co-installed Quicker action.
STANDALONE = Path(__file__).with_name("start.py").is_file()
OCR_APP = STANDALONE and Path(__file__).with_name("ocr_app.py").is_file()
OCR_ENABLED = not STANDALONE or OCR_APP
APP_DIR = Path(os.environ["LOCALAPPDATA"]) / ("AIOcr" if OCR_APP else "AIWindow" if STANDALONE else "Quicker/AskAIWindow")
if STANDALONE and Path(__file__).with_name("quicker.mode").is_file():
    APP_DIR = APP_DIR.with_name("TaoQTools-" + APP_DIR.name + "-Quicker")
INBOX = APP_DIR / "inbox"
PREFS = APP_DIR / "window_settings.json"
INSTANCE_KEY = APP_DIR / "instance.key"
MAX_QUOTE = 60_000
MAX_HANDOFF = 2_400_000
WINDOW_TITLE = "AI小窗"
WINDOW_MARKER = "Quicker.AskAI.ChatWindow." + sha256(str(APP_DIR.absolute()).upper().encode("utf-8")).hexdigest()[:16].upper()
DIRECT_LABEL = b"QuickerAskAI/direct-wake/v1"
WAKE_ID = re.compile(r"[0-9a-f]{24}\Z")
OCR_INTENTS = {"ocr", "ocr-prompt", "ocr-settings"}
INTENTS = {"", "translate", "settings", "new-window"}
if STANDALONE:
    INTENTS.add("tray-exit")
if OCR_ENABLED:
    INTENTS.update(OCR_INTENTS)
STARTUP_TIMEOUT = 6.0
PIPE_TIMEOUT = .8
PIPE_CONTENTION = {5, 32, 183, 231}


@dataclass(frozen=True)
class LaunchContext:
    quote: str = ""
    image: str = ""  # Reserved for older residents that require this wire field.
    notice: str = ""
    question: str = ""
    intent: str = ""
    handle: int = 0
    pid: int = 0
    started_ns: int = 0
    wake_id: str = ""
    transport: str = ""
    ocr_bundle: str = ""
    ocr_session: str = ""


@dataclass(frozen=True)
class CheckForUpdate:
    pass


def load_context(path, *, inbox=INBOX):
    if path is None:
        return LaunchContext()
    try:
        path = path.resolve()
        if path.parent != inbox.resolve() or not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
            raise ValueError("unexpected launch path")
        try:
            with path.open("rb") as file:
                raw = file.read(450_001)
        finally:
            path.unlink(missing_ok=True)
        if len(raw) > 450_000:
            raise ValueError("launch record too large")
        record = json.loads(raw.decode("utf-8-sig"))
        return launch_record(record, "handoff")
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return LaunchContext(notice="无法读取传来的引用或窗口。")


def launch_record(record, transport):
    quote = record["quote"]
    handle, pid = record.get("handle", 0), record.get("pid", 0)
    if (not isinstance(quote, str) or type(handle) is not int or not 0 <= handle < 1 << 63
            or type(pid) is not int or not 0 <= pid < 1 << 32):
        raise ValueError("invalid wake data")
    mode = record.get("intent") or record.get("mode", "")
    intent = {"setting": "settings", "new_window": "new-window"}.get(mode, mode)
    if intent not in INTENTS:
        raise ValueError("invalid wake intent")
    wake_id = record.get("wake_id", "")
    if not isinstance(wake_id, str) or (wake_id or transport == "direct") and not WAKE_ID.fullmatch(wake_id):
        raise ValueError("invalid wake identifier")
    started = record.get("started_ns", 0)
    now = perf_counter_ns()
    if type(started) is not int or not now - 60_000_000_000 <= started <= now:
        started = 0
    notice = f"选区较长，已保留前 {MAX_QUOTE} 个字符。" if len(quote) > MAX_QUOTE or record.get("truncated") is True else ""
    question = "请翻译引用内容。外文译成中文，中文译成英文。" if intent == "translate" else ""
    return LaunchContext(quote=quote[:MAX_QUOTE] if quote.strip() else "", notice=notice, question=question,
                         intent=intent, handle=handle, pid=pid, started_ns=started, wake_id=wake_id, transport=transport,
                         ocr_bundle=bundle_id(record), ocr_session=ocr_session_id(record, intent))


def bundle_id(record):
    value = record.get("ocr_bundle", "")
    if not OCR_ENABLED and value:
        raise ValueError("unexpected bundle")
    if not isinstance(value, str) or value and not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("invalid OCR bundle identifier")
    return value


def ocr_session_id(record, intent):
    value = record.get("ocr_session", "")
    if intent in {"ocr", "ocr-prompt"}:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
            raise ValueError("invalid OCR session identifier")
    elif value != "":
        raise ValueError("unexpected OCR session identifier")
    return value


def pack_context(context):
    return json.dumps(asdict(context), ensure_ascii=False).encode("utf-8")


def unpack_context(data):
    payload = json.loads(data)
    quote, notice, question = (
        payload[key] for key in ("quote", "notice", "question")
    )
    if not all(isinstance(item, str) for item in (quote, notice, question)):
        raise ValueError("unexpected launch context")
    if len(quote) > MAX_QUOTE or len(notice) > 200 or len(question) > 200:
        raise ValueError("launch context too long")
    intent = payload.get("intent", "")
    # Legacy launchers sent the translation prompt without a separate intent.
    if not intent and question == "请翻译引用内容。外文译成中文，中文译成英文。":
        intent = "translate"
    handle, pid, started_ns = (payload.get(name, 0) for name in ("handle", "pid", "started_ns"))
    if intent not in INTENTS or not all(type(value) is int and value >= 0
                                                  for value in (handle, pid, started_ns)):
        raise ValueError("unexpected launch metadata")
    if handle >= (1 << 63) or pid >= (1 << 32) or started_ns >= (1 << 63):
        raise ValueError("launch metadata out of range")
    wake_id = payload.get("wake_id", "")
    if not isinstance(wake_id, str) or wake_id and not WAKE_ID.fullmatch(wake_id):
        raise ValueError("unexpected activation identifier")
    transport = payload.get("transport", "")
    if transport not in {"", "handoff", "direct"}:
        raise ValueError("unexpected transport")
    return LaunchContext(quote=quote, notice=notice, question=question, intent=intent, handle=handle, pid=pid,
                         started_ns=started_ns, wake_id=wake_id, transport=transport, ocr_bundle=bundle_id(payload),
                         ocr_session=ocr_session_id(payload, intent))


class PipeExchange:
    """Keep the existing authentication protocol inside one Windows I/O deadline."""

    def __init__(self, connection, timeout=PIPE_TIMEOUT):
        self.connection = connection
        self.deadline = monotonic() + timeout

    def remaining(self):
        return max(0, self.deadline - monotonic())

    def recv_bytes(self, maxlength):
        if not self.connection.poll(self.remaining()):
            raise TimeoutError("The local pipe did not respond.")
        return self.connection.recv_bytes(maxlength)

    def send_bytes(self, data):
        operation, status = _winapi.WriteFile(self.connection.fileno(), data, overlapped=True)
        if status == _winapi.ERROR_IO_PENDING:
            if _winapi.WaitForMultipleObjects([operation.event], False, int(1000 * self.remaining())) != _winapi.WAIT_OBJECT_0:
                operation.cancel()
                operation.GetOverlappedResult(True)
                raise TimeoutError("The local pipe did not receive the request.")
        written, status = operation.GetOverlappedResult(True)
        if status or written != len(data):
            raise OSError(status, "Local pipe write failed.")


def connect_pipe(address):
    # CreateFile returns immediately for a missing or busy instance. Client()
    # retries opening and authenticates without the caller's wake deadline.
    handle = _winapi.CreateFile(address, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0,
                               _winapi.NULL, _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED, _winapi.NULL)
    try:
        _winapi.SetNamedPipeHandleState(handle, _winapi.PIPE_READMODE_MESSAGE, None, None)
        return PipeConnection(handle)
    except BaseException:
        _winapi.CloseHandle(handle)
        raise


class LaunchInbox:
    """Pass draft attachments to an already open chat via a private local pipe."""

    def __init__(self, secret):
        prefix = r"\\.\pipe\QuickerAskAI-" + secret[:12].hex()
        self.address = prefix + "-resident"
        self.direct_address = prefix + "-direct"
        self.secret = secret
        self.direct_token = hmac.new(secret, DIRECT_LABEL, sha256).hexdigest()
        self.queue = Queue()
        self.stopping = Event()
        self.receiver = None
        self.direct = None

    def deliver(self, context, *, timeout=PIPE_TIMEOUT):
        return self._send(pack_context(context), timeout=timeout)

    def notify_update(self):
        return self._send(b'{"op":"check-update"}')

    def _send(self, data, *, timeout=PIPE_TIMEOUT):
        try:
            with connect_pipe(self.address) as connection:
                client = PipeExchange(connection, timeout)
                answer_challenge(client, self.secret)
                deliver_challenge(client, self.secret)
                client.send_bytes(data)
                return client.recv_bytes(16) == b"ok"
        except (OSError, EOFError, AuthenticationError):
            return False

    def listen(self):
        # Windows' Listener claims the first pipe instance exclusively.
        listener = Listener(self.address, family="AF_PIPE")
        self.receiver = Thread(target=self.receive, args=(listener,), daemon=True)
        try:
            self.receiver.start()
        except BaseException:
            self.receiver = None
            listener.close()
            raise
        from direct_pipe import DirectPipe

        try:
            self.direct = DirectPipe(self.direct_address, self.accept_direct)
        except OSError:
            pass  # The original launcher remains usable if the direct endpoint is unavailable.

    def accept_direct(self, data):
        if self.stopping.is_set():
            return False
        try:
            record = json.loads(data.decode("utf-8"))
            token = record.get("token")
            if not isinstance(token, str) or not token.isascii() or not hmac.compare_digest(token, self.direct_token):
                return False
            self.queue.put(launch_record(record, "direct"))
            return True
        except (UnicodeError, ValueError, KeyError, TypeError, AttributeError):
            return False

    def close(self):
        receiver, self.receiver = self.receiver, None
        if receiver is not None:
            self.stopping.set()
            if self.direct is not None:
                self.direct.close()
                self.direct = None
            deadline = monotonic() + 1.8
            while receiver.is_alive() and monotonic() < deadline:
                if self._send(b'{"op":"close-listener"}', timeout=min(PIPE_TIMEOUT, deadline - monotonic())):
                    break
                receiver.join(timeout=0.05)
            receiver.join(timeout=max(0, deadline - monotonic()))

    def receive(self, listener):
        try:
            while True:
                try:
                    with listener.accept() as connection:
                        client = PipeExchange(connection)
                        deliver_challenge(client, self.secret)
                        answer_challenge(client, self.secret)
                        data = client.recv_bytes(MAX_HANDOFF)
                        if self.stopping.is_set():
                            if data == b'{"op":"close-listener"}':
                                client.send_bytes(b"ok")
                                return
                            client.send_bytes(b"retry")
                            continue
                        context = CheckForUpdate() if data == b'{"op":"check-update"}' else unpack_context(data)
                        self.queue.put(context)
                        client.send_bytes(b"ok")
                except (OSError, EOFError, AuthenticationError, ValueError, KeyError, TypeError):
                    continue
        finally:
            listener.close()


class StartupBusy(Exception):
    pass


def find_window():
    user = ctypes.windll.user32
    user.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    user.GetPropW.restype = wintypes.HANDLE
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    matched = None

    @callback
    def locate(window, _):
        nonlocal matched
        if user.GetPropW(window, WINDOW_MARKER) == 1:
            import psutil

            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(window, ctypes.byref(pid))
            try:
                if pid.value and installed_host(psutil.Process(pid.value)):
                    matched = window
                    return False
            except (psutil.Error, OSError):
                pass
        return True

    user.EnumWindows(locate, 0)
    return matched


def allow_foreground(window):
    user = ctypes.windll.user32
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(window, ctypes.byref(pid))
    if pid.value:
        user.AllowSetForegroundWindow(pid.value)


def installed_host(process):
    try:
        if STANDALONE:
            return Path(process.exe()).resolve() == Path(__file__).resolve().parent / "host" / "AskAiHost.exe"
        release, folder, executable = Path(process.exe()).resolve().relative_to(APP_DIR.resolve() / "releases").parts
    except ValueError:
        return False
    return (folder.casefold() == "host" and executable.casefold() == "askaihost.exe"
            and re.fullmatch(r"r-[0-9a-f]{20}", release) is not None)


def reclaim_orphan_hosts(secret):
    """Run only after winning the pipe, and leave hosts with living parents alone."""
    try:
        if not hmac.compare_digest(INSTANCE_KEY.read_bytes(), secret):
            return
    except OSError:
        return
    import psutil
    from performance import record

    for process in psutil.process_iter(("name",)):
        if (process.info["name"] or "").casefold() != "askaihost.exe":
            continue
        try:
            if not installed_host(process) or process.parent() is not None:
                continue
            args = process.cmdline()
            if len(args) != 8 or Path(args[2]).resolve() != (APP_DIR / "webview-profile" / "data").resolve():
                continue
        except (psutil.Error, OSError):
            continue
        started = perf_counter_ns()
        try:
            process.wait(timeout=.25)  # Normally the host already exits on its parent's EOF.
        except psutil.TimeoutExpired:
            try:
                process.terminate()
                process.wait(timeout=1.5)
            except (psutil.Error, OSError):
                record("orphan_host_cleanup_failed", started)
                continue
            record("orphan_host_released", started, outcome="terminated")
        except (psutil.Error, OSError):
            pass


def open_or_wake(inbox, context):
    started = perf_counter_ns()
    deadline = monotonic() + STARTUP_TIMEOUT
    while True:
        window = find_window() if context is not None else None
        if window:
            allow_foreground(window)
        if context is not None and inbox.deliver(context, timeout=min(PIPE_TIMEOUT, max(0, deadline - monotonic()))):
            return False
        try:
            inbox.listen()
        except OSError as error:
            code = getattr(error, "winerror", None)
            if code not in PIPE_CONTENTION:
                raise
            if context is None:
                return False
        else:
            reclaim_orphan_hosts(inbox.secret)
            return True
        remaining = deadline - monotonic()
        if remaining <= 0:
            from performance import record

            record("startup_busy", started, outcome=f"pipe_winerror_{code}")
            raise StartupBusy("The resident pipe did not acknowledge the request.")
        sleep(min(.10, remaining))
