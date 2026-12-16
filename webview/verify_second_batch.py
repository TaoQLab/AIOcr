"""History, archive media and branching tests using the local SSE provider."""

import json
from contextlib import closing
import sqlite3
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from verify_batch_one import events, offline, png


def result(harness, protocol, prompt, *, window=0, **fields):
    _, response = harness.ask(protocol, prompt, window=window, **fields)
    with response:
        frames = list(events(response))
    turn = next(data for kind, data in frames if kind == "turn")
    assert frames[-1][0] == "finish", frames[-1]
    return turn


def post(harness, route, data, window=0):
    with harness.post(route, data, window) as reply:
        return json.load(reply)


def check(harness):
    database = harness.archive.path
    with urlopen(Request(harness.urls[0] + "api/setup", headers={"X-AskAI-UI": "1"}), timeout=5) as setup:
        config = json.load(setup)
    assert config["preferences"]["appearance"]["font"] == 13 and not database.exists()
    assert not harness.manager.get(harness.ids_windows[0]).view()
    assert not database.exists() and harness.archive.worker is None
    call = Request(harness.urls[0] + "api/attachments", data=png(), headers={
        "X-AskAI-UI": "1", "Content-Type": "application/octet-stream", "X-AskAI-Filename": "archive-fixture.png",
    })
    with urlopen(call, timeout=5) as reply:
        attachment = json.load(reply)
    assert not database.exists()
    first = result(harness, "openai_responses", "论文第一问 关键字-收藏", attachments=[attachment["id"]])
    second = result(harness, "openai_responses", "继续前一问 藏在正文中")
    rows = harness.archive.search("藏在正文中")
    assert len(rows) == 1 and rows[0]["title"].startswith("论文第一问")
    original = rows[0]["id"]
    image_ref = first["user"]["attachments"][0]["digest"]
    assert harness.archive.get_media(image_ref).startswith(b"\x89PNG")
    saved = harness.archive.load(original)
    assert len(saved["nodes"]) == 4 and "base64" not in json.dumps(saved)
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"

    revision = result(harness, "openai_responses", "改写的第一问", edit=first["user"]["id"])
    assert revision["user"]["branch"]["count"] == 2
    prior = post(harness, "branch", {"id": first["user"]["id"]})["path"]
    assert len(prior) == 4 and prior[-1]["id"] == second["assistant"]["id"]
    answer = result(harness, "gemini", "", retry=first["user"]["id"])
    assert answer["assistant"]["branch"]["count"] == 2
    assert answer["user"]["id"] == first["user"]["id"]
    gemini_payload = harness.upstream.requests[-1][1]
    assert any("inlineData" in part for part in gemini_payload["contents"][-1]["parts"])
    prior = post(harness, "branch", {"id": first["assistant"]["id"]})["path"]
    assert len(prior) == 4 and prior[1]["branch"]["count"] == 2

    restored = post(harness, "history/load", {"id": original}, 1)["path"]
    assert [item["id"] for item in prior] == [item["id"] for item in restored]
    follow = result(harness, "openai_responses", "另一个小窗继续提问", window=1)
    assert follow["user"]["question"] == "另一个小窗继续提问"
    mirrored = harness.archive.search("另一个小窗继续提问")
    assert len(mirrored) == 1 and mirrored[0]["id"] != original
    post(harness, "history/delete", {"id": mirrored[0]["id"]}, 1)
    assert not harness.archive.search("另一个小窗继续提问")
    assert harness.archive.get_media(image_ref)
    post(harness, "reset", {})
    assert harness.archive.load(original) and harness.archive.get_media(image_ref)
    post(harness, "history/delete", {"id": original})
    assert not harness.archive.search("") and harness.archive.get_media(image_ref) is None

    result(harness, "deepseek", "清空之前的第三条对话")
    try:
        post(harness, "history/clear", {"confirmed": False})
    except HTTPError as error:
        assert error.code == 400
    else:
        raise AssertionError("Clear all needs explicit confirmation.")
    assert harness.archive.search("第三条")
    post(harness, "history/clear", {"confirmed": True})
    assert harness.archive.search("") == []
    config = post(harness, "preferences", {"name": "appearance", "value": {
        "font": 14.5, "opacity": 59, "color": "#181d20", "transparent": True, "blur": True,
    }})
    assert config["appearance"] == {"font": 14.5, "background": "#F8FAFF"}
    assert "capture_window" not in config
    try:
        post(harness, "preferences", {"name": "capture_window", "value": True})
    except HTTPError as error:
        assert error.code == 400
    else:
        raise AssertionError("Wake capture preference must be unavailable.")
    custom = post(harness, "preferences", {"name": "shortcuts", "value": [
        {"name": "自定义命令", "prompt": "用户自己的提示", "scene": "both", "offline": False}
    ]})
    assert custom["shortcuts"][0]["name"] == "自定义命令" and not custom["shortcuts"][0]["offline"]
    try:
        post(harness, "preferences", {"name": "shortcuts", "previous": [], "value": []})
    except HTTPError as error:
        assert error.code == 400
    else:
        raise AssertionError("Stale edits must not clobber another window's shortcuts.")
    print("Verified lazy DB, WAL, title/body search, archive media, edit and regenerate branches, "
          "restored follow-up, archive retention on reset, single/all deletion, and preferences.")


if __name__ == "__main__":
    with offline() as (harness, _):
        check(harness)
