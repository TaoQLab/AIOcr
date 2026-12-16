"""DPAPI-backed model configuration with stable profile IDs."""

from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
from threading import RLock
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from profile_copy import PROFILE_FILE, read_profiles, save_profiles


BASES = {
    "openai_responses": "https://api.openai.com/v1",
    "openai_chat": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "deepseek": "https://api.deepseek.com",
}
STRENGTHS = ("none", "low", "medium", "high")
PROFILE_ID = re.compile(r"[0-9a-f]{32}\Z")
STATE_VERSION = 2
DEFAULT_HISTORY_ROUNDS = 30
MIN_HISTORY_ROUNDS = 4
MAX_HISTORY_ROUNDS = 100


class ProfileError(Exception):
    pass


def base_url(value):
    if not isinstance(value, str) or len(value) > 600:
        raise ProfileError("接口地址无效。")
    value = value.strip().rstrip("/")
    if re.search(r"[\s<>\\]", value):
        raise ProfileError("接口地址含有无效字符。")
    try:
        url = urlsplit(value)
        local = url.hostname in {"127.0.0.1", "localhost"} and bool(url.port)
        if not url.hostname or url.username is not None or url.query or url.fragment or (
            url.scheme != "https" and not (url.scheme == "http" and local)
        ):
            raise ValueError
        _ = url.port
    except ValueError:
        raise ProfileError("接口地址须为 HTTPS，或带端口的本机 HTTP 地址。") from None
    for suffix in ("/chat/completions", "/responses"):
        if value.endswith(suffix):
            return value[:-len(suffix)]
    return value


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    model: str
    protocol: str
    base_url: str
    key: str = field(repr=False)
    vision: bool = True
    search: bool = False
    minimum: str = "low"
    strength: str = "low"
    instructions: str = ""
    use_history: bool = True
    history_num: int = DEFAULT_HISTORY_ROUNDS * 2
    chat_effort: bool = False

    def public(self):
        return {
            "id": self.id, "name": self.name, "model": self.model, "protocol": self.protocol,
            "base_url": self.base_url, "vision": self.vision, "search": self.search,
            "minimum": self.minimum, "strength": self.strength, "instructions": self.instructions,
            "has_key": bool(self.key.strip()), "chat_effort": self.chat_effort,
            "history_rounds": self.history_num // 2,
        }

    def stored(self):
        row = self.public()
        row.pop("has_key")
        row.update(key=self.key, use_history=self.use_history,
                   history_num=str(self.history_num), api_url=self.base_url)
        return row

    def scope(self):
        url = urlsplit(self.base_url)
        return self.protocol, url.scheme, url.hostname, url.port or (443 if url.scheme == "https" else 80)

    def endpoint(self, suffix):
        return self.base_url + suffix


def protocol_for(model):
    if model.startswith("gemini"):
        return "gemini"
    if model.startswith("deepseek"):
        return "deepseek"
    return "openai_responses"


def legacy_id(model, index):
    return uuid5(NAMESPACE_URL, f"quicker-askai:{model}:{index}").hex


