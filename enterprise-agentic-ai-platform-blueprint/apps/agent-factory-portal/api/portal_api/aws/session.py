# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""boto3 client factory.

Platform-account data is read with the function's own role. Cell-account data
is read by assuming the cell's reader role (with its external id when set); the
temporary credentials are cached until shortly before they expire.

Each function assumes a role of its own in a cell: the read API the cell's
reader role, the containment function the containment target role, the
sweeper the sweep target role, which trusts the sweeper's role alone and
holds no resource policy write, and the cost collector the cost reader role
of the cell's account, which trusts the collector's role alone and holds two
billing reads. The two proposal functions assume no role of their own in a
cell: where a cell lets them (``proposalChecks``), they assume the cell's
reader role, which then trusts them beside the read API, and read with it
what a proposed change is checked against. So the role is the limit of what
a function can do in a cell, not the function's code. Each also uses a
session name of its own, so the cell's CloudTrail names both the role and
the function.

A function can narrow what the assumed role may do with a session policy.
The sweeper does, as a second layer: the document repeats what its role
allows, so a role that was given more by mistake is still held to it.
"""

from __future__ import annotations

import datetime as dt
import os
import threading
from collections.abc import Callable
from time import monotonic, sleep
from typing import Any

import boto3
from botocore.config import Config

from portal_api.aws import deadline
from portal_api.config import Cell

BOTO_CONFIG = Config(
    connect_timeout=3,
    read_timeout=10,
    retries={"max_attempts": 3, "mode": "standard"},
    user_agent_extra="agent-factory-portal",
)

# The same, with every request sent once and never again by the SDK. For the cost collector's
# reads with an assumed role: a request to AWS Cost Explorer is billed, so one the SDK sent again
# would be a billed request that the run neither bounds nor counts, and four tries of a request
# that hangs would outlast the time the run keeps back. The next scheduled run is the retry.
ONE_ATTEMPT_CONFIG = BOTO_CONFIG.merge(Config(retries={"total_max_attempts": 1, "mode": "standard"}))

DASHBOARD_CONFIG = ONE_ATTEMPT_CONFIG.merge(Config(connect_timeout=1, read_timeout=2))

_REFRESH_MARGIN = dt.timedelta(minutes=5)
_SESSION_DURATION_SECONDS = 900
# The role session name of each function that assumes a role in a cell. It is in every CloudTrail
# event of the cell account that the function causes, as the last part of the caller's ARN.
SESSION_READER = "portal-reader"  # the read API, with a cell's reader role
SESSION_CONTAINMENT = "portal-containment"  # the containment function, with a cell's containment role
SESSION_SWEEPER = "portal-sweeper"  # the sweeper, with a cell's sweep role and a session policy
# The cost collector, with an account's cost reader role and with the billing tag reader of the payer account.
SESSION_COST = "portal-cost"
# The two proposal functions, with the reader role of a cell that lets them check a proposed change.
SESSION_PROPOSALS = "portal-proposals"


def _registry_pacer(interval_seconds: float) -> Callable[..., None]:
    lock = threading.Lock()
    next_send = 0.0

    def before_send(**_: Any) -> None:
        nonlocal next_send
        with lock:
            delay = max(0.0, next_send - monotonic())
            deadline.check(deadline.SEND_RESERVE + delay)
            if delay:
                sleep(delay)
            next_send = monotonic() + interval_seconds

    return before_send


def _pace_registry_record_reads(client: Any, before_send: Callable[..., None]) -> None:
    """Space SDK sends for GetRegistryRecord on both interactive and standard clients."""
    service_id = client.meta.service_model.service_id.hyphenize()
    client.meta.events.register(f"before-send.{service_id}.GetRegistryRecord", before_send)


class AwsClients:
    """Creates and reuses boto3 clients for the platform account and for each cell."""

    def __init__(
        self,
        session: boto3.session.Session | None = None,
        home_region: str | None = None,
        session_name: str = SESSION_READER,
        assumed_config: Config | None = None,
        registry_get_interval_ms: int = 0,
    ) -> None:
        self._session = session or boto3.session.Session()
        self._home_region = home_region
        self._session_name = session_name
        self._registry_pacer = _registry_pacer(registry_get_interval_ms / 1000) if registry_get_interval_ms else None
        # How the clients that use an assumed role are made. The function's own clients, and the
        # request that assumes a role, always use ``BOTO_CONFIG``.
        self._assumed_config = assumed_config or BOTO_CONFIG
        self._lock = threading.Lock()
        self._clients: dict[tuple[Any, ...], Any] = {}
        self._cell_credentials: dict[tuple[Any, ...], tuple[dt.datetime, dict[str, str]]] = {}

    def _client(self, service: str, region: str | None, config: Config, **credentials: str) -> Any:
        bounded = deadline.active()
        if bounded:
            deadline.check(deadline.SEND_RESERVE)
        client = self._session.client(
            service, region_name=region, config=DASHBOARD_CONFIG if bounded else config, **credentials
        )
        if bounded:
            client.meta.events.register_last("before-send", deadline.before_send)
        return client

    def platform(self, service: str, region: str) -> Any:
        key = ("platform", service, region, deadline.active())
        with self._lock:
            client = self._clients.get(key)
            if client is None:
                client = self._client(service, region, BOTO_CONFIG)
                if service == "agent-registry-control" and self._registry_pacer:
                    _pace_registry_record_reads(client, self._registry_pacer)
                self._clients[key] = client
            return client

    def descriptor_cache(self) -> Any:
        """The cache table is in the Lambda's Region. A slow cache must yield to the live registry."""
        region = os.environ.get("AWS_REGION") or self._home_region
        key = ("descriptor-cache", region, deadline.active())
        with self._lock:
            if key not in self._clients:
                self._clients[key] = self._client("dynamodb", region, DASHBOARD_CONFIG)
            return self._clients[key]

    def cell(self, cell: Cell, service: str) -> Any:
        """A client in the cell's account, through the cell's reader role."""
        return self.assumed(cell.reader_role_arn, cell.external_id, cell.region, service)

    def assumed(
        self, role_arn: str, external_id: str | None, region: str, service: str, session_policy: str | None = None
    ) -> Any:
        """A client that uses a role assumed with the given external id.

        ``session_policy`` is an IAM policy document that narrows the role
        for this session: the session can do only what both the role's own
        policies and this document allow.
        """
        scope = (role_arn, external_id, region, session_policy)
        credentials = self._credentials_for(role_arn, external_id, region, session_policy)
        key = ("cell", scope, service, deadline.active(), credentials["AccessKeyId"])
        with self._lock:
            client = self._clients.get(key)
            if client is None:
                # Drop clients built on credentials that have since been rotated.
                stale = [k for k in self._clients if k[:4] == key[:4]]
                for old in stale:
                    del self._clients[old]
                client = self._client(
                    service,
                    region,
                    self._assumed_config,
                    aws_access_key_id=credentials["AccessKeyId"],
                    aws_secret_access_key=credentials["SecretAccessKey"],
                    aws_session_token=credentials["SessionToken"],
                )
                self._clients[key] = client
            return client

    def _credentials_for(
        self, role_arn: str, external_id: str | None, region: str, session_policy: str | None = None
    ) -> dict[str, str]:
        now = dt.datetime.now(dt.UTC)
        # Credentials narrowed by a session policy are never handed out for a request without one.
        scope = (role_arn, external_id, session_policy)
        with self._lock:
            cached = self._cell_credentials.get(scope)
            if cached is not None and cached[0] - _REFRESH_MARGIN > now:
                return cached[1]
        params: dict[str, Any] = {
            "RoleArn": role_arn,
            "RoleSessionName": self._session_name,
            "DurationSeconds": _SESSION_DURATION_SECONDS,
        }
        if external_id:
            params["ExternalId"] = external_id
        if session_policy:
            params["Policy"] = session_policy
        response = self.platform("sts", self._home_region or region).assume_role(**params)
        credentials = response["Credentials"]
        expiry = credentials["Expiration"]
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=dt.UTC)
        with self._lock:
            self._cell_credentials[scope] = (expiry, credentials)
        return credentials


def paginate(client: Any, operation: str, result_key: str, **kwargs: Any) -> list[Any]:
    """Collect every page of a list operation."""
    items: list[Any] = []
    for page in client.get_paginator(operation).paginate(**kwargs):
        items.extend(page.get(result_key) or [])
    return items


def error_code(exc: BaseException) -> str:
    """A short, safe hint for an AWS failure: the error code only, never a message or ARN."""
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = response.get("Error", {}).get("Code")
        if isinstance(code, str) and code:
            return code
    return type(exc).__name__
