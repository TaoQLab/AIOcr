"""Validation for shared appearance and shortcut preferences."""

import math
import re
import secrets


APPEARANCE = {"font": 13, "background": "#F8FAFF"}
BACKGROUNDS = {"#F8FAFF", "#FFFFFF", "#F3F5F8", "#FAF7F0", "#F1F7F3", "#F6F4FB"}
SHORTCUTS = (
    ("translate", "翻译", "请翻译选中的内容。", "text"),
    ("explain", "解释", "请解释选中的内容。", "text"),
    ("summarize", "总结", "请总结选中的内容。", "text"),
    ("polish", "润色", "请润色选中的文字，保留原意。", "text"),
    ("ocr", "提取文字/公式", "请提取图片里的文字和公式。数学公式使用 LaTeX。", "image"),
    ("chart", "解析图表", "请解析图片中的图表，说明关键数据和结论。", "image"),
)


def appearance(value):
    values = value if isinstance(value, dict) else {}
    font = values.get("font", 13)
    background = values.get("background")
    return {
        "font": max(11, min(16, round(font * 2) / 2)) if type(font) in {int, float} and math.isfinite(font) else 13,
        "background": background if isinstance(background, str) and background in BACKGROUNDS else APPEARANCE["background"],
    }


def shortcuts(values):
    if not isinstance(values, list):
        return [{"id": identifier, "name": name, "prompt": prompt, "scene": scene, "offline": True}
                for identifier, name, prompt, scene in SHORTCUTS]
    result, ids = [], set()
    for row in values[:60]:
        if not isinstance(row, dict):
            continue
        name, prompt, scene, identifier = (row.get(key) for key in ("name", "prompt", "scene", "id"))
        if not isinstance(name, str) or not name.strip() or not isinstance(prompt, str) or not prompt.strip():
            continue
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", identifier) or identifier in ids:
            identifier = secrets.token_hex(10)
        if scene not in ("text", "image", "both"):
            scene = "both"
        ids.add(identifier)
        result.append({"id": identifier, "name": name.strip()[:42], "prompt": prompt.strip()[:10000],
                       "scene": scene, "offline": row.get("offline") is True})
    return result
