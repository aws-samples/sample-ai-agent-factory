# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The caller key: the value a client sends in ``x-portal-caller``. Pure functions, standard library only.

The firewall in front of the API counts requests per person on that header.
It runs before any code of the portal, so it cannot check the header: a
value that anyone could write for a person would let anyone use up that
person's count. So the header carries a value that only the person is ever
given and that nobody else can work out, a keyed hash of the token's subject
under a key made from one generation of the origin secret::

    derive(secret)           = HMAC-SHA256(key = secret, msg = CONTEXT)
    caller_key(derived, sub) = base64url without padding of HMAC-SHA256(key = derived, msg = sub as UTF-8)

It is 43 characters and holds nothing of the subject. Only the gateway
authorizer reads the origin secret, so only it makes a key and only it can
check one (``portal_api/identity/gateway_authorizer.py``). The read API hands
a person the key the authorizer made for that person's own request
(``GET /users/me``, ``portal_api/routes/users.py``).

A caller key is a counting key and never an identity. No function decides
anything on it, and it is never logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from typing import Any

# What the key of one generation is derived for. A new use of the origin secret takes a new label.
CONTEXT = b"agent-factory-portal/caller-key/v1"
# The 32 bytes of a SHA-256 digest as base64url without padding.
LENGTH = 43
_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)


def derive(secret: bytes) -> bytes:
    """The key caller keys are made with, from one generation of the origin secret. Made once for a generation."""
    return hmac.new(secret, CONTEXT, hashlib.sha256).digest()


def caller_key(derived: bytes, subject: str) -> str:
    """The caller key of a subject under one generation's derived key: 43 characters of the base64url alphabet."""
    digest = hmac.new(derived, subject.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def well_formed(value: Any) -> bool:
    """Whether a value has the form of a caller key at all. Says nothing about whose it is, or whether it is one."""
    return isinstance(value, str) and _SHAPE.fullmatch(value) is not None
