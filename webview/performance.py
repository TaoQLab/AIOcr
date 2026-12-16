"""Bounded local timing records. Callers supply timing and non-content labels only."""

import json
from threading import Lock
import time

from launch_context import APP_DIR


LOG = APP_DIR / "performance.jsonl"
LOCK = Lock()


def record(stage, started_ns, *, sequence=None, mode=None, outcome=None):
    row = {
        "time": int(time.time() * 1000),
        "stage": stage,
        "ms": round(max(0, time.perf_counter_ns() - started_ns) / 1_000_000, 2),
    }
    if sequence is not None:
        row["sequence"] = sequence
    if mode is not None:
        row["mode"] = mode
    if outcome is not None:
        row["outcome"] = outcome
    try:
        with LOCK:
            if LOG.exists() and LOG.stat().st_size >= 256 * 1024:
                LOG.replace(LOG.with_suffix(".1.jsonl"))
            with LOG.open("a", encoding="utf-8") as log:
                log.write(json.dumps(row, separators=(",", ":")) + "\n")
    except OSError:
        pass
