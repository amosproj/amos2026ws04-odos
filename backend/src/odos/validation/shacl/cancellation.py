"""Stopping a validation run from outside, wherever it is.

The rules of a run are checked in several threads. Each of them asks here before a request to the model and while it waits for another process, so
that a cancelled run spends nothing more. A request that was already sent cannot be taken back; nobody waits for its answer.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar


class RunStopped(BaseException):
    """The run was cancelled. No `Exception`: whoever handles the failure of one request or one shape must not take it for one."""


_stopped: ContextVar[Callable[[], bool] | None] = ContextVar("shacl_run_stopped", default=None)


@contextmanager
def stop_when(stopped: Callable[[], bool]) -> Iterator[None]:
    """`stopped` is asked in this block. A thread started in it needs a copy of the context."""
    token = _stopped.set(stopped)
    try:
        yield
    finally:
        _stopped.reset(token)


def check_stopped() -> None:
    """Raises `RunStopped` if the run this belongs to was cancelled."""
    stopped = _stopped.get()
    if stopped is not None and stopped():
        raise RunStopped
