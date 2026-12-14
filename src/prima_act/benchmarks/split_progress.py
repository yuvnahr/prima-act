"""Best-effort aggregate updates outside benchmark artifacts and timed loops."""

import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
from threading import Thread
from time import monotonic_ns
from uuid import uuid4

from ..wire import encode
from .quick_process import replace_pending


CHANNEL = "PRIMA_SPLIT_PROGRESS"
PENDING = Queue(maxsize=1)
WRITER = None


def replace(path, value):
    temporary = path.with_name(f".{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(encode(value))
        replace_pending(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_events():
    while True:
        path, value = PENDING.get()
        try:
            if not path.parent.is_symlink() and not path.parent.is_junction():
                replace(path, value)
        except (OSError, ValueError):
            pass


def publish(stage, *, completed=None, total=None, unit=None, imported=0, offers=None, weights=None):
    global WRITER
    channel = os.environ.get(CHANNEL)
    if not channel:
        return
    try:
        path = Path(channel)
        if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name) or not path.parent.name.endswith((".display-A", ".display-B")):
            return
        if WRITER is None:
            WRITER = Thread(target=write_events, daemon=True)
            WRITER.start()
        item = path, dict(schema=1, attempt=path.stem, stage=stage, completed=completed, total=total,
                          unit=unit, imported=imported, offers=offers, weights=weights, updated_ns=monotonic_ns())
        try:
            PENDING.get_nowait()
        except Empty:
            pass
        PENDING.put_nowait(item)
    except (OSError, ValueError, RuntimeError, Full):
        pass
