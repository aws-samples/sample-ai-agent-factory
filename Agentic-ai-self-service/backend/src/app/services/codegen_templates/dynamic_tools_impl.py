"""Canonical built-in web tool implementations (DEPLOYED-CODE TEMPLATE, not app code).

Single source of truth for Wikipedia lookup, Open-Meteo weather, and the
SSRF-guarded webpage-fetch tool plus the shared ``_http_get`` retry helper,
``ToolUnavailable`` semantics, and the ``WMO_CODES`` table.

Full web search is deliberately absent. Saved ``duckduckgo_search`` canvas IDs
are migrated to the managed AgentCore Web Search Gateway connector before a
Lambda schema is built; standalone MCP servers must use a user-supplied search
implementation.

This file is read as TEXT and embedded into:
  - the Gateway dynamic-tools Lambda (gateway_deployer)
  - generated standalone MCP code (code_generator)
  - downloadable CFN bundles (cfn_template_generator)

Edit here once; every deploy surface picks it up.
"""

import email.utils as _web_email_utils
import errno as _web_errno
import http.client
import io
import ipaddress
import json
import random as _web_random
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime as _web_datetime
from datetime import timezone as _web_timezone

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0"
_WIKIPEDIA_UA = "SampleAIAgentFactoryBot/1.0 (https://github.com/aws-samples/sample-ai-agent-factory)"
WMO_CODES = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Foggy",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    71: "Slight snow",
    73: "Moderate snow",
    75: "Heavy snow",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Thunderstorm with heavy hail",
}


class ToolUnavailable(Exception):
    # Raised when an external dependency (web/api) can't be reached after retries.
    # The dispatcher turns this into a STRUCTURED {"error":"tool_unavailable",...}
    # body so the agent (and tests) can distinguish "the tool failed" from
    # "the tool ran and found nothing".
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never let a validated public URL redirect a tool into a private network."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        return None


_HTTP_OPENER = urllib.request.build_opener(_NoRedirect)
_MAX_RESPONSE_BYTES = 256 * 1024


def _read_bounded(response, max_bytes):
    # Limit allocation before decoding, including chunked/unknown-length bodies.
    data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ToolUnavailable("Response exceeds the allowed byte limit")
    return data


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ToolUnavailable("Request deadline exceeded")
    return remaining


class _DeadlineReader(io.RawIOBase):
    def __init__(self, connection, deadline):
        self._connection = connection
        self._deadline = deadline
        # Native makefile holds a socket reference until HTTPResponse closes it.
        self._raw = connection.makefile("rb", buffering=0)

    def readable(self):
        return True

    def readinto(self, buffer):
        self._connection.settimeout(_remaining(self._deadline))
        return self._raw.readinto(buffer)

    def close(self):
        self._raw.close()
        super().close()


class _DeadlineSocket:
    def __init__(self, connection, deadline):
        self._connection = connection
        self._deadline = deadline

    def sendall(self, data):
        self._connection.settimeout(_remaining(self._deadline))
        self._connection.sendall(data)

    def makefile(self, mode):
        return io.BufferedReader(_DeadlineReader(self._connection, self._deadline))

    def close(self):
        self._connection.close()


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port, address_record, timeout, deadline):
        super().__init__(host, port=port, timeout=timeout)
        self._address_record = address_record
        self._deadline = deadline

    def connect(self):
        family, socktype, proto, _, address = self._address_record
        connection = socket.socket(family, socktype, proto)
        try:
            connection.settimeout(_remaining(self._deadline))
            connection.connect(address)
        except Exception:
            connection.close()
            raise
        self.sock = _DeadlineSocket(connection, self._deadline)


class _PinnedHTTPSConnection(_PinnedHTTPConnection):
    default_port = 443

    def connect(self):
        super().connect()
        try:
            connection = self.sock._connection
            connection.settimeout(_remaining(self._deadline))
            tls_context = ssl.create_default_context()
            # State the floor instead of inheriting it: TLS 1.0 and 1.1 are refused
            # whatever the interpreter or OpenSSL build would otherwise permit.
            tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
            secure = tls_context.wrap_socket(connection, server_hostname=self.host)
            self.sock = _DeadlineSocket(secure, self._deadline)
        except Exception:
            self.sock.close()
            raise


