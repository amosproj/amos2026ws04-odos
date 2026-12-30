"""The requests of one validation run to the language model.

The rules of a run ask at the same time. What concerns all of them is decided here, between the generator and the Bedrock client:

* **The prompt cache is written once.** All rules share a long system prompt with the catalogue of the twin. Requests that start together would each
  pay for writing it. So the first one with a prompt goes alone, and the others wait for its answer and read what it wrote.
* **No request without a chance.** If the tokens of the day are used up or the key is refused, every further request would meet the same error.
* **Too many requests at once** are a matter of seconds. Nothing is paid for a refused request, while a rule that is given up has to be paid again.
* **An interruption costs nothing** (`AnswerMemory`). A rule that was interrupted, by a used-up quota or because the run was stopped, asks the same questions in the
  next run, up to the point it had reached. A rule that was finished without a usable shape is really tried again.
* **A stopped run asks nothing more** (`cancellation`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from odos.llm.bedrock import BedrockAuthError, BedrockConfigError, BedrockError, BedrockQuotaError, BedrockThrottledError
from odos.validation.shacl.cancellation import check_stopped

logger = logging.getLogger(__name__)

_SHARED_PROMPT_CHARS = 4000
"""A shorter prompt is hardly cached (Bedrock's minimum is 1,024 tokens), so nobody waits for it."""
_WAITS_S = (5.0, 15.0, 45.0)
_POLL_S = 0.1
_HOPELESS = (BedrockQuotaError, BedrockAuthError, BedrockConfigError)


@dataclass
class _Rule:
    """The questions asked for one rule: every rule is checked in a context of its own (`pipeline`)."""

    run: ModelRequests
    keys: list[str] = field(default_factory=list)
    interrupted: bool = False


_rule: ContextVar[_Rule | None] = ContextVar("shacl_rule_requests", default=None)


@dataclass(frozen=True)
class _Answer:
    text: str
    run: int
    at: float


class AnswerMemory:
    """Answers of the model by the complete request, in the memory of the server only: they may quote values of the twin. They are kept until a run with
    these questions was completed (`settle`).

    All runs share it, and their requests can overlap: the answer to a request of a cancelled run may arrive while the next run is at work, or after it. So
    every run has a number, and an answer counts only if no later run has got its own answer or has settled the question."""

    def __init__(self, *, max_answers: int = 1000, max_age_s: float = 24 * 3600) -> None:
        self._answers: OrderedDict[str, _Answer] = OrderedDict()
        self._settled: OrderedDict[str, int] = OrderedDict()  # the last run that settled a question
        self._max_answers, self._max_age_s = max_answers, max_age_s
        self._runs = 0
        self._lock = threading.Lock()

    def new_run(self) -> int:
        with self._lock:
            self._runs += 1
            return self._runs

    def settle(self, keys: set[str], run: int) -> None:
        """What came out for these questions is stored, or shall be tried again."""
        with self._lock:
            for key in keys:
                self._answers.pop(key, None)
                self._settled[key] = max(run, self._settled.pop(key, 0))
            while len(self._settled) > 10 * self._max_answers:
                self._settled.popitem(last=False)

    def get(self, key: str) -> str | None:
        with self._lock:
            known = self._answers.get(key)
            return known.text if known and time.monotonic() - known.at < self._max_age_s else None

    def put(self, key: str, text: str, run: int) -> None:
        with self._lock:
            known = self._answers.get(key)
            if self._settled.get(key, 0) > run or (known is not None and known.run > run):
                return
            self._answers[key] = _Answer(text, run, time.monotonic())
            self._answers.move_to_end(key)
            while len(self._answers) > self._max_answers:
                self._answers.popitem(last=False)


class ModelRequests:
    """A `ConverseClient` for one run (see the module text). `reuse=False`: every question is asked anew, for a user who wants other shapes."""

    def __init__(self, client: Any, answers: AnswerMemory | None = None, *, reuse: bool = True) -> None:
        self.config = getattr(client, "config", None)  # the generator reads the name of the model
        self._client = client
        self._answers = answers if answers is not None else AnswerMemory()
        self._reuse = reuse
        self._run = self._answers.new_run()
        self._rules: list[_Rule] = []
        self._written: dict[str, threading.Event] = {}
        self._hopeless: BedrockError | None = None
        self._lock = threading.Lock()

    def converse(self, system: str, user: str, **options: Any) -> Any:
        check_stopped()
        key = hashlib.sha256(json.dumps([getattr(self.config, "model_id", ""), system, user, options], sort_keys=True).encode("utf-8")).hexdigest()
        rule = self._current_rule()
        rule.keys.append(key)
        known = self._answers.get(key) if self._reuse else None
        if known is not None:
            return SimpleNamespace(text=known, input_tokens=0, output_tokens=0)
        shared = system[:options.get("cache_until") or 0]
        try:
            with self._first_alone(shared) if len(shared) >= _SHARED_PROMPT_CHARS else _nothing():
                response = self._sent(system, user, options)
        except BaseException:
            rule.interrupted = True
            raise
        self._answers.put(key, str(getattr(response, "text", "")), self._run)
        return response

    def completed(self) -> None:
        """The run has its report. Only a rule that got no answer any more goes on in the next run where it was. A run that was stopped is never completed."""
        with self._lock:
            open_ = {key for rule in self._rules if rule.interrupted for key in rule.keys}
            done = {key for rule in self._rules for key in rule.keys} - open_
        self._answers.settle(done, self._run)

    def _current_rule(self) -> _Rule:
        rule = _rule.get()
        if rule is None or rule.run is not self:
            rule = _Rule(self)
            _rule.set(rule)
            with self._lock:
                self._rules.append(rule)
        return rule

    def _sent(self, system: str, user: str, options: dict[str, Any]) -> Any:
        for wait in (*_WAITS_S, None):
            check_stopped()
            if self._hopeless is not None:
                raise self._hopeless
            try:
                return self._client.converse(system, user, **options)
            except _HOPELESS as exc:
                self._hopeless = exc
                logger.warning("no further model requests in this validation run: %s", exc.diagnostics() or type(exc).__name__)
                raise
            except BedrockThrottledError:
                if wait is None:
                    raise
                logger.info("the model is asked again in %.0f s: too many requests", wait)
                end = time.monotonic() + wait
                while time.monotonic() < end:
                    check_stopped()
                    time.sleep(_POLL_S)
        raise AssertionError("unreachable")

    @contextmanager
    def _first_alone(self, prompt: str) -> Iterator[None]:
        with self._lock:
            written, first = self._written.get(prompt), prompt not in self._written
            if written is None:
                written = self._written[prompt] = threading.Event()
        while not first and not written.wait(_POLL_S):
            check_stopped()
        try:
            yield
        finally:
            written.set()  # also after an error: the others then find out for themselves


@contextmanager
def _nothing() -> Iterator[None]:
    yield
