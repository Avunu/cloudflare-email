---
title: Mail servers
description: Run your own mail server, such as Stalwart, Dovecot or Postfix, with no public MX or port 25, receiving through the relay over LMTP and sending through Cloudflare's SMTP endpoint.
order: 4
tags: [lmtp, stalwart, mail-server, adapter]
updated: 2026-12-12
---

A mail server of your own can use Cloudflare for both directions and still accept nothing on port 25:

- **Receiving.** Email Routing hands each message to the relay, which stores it and pushes it to `cloudflare-email-lmtp`, a small receiver in the [cloudflare-email](https://github.com/Avunu/cloudflare-email) repository. The receiver verifies the push and delivers the message to the server's LMTP listener.
- **Sending.** The server relays its outbound queue to Cloudflare's SMTP endpoint. That's ordinary configuration of a smarthost and needs no Avunu code.

This suits a host that already reaches the internet only through a Cloudflare Tunnel or a reverse proxy. Mail clients still need to reach the server for IMAP, JMAP or submission: see [What this does not cover](#what-this-does-not-cover).

## How a message travels

```text
INBOUND
  sender's mail server -> Cloudflare Email Routing -> relay Worker (R2, retries)
    -> signed HTTPS POST through your tunnel or proxy -> cloudflare-email-lmtp
    -> LMTP on the same host -> your mail server's mailboxes

OUTBOUND
  your mail server's queue -> smtp.mx.cloudflare.net:465 (implicit TLS, API token)
    -> the recipient's mail server
```

## Install the receiver

On NixOS, import the module from this repository's flake and point it at the server's LMTP listener:

```nix
{
  inputs.cloudflare-email.url = "github:Avunu/cloudflare-email";
  # in the host's modules:
  imports = [ inputs.cloudflare-email.nixosModules.lmtp ];

  services.cloudflare-email-lmtp = {
    enable = true;
    lmtp = "127.0.0.1:24";              # or a unix socket path
    domains = [ "example.com" ];
    keyFile = "/run/secrets/relay-key";       # at least 32 characters
    secretFile = "/run/secrets/relay-secret"; # at least 32 characters
  };
}
```

The service listens on `/run/cloudflare-email-lmtp/http.sock`, which only members of the `cloudflare-email-lmtp` group can open. It reads the key and the secret as systemd credentials. To reach an LMTP socket owned by another group, list that group in `supplementaryGroups`.

Elsewhere, run the single file `receiver/cloudflare_email_lmtp.py`, which needs only Python 3.11 or later:

```bash
python3 cloudflare_email_lmtp.py --listen 127.0.0.1:8025 --lmtp 127.0.0.1:24 \
  --domain example.com --key-file key --secret-file secret --state delivered.sqlite
```

Generate the key and the secret once, with `openssl rand -hex 32` each. Keep them out of Git.

## Publish the inbound URL

Route `https://<host>/inbound/<key>` to the receiver through whatever already serves the host's HTTPS. With Caddy behind a tunnel:

```caddyfile
handle /inbound/* {
	reverse_proxy unix//run/cloudflare-email-lmtp/http.sock
}
```

Add Caddy's user to the `cloudflare-email-lmtp` group so it can open the socket. Allow at least 26 MiB of request body: Email Routing accepts messages up to 25 MiB.

## Add the server to the relay

1. Add a [tenant](../reference/tenants.md) with `"platform": "lmtp"` and the server's domains. Its `inboundUrl` is `https://<host>/inbound/<key>` and its `secret` is the secret.
2. In each zone's **Email Routing**, route the addresses that have mailboxes to the relay Worker. Prefer explicit addresses over the catch-all, for the reason under [Answers](#answers).
3. Send a message to a routed address. It should appear in the mailbox, and the relay's row should reach `delivered`, with the LMTP server's reply as `remoteRef`.

## Answers

The receiver checks each request in the order the [inbound contract](../reference/inbound-contract.md) asks for, then turns the LMTP server's reply into the relay's answer:

| Situation                                             | Answer | Relay                 |
| ----------------------------------------------------- | ------ | --------------------- |
| Delivered (LMTP 2xx), or a relay id already delivered | 200    | `delivered`           |
| Unknown key in the URL                                | 404    | Parked as `rejected`  |
| Bad signature or stale timestamp                      | 401    | Parked as `rejected`  |
| Recipient domain not in `domains`                     | 422    | Parked as `rejected`  |
| LMTP 5xx, such as an unknown mailbox                  | 422    | Parked as `rejected`  |
| LMTP 4xx, or the LMTP server is unreachable           | 503    | Retried with back-off |

The relay accepted the message at SMTP time, before the mail server ever saw it, so a 5xx from LMTP cannot bounce back to the sender. The row is parked for an operator instead. Routing only the addresses that exist lets Email Routing refuse the rest while the sender is still connected.

Each delivered relay id is kept for 30 days in the `--state` file, so a retry after a lost answer does not deliver a message twice. The receiver removes the `Delivered-To` and `Return-Path` lines the relay prepends, because the mail server writes its own from the LMTP envelope. Pass `--keep-envelope-lines` to keep them.

## Configure the mail server

**Trust.** Every message arrives over LMTP from the host itself, so checks that look at the connecting address mean nothing for it: SPF, reverse DNS, IP reputation and DMARC built on SPF. Turn those off for the LMTP listener. In Stalwart, write the sender-authentication settings as expressions on the `listener` or `remote_ip` variable. Email Routing puts its own verdict in the message as an `Authentication-Results` header with the authserv-id `mx.cloudflare.net`. Trust only the first header with that authserv-id, as [Cloudflare's guidance](https://developers.cloudflare.com/email-service/api/route-emails/email-handler/) says. DKIM verification still works, because the relay never changes a message's bytes.

**Sending.** Add a smarthost route for all outbound mail:

| Setting  | Value                                                              |
| -------- | ------------------------------------------------------------------ |
| Host     | `smtp.mx.cloudflare.net`                                           |
| Port     | 465, implicit TLS. Cloudflare offers no STARTTLS and no port 587   |
| Username | `api_token`, literally                                             |
| Password | A Cloudflare API token with the **Email Sending: Edit** permission |

Every sending domain must be onboarded for Email Sending. Cloudflare signs outbound mail with DKIM itself, so turn off the server's own DKIM signing on this route. The server still queues, retries and writes delivery status notifications for anything Cloudflare refuses while the connection is open.

## Limits

- **Size.** 25 MiB per message, in both directions.
- **Recipients.** 50 per message, and 50 `RCPT TO` per SMTP session.
- **Quota.** New accounts start with a small daily quota that grows over time. Once it is spent, Cloudflare answers `451 4.7.1` and the server's queue retries.
- **Headers Cloudflare controls.** Cloudflare sets `Return-Path` to its own bounce processor and generates the `Message-ID`. Bounces that arrive after Cloudflare accepted a message therefore go to Cloudflare, not to your server.
- **Product status.** Email Sending is in beta.

Cloudflare's [limits page](https://developers.cloudflare.com/email-service/platform/limits/) is the authority on the current numbers.

## What this does not cover

Mail clients connect to the server, not through Cloudflare. A tunnel carries HTTPS, so webmail, JMAP and CalDAV can go through it. IMAP (993) and SMTP submission (465 or 587) cannot, and need another way in: a public address with those ports open, or a VPN.

## Related

- [Inbound contract](../reference/inbound-contract.md): the request the receiver verifies.
- [Tenants and secrets](../reference/tenants.md): where `inboundUrl` and `secret` go.
- [Troubleshooting](../troubleshooting.md): relay-side symptoms and the ops API.
