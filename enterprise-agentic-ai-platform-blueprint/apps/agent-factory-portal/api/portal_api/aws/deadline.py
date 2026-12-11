# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A request-local deadline shared by dashboard reads and their bounded worker pool."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

DASHBOARD_SECONDS = 23.0
# Dashboard sockets have a one-second connect and two-second read timeout.
SEND_RESERVE = 3.25


class ReadDeadlineExceeded(Exception):
    """The next read would exceed the remaining interactive request budget."""


@dataclass
class _Budget:
    expires: float
    interrupted: bool = False


_active: ContextVar[_Budget | None] = ContextVar("dashboard_read_budget", default=None)


def active() -> bool:
    return _active.get() is not None


@contextmanager
def dashboard_budget(seconds: float) -> Iterator[None]:
    token = _active.set(_Budget(time.monotonic() + min(seconds, DASHBOARD_SECONDS)))
    try:
        yield
    finally:
        _active.reset(token)


def check(reserve: float = 0.0) -> None:
    budget = _active.get()
    if budget and (budget.interrupted or budget.expires - time.monotonic() <= reserve):
        budget.interrupted = True
        raise ReadDeadlineExceeded


def before_send(**_: Any) -> None:
    check(SEND_RESERVE)
