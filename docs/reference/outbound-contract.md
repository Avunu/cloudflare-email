---
title: Outbound contract
description: The signed HTTPS request an ERP makes to send a message through the Cloudflare Email relay, its headers and signature, the answers, and how repeats are handled.
order: 3
tags: [sending, hmac, reference]
updated: 2026-12-31
---

This page specifies how a system sends mail through the relay. The Odoo, Frappe and WordPress adapters already implement it. Read it when you debug a refused send, test a relay without an ERP or write a sender for another system.

A tenant sends with the same `secret` the relay signs its deliveries with, so one secret covers both directions and the system holds no Cloudflare API token.

Addresses may be objects (`{"address": "...", "name": "..."}`) or strings. A recipient may also be written as `Name <address>`; the sender may not.

## The request

`POST https://<RELAY_HOST>/send/<SLUG>` sends one message. The body is the JSON request body of Cloudflare's [Email Sending REST API](https://developers.cloudflare.com/email-service/api/send-emails/rest-api/): `from`, `to`, `cc`, `bcc`, `reply_to`, `subject`, `text`, `html`, `headers` and `attachments`. It may be at most 5 MiB.

| Header                    | Value                                                                                                                 |
| ------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `X-Email-Relay-Id`        | 16 to 64 characters of `A-Z`, `a-z`, `0-9`, `_` and `-`. New for each message, and repeated when a request is retried. |
| `X-Email-Relay-Timestamp` | Unix seconds, within 300 seconds of the relay's clock. Take it afresh for every attempt.                              |
| `X-Email-Relay-Signature` | `v1=` followed by the hex HMAC-SHA256 of `"send.<timestamp>.<id>." + body`, keyed with the tenant secret.             |

The sender's domain must be one of the tenant's [`domains`](tenants.md#domains), matched by the same rule as inbound mail, or one of its [`sendDomains`](tenants.md#domains-it-only-sends-from). On a shared relay, this is what stops one tenant from sending as another.

`POST /send/<SLUG>/verify`, signed the same way over an empty body, checks the secret and the relay's sending binding without sending anything. The connection tests in the adapters use it.

## Signing

```python
import hashlib
import hmac

payload = f"send.{timestamp}.{send_id}.".encode() + body
signature = "v1=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
```

Sign the exact bytes you post. The leading `send.` keeps the two directions apart: a signature made for an [inbound delivery](inbound-contract.md) never verifies here, nor the reverse.

The test vector every side pins: key `key`, timestamp `1700000000`, ID `0123456789abcdef` and body `hello` give

```text
v1=5857988a9e1ecc94b4afe14f9486faaf347e04c229f3dca64c0003f40954779a
```

The vector is also kept as data in [`spec/outbound-contract.json`](../../spec/outbound-contract.json), and the suite repository's CI fails when a project's tests stop pinning it.

## The answer

The answer has the shape of Cloudflare's API:

```json
{ "success": false, "errors": [{ "code": "E_SENDER_NOT_ALLOWED", "message": "..." }], "messages": [], "result": null }
```

| Status   | Meaning                                                                                                                                                                                       | Retry?                       |
| -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------- |
| 200      | Email Sending accepted the message.                                                                                                                                                           | No                           |
| 400, 413 | The message is malformed, or over 5 MiB.                                                                                                                                                      | No                           |
| 401      | `E_UNAUTHORIZED`: unknown tenant, bad signature or stale timestamp. The answer never says which.                                                                                              | After fixing the cause       |
| 403      | Nothing from this tenant can be sent: the tenant is disabled (`E_TENANT_DISABLED`), the Worker has no `send_email` binding (`E_SENDING_DISABLED`), or Cloudflare suspended the account.           | After fixing the cause       |
| 422      | This message was refused: its sender is outside the tenant's domains (`E_SENDER_NOT_ALLOWED`), or Cloudflare refused it, with Cloudflare's own `E_` code.                                      | No                           |
| 429, 5xx | A sending limit, a request with this ID still in progress (`E_IN_PROGRESS`, with `Retry-After`), or Email Sending unavailable.                                                                | Yes, with the same ID        |

The Workers binding reports no outcome per recipient, so a success lists every recipient under `result.queued`. This is the one difference from calling Cloudflare's API directly, which can name recipients that bounced permanently or are suppressed.

## Repeating a request

A sender that loses the connection cannot know whether its message went out. Repeat the request with the same `X-Email-Relay-Id`, a fresh timestamp and a new signature. The relay remembers an ID for an hour: a message already sent returns the first answer and is not sent again, and a failed one is tried again.

The relay does not queue outbound mail. If sending fails, the ERP's own mail queue holds the message and decides when to try again. WordPress has no such queue: a failed message stays in the plugin's log, where it can be resent.

## Testing a relay without an ERP

This script runs the check that sends nothing:

```python
import hashlib
import hmac
import time
import urllib.error
import urllib.request
import uuid

URL = "https://<RELAY_HOST>/send/<SLUG>/verify"
SECRET = "<SHARED_SECRET>"
body = b""

timestamp, send_id = str(int(time.time())), uuid.uuid4().hex
payload = f"send.{timestamp}.{send_id}.".encode() + body
digest = hmac.new(SECRET.encode(), payload, hashlib.sha256).hexdigest()

request = urllib.request.Request(URL, data=body, method="POST", headers={
    "User-Agent": "relay-check",
    "X-Email-Relay-Id": send_id,
    "X-Email-Relay-Timestamp": timestamp,
    "X-Email-Relay-Signature": f"v1={digest}",
})
try:
    with urllib.request.urlopen(request) as response:
        print(response.status, response.read().decode())
except urllib.error.HTTPError as error:
    print(error.code, error.read().decode())
```

A 200 lists the tenant's domains. It does not prove that they are onboarded for Email Sending, which only a real message shows.

## Related

- [Inbound contract](inbound-contract.md): the other direction, signed with the same secret.
- [Tenants and secrets](tenants.md): where the secret and the domains are configured.
- [Troubleshooting](../troubleshooting.md#sending-through-the-relay): what each refusal means.
