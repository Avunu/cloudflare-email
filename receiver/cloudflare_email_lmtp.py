#!/usr/bin/env python3
"""cloudflare-email-lmtp: deliver the Cloudflare email relay's pushes to a mail server over LMTP.

The relay (Avunu/cloudflare-email-relay) receives a domain's mail through Cloudflare Email Routing,
stores each message, and POSTs it to the tenant's inbound URL as a signed request (the inbound
contract: docs/reference/inbound-contract.md). This service is such an inbound URL for a mail server
of your own, Stalwart, Dovecot, Postfix or anything else that speaks LMTP. It needs no inbound port:
put it behind the same tunnel or reverse proxy as the rest of the host's HTTPS.

For each request, in this order:

1. The key in the path (`POST /inbound/<key>`) must match, or 404.
2. The signature and its timestamp must verify, or 401, without saying which check failed.
3. The envelope recipient's domain must be one of `--domain`, or 422 (a shared relay misrouting).
4. A relay id already delivered answers 200 again without delivering twice.
5. The message goes to the LMTP server with the relay's envelope, minus the Delivered-To and
   Return-Path lines the relay prepended (the mail server writes its own from the envelope).
6. The LMTP server's answer becomes the relay's: 2xx is 200 (delivered), 4xx or no answer is 503
   (the relay retries), 5xx is 422 (the relay parks the row for an operator).

Standard library only. Configuration is on the command line; the key and the secret are read from
files (systemd credentials), never from arguments.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import smtplib
import socket
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

VERSION = "0.1.0"

#: The relay's signature window, in seconds, either side of the receiver's clock.
MAX_SKEW_SECONDS = 300
#: Cloudflare Email Routing accepts messages up to 25 MiB; the relay adds two header lines.
DEFAULT_MAX_BYTES = 26 * 1024 * 1024
#: How long a delivered relay id is remembered. The relay's retry schedule is far shorter.
DEFAULT_DEDUP_DAYS = 30

log = logging.getLogger("cloudflare-email-lmtp")


# ── The contract ─────────────────────────────────────────────────────────────────────────────


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """The relay's signature: `v1=` + hex HMAC-SHA256(secret, "<timestamp>." + body)."""
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"v1={digest.hexdigest()}"


def verify(secret: str, timestamp: str | None, signature: str | None, body: bytes, now: float) -> bool:
    """True when the signature matches and the timestamp is inside the window."""
    if not timestamp or not signature or not timestamp.isdigit():
        return False
    good = hmac.compare_digest(sign(secret, timestamp, body), signature)
    return good and abs(now - int(timestamp)) <= MAX_SKEW_SECONDS


def envelope_value(raw: str | None) -> str | None:
    """Decode an envelope header. The relay percent-encodes every character outside printable ASCII,
    `%` included, so unquoting is exact."""
    if raw is None:
        return None
    return unquote(raw, errors="strict")


def strip_envelope_lines(body: bytes, envelope_to: str, envelope_from: str) -> bytes:
    """Remove the two header lines the relay prepends, when they are exactly what it writes for this
    envelope. Anything else is left as it is."""
    return_path = "<>" if envelope_from == "" else f"<{envelope_from}>"
    prefix = f"Delivered-To: {envelope_to}\r\nReturn-Path: {return_path}\r\n".encode()
    return body[len(prefix) :] if body.startswith(prefix) else body


def domain_matches(address: str, domains: list[str]) -> bool:
    """`example.com` matches exactly; `*.example.com` matches every subdomain, not the apex (as the
    relay's own tenant table does)."""
    _, at, domain = address.rpartition("@")
    if not at:
        return False
    domain = domain.lower().rstrip(".")
    for pattern in domains:
        pattern = pattern.lower()
        if pattern.startswith("*."):
            if domain.endswith(pattern[1:]) and domain != pattern[2:]:
                return True
        elif domain == pattern:
            return True
    return False


# ── Delivery ─────────────────────────────────────────────────────────────────────────────────


@dataclass
class Outcome:
    """What to answer the relay: an HTTP status and a one-line reason for its operator."""

    status: HTTPStatus
    detail: str
    remote_ref: str | None = None


def deliver_lmtp(target: str, envelope_from: str, envelope_to: str, message: bytes, timeout: float) -> Outcome:
    """Hand one message for one recipient to the LMTP server at `target`: a unix socket path, or
    `host:port`."""
    host, port = (target, 0) if target.startswith("/") else _host_port(target, default_port=24)
    try:
        with smtplib.LMTP(host, port, timeout=timeout) as lmtp:
            lmtp.ehlo_or_helo_if_needed()
            options = []
            if any(byte > 0x7F for byte in message) and lmtp.has_extn("8bitmime"):
                options.append("BODY=8BITMIME")
            if not (envelope_from + envelope_to).isascii():
                if not lmtp.has_extn("smtputf8"):
                    return Outcome(HTTPStatus.UNPROCESSABLE_ENTITY, "the LMTP server does not offer SMTPUTF8")
                options.append("SMTPUTF8")
            code, reply = lmtp.mail(envelope_from, options)
            if code != 250:
                return _answer(code, reply, "MAIL FROM")
            code, reply = lmtp.rcpt(envelope_to)
            if code not in (250, 251):
                return _answer(code, reply, "RCPT TO")
            code, reply = lmtp.data(message)
            return _answer(code, reply, "DATA")
    except smtplib.SMTPServerDisconnected as error:
        return Outcome(HTTPStatus.SERVICE_UNAVAILABLE, f"LMTP server disconnected: {error}")
    except smtplib.SMTPResponseException as error:
        return _answer(error.smtp_code, error.smtp_error, "LMTP")
    except (OSError, smtplib.SMTPException) as error:
        return Outcome(HTTPStatus.SERVICE_UNAVAILABLE, f"LMTP server unreachable: {error}")


