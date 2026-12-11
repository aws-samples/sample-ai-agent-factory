"""Causal checks of the production OpenAPI/HTTPS fetch boundary; no remote I/O."""

import errno
import io
import json
import socket
import ssl
import urllib.error
import urllib.request

import pytest
from app.services import gateway_deployer as gd
from app.services import outbound_http as outbound


def record(ip="93.184.216.34", port=443):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    address = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
    return family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", address


class Socket:
    def __init__(self, wire):
        self.wire, self.connected, self.closed = wire, None, False
        self.sent = b""

    def settimeout(self, timeout):
        assert 0 < timeout <= 30

    def connect(self, address):
        self.connected = address

    def sendall(self, data):
        self.sent += data

    def makefile(self, mode, buffering=-1):
        assert mode == "rb"
        return io.BytesIO(self.wire)

    def close(self):
        self.closed = True


def install_peer(monkeypatch, wire, *, addresses=None):
    sock, names, lookups = Socket(wire), [], []

    def dns(*args):
        lookups.append(args)
        # A second lookup would simulate the DNS change we must not follow.
        return (addresses or [record()]) if len(lookups) == 1 else [record("169.254.169.254")]

    class Tls:
        def wrap_socket(self, connection, *, server_hostname):
            names.append(server_hostname)
            return connection

    monkeypatch.setattr(socket, "getaddrinfo", dns)
    monkeypatch.setattr(socket, "socket", lambda *args: sock)
    monkeypatch.setattr(ssl, "create_default_context", Tls)
    return sock, names, lookups


def test_https_pins_the_public_peer_preserving_host_sni_and_path_despite_proxy(monkeypatch):
    sock, names, lookups = install_peer(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")
    monkeypatch.setenv("https_proxy", "http://169.254.169.254:80")
    with outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/path?q=1"), timeout=3) as response:
        assert response.read() == b"hello"
    assert sock.connected == ("93.184.216.34", 443)
    assert names == ["public.example"]
    assert len(lookups) == 1
    assert b"Host: public.example\r\n" in sock.sent
    assert b"GET /path?q=1 HTTP/1.1" in sock.sent
    assert sock.closed


def test_dns_change_after_the_openapi_precheck_is_rejected_before_connect(monkeypatch):
    answers = iter([[record()], [record("10.0.0.1")]])
    monkeypatch.delenv("OUTBOUND_HOST_ALLOWLIST", raising=False)
    monkeypatch.delenv("OIDC_DISCOVERY_HOST_ALLOWLIST", raising=False)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: next(answers))
    monkeypatch.setattr(socket, "socket", lambda *args: pytest.fail("Rebound private peer must not connect"))
    with pytest.raises(urllib.error.URLError, match="non-public"):
        gd._fetch_openapi_spec("https://public.example/openapi.json")


def test_public_ipv6_custom_port_keeps_the_original_host_header_and_tls_name(monkeypatch):
    peer = record("2606:4700:4700::1111", 8443)
    sock, names, lookups = install_peer(
        monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}", addresses=[peer]
    )
    with outbound.no_redirect_urlopen(
        urllib.request.Request("https://public.example:8443/spec"), timeout=3
    ) as response:
        assert response.read() == b"{}"
    assert sock.connected == peer[4]
    assert names == ["public.example"]
    assert lookups[0][1] == 8443
    assert b"Host: public.example:8443\r\n" in sock.sent


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "224.0.0.1",
        "::1",
        "fd00::1",
        "::ffff:10.0.0.1",
        "2001:db8::1",
    ],
)
def test_any_nonpublic_answer_blocks_the_entire_record_set(monkeypatch, address):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: [record(), record(address)])
    monkeypatch.setattr(socket, "socket", lambda *args: pytest.fail("Mixed private DNS answer must not connect"))
    with pytest.raises(urllib.error.URLError, match="non-public"):
        outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3)


@pytest.mark.parametrize(
    "url",
    [
        "http://public.example/",
        "https://user:password@public.example/",  # pragma: allowlist secret
    ],
)
def test_scheme_and_embedded_credentials_fail_before_dns(monkeypatch, url):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("Rejected URL must not resolve"))
    with pytest.raises(urllib.error.URLError, match="HTTPS"):
        outbound.no_redirect_urlopen(urllib.request.Request(url), timeout=3)


@pytest.mark.parametrize("port", ["0", "65536", "not-a-port"])
def test_invalid_ports_cannot_change_the_connected_authority(monkeypatch, port):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("Invalid port must not resolve"))
    with pytest.raises(urllib.error.URLError, match="invalid port"):
        outbound.no_redirect_urlopen(urllib.request.Request(f"https://public.example:{port}/"), timeout=3)


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_timeouts_fail_before_any_network_operation(monkeypatch, timeout):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("Invalid timeout must not resolve"))
    with pytest.raises(ValueError, match="positive finite"):
        outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=timeout)


@pytest.mark.parametrize("destination", ["https://other-public.example/", "http://169.254.169.254/"])
def test_redirects_never_trigger_another_lookup_or_request(monkeypatch, destination):
    wire = f"HTTP/1.1 302 Found\r\nLocation: {destination}\r\nContent-Length: 0\r\n\r\n".encode()
    sock, _, lookups = install_peer(monkeypatch, wire)
    with pytest.raises(urllib.error.HTTPError) as error:
        outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3)
    assert error.value.code == 302
    assert len(lookups) == 1
    assert sock.sent.count(b"GET ") == 1
    assert sock.closed


