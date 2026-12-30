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

    memory: AnswerMemory
    keys: list[str] = field(default_factory=list)
    interrupted: bool = False


_rule: ContextVar[_Rule | None] = ContextVar("shacl_rule_requests", default=None)


class AnswerMemory:
    """Answers of the model by the complete request, in the memory of the server only: they may quote values of the twin. They are kept until a run with
    these questions was completed."""

    def __init__(self, *, max_answers: int = 1000, max_age_s: float = 24 * 3600) -> None:
        self._answers: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._max_answers, self._max_age_s = max_answers, max_age_s
        self._rules: list[_Rule] = []
        self._lock = threading.Lock()

    def current_rule(self) -> _Rule:
        rule = _rule.get()
        if rule is None or rule.memory is not self:
            rule = _Rule(self)
            _rule.set(rule)
            with self._lock:
                self._rules.append(rule)
        return rule

    def run_completed(self) -> None:
        """What came out for the rules is stored, or shall be tried again. Only a rule that got no answer any more goes on where it was."""
        with self._lock:
            for rule in self._rules:
                for key in () if rule.interrupted else rule.keys:
                    self._answers.pop(key, None)
            self._rules.clear()

    def get(self, key: str) -> str | None:
        with self._lock:
            stored = self._answers.get(key)
            return stored[1] if stored and time.monotonic() - stored[0] < self._max_age_s else None

    def put(self, key: str, text: str) -> None:
        with self._lock:
            self._answers[key] = (time.monotonic(), text)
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
        self._written: dict[str, threading.Event] = {}
        self._hopeless: BedrockError | None = None
        self._lock = threading.Lock()

    def converse(self, system: str, user: str, **options: Any) -> Any:
        check_stopped()
        key = hashlib.sha256(json.dumps([getattr(self.config, "model_id", ""), system, user, options], sort_keys=True).encode("utf-8")).hexdigest()
        rule = self._answers.current_rule()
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
        self._answers.put(key, str(getattr(response, "text", "")))
        return response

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
