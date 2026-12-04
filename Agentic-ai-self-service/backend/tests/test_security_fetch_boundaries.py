"""Exercise socket binding and bounded reads in the shared deployed web-tool code."""

import io
import json
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from app.services.codegen_templates import dynamic_tools_impl as web


def record(ip="93.184.216.34", port=443):
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port))


class Socket:
    def __init__(self, wire):
        self.wire = wire
        self.connected = None
        self.sent = b""
        self.closed = False

    def settimeout(self, timeout):
        assert 0 < timeout <= 12

    def connect(self, address):
        self.connected = address

    def sendall(self, data):
        self.sent += data

    def makefile(self, mode, buffering=-1):
        assert mode == "rb"
        return io.BytesIO(self.wire)

    def close(self):
        self.closed = True


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_rebinding_cannot_change_the_connected_address_and_host_is_preserved(monkeypatch, scheme):
    port = 443 if scheme == "https" else 80
    calls, tls_names = [], []
    sock = Socket(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")

    def dns(*args):
        calls.append(args)
        return [record(port=port)] if len(calls) == 1 else [record("169.254.169.254", port)]

    class Tls:
        def wrap_socket(self, connection, *, server_hostname):
            tls_names.append(server_hostname)
            return connection

    monkeypatch.setattr(socket, "getaddrinfo", dns)
    monkeypatch.setattr(socket, "socket", lambda *args: sock)
    monkeypatch.setattr(ssl, "create_default_context", lambda: Tls())
    result = json.loads(web._do_fetch_webpage(f"{scheme}://public.example/path?q=1"))
    assert result["content"] == "hello"
    assert len(calls) == 1
    assert sock.connected == ("93.184.216.34", port)
    assert b"Host: public.example\r\n" in sock.sent
    assert b"GET /path?q=1 HTTP/1.1" in sock.sent
    assert tls_names == (["public.example"] if scheme == "https" else [])
    assert sock.closed


def test_https_uses_a_verifying_default_context():
    context = ssl.create_default_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def test_mixed_public_and_private_answers_are_rejected_before_connect(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: [record(), record("10.0.0.1")])
    monkeypatch.setattr(socket, "socket", lambda *a: pytest.fail("A private answer must block all connection attempts"))
    assert "blocked" in json.loads(web._do_fetch_webpage("https://public.example/"))["error"]


def test_redirect_to_metadata_is_not_followed(monkeypatch):
    sock = Socket(b"HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/\r\nContent-Length: 0\r\n\r\n")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: [record(port=80)])
    monkeypatch.setattr(socket, "socket", lambda *a: sock)
    with pytest.raises(web.ToolUnavailable, match="HTTP 302"):
        web._do_fetch_webpage("http://public.example/")
    assert sock.connected == ("93.184.216.34", 80)
    assert sock.closed


@pytest.mark.parametrize("encoding", ["no-length", "chunked", "content-length"])
def test_oversized_response_is_bounded_before_decode(monkeypatch, encoding):
    body = b"x" * (web._MAX_RESPONSE_BYTES + 100)
    if encoding == "chunked":
        wire = b"Transfer-Encoding: chunked\r\n\r\n" + f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
    elif encoding == "content-length":
        wire = f"Content-Length: {len(body)}\r\n\r\n".encode() + body
    else:
        wire = b"Connection: close\r\n\r\n" + body
    sock = Socket(b"HTTP/1.1 200 OK\r\n" + wire)
    monkeypatch.setattr(socket, "socket", lambda *a: sock)
    with pytest.raises(web.ToolUnavailable, match="byte limit"):
        web._http_get("http://public.example/", address_records=[record(port=80)])
    assert sock.closed


def test_fixed_host_tools_share_the_same_read_limit(monkeypatch):
    reads = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, amount):
            reads.append(amount)
            return b"x" * amount

    monkeypatch.setattr(web._HTTP_OPENER, "open", lambda *a, **k: Response())
    with pytest.raises(web.ToolUnavailable, match="byte limit"):
        web._http_get("https://en.wikipedia.org/test")
    assert reads == [web._MAX_RESPONSE_BYTES + 1]


def test_trickling_response_cannot_extend_the_request_deadline(monkeypatch):
    clock = [0.0]
    wire = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello"

    class Trickler(io.BytesIO):
        def readinto(self, buffer):
            clock[0] += 1
            # Small successful reads would keep resetting a plain socket timeout.
            return super().readinto(memoryview(buffer)[:1])

    sock = Socket(wire)
    monkeypatch.setattr(sock, "makefile", lambda *a, **k: Trickler(wire))
    monkeypatch.setattr(socket, "socket", lambda *a: sock)
    monkeypatch.setattr(web.time, "monotonic", lambda: clock[0])
    with pytest.raises(web.ToolUnavailable, match="deadline"):
        web._http_get("http://public.example/", timeout=3, address_records=[record(port=80)])
    assert clock[0] == 3
    assert sock.closed


@pytest.mark.parametrize("declared_length", [False, True])
def test_native_socket_retains_response_reads_after_connection_close(declared_length):
    """Use a controlled localhost server to verify the real socket/file lifetime."""
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            observed.append(self.headers["Host"])
            self.send_response(200)
            if declared_length:
                self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"hello")

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        port = server.server_port
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        response = web._http_get(
            f"http://public.example:{port}/", timeout=3, retries=0, address_records=[record("127.0.0.1", port)]
        )
        thread.join(timeout=3)
    assert response == b"hello"
    assert observed == [f"public.example:{port}"]
