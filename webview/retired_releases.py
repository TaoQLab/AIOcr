"""Prune only retired binaries and legacy browser storage after their owners exit."""

from contextlib import contextmanager
import msvcrt
from pathlib import Path
import re
import shutil


RELEASE = re.compile(r"r-[0-9a-f]{20}\Z")
PREVIOUS_POINTER = "previous-release"
CLEANUP_PENDING = ".retired-cleanup"
OLD_CACHE = ("webview-profiles", "webview-data")
OLD_ROOT = ("host", "webui", "desktop_chat.py", "launch_context.py", "profile_copy.py", "search_bridge.py")


@contextmanager
def release_lock(root, *, wait=True):
    with (root / ".release-lock").open("a+b") as stream:
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        except OSError:
            if wait:
                raise
            yield False
            return
        try:
            yield True
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def pointer(root, name):
    try:
        value = (root / name).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    return value if RELEASE.fullmatch(value) else None


def old_owner_running(root, current):
    import psutil

    released_binaries = root / "releases" / current
    legacy_profiles = [root / name for name in OLD_CACHE]
    for process in psutil.process_iter(("name",)):
        name = (process.info["name"] or "").lower()
        try:
            if name == "askaihost.exe":
                executable = Path(process.exe()).resolve()
                if executable.is_relative_to(root) and not executable.is_relative_to(released_binaries):
                    return True
            elif name == "msedgewebview2.exe":
                for arg in process.cmdline():
                    if arg.lower().startswith("--user-data-dir="):
                        directory = Path(arg.split("=", 1)[1]).resolve()
                        if any(directory.is_relative_to(path) for path in legacy_profiles):
                            return True
        except (psutil.NoSuchProcess, OSError, ValueError):
            continue
        except psutil.AccessDenied:
            if name == "askaihost.exe":
                return True
    return False


def checked_remove(target, parent):
    if not target.exists() and not target.is_symlink():
        return
    if target.is_symlink() or target.is_junction() or target.resolve().parent != parent:
        raise ValueError("Retired path escaped its intended parent.")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()


def reap_retired(root):
    root = root.resolve()
    pending = root / CLEANUP_PENDING
    if not pending.exists():
        return True
    if (root.name.casefold(), root.parent.name.casefold()) != ("askaiwindow", "quicker"):
        return False
    with release_lock(root, wait=False) as acquired:
        if not acquired:
            return False
        current = pointer(root, "current-release")
        previous = pointer(root, PREVIOUS_POINTER)
        releases = root / "releases"
        if (not current or releases.is_symlink() or releases.is_junction()
                or releases.resolve().parent != root or not (releases / current / "desktop_entry.py").is_file()):
            return False
        if old_owner_running(root, current):
            return False
        try:
            # Only the stable launcher that imports from releases makes these root copies redundant.
            launcher = (root / "chat_window.py").read_bytes()
            if launcher != (releases / current / "bootstrap.py").read_bytes():
                return False
            for name in (*OLD_CACHE, *OLD_ROOT):
                checked_remove(root / name, root)
            for path in releases.iterdir():
                if RELEASE.fullmatch(path.name) and path.name not in {current, previous}:
                    checked_remove(path, releases)
            pending.unlink(missing_ok=True)
        except (OSError, ValueError):
            return False
    return True
