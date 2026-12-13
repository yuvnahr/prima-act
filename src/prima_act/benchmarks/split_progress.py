"""Best-effort aggregate updates outside benchmark artifacts and timed loops."""

import os
from pathlib import Path
import re
from time import monotonic_ns
from uuid import uuid4

from ..wire import encode


CHANNEL = "PRIMA_SPLIT_PROGRESS"


def replace(path, value):
    temporary = path.with_name(f".{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(encode(value))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def publish(stage, *, completed=None, total=None, unit=None, imported=0, offers=None, weights=None):
    channel = os.environ.get(CHANNEL)
    if not channel:
        return
    try:
        path = Path(channel)
        if (not re.fullmatch(r"[0-9a-f]{32}\.json", path.name) or not path.parent.name.endswith((".display-A", ".display-B"))
                or path.parent.is_symlink() or path.parent.is_junction()):
            return
        replace(path, dict(schema=1, attempt=path.stem, stage=stage, completed=completed, total=total,
                           unit=unit, imported=imported, offers=offers, weights=weights, updated_ns=monotonic_ns()))
    except (OSError, ValueError):
        pass
