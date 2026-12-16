"""Bounded, local byte-pipe transport for the Quicker launcher."""

from threading import Thread
from time import monotonic

import pywintypes
import win32api
import win32con
import win32event
import win32file
import win32pipe
import win32security
import winerror


MAX_LINE = 450_000
FIRST_PIPE_INSTANCE = 0x00080000


def logon_security():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        groups = win32security.GetTokenInformation(token, win32security.TokenGroups)
        flag = 0xC0000000
        sid = next((sid for sid, attributes in groups if attributes & flag == flag), None)
        if sid is None:
            raise PermissionError("No interactive logon principal for the direct pipe.")
    finally:
        token.Close()
    acl = win32security.ACL()
    acl.AddAccessAllowedAce(win32security.ACL_REVISION, win32con.GENERIC_READ | win32con.GENERIC_WRITE, sid)
    security = pywintypes.SECURITY_ATTRIBUTES()
    security.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl(True, acl, False)
    return security


class DirectPipe:
    def __init__(self, address, accept):
        self.accept = accept
        try:
            self.pipe = win32pipe.CreateNamedPipe(
                address, win32pipe.PIPE_ACCESS_DUPLEX | win32file.FILE_FLAG_OVERLAPPED | FIRST_PIPE_INSTANCE,
                win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
                1, 4096, 65536, 0, logon_security(),
            )
        except pywintypes.error as error:
            raise OSError(error.winerror, "Direct pipe initialization failed.") from None
        self.stop = win32event.CreateEvent(None, True, False, None)
        self.io = win32event.CreateEvent(None, True, False, None)
        self.worker = Thread(target=self.run, name="direct-wake", daemon=True)
        self.worker.start()

    def close(self):
        win32event.SetEvent(self.stop)
        self.worker.join(timeout=1)

    def operation(self):
        win32event.ResetEvent(self.io)
        operation = pywintypes.OVERLAPPED()
        operation.hEvent = self.io
        return operation

    def complete(self, status, operation, timeout=win32event.INFINITE):
        if status == winerror.ERROR_IO_PENDING:
            ready = win32event.WaitForMultipleObjects((self.stop, self.io), False, timeout)
            if ready != win32event.WAIT_OBJECT_0 + 1:
                win32file.CancelIo(self.pipe)
                try:
                    win32file.GetOverlappedResult(self.pipe, operation, True)
                except pywintypes.error:
                    pass
                raise TimeoutError
        elif status != 0:
            raise OSError(status, "Direct pipe I/O failed.")
        return win32file.GetOverlappedResult(self.pipe, operation, False)

    def connect(self):
        operation = self.operation()
        try:
            status = win32pipe.ConnectNamedPipe(self.pipe, operation) or 0
        except pywintypes.error as error:
            status = error.winerror
        if status != winerror.ERROR_PIPE_CONNECTED:
            self.complete(status, operation)

    def read(self, size, timeout):
        operation = self.operation()
        buffer = win32file.AllocateReadBuffer(size)
        status, _ = win32file.ReadFile(self.pipe, buffer, operation)
        amount = self.complete(status, operation, timeout)
        return bytes(buffer[:amount])

    def request(self):
        data = bytearray()
        deadline = monotonic() + 1.0
        while len(data) <= MAX_LINE:
            wait_ms = int((deadline - monotonic()) * 1000)
            if wait_ms <= 0:
                return
            chunk = self.read(min(65536, MAX_LINE + 1 - len(data)), wait_ms)
            if not chunk:
                return
            data.extend(chunk)
            if b"\n" in chunk:
                break
        if not data.endswith(b"\n") or len(data) > MAX_LINE or not self.accept(bytes(data[:-1])):
            return
        operation = self.operation()
        status, _ = win32file.WriteFile(self.pipe, b"ok\n", operation)
        self.complete(status, operation, 150)
        # Let the client consume the ACK and close before discarding the instance's buffers.
        self.read(1, 150)

    def run(self):
        try:
            while win32event.WaitForSingleObject(self.stop, 0) != win32event.WAIT_OBJECT_0:
                try:
                    self.connect()
                    self.request()
                except (OSError, pywintypes.error):
                    pass
                finally:
                    try:
                        win32pipe.DisconnectNamedPipe(self.pipe)
                    except pywintypes.error:
                        pass
        finally:
            self.pipe.Close()
            self.io.Close()
            self.stop.Close()
