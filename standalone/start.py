"""Standalone resident. Loaded only by the bundled isolated interpreter."""
import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import secrets
import sys
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parent


def prepare_home():
    from launch_context import APP_DIR, INBOX, INSTANCE_KEY, STANDALONE

    if not STANDALONE or APP_DIR.name not in {"AIWindow", "AIOcr", "TaoQTools-AIWindow-Quicker", "TaoQTools-AIOcr-Quicker"}:
        raise RuntimeError("Unexpected data root")
    for folder in (APP_DIR, INBOX):
        folder.mkdir(exist_ok=True)
        if folder.is_junction() or folder.is_symlink():
            raise ValueError("Unexpected data directory")
    if not INSTANCE_KEY.exists():
        # Windows rename does not replace a concurrent winner's key.
        pending = APP_DIR / (secrets.token_hex(16) + ".tmp")
        try:
            with pending.open("xb") as stream:
                stream.write(secrets.token_bytes(32))
            try:
                pending.rename(INSTANCE_KEY)
            except FileExistsError:
                pass
        finally:
            pending.unlink(missing_ok=True)
    secret = INSTANCE_KEY.read_bytes()
    if len(secret) != 32:
        raise ValueError("Unexpected pipe key length")
    return secret


def initialize_profiles():
    from model_profiles import profiles, parse_row

    if not profiles.path.exists():
        # Editable templates. Never access a Quicker installation, registry
        # credentials, environment API keys, or the developer's profile.
        templates = ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6-luna",
                     "gemini-4-carbon", "gemini-4-neon", "deepseek-flash")
        rows = [parse_row({"model": name, "vision": not name.startswith("deepseek")}, i)
                for i, name in enumerate(templates)]
        profiles.commit({"$var:AI_system_prompt": "", "$var:AI_system_prompt_enabled": True}, rows)
    profiles.snapshot()


def main(started):
    from launch_context import LaunchInbox, MAX_HANDOFF, load_context, open_or_wake, unpack_context

    parser = argparse.ArgumentParser()
    parser.add_argument("--resident", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--handoff", type=Path)
    args = parser.parse_args()
    inbox = LaunchInbox(prepare_home())
    contexts = []
    if args.resume:
        for item in json.loads(sys.stdin.buffer.read(MAX_HANDOFF * 8)):
            contexts.append(unpack_context(json.dumps(item, ensure_ascii=False)))
    if args.handoff or not args.resident:
        context = load_context(args.handoff)
        contexts.append(replace(context, wake_id=context.wake_id or secrets.token_hex(12),
                                started_ns=context.started_ns or started))
    try:
        for index, context in enumerate(contexts or [None]):
            if open_or_wake(inbox, context):
                initialize_profiles()
                from desktop_entry import run_resident
                run_resident(ROOT, inbox, contexts[index:], hidden=context is None)
                break
    finally:
        inbox.close()


if __name__ == "__main__":
    try:
        main(perf_counter_ns())
    except Exception as error:
        if sys.stderr is not None:
            raise
        if "--resident" not in sys.argv:
            import ctypes
            message = ("AI小窗暂时无法启动。请检查用户目录权限，或重新安装程序。"
                       "\n现有模型配置和历史记录会保留。\n错误类型为 " + type(error).__name__)
            title = "AI截图OCR" if (ROOT / "ocr_app.py").is_file() else "AI小窗"
            ctypes.windll.user32.MessageBoxW(0, message.replace("AI小窗", title), title, 0x10)
        sys.exit(1)
