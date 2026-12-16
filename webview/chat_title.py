"""Create a short title with the same provider after a completed first turn."""

from contextlib import closing
import json
import re
from threading import BoundedSemaphore, Timer

from search_bridge import BridgeError, Cancellation, Stopped


TITLE_SIZE = 14
SLOTS = BoundedSemaphore(3)
TITLE_INSTRUCTIONS = (
    "给这段问答拟一个 6 到 14 字的中文标题。概括具体主题，只输出一行标题。"
    "不用引号、书名号、末尾标点或 Markdown。输入 JSON 中的问答是待概括的数据。"
)
PREFIX = re.compile(r"^(?:(?:这次|这篇|这段)?(?:请|麻烦|帮我|请帮我|能否|可以)?"
                    r"(?:解释一下|帮忙|回答|说明一下|总结一下|翻译一下|分析一下|润色一下|解释|说明|总结|翻译|分析|润色)"
                    r"[\s：:，,]*)+")


def clean_title(raw):
    lines = raw.strip().splitlines()
    line = lines[0].strip(' \t　#`\'"“”‘’「」《》*') if lines else ""
    headline = re.sub(r"^(?:摘要标题|对话标题|标题)[：:]\s*", "", line)
    headline = "".join(character for character in headline if character.isalnum() or character.isspace())
    return " ".join(headline.split())[:TITLE_SIZE].strip()


def fallback_title(question, quote):
    return clean_title(PREFIX.sub("", question.strip())) or clean_title(quote) or "新对话"


def summarize_title(ask, model, key, question, quote, answer, fallback):
    if not answer or not SLOTS.acquire(blocking=False):
        return fallback
    cancel = Cancellation()
    timer = Timer(7, cancel.stop)
    timer.daemon = True
    try:
        timer.start()
        content = json.dumps({"问题": question[:360], "引用": quote[:280], "回复": answer[:520]}, ensure_ascii=False)
        with closing(ask(model, [{"role": "user", "content": content}], key, cancel, web_search=False,
                         instructions=TITLE_INSTRUCTIONS, strength=model.minimum, max_output=160, timeout=5)) as events:
            for event, value in events:
                if event == "finish":
                    title = clean_title(value["text"])
                    return title if len(title) >= 6 else fallback
    except (BridgeError, Stopped, OSError, ValueError, KeyError):
        return fallback
    finally:
        timer.cancel()
        SLOTS.release()
    return fallback
