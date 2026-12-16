"""Explicit OpenAI image requests and a bounded, local PNG store."""

import base64
from io import BytesIO
import json
from pathlib import Path
import re
import secrets
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import Request

from urllib3.filepost import encode_multipart_formdata

from launch_context import APP_DIR
from model_profiles import BASES, find_effective_key
from search_bridge import BridgeError, json_bytes, upstream_opener


IMAGE_MODEL = "gpt-image-2.6-flare"
MAX_IMAGES = 80
MAX_STORAGE = 256 * 1024 * 1024
MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_IMAGE_PIXELS = 28_000_000
IMAGE_ID = re.compile(r"[0-9a-f]{32}\Z")


class GeneratedImages:
    def __init__(self, folder=APP_DIR / "generated"):
        self.folder = Path(folder)
        self.lock = Lock()

    def path(self, identifier):
        if not isinstance(identifier, str) or not IMAGE_ID.fullmatch(identifier):
            return None
        path = self.folder / (identifier + ".png")
        return path if path.is_file() and not path.is_symlink() else None

    def save(self, encoded):
        try:
            if not isinstance(encoded, str) or len(encoded) > 44_000_000:
                raise ValueError
            source = base64.b64decode(encoded, altchars=b"-_", validate=True)
        except ValueError:
            raise BridgeError(502, "模型返回的图片编码无效。") from None
        return self.save_bytes(source)

    def save_bytes(self, source):
        from PIL import Image, UnidentifiedImageError

        try:
            if not source or len(source) > MAX_IMAGE_BYTES:
                raise ValueError
            with Image.open(BytesIO(source)) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValueError
                if image.format == "PNG":
                    image.verify()
                else:
                    with BytesIO() as png:
                        image.convert("RGBA").save(png, "PNG")
                        if png.tell() > MAX_IMAGE_BYTES:
                            raise ValueError
                        source = png.getvalue()
        except (ValueError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
            raise BridgeError(502, "图片数据不可用或尺寸过大。") from None
        identifier = secrets.token_hex(16)
        with self.lock:
            self.folder.mkdir(exist_ok=True)
            path = self.folder / (identifier + ".png")
            staged = path.with_suffix(".tmp")
            try:
                staged.write_bytes(source)
                staged.replace(path)
            finally:
                staged.unlink(missing_ok=True)
            files = sorted(
                (item.stat().st_mtime_ns, item.stat().st_size, item)
                for item in self.folder.glob("*.png")
                if IMAGE_ID.fullmatch(item.stem) and not item.is_symlink()
            )
            used = sum(amount for _, amount, _ in files)
            remaining = len(files)
            for _, amount, entry in files:
                if remaining <= MAX_IMAGES and used <= MAX_STORAGE:
                    break
                if entry != path:
                    try:
                        entry.unlink()
                    except OSError:
                        continue
                    remaining -= 1
                    used -= amount
        return identifier


def official_key(models, selected, state=None):
    options = [model for model in models if model.protocol in {"openai_responses", "openai_chat"}
               and model.scope()[1:] == ("https", "api.openai.com", 443)]
    options.sort(key=lambda model: model.id != selected)
    return next((key for item in options if (key := find_effective_key(item, models, state))), "") or next(
        (row["key"].strip() for row in (state or {}).get("$askai_saved_keys", ())
         if tuple(row.get("scope", ())) in {
             ("openai_responses", "https", "api.openai.com", 443), ("openai_chat", "https", "api.openai.com", 443)
         } and row.get("key", "").strip()), "")


def image_request(prompt, images, key):
    fields = {"model": IMAGE_MODEL, "prompt": prompt, "n": 1, "quality": "medium",
              "complexity": "low", "size": "auto", "output_format": "png"}
    if images:
        parts = [(name, str(value)) for name, value in fields.items()]
        for index, item in enumerate(images, 1):
            extension = "jpg" if item.mime == "image/jpeg" else "png"
            parts.append(("image[]", (f"reference-{index}.{extension}", item.data, item.mime)))
        body, media = encode_multipart_formdata(parts)
        endpoint = "/images/edits"
    else:
        body, media = json_bytes(fields), "application/json"
        endpoint = "/images/generations"
    return Request(BASES["openai_responses"] + endpoint, data=body, method="POST",
                   headers={"Authorization": f"Bearer {key}", "Content-Type": media})


def generate_image(prompt, images, key, cancel, store):
    request = image_request(prompt, images, key)
    try:
        with upstream_opener().stream(request, cancel, timeout=210) as response:
            body = bytearray()
            while data := response.read1(65536):
                cancel.check()
                body.extend(data)
                if len(body) > 45_000_000:
                    raise BridgeError(502, "生图响应超出处理上限。")
        cancel.check()
        encoded = json.loads(body)["data"][0]["b64_json"]
    except HTTPError as error:
        raise BridgeError(error.code, f"OpenAI 生图接口返回 HTTP {error.code}。") from None
    except (URLError, OSError, ValueError, KeyError, IndexError, TypeError):
        cancel.check()
        raise BridgeError(502, "OpenAI 生图请求未能完成。") from None
    return store.save(encoded)
