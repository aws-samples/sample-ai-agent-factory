# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Small in-process TTL cache for list calls. Lives for the life of one Lambda sandbox."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable
from typing import Any, TypeVar

from portal_api.aws import deadline

T = TypeVar("T")


class TTLCache:
    def __init__(self, clock: Callable[[], float] = time.monotonic, max_entries: int = 512) -> None:
        self._clock = clock
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._entries: dict[Hashable, tuple[float, Any]] = {}

    def get_or_load(
        self,
        key: Hashable,
        ttl_seconds: float,
        loader: Callable[[], T],
        *,
        refresh: bool = False,
        ttl_for: Callable[[T], float] | None = None,
    ) -> T:
        """Return the cached value for ``key`` or call ``loader``. Failures are never cached.

        With ``refresh`` the cached value is not looked at: the loader runs and
        its value replaces what was cached. If the loader fails, what was
        cached stays.

        ``ttl_for`` gives the lifetime of the value that was loaded, for a
        loader that answers instead of raising when it could not read: such an
        answer can be kept for a shorter time than a good one. It is never
        longer than ``ttl_seconds``, and with ``ttl_seconds`` 0 nothing is kept.
        A value whose lifetime is 0 is not kept, and neither is the value it
        was loaded to replace.
        """
        now = self._clock()
        if ttl_seconds > 0 and not refresh:
            with self._lock:
                hit = self._entries.get(key)
                if hit is not None and hit[0] > now:
                    return hit[1]
        value = loader()
        # Some best-effort loaders translate read failures to partial models. A deadline-
        # interrupted dashboard must never populate a cache shared with subsequent requests.
        deadline.check()
        if ttl_seconds > 0 and ttl_for is not None:
            ttl_seconds = max(0.0, min(ttl_seconds, ttl_for(value)))
            if ttl_seconds <= 0:
                with self._lock:
                    self._entries.pop(key, None)
        if ttl_seconds > 0:
            with self._lock:
                if len(self._entries) >= self._max_entries:
                    self._entries = {k: v for k, v in self._entries.items() if v[0] > now}
                    if len(self._entries) >= self._max_entries:
                        self._entries.clear()
                self._entries[key] = (now + ttl_seconds, value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
