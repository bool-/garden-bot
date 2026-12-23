"""Write files that hold secrets (login cookie, API token) readable by the owner only."""

import json
import os
import threading

_lock = threading.Lock()  # the UI thread and the bot loop share one temp name


def write_private_json(path: str, data, indent: int = 2):
    """Atomically replace `path` with `data` as JSON, mode 0600.

    os.replace keeps the temp file's mode, so the temp file itself has to be
    private. On Windows the mode bits are mostly ignored.
    """
    path = os.path.realpath(path)  # replace a symlink's target, not the link
    tmp = path + ".tmp"
    with _lock:
        # The mode passed to os.open only applies to a new file: drop leftovers.
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=indent)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