@pytest.mark.parametrize("encoding", ["no-length", "chunked", "content-length"])
def test_body_limit_applies_before_decode_for_all_response_framings(monkeypatch, encoding):
    monkeypatch.setattr(outbound, "MAX_RESPONSE_BYTES", 64)
    body = b"x" * 65
    if encoding == "chunked":
        framing = b"Transfer-Encoding: chunked\r\n\r\n" + b"41\r\n" + body + b"\r\n0\r\n\r\n"
    elif encoding == "content-length":
        framing = b"Content-Length: 65\r\n\r\n" + body
    else:
        framing = b"Connection: close\r\n\r\n" + body
    sock, _, _ = install_peer(monkeypatch, b"HTTP/1.1 200 OK\r\n" + framing)
    with outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3) as response:
        with pytest.raises(outbound.ResponseTooLarge, match="byte limit"):
            response.read()
    assert sock.closed


def test_openapi_reads_only_limit_plus_one_and_accepts_curated_spec_size(monkeypatch):
    assert outbound.MAX_RESPONSE_BYTES == 16 * 1024 * 1024
    reads = []
    body = b"x" * (13 * 1024 * 1024)

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, amount):
            reads.append(amount)
            return body[:amount]

    monkeypatch.setattr(gd, "_validate_outbound_url", lambda *args: args[0])
    monkeypatch.setattr(gd, "no_redirect_urlopen", lambda *args, **kwargs: Response())
    assert len(gd._fetch_openapi_spec("https://public.example/spec")) == len(body)
    assert reads == [outbound.MAX_RESPONSE_BYTES + 1]
    body = b"x" * (outbound.MAX_RESPONSE_BYTES + 1)
    with pytest.raises(outbound.ResponseTooLarge):
        gd._fetch_openapi_spec("https://public.example/spec")


def test_chunked_reads_cannot_evade_the_cumulative_limit(monkeypatch):
    monkeypatch.setattr(outbound, "MAX_RESPONSE_BYTES", 64)
    sock, _, _ = install_peer(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 65\r\n\r\n" + b"x" * 65)
    with outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3) as response:
        assert response.read(32) == b"x" * 32
        assert response.read(32) == b"x" * 32
        with pytest.raises(outbound.ResponseTooLarge):
            response.read(1)
    assert sock.closed


def test_trickling_successful_reads_do_not_extend_the_deadline(monkeypatch):
    clock = [0.0]
    sock, _, _ = install_peer(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")

    class Trickler(io.BytesIO):
        def readinto(self, buffer):
            clock[0] += 1
            return super().readinto(memoryview(buffer)[:1])

    monkeypatch.setattr(sock, "makefile", lambda *args, **kwargs: Trickler(sock.wire))
    monkeypatch.setattr(outbound.time, "monotonic", lambda: clock[0])
    with pytest.raises(urllib.error.URLError, match="deadline"):
        outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3)
    assert clock[0] == 3
    assert sock.closed


def test_trickling_body_cannot_keep_resetting_the_socket_timeout(monkeypatch):
    clock = [0.0]
    headers = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n"
    sock, _, _ = install_peer(monkeypatch, headers + b"hello")

    class BodyTrickler(io.BytesIO):
        def readinto(self, buffer):
            if self.tell() >= len(headers):
                clock[0] += 1
            return super().readinto(memoryview(buffer)[:1])

    monkeypatch.setattr(sock, "makefile", lambda *args, **kwargs: BodyTrickler(sock.wire))
    monkeypatch.setattr(outbound.time, "monotonic", lambda: clock[0])
    with outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3) as response:
        with pytest.raises(urllib.error.URLError, match="deadline"):
            response.read()
    assert clock[0] == 3
    assert sock.closed


def test_public_dual_stack_fallback_never_resolves_again(monkeypatch):
    sockets = [Socket(b""), Socket(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")]

    def no_route(address):
        raise OSError(errno.ENETUNREACH, "synthetic IPv6 route unavailable")

    sockets[0].connect = no_route
    first, second = sockets
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: [record("2606:4700:4700::1111"), record()])
    monkeypatch.setattr(socket, "socket", lambda *args: sockets.pop(0))

    class Tls:
        def wrap_socket(self, connection, *, server_hostname):
            return connection

    monkeypatch.setattr(ssl, "create_default_context", Tls)
    with outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3) as response:
        assert json.loads(response.read()) == {}
    assert first.closed and second.closed


def test_certificate_failure_does_not_try_an_alternate_peer(monkeypatch):
    sock, _, _ = install_peer(monkeypatch, b"", addresses=[record(), record("8.8.8.8")])

    class InvalidCertificate:
        def wrap_socket(self, connection, *, server_hostname):
            raise ssl.SSLCertVerificationError("synthetic certificate mismatch")

    monkeypatch.setattr(ssl, "create_default_context", InvalidCertificate)
    with pytest.raises(urllib.error.URLError):
        outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3)
    assert sock.connected == ("93.184.216.34", 443)
    assert sock.closed


def test_pinned_https_states_a_tls_1_2_floor_on_the_context_it_handshakes_with(monkeypatch):
    floors = []
    install_peer(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

    class Tls:
        def wrap_socket(self, connection, *, server_hostname):
            # Read at the handshake: only what the transport itself set on this context.
            floors.append(getattr(self, "minimum_version", None))
            return connection

    monkeypatch.setattr(ssl, "create_default_context", Tls)
    with outbound.no_redirect_urlopen(urllib.request.Request("https://public.example/"), timeout=3) as response:
        assert json.loads(response.read()) == {}
    assert floors == [ssl.TLSVersion.TLSv1_2]


def test_real_default_tls_context_checks_hostname_and_certificate():
    context = ssl.create_default_context()
    assert context.check_hostname
    assert context.verify_mode == ssl.CERT_REQUIRED
