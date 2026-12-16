"""Local chat archives. Importing this module does not open SQLite or start a worker."""

from concurrent.futures import Future
import json
from pathlib import Path
from queue import Queue
import re
import secrets
from threading import Lock, Thread

from launch_context import APP_DIR


CHAT_ID = re.compile(r"[0-9a-f]{32}\Z")
ASSET_ID = re.compile(r"[0-9a-f]{64}\Z")


class ArchiveStore:
    def __init__(self, path=APP_DIR / "history.db"):
        self.path = Path(path)
        self.media = self.path.parent / "history-files"
        self.queue = Queue()
        self.lock = Lock()
        self.worker = None
        self.epoch = 0
        self.deleted = set()
        self.claimed = {}
        self.closed = False

    def _submit(self, operation, *args):
        if self.closed:
            raise OSError("聊天历史已关闭。")
        future = Future()
        self.queue.put((operation, args, future))
        if self.worker is None:
            self.worker = Thread(target=self._work, name="askai-history", daemon=True)
            self.worker.start()
        return future

    def _work(self):
        # This is the first sqlite3 import and the first DB access in a resident.
        import sqlite3

        db = None
        while True:
            job = self.queue.get()
            if job is None:
                if db is not None:
                    db.close()
                return
            operation, args, future = job
            try:
                if db is None:
                    db = self._connect(sqlite3)
                with db:
                    result = operation(db, *args)
                if operation == self._erase or operation == self._erase_all:
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                future.set_result(result)
            except Exception:
                future.set_exception(OSError("无法读写本机聊天历史。"))
            finally:
                # Do not retain the last snapshot while the worker is idle.
                operation = args = future = job = None

    def _connect(self, sqlite3):
        db = sqlite3.connect(self.path, timeout=4)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT NOT NULL,
                    created INTEGER NOT NULL, updated INTEGER NOT NULL,
                    body TEXT NOT NULL, tree TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS chats_recent ON chats(updated DESC);
                CREATE TABLE IF NOT EXISTS refs (
                    chat TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    asset TEXT NOT NULL,
                    PRIMARY KEY (chat, asset)
                );
            """)
        except sqlite3.Error:
            db.close()
            raise
        return db

    def shutdown(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            worker = self.worker
            if worker is not None:
                self.queue.put(None)
        if worker is not None:
            worker.join(timeout=6)

    def claim(self, identifier, owner):
        with self.lock:
            if identifier in self.claimed and self.claimed[identifier] is not owner:
                identifier = secrets.token_hex(16)
                self.claimed[identifier] = owner
                return identifier, True
            self.claimed[identifier] = owner
            return identifier, False

    def release(self, identifier, owner):
        with self.lock:
            if self.claimed.get(identifier) is owner:
                self.claimed.pop(identifier, None)

    def archive(self, document, epoch, assets):
        with self.lock:
            if epoch != self.epoch or document["id"] in self.deleted:
                return
            self._submit(self._write, document, assets)

    def retitle(self, identifier, epoch, title):
        with self.lock:
            if not self.closed and epoch == self.epoch and identifier not in self.deleted:
                self._submit(self._retitle, identifier, title)

    def search(self, query, offset=0):
        with self.lock:
            future = self._submit(self._search, query, offset)
        return future.result(timeout=12)

    def load(self, identifier):
        with self.lock:
            if identifier in self.deleted:
                return None
            future = self._submit(self._load, identifier)
        return future.result(timeout=12)

    def delete(self, identifier):
        with self.lock:
            self.deleted.add(identifier)
            future = self._submit(self._erase, identifier)
        future.result(timeout=12)

    def clear(self):
        with self.lock:
            self.epoch += 1
            self.deleted.clear()
            future = self._submit(self._erase_all)
        future.result(timeout=12)

    def get_media(self, digest):
        if not isinstance(digest, str) or not ASSET_ID.fullmatch(digest):
            return None
        path = self.media / digest
        try:
            if path.is_symlink():
                return None
            with path.open("rb") as stream:
                raw = stream.read(12 * 1024 * 1024 + 1)
            return raw if 0 < len(raw) <= 12 * 1024 * 1024 else None
        except OSError:
            return None

    def _write(self, db, document, assets):
        nodes = document["nodes"].values()
        refs = {item["digest"] for node in nodes for item in node.get("attachments", [])}
        if assets:
            self.media.mkdir(exist_ok=True)
            for digest, binary in assets.items():
                if digest not in refs or not ASSET_ID.fullmatch(digest):
                    continue
                path = self.media / digest
                if not path.exists():
                    staged = path.with_suffix(".tmp")
                    try:
                        staged.write_bytes(binary)
                        staged.replace(path)
                    finally:
                        staged.unlink(missing_ok=True)
        body = "\n".join(
            node.get("question", "") + "\n" + node.get("quote", "") + "\n" + node.get("result", {}).get("text", "")
            for node in nodes
        )
        current = document["id"]
        db.execute("""
            INSERT INTO chats (id,title,model,created,updated,body,tree) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET title=excluded.title, model=excluded.model,
                updated=excluded.updated, body=excluded.body, tree=excluded.tree
        """, (current, document["title"], document["model"], document["created"], document["updated"], body,
              json.dumps(document, ensure_ascii=False, separators=(",", ":"))))
        db.executemany("INSERT OR IGNORE INTO refs (chat,asset) VALUES (?,?)",
                       ((current, digest) for digest in refs))

    @staticmethod
    def _search(db, query, offset):
        return [{"id": identifier, "title": title, "model": model, "time": updated}
                for identifier, title, model, updated in db.execute("""
                    SELECT id,title,model,updated FROM chats
                    WHERE instr(lower(title), lower(?)) > 0 OR instr(lower(body), lower(?)) > 0
                    ORDER BY updated DESC, id LIMIT 60 OFFSET ?
                """, (query, query, offset))]

    @staticmethod
    def _load(db, identifier):
        row = db.execute("SELECT tree FROM chats WHERE id=?", (identifier,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _retitle(db, identifier, title):
        db.execute("UPDATE chats SET title=?, tree=json_set(tree, '$.title', ?) WHERE id=?", (title, title, identifier))

    def _prune(self, db, assets):
        for asset in assets:
            if ASSET_ID.fullmatch(asset) and not db.execute("SELECT 1 FROM refs WHERE asset=? LIMIT 1", (asset,)).fetchone():
                try:
                    (self.media / asset).unlink(missing_ok=True)
                except OSError:
                    pass

    def _erase(self, db, identifier):
        assets = [row[0] for row in db.execute("SELECT asset FROM refs WHERE chat=?", (identifier,))]
        db.execute("DELETE FROM chats WHERE id=?", (identifier,))
        db.commit()
        self._prune(db, assets)

    def _erase_all(self, db):
        assets = [path.name for path in self.media.iterdir()] if self.media.is_dir() else []
        db.execute("DELETE FROM chats")
        db.commit()
        self._prune(db, assets)


history = ArchiveStore()
