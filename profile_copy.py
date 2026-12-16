"""Store the migrated Ask AI API configuration under the current Windows account."""

import json
from pathlib import Path
import secrets

import win32crypt

from launch_context import APP_DIR


PROFILE_FILE = APP_DIR / "profiles.dpapi"


def read_profiles(path=PROFILE_FILE):
    _, plain = win32crypt.CryptUnprotectData(Path(path).read_bytes(), None, None, None, 1)
    return json.loads(plain)


def save_profiles(values, path=PROFILE_FILE):
    encoded = json.dumps(values, ensure_ascii=False).encode("utf-8")
    protected = win32crypt.CryptProtectData(encoded, "Quicker Ask AI settings", None, None, None, 1)
    temp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        temp.write_bytes(protected)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