def _answer(code: int, reply: bytes | str, stage: str) -> Outcome:
    text = (reply.decode(errors="replace") if isinstance(reply, bytes) else str(reply)).replace("\n", " ")
    line = f"{stage}: {code} {text}"[:200]
    if 200 <= code < 300:
        return Outcome(HTTPStatus.OK, line, remote_ref=text[:200] or None)
    if 400 <= code < 500:
        return Outcome(HTTPStatus.SERVICE_UNAVAILABLE, line)
    return Outcome(HTTPStatus.UNPROCESSABLE_ENTITY, line)


def _host_port(value: str, default_port: int) -> tuple[str, int]:
    host, sep, port = value.rpartition(":")
    if not sep:
        return value, default_port
    return host.strip("[]"), int(port)


class Delivered:
    """The relay ids already delivered, so a retry after a lost answer delivers nothing twice."""

    def __init__(self, path: Path | None, keep_days: int):
        self._db = sqlite3.connect(path or ":memory:", check_same_thread=False, isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS delivered (id TEXT PRIMARY KEY, at INTEGER, ref TEXT)")
        self._lock = threading.Lock()
        self._in_flight: set[str] = set()
        self._keep = keep_days * 86400

    def claim(self, relay_id: str) -> tuple[bool, str | None]:
        """(True, None) if the caller should deliver; (False, ref) if it was delivered already, or
        (False, None) if another request is delivering it right now."""
        with self._lock:
            row = self._db.execute("SELECT ref FROM delivered WHERE id = ?", (relay_id,)).fetchone()
            if row is not None:
                return False, row[0]
            if relay_id in self._in_flight:
                return False, None
            self._in_flight.add(relay_id)
            return True, None

    def release(self, relay_id: str, delivered: bool, ref: str | None, now: float) -> None:
        with self._lock:
            self._in_flight.discard(relay_id)
            if delivered:
                self._db.execute("INSERT OR REPLACE INTO delivered VALUES (?, ?, ?)", (relay_id, int(now), ref))
                self._db.execute("DELETE FROM delivered WHERE at < ?", (int(now) - self._keep,))

    def close(self) -> None:
        with self._lock:
            self._db.close()


# ── HTTP ─────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Config:
    key: str
    secret: str
    lmtp: str
    domains: list[str]
    max_bytes: int = DEFAULT_MAX_BYTES
    timeout: float = 60.0
    keep_envelope_lines: bool = False
    delivered: Delivered = field(default_factory=lambda: Delivered(None, DEFAULT_DEDUP_DAYS))
    clock: Callable[[], float] = time.time


class Handler(BaseHTTPRequestHandler):
    server_version = f"cloudflare-email-lmtp/{VERSION}"
    config: Config  # set on the subclass made by make_server

    def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
        if self.path == "/health":
            self._reply(HTTPStatus.OK, {"ok": True, "version": VERSION})
        else:
            self._reply(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        outcome, relay_id = self._handle()
        if outcome.status == HTTPStatus.OK:
            self._reply(outcome.status, {"ok": True, "remote_ref": outcome.remote_ref, "id": relay_id})
        else:
            self._reply(outcome.status, {"ok": False, "error": outcome.detail})
        level = logging.INFO if outcome.status == HTTPStatus.OK else logging.WARNING
        log.log(level, "id=%s status=%d %s", relay_id or "-", outcome.status, outcome.detail)

    def _handle(self) -> tuple[Outcome, str | None]:
        config = self.config
        prefix = "/inbound/"
        if not self.path.startswith(prefix) or not hmac.compare_digest(
            self.path[len(prefix) :].encode(), config.key.encode()
        ):
            self._drain()
            return Outcome(HTTPStatus.NOT_FOUND, "unknown key"), None

        length = self.headers.get("Content-Length")
        if length is None or not length.isdigit():
            return Outcome(HTTPStatus.LENGTH_REQUIRED, "Content-Length required"), None
        if int(length) > config.max_bytes:
            return Outcome(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, f"message larger than {config.max_bytes} bytes"), None
        body = self.rfile.read(int(length))

        headers = self.headers
        if not verify(
            config.secret,
            headers.get("X-Email-Relay-Timestamp"),
            headers.get("X-Email-Relay-Signature"),
            body,
            config.clock(),
        ):
            return Outcome(HTTPStatus.UNAUTHORIZED, "signature check failed"), None

        relay_id = headers.get("X-Email-Relay-Id")
        try:
            envelope_to = envelope_value(headers.get("X-Email-Relay-Envelope-To"))
            envelope_from = envelope_value(headers.get("X-Email-Relay-Envelope-From")) or ""
        except UnicodeDecodeError:
            return Outcome(HTTPStatus.UNPROCESSABLE_ENTITY, "envelope header is not valid UTF-8"), relay_id
        if not relay_id or not envelope_to:
            return Outcome(HTTPStatus.UNPROCESSABLE_ENTITY, "X-Email-Relay-Id and -Envelope-To are required"), relay_id
        if not domain_matches(envelope_to, config.domains):
            return Outcome(HTTPStatus.UNPROCESSABLE_ENTITY, "recipient domain is not served here"), relay_id

        go, ref = config.delivered.claim(relay_id)
        if not go:
            if ref is None:
                return Outcome(HTTPStatus.SERVICE_UNAVAILABLE, "already being delivered"), relay_id
            return Outcome(HTTPStatus.OK, "already delivered", remote_ref=ref), relay_id

        message = body if config.keep_envelope_lines else strip_envelope_lines(body, envelope_to, envelope_from)
        outcome = Outcome(HTTPStatus.SERVICE_UNAVAILABLE, "delivery did not finish")
        try:
            outcome = deliver_lmtp(config.lmtp, envelope_from, envelope_to, message, config.timeout)
        finally:
            config.delivered.release(relay_id, outcome.status == HTTPStatus.OK, outcome.remote_ref, config.clock())
        return outcome, relay_id

    def _drain(self) -> None:
        length = self.headers.get("Content-Length")
        if length and length.isdigit() and int(length) <= self.config.max_bytes:
            self.rfile.read(int(length))
        else:
            self.close_connection = True

    def _reply(self, status: HTTPStatus, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def address_string(self) -> str:
        # A unix socket's peer has no address; http.server would index an empty string.
        return self.client_address[0] if isinstance(self.client_address, tuple) else "unix"

    def log_message(self, format: str, *args) -> None:  # noqa: A002 (http.server's signature)
        log.debug("%s %s", self.address_string(), format % args)


class UnixHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_UNIX

    def server_bind(self) -> None:
        path = Path(self.server_address)
        if path.is_socket():
            path.unlink()
        super(ThreadingHTTPServer, self).server_bind()  # socketserver.TCPServer.server_bind
        self.server_name, self.server_port = "localhost", 0


def make_server(listen: str, config: Config) -> ThreadingHTTPServer:
    """`listen` is a unix socket path (`/run/...`) or `host:port`."""
    handler = type("BoundHandler", (Handler,), {"config": config})
    if listen.startswith("/"):
        server = UnixHTTPServer(listen, handler)
        os.chmod(listen, 0o660)
        return server
    host, port = _host_port(listen, default_port=8025)
    return ThreadingHTTPServer((host, port), handler)


# ── Command line ─────────────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cloudflare-email-lmtp", description=__doc__.splitlines()[0])
    parser.add_argument("--listen", required=True, help="unix socket path, or host:port")
    parser.add_argument("--lmtp", required=True, help="the LMTP server: unix socket path, or host:port")
    parser.add_argument(
        "--domain",
        action="append",
        required=True,
        dest="domains",
        help="a recipient domain served here (repeat); *.example.com for every subdomain",
    )
    parser.add_argument("--key-file", required=True, type=Path, help="file holding the URL key")
    parser.add_argument("--secret-file", required=True, type=Path, help="file holding the signing secret")
    parser.add_argument("--state", type=Path, help="SQLite file remembering delivered relay ids")
    parser.add_argument("--dedup-days", type=int, default=DEFAULT_DEDUP_DAYS)
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--timeout", type=float, default=60.0, help="LMTP timeout in seconds")
    parser.add_argument(
        "--keep-envelope-lines",
        action="store_true",
        help="pass the relay's Delivered-To and Return-Path lines through instead of removing them",
    )
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)

    logging.basicConfig(level=args.log_level.upper(), format="%(levelname)s %(message)s", stream=sys.stderr)
    key = args.key_file.read_text().strip()
    secret = args.secret_file.read_text().strip()
    if len(key) < 32 or len(secret) < 32:
        parser.error("the key and the secret must each be at least 32 characters")

    config = Config(
        key=key,
        secret=secret,
        lmtp=args.lmtp,
        domains=args.domains,
        max_bytes=args.max_bytes,
        timeout=args.timeout,
        keep_envelope_lines=args.keep_envelope_lines,
        delivered=Delivered(args.state, args.dedup_days),
    )
    server = make_server(args.listen, config)
    log.info("listening on %s, delivering to %s for %s", args.listen, args.lmtp, ", ".join(args.domains))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        config.delivered.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