def _pinned_get(url, address_record, timeout, max_bytes, deadline):
    parsed = urllib.parse.urlsplit(url)
    connection_class = _PinnedHTTPSConnection if parsed.scheme == "https" else _PinnedHTTPConnection
    connection = connection_class(
        parsed.hostname,
        parsed.port or (443 if parsed.scheme == "https" else 80),
        address_record,
        timeout,
        deadline,
    )
    try:
        path = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
        # HTTPConnection supplies the original Host; HTTPS uses that hostname
        # for SNI/certificate verification while connect uses only the pinned IP.
        connection.request("GET", path, headers={"User-Agent": UA})
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            retry_after = response.getheader("Retry-After")
            headers = {"Retry-After": retry_after} if retry_after else {}
            # Keep the typed status for the common retry boundary; never read a
            # failure body. The connection still closes in finally.
            raise urllib.error.HTTPError(url, response.status, "read-only dependency failure", headers, None)
        return _read_bounded(response, max_bytes)
    finally:
        connection.close()


def _read_retry_delay(error, attempt, deadline):
    remaining = deadline - time.monotonic()
    delay = attempt + 1 + _web_random.uniform(0, 0.25)
    raw = error.headers.get("Retry-After") if error.headers else None
    if raw is not None:
        if not isinstance(raw, str) or len(raw) > 128:
            return None
        try:
            if raw.isascii() and raw.isdigit():
                delay = int(raw)
            else:
                when = _web_email_utils.parsedate_to_datetime(raw)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=_web_timezone.utc)
                delay = max(0.0, (when - _web_datetime.now(_web_timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None
    # A Retry-After outside this call's total deadline is an unavailable result,
    # never an early replay or an unbounded sleep.
    return delay if 0 <= delay < remaining else None


def _http_get(url, timeout=10, retries=2, address_records=None, max_bytes=_MAX_RESPONSE_BYTES, user_agent=UA):
    # Refuse non-http(s) schemes outright — urlopen would happily follow
    # file:// or ftp:// (Bandit B310); the SSRF net-range guard in
    # _do_fetch_webpage covers hosts, this covers schemes for every caller.
    # Redirects are disabled as well: validating the first host and then
    # following a 302 to IMDS/private space would bypass that host check.
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise ToolUnavailable(f"unsupported URL scheme: {url.split(':', 1)[0]}")
    last_err = None
    deadline = time.monotonic() + timeout
    for attempt in range(retries + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ToolUnavailable("Request deadline exceeded")
        try:
            if address_records:
                return _pinned_get(url, address_records[attempt % len(address_records)], remaining, max_bytes, deadline)
            req = urllib.request.Request(url, headers={"User-Agent": user_agent})
            with _HTTP_OPENER.open(req, timeout=remaining) as resp:
                return _read_bounded(resp, max_bytes)
        except ToolUnavailable:
            raise
        except urllib.error.HTTPError as e:
            last_err = e
            # Read-only GETs may retry a short-lived upstream failure. A real
            # 4xx (including auth/validation/missing resources) is authoritative.
            if e.code not in (429, 500, 502, 503, 504):
                break
            if attempt < retries:
                delay = _read_retry_delay(e, attempt, deadline)
                if delay is None:
                    break
                time.sleep(delay)
        except (TimeoutError, ConnectionError, urllib.error.URLError) as e:
            last_err = e
            if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
                break
            if attempt < retries:
                time.sleep(min(attempt + 1 + _web_random.uniform(0, 0.25), max(0, deadline - time.monotonic())))
        except OSError as e:
            last_err = e
            # A public IPv6 route may be unavailable while the next already
            # validated IPv4 address works. Preserve that fallback without
            # retrying TLS validation, parser errors or arbitrary OS failures.
            retryable = e.errno in {
                _web_errno.ENETUNREACH,
                _web_errno.EHOSTUNREACH,
                _web_errno.ENETDOWN,
                _web_errno.ECONNREFUSED,
                _web_errno.ECONNRESET,
                _web_errno.ETIMEDOUT,
            } or (isinstance(e, socket.gaierror) and e.errno == socket.EAI_AGAIN)
            if isinstance(e, ssl.SSLError) or not retryable:
                break
            if attempt < retries:
                time.sleep(min(attempt + 1 + _web_random.uniform(0, 0.25), max(0, deadline - time.monotonic())))
        except Exception as e:
            last_err = e
            break
    detail = (
        f"The read-only dependency returned HTTP {last_err.code}"
        if isinstance(last_err, urllib.error.HTTPError)
        else "The read-only dependency request failed"
    )
    raise ToolUnavailable(detail) from last_err


def _do_wikipedia_search(query):
    url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(query)
    try:
        # Identify this API client and contact project rather than impersonating
        # a browser. Do not retry inside the tool call: a provider's Retry-After
        # can exceed this call's deadline, and throttling must remain explicit.
        data = json.loads(_http_get(url, timeout=10, retries=0, user_agent=_WIKIPEDIA_UA).decode())
        return json.dumps(
            {
                "title": data.get("title", query),
                "summary": data.get("extract", ""),
                "url": data.get("content_urls", {}).get("desktop", {}).get("page", ""),
            }
        )
    except ToolUnavailable as exc:
        if isinstance(exc.__cause__, urllib.error.HTTPError) and exc.__cause__.code == 404:
            return json.dumps({"error": f"No Wikipedia article found for: {query}"})
        raise


def _do_weather(location):
    geo_url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": location, "count": 1})
    geo = json.loads(_http_get(geo_url, timeout=8).decode())
    results = geo.get("results", [])
    if not results:
        return json.dumps({"error": f"Location not found: {location}"})
    lat, lon = results[0]["latitude"], results[0]["longitude"]
    place = results[0].get("name", location)
    country = results[0].get("country", "")
    wx_url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
        }
    )
    wx = json.loads(_http_get(wx_url, timeout=8).decode())
    cur = wx.get("current", {})
    code = cur.get("weather_code", -1)
    desc = WMO_CODES.get(code, f"Code {code}")
    return json.dumps(
        {
            "location": f"{place}, {country}",
            "description": desc,
            "temperature_F": cur.get("temperature_2m"),
            "humidity_pct": cur.get("relative_humidity_2m"),
            "wind_mph": cur.get("wind_speed_10m"),
        }
    )


_FETCH_BLOCKED_NETS = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::1/128",
        "::/128",
        "::ffff:0:0/96",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
]


def _do_fetch_webpage(url):
    # SECURITY: Validate scheme + DNS-resolve host and block private/link-local/IMDS
    # ranges. Substring/literal-host denylists are bypassable via DNS rebinding.
    import socket as _socket

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return json.dumps({"error": "Only http/https URLs are allowed"})
    host = (parsed.hostname or "").lower()
    if not host:
        return json.dumps({"error": "URL has no host component"})
    try:
        infos = _socket.getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80), _socket.AF_UNSPEC, _socket.SOCK_STREAM
        )
    except Exception as e:
        return json.dumps({"error": f"DNS resolution failed: {e}"})
    if not infos:
        return json.dumps({"error": "DNS returned no addresses"})
    for info in infos:
        ip_str = info[4][0].split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return json.dumps({"error": f"Unparseable resolved IP: {ip_str}"})
        for net in _FETCH_BLOCKED_NETS:
            if ip_obj.version == net.version and ip_obj in net:
                return json.dumps({"error": "Requests to internal/private endpoints are blocked"})
    text = _http_get(url, timeout=12, address_records=infos).decode(errors="replace")
    return json.dumps({"url": url, "content": text[:8000]})
