---
title: Adapters
description: The Frappe and ERPNext app, the Odoo module and the WordPress plugin that connect a system to Cloudflare Email, and how each one fits with the relay.
order: 0
tags: [adapters, frappe, odoo, wordpress]
updated: 2026-12-31
---

An adapter is the part of the suite that lives inside your business system. It does two jobs, and only the first one is mandatory:

- **Send.** It replaces the system's SMTP connection with signed requests to the [relay](../deploying-the-relay.md), using the secret it also receives with, or with calls to the Cloudflare Email Sending API, using an account ID and an API token.
- **Receive.** It exposes a signed webhook that the [relay](../deploying-the-relay.md) posts incoming mail to, and feeds each message into the system's own inbound mail path.

Each adapter is its own open-source project with its own repository, releases, issue tracker and documentation. The guides in this section cover connecting each one to the relay; the adapter's own documentation is the authority for installing and configuring it.

| System                | Adapter                                                                                 | Sends              | Receives | Guide                                   |
| --------------------- | --------------------------------------------------------------------------------------- | ------------------ | -------- | --------------------------------------- |
| Frappe 16 and ERPNext | [cloudflare_email_delivery](https://github.com/Avunu/cloudflare_email_delivery)         | Yes                | Yes      | [Frappe and ERPNext](frappe-erpnext.md) |
| Odoo 18               | [mail_cloudflare](https://github.com/Avunu/mail-addons/tree/18.0/mail_cloudflare)       | Yes                | Yes      | [Odoo](odoo.md)                         |
| WordPress 7.0         | [wordpress-cloudflare-email](https://github.com/Avunu/wordpress-cloudflare-email)       | Yes                | No       | [WordPress](wordpress.md)               |
| A mail server         | cloudflare-email-lmtp, in [cloudflare-email](https://github.com/Avunu/cloudflare-email) | Its own SMTP relay | Yes      | [Mail servers](mail-servers.md)         |

## Connecting a system, end to end

The steps are the same for Odoo and Frappe. WordPress only sends: after onboarding its domain, follow [Send through the relay](wordpress.md#send-through-the-relay).

1. **Cloudflare.** Onboard every sending domain for Email Sending, in the relay's account. Cloudflare adds the bounce, SPF, DKIM and DMARC records when you onboard a domain, so deliverability is managed in one place.
2. **Adapter, receiving.** Create the incoming side. The adapter generates a **webhook URL**, which carries a per-server key, and a **webhook secret**.
3. **Relay.** Add the system as a [tenant](../reference/tenants.md): a row in `tenants.json` with its domains, and a `TENANT_<SLUG>` secret holding the webhook URL as `inboundUrl` and the webhook secret as `secret`. Redeploy for the row; the secret needs no redeploy.
4. **Routing.** In the zone's Email Routing, send the addresses (or the catch-all) to the relay Worker.
5. **Test receiving.** Send a message to a routed address and watch its row reach `delivered` in the [ops API](../reference/ops-api.md).
6. **Adapter, sending.** Put the **Relay Send URL**, `https://<RELAY_HOST>/send/<SLUG>`, into the outgoing mail server in Odoo or the Email Domain in Frappe. It signs with the webhook secret from step 2, so there is nothing else to enter.
7. **Test sending.** Check the connection and send a test message, as described in the adapter's guide.

### Sending without the relay

A system that has no relay, or keeps its own credentials, calls Cloudflare's API itself. After onboarding the domain, create an API token with the **Email Sending: Edit** permission and put it into the adapter with the Cloudflare account ID: the outgoing mail server in Odoo, the Email Domain in Frappe, or two constants in `wp-config.php` for WordPress.

### Moving an ERP from an API token to the relay

Receiving must already work, or at least the tenant and its secret must exist on the relay. Fill in the **Relay Send URL**, run the connection test and send a message. Then revoke the API token in Cloudflare if nothing else uses it. Clearing the field goes back to the API.

> [!IMPORTANT]
> The webhook URL embeds a key and the secret signs every delivery. Treat both as credentials: do not paste them into tickets, chat or Git.

## What the adapters have in common

- **Headers.** Cloudflare allows a closed list of headers plus anything starting with `X-`. The Odoo and Frappe adapters pass the threading headers, the `List-*` headers, `Precedence`, `Auto-Submitted` and the `X-*` headers, and drop the rest, because one disallowed header fails the whole request. The WordPress plugin sends custom headers as given.
- **Reply threading.** Cloudflare replaces the `Message-ID` of outbound mail. Odoo and Frappe add their own ID to `References`, and replies thread because mainstream mail clients copy `References` into a reply.
- **Limits.** 5 MiB per encoded message and 50 recipients (To, Cc and Bcc combined). The Odoo and Frappe adapters also enforce 20 custom headers of at most 2,048 bytes each and 16 KB in total. The numbers and the messages you see are in [Troubleshooting](../troubleshooting.md).
- **No async bounces.** Bounces for mail that Cloudflare accepted go to a Cloudflare-controlled address and never reach the ERP. Only recipients Cloudflare rejects at send time are reported back, and through the relay not one by one.
- **Licences.** The relay, the Frappe app and the WordPress plugin are MIT licensed. The Odoo module declares AGPL-3 in its manifest.
