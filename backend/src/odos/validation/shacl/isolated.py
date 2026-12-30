"""Run a function in another process with hard limits.

A SPARQL query of a generated shape can run forever, also on a few dozen triples, and neither rdflib nor a thread can be
stopped from outside. Only a process can. So every query of a generated shape runs here, never in the process of the server.

* **The processes are used again.** Starting one costs more than most of the checks. One that was stopped, that crashed or that has done
  `_JOBS_PER_WORKER` jobs is replaced. `close_idle_workers` ends the others after a run, so an idle server keeps none.
* **The limit is processor time**, not time on the clock: how much work a shape may cause must not depend on what else the machine is doing.
  Time on the clock is only the second line (`Overloaded`). The two are different results: a query that uses up its time does so again,
  while an overloaded machine says nothing about the shape.
* **The same input gives the same result.** Python orders sets differently in every process unless the seed is fixed. Which of several equal objects a
  comparison looked at first, and named in its reason, used to depend on it.
* **A cancelled run** ends its processes at once (`cancellation`).
"""

from __future__ import annotations

import atexit
import importlib
import json
import logging
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from odos.validation.shacl.cancellation import check_stopped

_JOBS_PER_WORKER = 200
_PATIENCE = 4  # how much longer than the processor time a job may take on the clock
_MEMORY_LIMIT = 3 * 2**30  # bytes of address space: a runaway query must not take the server's memory
_POLL_S = 0.1
_CPU_TIMER = hasattr(signal, "setitimer")  # not on Windows, where only the clock counts


class Overloaded(Exception):
    """The job got too little processor time to finish. It may well succeed another time."""


def run_isolated(function: Callable[[Any], Any], payload: Any, time_limit_s: float) -> Any:
    """`function(payload)` of a module-level function; payload and result are JSON values. Raises `TimeoutError` when the function has used
    `time_limit_s` seconds of processor time, `RuntimeError` when it failed ("KeyError: 'x'"), and `Overloaded`."""
    request = json.dumps({"module": function.__module__, "function": function.__name__, "payload": payload, "limit": time_limit_s})
    worker, usable = _take(), False
    try:
        answer = worker.ask(request, time_limit_s)
        usable = True
    finally:
        _give_back(worker, usable)
    if "error" in answer:
        raise RuntimeError(answer["error"])
    return answer["result"]


# ── the processes ────────────────────────────────────────────────────────────────────────────────────────────────────

class _Worker:
    def __init__(self) -> None:
        self.jobs = 0
        self._process = subprocess.Popen([sys.executable, "-c", "from odos.validation.shacl.isolated import _serve; _serve()"],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                         env={**os.environ, "PYTHONHASHSEED": "0"})
        self._answers: queue.Queue[str | None] = queue.Queue()  # None: the process has ended
        threading.Thread(target=self._read, name="shacl-worker-output", daemon=True).start()

    def _read(self) -> None:  # a pipe cannot be read with a time limit on every platform, a queue can
        assert self._process.stdout is not None
        with self._process.stdout as lines:
            for line in lines:
                self._answers.put(line)
        self._answers.put(None)

    def ask(self, request: str, limit_s: float) -> dict[str, Any]:
        assert self._process.stdin is not None
        self.jobs += 1
        try:
            self._process.stdin.write(request + "\n")
            self._process.stdin.flush()
        except OSError:
            pass  # it has ended, which the queue says as well
        end = time.monotonic() + (limit_s * _PATIENCE + 5 if _CPU_TIMER else limit_s)
        while True:
            check_stopped()
            try:
                line = self._answers.get(timeout=_POLL_S)
                break
            except queue.Empty:
                if time.monotonic() > end:
                    if not _CPU_TIMER:
                        raise TimeoutError(f"stopped after {limit_s:.0f} s") from None
                    raise Overloaded("The server was too busy to finish the check.") from None
        if line is not None:
            return json.loads(line)
        code = self._process.wait()
        if _CPU_TIMER and code == -signal.SIGPROF:
            raise TimeoutError(f"stopped after {limit_s:.0f} s")
        raise RuntimeError(f"process ended with code {code}")

    def close(self) -> None:
        self._process.kill()
        self._process.wait()
        try:
            if self._process.stdin is not None:
                self._process.stdin.close()
        except OSError:  # an unfinished request was still in its buffer
            pass


_slots = threading.BoundedSemaphore(max(1, min(8, os.cpu_count() or 1)))
_idle: list[_Worker] = []
_lock = threading.Lock()


def _take() -> _Worker:
    while not _slots.acquire(timeout=_POLL_S):
        check_stopped()
    try:
        with _lock:
            if _idle:
                return _idle.pop()
        return _Worker()
    except BaseException:
        _slots.release()
        raise


def _give_back(worker: _Worker, usable: bool) -> None:
    try:
        if usable and worker.jobs < _JOBS_PER_WORKER:
            with _lock:
                _idle.append(worker)
        else:
            worker.close()
    finally:
        _slots.release()


def close_idle_workers() -> None:
    with _lock:
        workers, _idle[:] = list(_idle), []
    for worker in workers:
        worker.close()


atexit.register(close_idle_workers)


# ── inside of a process ──────────────────────────────────────────────────────────────────────────────────────────────

def _serve() -> None:
    """Answers one request per line until the input ends, which it also does when the server is gone."""
    from odos.validation.shacl.sparql_semantics import reuse_parsed_queries

    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)  # what a library prints must not get between the answers
    logging.disable(logging.CRITICAL)  # rdflib logs every malformed literal
    _limit_memory()
    reuse_parsed_queries()
    for line in sys.stdin:
        request = json.loads(line)
        try:
            function = getattr(importlib.import_module(request["module"]), request["function"])
            _limit_processor_time(request["limit"])
            try:
                answer = json.dumps({"result": function(request["payload"])})
            finally:
                _limit_processor_time(0)
        except Exception as exc:
            answer = json.dumps({"error": f"{type(exc).__name__}: {exc}"})
        answers.write(answer + "\n")
        answers.flush()


def _limit_processor_time(seconds: float) -> None:
    """The process ends when the time is used up: no Python code has to run for that. 0: no limit."""
    if _CPU_TIMER:
        signal.setitimer(signal.ITIMER_PROF, seconds)


def _limit_memory() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (_MEMORY_LIMIT, _MEMORY_LIMIT))
    except (ImportError, ValueError, OSError):  # Windows has no such limit, macOS does not accept it
        pass
