"""Tests for cloudflare_email_lmtp, against a fake LMTP server. Standard library only:

    python3 -m unittest -v test_cloudflare_email_lmtp
"""

from __future__ import annotations

import json
import logging
import socketserver
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import cloudflare_email_lmtp as rx

SPEC = Path(__file__).resolve().parent.parent / "spec" / "inbound-contract.json"
KEY = "k" * 40
SECRET = "s" * 40


class FakeLMTP(socketserver.ThreadingTCPServer):
    """Speaks just enough LMTP: LHLO, MAIL, RCPT, DATA, RSET, QUIT. `answers` overrides the reply to a
    command (by its first word); `messages` records what DATA received."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, extensions=("8BITMIME", "SMTPUTF8")):
        self.answers: dict[str, str] = {}
        self.messages: list[dict] = []
        self.extensions = extensions
        super().__init__(("127.0.0.1", 0), FakeLMTPHandler)


class FakeLMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        server: FakeLMTP = self.server  # type: ignore[assignment]
        self.wfile.write(b"220 fake LMTP\r\n")
        envelope = {"from": None, "to": []}
        while line := self.rfile.readline():
            verb = line.split(b" ", 1)[0].split(b":", 1)[0].strip().upper().decode()
            if verb in server.answers:
                self.wfile.write(server.answers[verb].encode() + b"\r\n")
                continue
            if verb == "LHLO":
                lines = ["250-fake", *[f"250-{ext}" for ext in server.extensions], "250 PIPELINING"]
                self.wfile.write(("\r\n".join(lines) + "\r\n").encode())
            elif verb == "MAIL":
                envelope["from"] = line.decode("utf-8").split(":", 1)[1].strip()
                self.wfile.write(b"250 2.1.0 OK\r\n")
            elif verb == "RCPT":
                envelope["to"].append(line.decode("utf-8").split(":", 1)[1].strip())
                self.wfile.write(b"250 2.1.5 OK\r\n")
            elif verb == "DATA":
                self.wfile.write(b"354 go ahead\r\n")
                data = b""
                while (chunk := self.rfile.readline()) != b".\r\n":
                    data += chunk
                server.messages.append({**envelope, "data": data})
                self.wfile.write(b"250 2.0.0 <queued-1> accepted\r\n")
            elif verb == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 OK\r\n")


def message(body: bytes = b"Hello.\r\n", to="alice@example.com", sender="bob@example.org") -> bytes:
    return_path = "<>" if sender == "" else f"<{sender}>"
    return (
        f"Delivered-To: {to}\r\nReturn-Path: {return_path}\r\n".encode()
        + f"From: {sender or 'MAILER-DAEMON@example.org'}\r\nTo: {to}\r\nSubject: hi\r\n\r\n".encode()
        + body
    )


class ContractTest(unittest.TestCase):
    def test_shared_vectors(self):
        for vector in json.loads(SPEC.read_text())["signature"]:
            with self.subTest(vector["name"]):
                got = rx.sign(vector["secret"], vector["timestamp"], vector["body"].encode())
                self.assertEqual(got, vector["signature"])

    def test_verify_window(self):
        sig = rx.sign("key", "1700000000", b"hello")
        self.assertTrue(rx.verify("key", "1700000000", sig, b"hello", now=1700000300))
        self.assertFalse(rx.verify("key", "1700000000", sig, b"hello", now=1700000301))
        self.assertFalse(rx.verify("key", "1700000000", sig, b"hello!", now=1700000000))
        self.assertFalse(rx.verify("key", "-1", sig, b"hello", now=1700000000))
        self.assertFalse(rx.verify("key", None, sig, b"hello", now=1700000000))

    def test_domains(self):
        self.assertTrue(rx.domain_matches("a@Example.COM", ["example.com"]))
        self.assertFalse(rx.domain_matches("a@sub.example.com", ["example.com"]))
        self.assertTrue(rx.domain_matches("a@sub.example.com", ["*.example.com"]))
        self.assertFalse(rx.domain_matches("a@example.com", ["*.example.com"]))
        self.assertFalse(rx.domain_matches("a@badexample.com", ["*.example.com"]))
        self.assertFalse(rx.domain_matches("nodomain", ["example.com"]))

    def test_envelope_decoding(self):
        self.assertEqual(rx.envelope_value("j%C3%BCrgen@example.com"), "jürgen@example.com")
        self.assertEqual(rx.envelope_value("100%25@example.com"), "100%@example.com")

    def test_strip_only_the_relays_lines(self):
        raw = message()
        self.assertTrue(rx.strip_envelope_lines(raw, "alice@example.com", "bob@example.org").startswith(b"From: "))
        self.assertEqual(rx.strip_envelope_lines(raw, "carol@example.com", "bob@example.org"), raw)
        bounce = message(sender="")
        self.assertTrue(rx.strip_envelope_lines(bounce, "alice@example.com", "").startswith(b"From: "))


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.lmtp = FakeLMTP()
        threading.Thread(target=self.lmtp.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.now = time.time()
        self.config = rx.Config(
            key=KEY,
            secret=SECRET,
            lmtp=f"127.0.0.1:{self.lmtp.server_address[1]}",
            domains=["example.com", "*.example.net"],
            timeout=5,
            delivered=rx.Delivered(Path(self.tmp.name) / "state.sqlite", 30),
            clock=lambda: self.now,
        )
        self.server = rx.make_server("127.0.0.1:0", self.config)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.lmtp.shutdown()
        self.lmtp.server_close()
        self.config.delivered.close()
        self.tmp.cleanup()

    def post(self, body: bytes, *, to="alice@example.com", sender="bob@example.org", relay_id="01J0TEST",
             key=KEY, secret=SECRET, timestamp=None) -> tuple[int, dict]:
        timestamp = timestamp or str(int(self.now))
        headers = {
            "Content-Type": "message/rfc822",
            "X-Email-Relay-Id": relay_id,
            "X-Email-Relay-Timestamp": timestamp,
            "X-Email-Relay-Signature": rx.sign(secret, timestamp, body),
            "X-Email-Relay-Envelope-From": sender,
            "X-Email-Relay-Envelope-To": to,
        }
        request = urllib.request.Request(f"{self.base}/inbound/{key}", data=body, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def test_delivers_without_the_relays_lines(self):
        status, answer = self.post(message())
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["id"], "01J0TEST")
        self.assertIn("accepted", answer["remote_ref"])
        [got] = self.lmtp.messages
        self.assertEqual(got["from"], "<bob@example.org>")
        self.assertEqual(got["to"], ["<alice@example.com>"])
        self.assertTrue(got["data"].startswith(b"From: bob@example.org\r\n"))

    def test_bounce_has_null_sender(self):
        status, _ = self.post(message(sender=""), sender="")
        self.assertEqual(status, 200)
        self.assertEqual(self.lmtp.messages[0]["from"], "<>")

    def test_retry_is_not_delivered_twice(self):
        self.assertEqual(self.post(message())[0], 200)
        status, answer = self.post(message())
        self.assertEqual(status, 200)
        self.assertEqual(len(self.lmtp.messages), 1)
        self.assertIn("accepted", answer["remote_ref"])

    def test_wrong_key_is_404(self):
        self.assertEqual(self.post(message(), key="x" * 40)[0], 404)

    def test_bad_signature_is_401(self):
        self.assertEqual(self.post(message(), secret="t" * 40)[0], 401)

    def test_stale_timestamp_is_401(self):
        self.assertEqual(self.post(message(), timestamp=str(int(self.now) - 301))[0], 401)

    def test_foreign_domain_is_422(self):
        status, answer = self.post(message(to="alice@other.example"), to="alice@other.example")
        self.assertEqual(status, 422)
        self.assertEqual(self.lmtp.messages, [])
        self.assertFalse(answer["ok"])

    def test_wildcard_domain(self):
        self.assertEqual(self.post(message(to="a@mail.example.net"), to="a@mail.example.net")[0], 200)

    def test_temporary_lmtp_failure_is_503_and_retryable(self):
        self.lmtp.answers["RCPT"] = "452 4.2.2 mailbox full"
        status, answer = self.post(message())
        self.assertEqual(status, 503)
        self.assertIn("452", answer["error"])
        del self.lmtp.answers["RCPT"]
        self.assertEqual(self.post(message())[0], 200)

    def test_permanent_lmtp_failure_is_422(self):
        self.lmtp.answers["RCPT"] = "550 5.1.1 no such user"
        status, answer = self.post(message())
        self.assertEqual(status, 422)
        self.assertIn("550", answer["error"])

    def test_unreachable_lmtp_is_503(self):
        self.config.lmtp = "127.0.0.1:1"
        self.assertEqual(self.post(message())[0], 503)

    def test_8bit_body_is_declared(self):
        status, _ = self.post(message(body="Grüße\r\n".encode()))
        self.assertEqual(status, 200)

    def test_non_ascii_recipient_needs_smtputf8(self):
        to = "jürgen@example.com"
        body = message(to=to)
        status, _ = self.post(body, to="j%C3%BCrgen@example.com")
        self.assertEqual(status, 200)
        self.assertEqual(self.lmtp.messages[0]["to"], ["<jürgen@example.com>"])
        self.assertTrue(self.lmtp.messages[0]["data"].startswith(b"From: "))

    def test_health(self):
        with urllib.request.urlopen(f"{self.base}/health", timeout=5) as response:
            self.assertEqual(json.loads(response.read())["ok"], True)


class UnixSocketTest(unittest.TestCase):
    def test_listens_on_a_unix_socket(self):
        import http.client
        import socket

        with tempfile.TemporaryDirectory() as tmp:
            path = f"{tmp}/rx.sock"
            config = rx.Config(key=KEY, secret=SECRET, lmtp="127.0.0.1:1", domains=["example.com"])
            server = rx.make_server(path, config)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                conn = http.client.HTTPConnection("localhost")
                conn.sock = socket.socket(socket.AF_UNIX)
                conn.sock.connect(path)
                conn.request("GET", "/health")
                self.assertEqual(conn.getresponse().status, 200)
            finally:
                server.shutdown()
                server.server_close()
                config.delivered.close()


def setUpModule():
    logging.disable(logging.CRITICAL)


if __name__ == "__main__":
    unittest.main()
