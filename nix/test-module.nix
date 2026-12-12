# The NixOS module end to end: a signed push over the unix socket reaches an LMTP server on a unix
# socket of its own group, with the key and secret read as systemd credentials. The LMTP server is
# aiosmtpd, which writes each message to a file; the receiver's own logic is covered by its unit
# tests, run when the package builds.
self:
{ pkgs, ... }:
let
  key = "k0123456789abcdef0123456789abcdef";
  secret = "s0123456789abcdef0123456789abcdef";
  fakeLmtp =
    pkgs.writers.writePython3 "fake-lmtp" { libraries = [ pkgs.python3Packages.aiosmtpd ]; }
      ''
        import os
        import pathlib
        import threading

        from aiosmtpd.controller import UnixSocketController
        from aiosmtpd.lmtp import LMTP


        class Save:
            async def handle_DATA(self, server, session, envelope):
                out = pathlib.Path("/var/lib/fake-lmtp")
                n = len(list(out.glob("*.eml")))
                (out / f"{n}.eml").write_bytes(envelope.original_content)
                (out / f"{n}.env").write_text(
                    f"{envelope.mail_from}\n{' '.join(envelope.rcpt_tos)}\n"
                )
                return "250 2.0.0 saved"


        class LMTPController(UnixSocketController):
            def factory(self):
                return LMTP(self.handler)


        path = "/run/fake-lmtp/lmtp.sock"
        controller = LMTPController(Save(), unix_socket=path)
        controller.start()
        os.chmod(path, 0o660)
        threading.Event().wait()
      '';
in
{
  name = "cloudflare-email-lmtp-module";

  nodes.machine = {
    imports = [ self.nixosModules.lmtp ];

    users.groups.fakelmtp = { };
    systemd.services.fake-lmtp = {
      wantedBy = [ "multi-user.target" ];
      before = [ "cloudflare-email-lmtp.service" ];
      serviceConfig = {
        ExecStart = fakeLmtp;
        DynamicUser = true;
        Group = "fakelmtp";
        RuntimeDirectory = "fake-lmtp";
        RuntimeDirectoryMode = "0750";
        StateDirectory = "fake-lmtp";
      };
    };

    services.cloudflare-email-lmtp = {
      enable = true;
      lmtp = "/run/fake-lmtp/lmtp.sock";
      supplementaryGroups = [ "fakelmtp" ];
      domains = [ "example.com" ];
      keyFile = pkgs.writeText "key" key;
      secretFile = pkgs.writeText "secret" secret;
    };

    environment.systemPackages = [ pkgs.curl ];
  };

  testScript = ''
    import base64, hashlib, hmac, time

    KEY = "${key}"
    SECRET = "${secret}"
    SOCK = "/run/cloudflare-email-lmtp/http.sock"

    def push(body, to, relay_id, key=KEY, secret=SECRET):
        ts = str(int(time.time()))
        sig = "v1=" + hmac.new(secret.encode(), f"{ts}.".encode() + body.encode(), hashlib.sha256).hexdigest()
        machine.succeed(f"echo {base64.b64encode(body.encode()).decode()} | base64 -d > /tmp/body")
        return machine.succeed(
            f"curl -s -o /tmp/answer -w '%{{http_code}}' --unix-socket {SOCK} "
            f"-H 'Content-Type: message/rfc822' -H 'X-Email-Relay-Id: {relay_id}' "
            f"-H 'X-Email-Relay-Timestamp: {ts}' -H 'X-Email-Relay-Signature: {sig}' "
            f"-H 'X-Email-Relay-Envelope-From: bob@example.org' -H 'X-Email-Relay-Envelope-To: {to}' "
            f"--data-binary @/tmp/body http://localhost/inbound/{key}"
        ).strip()

    machine.wait_for_unit("fake-lmtp.service")
    machine.wait_for_unit("cloudflare-email-lmtp.service")
    machine.wait_for_file(SOCK)
    machine.wait_for_file("/run/fake-lmtp/lmtp.sock")

    with subtest("the socket belongs to the service's group, not to everyone"):
        machine.succeed(f"stat -c '%a %G' {SOCK} | grep -x '660 cloudflare-email-lmtp'")

    body = (
        "Delivered-To: alice@example.com\r\nReturn-Path: <bob@example.org>\r\n"
        "From: bob@example.org\r\nTo: alice@example.com\r\nSubject: hi\r\n\r\nHello.\r\n"
    )

    with subtest("a signed push is delivered over LMTP, without the relay's envelope lines"):
        assert push(body, "alice@example.com", "01JTEST1") == "200", machine.succeed("cat /tmp/answer")
        machine.succeed("grep -q 'saved' /tmp/answer")
        eml = machine.succeed("cat /var/lib/fake-lmtp/0.eml")
        assert eml.startswith("From: bob@example.org"), eml
        machine.succeed("grep -qx 'bob@example.org' /var/lib/fake-lmtp/0.env")
        machine.succeed("grep -qx 'alice@example.com' <(sed -n 2p /var/lib/fake-lmtp/0.env)")

    with subtest("a retry of the same relay id is answered without a second delivery"):
        assert push(body, "alice@example.com", "01JTEST1") == "200"
        machine.fail("test -e /var/lib/fake-lmtp/1.eml")

    with subtest("the delivered ids survive a restart"):
        machine.succeed("systemctl restart cloudflare-email-lmtp.service")
        machine.wait_for_file(SOCK)
        assert push(body, "alice@example.com", "01JTEST1") == "200"
        machine.fail("test -e /var/lib/fake-lmtp/1.eml")

    with subtest("wrong key, wrong secret and a foreign domain are refused"):
        assert push(body, "alice@example.com", "01JTEST2", key="x" * 33) == "404"
        assert push(body, "alice@example.com", "01JTEST3", secret="x" * 33) == "401"
        assert push(body, "alice@other.example", "01JTEST4") == "422"
        machine.fail("test -e /var/lib/fake-lmtp/1.eml")

    with subtest("an LMTP server that is down makes the relay retry"):
        machine.succeed("systemctl stop fake-lmtp.service")
        assert push(body, "alice@example.com", "01JTEST5") == "503"
        machine.succeed("systemctl start fake-lmtp.service")
        machine.wait_for_file("/run/fake-lmtp/lmtp.sock")
        assert push(body, "alice@example.com", "01JTEST5") == "200"
        machine.succeed("test -e /var/lib/fake-lmtp/1.eml")
  '';
}
