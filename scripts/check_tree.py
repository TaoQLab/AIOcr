"""Preflight for a Git checkout. Reports paths, never matching secret text."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
UNTRACKABLE = {".exe", ".dll", ".pfx", ".p12", ".pem", ".key", ".whl", ".nupkg",
               ".dpapi", ".sqlite", ".db", ".jsonl", ".zip", ".log", ".bak", ".dmp"}
PRIVATE = {"downloads", "payload", "node_modules", "testbin", "agent_memory",
           "backup_codex_orig", "action-backups", "quicker-backups", "dist", "history-files"}
PATTERNS = {
    "credential": re.compile(r"sk-[A-Za-z0-9_-]{18,}|gh[pousr]_[A-Za-z0-9]{28,}|github_pat_[A-Za-z0-9_]{30,}"
                             r"|AIza[A-Za-z0-9_-]{32,}|AKIA[A-Z0-9]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "home path": re.compile(r"(?i)[A-Z]:[\\/]+Users[\\/]+[^\\/\s'\"<>]+"),
    "embedded credentials": re.compile(r"(?i)https?://[^/\s:@]+:[^/\s@]+@")
}


def main():
    names = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others",
                                     "--exclude-standard"], cwd=ROOT).decode().split("\0")
    errors = []
    for name in filter(None, names):
        p = ROOT / name
        if (not p.is_file() or p.is_symlink() or p.suffix.lower() in UNTRACKABLE
                or p.name.startswith(".env") or set(Path(name).parts) & PRIVATE):
            errors.append((name, "unexpected path"))
            continue
        if p.suffix.lower() in {".png", ".gif", ".pdf", ".woff2"}:
            continue
        text = p.read_text(encoding="utf-8-sig")
        if p.suffix == ".html":
            text = re.sub(r"data:image/[\w+.-]+;base64,[A-Za-z0-9+/=]+", "", text)
        for key, pattern in PATTERNS.items():
            if pattern.search(text):
                errors.append((name, key))
    for name, category in errors:
        print(name, category, file=sys.stderr)
    if errors:
        raise SystemExit("Review the flagged files before sharing.")
    print(len([s for s in names if s]), "files checked. Inspect binary assets and archives separately.")


if __name__ == "__main__":
    main()
