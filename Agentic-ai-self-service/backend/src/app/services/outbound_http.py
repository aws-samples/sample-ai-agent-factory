"""Pinned HTTPS transport for validated control-plane URLs.

Keep the original hostname for Host, SNI and certificate verification, but connect
only to public addresses validated by this transport. Redirects remain disabled.
"""

import ipaddress
import math
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from app.services.codegen_templates.dynamic_tools_impl import (
    ToolUnavailable,
    _PinnedHTTPSConnection,
    _remaining,
)

# Curated GitHub OpenAPI documents are about 12.5 MiB before the existing slimming
# step. 16 MiB admits those documents while bounding allocation before decoding.
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


class ResponseTooLarge(urllib.error.URLError):
    def __init__(self):
        super().__init__(f"Upstream response exceeds the {MAX_RESPONSE_BYTES}-byte limit")


def read_bounded_response(response) -> bytes:
    data = response.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ResponseTooLarge()
    return data


def _resolve_public_addresses(host, port):
    records = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    if not records:
        raise urllib.error.URLError("Upstream host returned no addresses")
    for record in records:
        try:
            address = ipaddress.ip_address(record[4][0].split("%", 1)[0])
        except ValueError as exc:
            raise urllib.error.URLError("Upstream host returned an invalid address") from exc
        if not address.is_global or address.is_multicast or address.is_reserved:
            raise urllib.error.URLError("Upstream host resolves to a non-public address")
    return records


class _PublicHTTPSConnection(_PinnedHTTPSConnection):
    def __init__(self, host, port, records, timeout, deadline):
        super().__init__(host, port, records[0], timeout, deadline)
        self._records = records

    def connect(self):
        for index, record in enumerate(self._records):
            self._address_record = record
            try:
                super().connect()
                return
            except ssl.SSLError:
                # Certificate failures must never turn into an alternate trust path.
                raise
            except OSError:
                if index == len(self._records) - 1:
                    raise
                _remaining(self._deadline)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, host, port, records, deadline):
        super().__init__()
        self._host, self._port = host, port
        self._records, self._deadline = records, deadline

    def https_open(self, request):
        def connection(_host, timeout, **_kwargs):
            return _PublicHTTPSConnection(self._host, self._port, self._records, timeout, self._deadline)

        return self.do_open(connection, request)


class _BoundedResponse:
    def __init__(self, response, deadline):
        self._response, self._deadline = response, deadline
        self._read_bytes = 0

    def read(self, amount=-1):
        try:
            _remaining(self._deadline)
            available = MAX_RESPONSE_BYTES - self._read_bytes
            data = self._response.read(min(amount, available + 1) if amount >= 0 else available + 1)
            if len(data) > available:
                raise ResponseTooLarge()
            self._read_bytes += len(data)
            return data
        except ToolUnavailable as exc:
            self.close()
            raise urllib.error.URLError("Upstream request deadline exceeded") from exc
        except Exception:
            self.close()
            raise

    def close(self):
        self._response.close()

    def __getattr__(self, name):
        return getattr(self._response, name)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if fp is not None:
            fp.close()
        raise urllib.error.HTTPError(req.full_url, code, "Redirects are not permitted", headers, None)


def no_redirect_urlopen(request, *, timeout: float):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("A positive finite upstream timeout is required")
    parsed = urllib.parse.urlsplit(request.full_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise urllib.error.URLError("Upstream URL must be HTTPS without embedded credentials")
    try:
        port = 443 if parsed.port is None else parsed.port
    except ValueError as exc:
        raise urllib.error.URLError("Upstream URL has an invalid port") from exc
    if not 1 <= port <= 65535:
        raise urllib.error.URLError("Upstream URL has an invalid port")
    deadline = time.monotonic() + timeout
    records = _resolve_public_addresses(parsed.hostname, port)
    try:
        _remaining(deadline)
        # An ambient proxy must not replace the validated peer or TLS hostname.
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _PinnedHTTPSHandler(parsed.hostname, port, records, deadline),
            _NoRedirects(),
        )
        return _BoundedResponse(opener.open(request, timeout=timeout), deadline)
    except ToolUnavailable as exc:
        raise urllib.error.URLError("Upstream request deadline exceeded") from exc