def saved_history_rounds(row):
    rounds = row.get("history_rounds")
    if type(rounds) is int and MIN_HISTORY_ROUNDS <= rounds <= MAX_HISTORY_ROUNDS:
        return rounds
    try:
        legacy_messages = int(row.get("history_num", 0))
    except (ValueError, TypeError, OverflowError):
        return DEFAULT_HISTORY_ROUNDS
    if legacy_messages < 20:
        return DEFAULT_HISTORY_ROUNDS
    return min(MAX_HISTORY_ROUNDS, legacy_messages // 2)


def parse_row(row, index):
    model = row["model"]
    protocol = row.get("protocol", protocol_for(model))
    minimum = row.get("minimum", "none" if model in {"gpt-6-luna", "deepseek-flash"} else "low")
    address = row.get("base_url", BASES[protocol])
    return Model(
        row.get("id", legacy_id(model, index)), row.get("name") or model, model, protocol,
        address, row.get("key") or "", row.get("vision", True) is True,
        row.get("search", True) is True, minimum,
        row.get("strength", minimum), row.get("instructions") or "",
        row.get("use_history", True) is True, saved_history_rounds(row) * 2, row.get("chat_effort") is True,
    )


def load_models(state):
    rows = json.loads(state["$var:AI_config"])
    return [parse_row(row, index) for index, row in enumerate(rows)]


def key_set(state):
    keys = {item.key for item in load_models(state) if item.key.strip()}
    keys.update(row["key"] for row in state.get("$askai_saved_keys", ()) if row.get("key", "").strip())
    return keys


def find_effective_key(model, models, state=None):
    if model.key.strip():
        return model.key.strip()
    scope = model.scope()
    saved = next((item.key.strip() for item in models if item.key.strip() and item.scope() == scope), "")
    return saved or next((row["key"].strip() for row in (state or {}).get("$askai_saved_keys", ())
                          if tuple(row.get("scope", ())) == scope and row.get("key", "").strip()), "")


def text_field(value, limit, label, *, empty=False):
    if (not isinstance(value, str) or len(value) > limit or (not empty and not value.strip())
            or "\x00" in value):
        raise ProfileError(f"{label}无效。")
    return value


def checked_model(data, old=None):
    if not isinstance(data, dict):
        raise ProfileError("无法读取模型配置。")
    protocol = data.get("protocol")
    if protocol not in BASES:
        raise ProfileError("请选择有效的接口协议。")
    address = base_url(data.get("base_url") or BASES[protocol])
    name = text_field(data.get("name"), 90, "显示名称").strip()
    identifier = text_field(data.get("model"), 160, "模型 ID").strip()
    if protocol == "gemini":
        identifier = identifier.removeprefix("models/")
    if not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,160}", identifier) or ".." in identifier:
        raise ProfileError("模型 ID 含有无法识别的字符。")
    minimum = data.get("minimum", "low")
    if minimum not in {"none", "low"}:
        raise ProfileError("思考强度下限无效。")
    # Official models whose minimum is known retain a valid lower bound.
    if (protocol == "openai_responses" and identifier in {"gpt-6.2-sol", "gpt-6.2-astra"}) or (
        protocol == "gemini" and identifier.startswith("gemini-4")
    ):
        minimum = "low"
    key = text_field(data.get("key", ""), 3000, "API Key", empty=True).strip()
    if key and not re.fullmatch(r"[!-~]+", key):
        raise ProfileError("API Key 包含无效字符。")
    strength = old.strength if old else minimum
    if strength not in STRENGTHS or STRENGTHS.index(strength) < STRENGTHS.index(minimum):
        strength = minimum
    explicit_rounds = "history_rounds" in data
    rounds = data.get("history_rounds", old.history_num // 2 if old else DEFAULT_HISTORY_ROUNDS)
    if type(rounds) is not int or not MIN_HISTORY_ROUNDS <= rounds <= MAX_HISTORY_ROUNDS:
        raise ProfileError("上下文轮数应为 4 至 100 的整数。")
    item = Model(
        old.id if old else secrets.token_hex(16), name, identifier, protocol, address, key,
        data.get("vision") is True, data.get("search") is True, minimum, strength,
        text_field(data.get("instructions", ""), 40_000, "模型附加指令", empty=True),
        explicit_rounds or old is None or old.use_history, rounds * 2, data.get("chat_effort") is True,
    )
    if not key and old and old.scope() == item.scope():
        row = item.stored()
        row["key"] = old.key
        item = parse_row(row, 0)
    return item


class ProfileStore:
    def __init__(self, path=PROFILE_FILE):
        self.path = Path(path)
        self.lock = RLock()

    def snapshot(self):
        state = read_profiles(self.path)
        return state, load_models(state)

    def public(self):
        with self.lock:
            state, models = self.snapshot()
            return {
                "revision": state.get("$askai_profile_revision", ""),
                "models": [{**m.public(), "has_key": bool(find_effective_key(m, models, state))} for m in models],
                "default": models[0].id if models else "",
                "instructions": state.get("$var:AI_system_prompt", "") or "",
                "instructions_enabled": state.get("$var:AI_system_prompt_enabled", True) is True,
            }

    def commit(self, state, models):
        state["$var:AI_config"] = json.dumps([item.stored() for item in models], ensure_ascii=False)
        state["$askai_profile_version"] = STATE_VERSION
        state["$askai_profile_revision"] = secrets.token_hex(12)
        save_profiles(state, self.path)

    def edit(self, payload):
        with self.lock:
            state, models = self.snapshot()
            action = payload.get("action")
            if action != "strength" and payload.get("revision") != state.get("$askai_profile_revision", ""):
                raise ProfileError("另一窗口修改了设置，请重新打开设置后再保存。")
            identifier = payload.get("id")
            index = next((i for i, model in enumerate(models) if model.id == identifier), None)
            if action == "instructions":
                state["$var:AI_system_prompt"] = text_field(payload.get("text", ""), 80_000, "个性化指令", empty=True)
                state["$var:AI_system_prompt_enabled"] = payload.get("enabled") is True
            elif action == "add":
                models.append(checked_model(payload.get("model")))
            elif index is None:
                raise ProfileError("该模型已被删除，请刷新设置。")
            elif action == "edit":
                old = models[index]
                models[index] = checked_model(payload.get("model"), old)
                if old.scope() != models[index].scope():
                    self.remember_key(state, old)
            elif action == "delete":
                self.remember_key(state, models.pop(index))
            elif action == "move":
                movement = payload.get("direction")
                if type(movement) is not int or movement not in {-1, 1}:
                    raise ProfileError("排序方向无效。")
                target = index + movement
                if 0 <= target < len(models):
                    models[index], models[target] = models[target], models[index]
            elif action == "strength":
                strength = payload.get("strength")
                if strength not in STRENGTHS or (strength == "none" and models[index].minimum == "low"):
                    raise ProfileError("该模型不支持此思考强度。")
                models[index] = replace(models[index], strength=strength)
            else:
                raise ProfileError("无法识别设置操作。")
            self.commit(state, models)
            return self.public()

    @staticmethod
    def remember_key(state, model):
        if model.key.strip():
            saved = state.setdefault("$askai_saved_keys", [])
            record = {"scope": list(model.scope()), "key": model.key}
            if record not in saved:
                saved.insert(0, record)

    def migrate(self):
        """Publish a verified encrypted migration, with a byte-exact backup."""
        with self.lock:
            raw = self.path.read_bytes()
            before, models = self.snapshot()
            if before.get("$askai_profile_version") == STATE_VERSION:
                return self.path, len(key_set(before))
            preserved = key_set(before)
            original_prompt = before.get("$var:AI_system_prompt", "")
            backups = self.path.parent / "profile-backups"
            backups.mkdir(exist_ok=True)
            backup = backups / f"before-model-settings-{sha256(raw).hexdigest()[:12]}.dpapi"
            if not backup.exists():
                with backup.open("xb") as stream:
                    stream.write(raw)
            if backup.read_bytes() != raw or key_set(read_profiles(backup)) != preserved:
                raise ProfileError("旧配置备份验证失败。")
            staged = self.path.with_name("." + self.path.name + "." + secrets.token_hex(8))
            after = dict(before)
            after["$var:AI_config"] = json.dumps([item.stored() for item in models], ensure_ascii=False)
            after["$askai_profile_version"] = STATE_VERSION
            after["$askai_profile_revision"] = secrets.token_hex(12)
            try:
                save_profiles(after, staged)
                check = read_profiles(staged)
                if key_set(check) != preserved or check.get("$var:AI_system_prompt", "") != original_prompt:
                    raise ProfileError("原 API Key 或系统提示词校验失败。")
                if self.path.read_bytes() != raw:
                    raise ProfileError("配置刚被修改，迁移已停止，请重试。")
                staged.replace(self.path)
                final = read_profiles(self.path)
                if key_set(final) != preserved or final.get("$var:AI_system_prompt", "") != original_prompt:
                    staged.write_bytes(raw)
                    staged.replace(self.path)
                    raise ProfileError("安装校验失败，原配置已恢复。")
            finally:
                staged.unlink(missing_ok=True)
            return backup, len(preserved)


profiles = ProfileStore()
