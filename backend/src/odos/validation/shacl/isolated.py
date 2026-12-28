"""Run a function in a process of its own with a hard time limit.

A SPARQL query of a generated shape can run forever, also on a few dozen triples, and neither rdflib nor a thread can be
stopped from outside. Only a process can.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from typing import Any

_SCRIPT = "import importlib, json, sys; p = json.load(sys.stdin); " \
          "r = getattr(importlib.import_module(p['module']), p['function'])(p['payload']); print('\\n' + json.dumps(r))"


def run_isolated(function: Callable[[Any], Any], payload: Any, time_limit_s: float) -> Any:
    """`function(payload)` of a module-level function; payload and result are JSON values. Raises `TimeoutError` when the
    time is over and `RuntimeError` with the last line of the error output when the function failed."""
    request = json.dumps({"module": function.__module__, "function": function.__name__, "payload": payload})
    try:
        process = subprocess.run([sys.executable, "-c", _SCRIPT], input=request, text=True, capture_output=True,
                                 timeout=time_limit_s, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"stopped after {time_limit_s:.0f} s") from exc
    if process.returncode != 0:
        raise RuntimeError(((process.stderr or "").strip() or f"process ended with code {process.returncode}").splitlines()[-1])
    return json.loads(process.stdout.strip().splitlines()[-1])
