"""A limit on how many documents are processed at the same time, shared by every API process on this host.

Inside one process the document executor already runs at most `limit` jobs. These slots make the limit hold across
processes as well (several uvicorn workers or API instances with the same ODOS_STORAGE_DIR): a job holds one of `limit`
lock files (`flock`, released by the operating system when the process dies) while Docling runs. No extra service is
needed. Without `fcntl` (Windows) only the in-process limit applies.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - not on Linux/macOS
    fcntl = None  # type: ignore[assignment]


class ProcessingSlots:
    def __init__(self, directory: Path, limit: int, poll_seconds: float = 0.5):
        self.directory, self.limit, self.poll_seconds = Path(directory), max(1, limit), poll_seconds

    def _try(self, slot: int):
        handle = (self.directory / f"slot-{slot}.lock").open("a+b")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return None
        return handle

    @contextmanager
    def acquire(self, give_up: Callable[[], bool] = lambda: False) -> Iterator[int | None]:
        """Wait for a free slot and hold it; yields its number, or None when `give_up()` became true first (the job was
        cancelled or deleted while it waited) or slots are not supported here."""
        if fcntl is None:
            yield None
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        while True:
            for slot in range(self.limit):
                handle = self._try(slot)
                if handle is not None:
                    try:
                        yield slot
                    finally:
                        fcntl.flock(handle, fcntl.LOCK_UN)
                        handle.close()
                    return
            if give_up():
                yield None
                return
            time.sleep(self.poll_seconds)
