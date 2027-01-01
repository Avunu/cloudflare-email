---
title: Cloudflare Email
description: Business email without SMTP or IMAP for Frappe, ERPNext, Odoo and WordPress, built on the Cloudflare Email Sending API and a store-first relay Worker.
nav_title: Overview
order: 0
tags: [email, cloudflare, workers]
updated: 2026-12-31
---

Cloudflare Email is a set of four open-source projects that give business systems email without SMTP credentials or IMAP polling. Incoming mail goes through Cloudflare Email Routing to a relay Worker, which stores every message in R2 before it delivers it to the Odoo or Frappe system that owns the recipient's domain as a signed HTTPS request. Those systems send through the same Worker, authenticated with the same secret, and WordPress can send through it too. Without the relay, each of them can call the Cloudflare Email Sending API itself. An outage on your side delays a message instead of losing it.

This site documents the whole suite. Its source is the [cloudflare-email](https://github.com/Avunu/cloudflare-email) repository, which also holds the shared test vectors of the [inbound](reference/inbound-contract.md) and [outbound](reference/outbound-contract.md) contracts and links each project in as a Git submodule. Each project keeps its own repository, releases and issue tracker; the [adapter guides](adapters/README.md) cover connecting each one to the relay.

## The four projects

| Project                                                                           | What it does                                                                                                                                                |
| --------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [email-relay-worker](https://github.com/Avunu/email-relay-worker)         | The Worker: stores each incoming message in R2, delivers it to the right system with signed retries, and sends for the same systems. See [Deploying the relay](deploying-the-relay.md). |
| [cloudflare_email_delivery](https://github.com/Avunu/cloudflare_email_delivery)   | The Frappe and ERPNext adapter: sends through the relay or the API and receives from the relay. See [Frappe and ERPNext](adapters/frappe-erpnext.md).                    |
| [mail_cloudflare](https://github.com/Avunu/mail-addons/tree/18.0/mail_cloudflare) | The Odoo adapter: sends through the relay or the API and receives from the relay. See [Odoo](adapters/odoo.md).                                                          |
| [wordpress-cloudflare-email](https://github.com/Avunu/wordpress-cloudflare-email) | The WordPress plugin: sends every `wp_mail()` message through the relay or the API and keeps a log, outbound only. See [WordPress](adapters/wordpress.md).               |

Which ones you need depends on the system and on whether it must receive mail:

| System                                            | Sending                                               | Receiving                                  |
| ------------------------------------------------- | ----------------------------------------------------- | ------------------------------------------ |
| Odoo 18                                           | `mail_cloudflare`                                     | `mail_cloudflare` plus the relay           |
| Frappe 16 and ERPNext                             | `cloudflare_email_delivery`                           | `cloudflare_email_delivery` plus the relay |
| WordPress                                         | `cloudflare-email` plugin                             | Not supported: the plugin is send-only     |
| Your own mail server (Stalwart, Dovecot, Postfix) | Its own smarthost route to Cloudflare's SMTP endpoint | `cloudflare-email-lmtp` plus the relay     |

## How a message travels

```text
OUTBOUND
  Odoo / Frappe / WordPress
    -> relay Worker: check the signature and the sender's domain
    -> Cloudflare Email Sending
    -> the recipient's mail server

  any of them, without a relay
    -> Cloudflare Email Sending API, with an API token
    -> the recipient's mail server

INBOUND
  sender's mail server
    -> Cloudflare Email Routing ("Send to a Worker")
    -> relay Worker: look up the domain, store the message in R2, queue it
    -> that tenant's Durable Object: signed HTTPS POST to the system
    -> Odoo or Frappe answers; the relay marks the message delivered,
       retries it later, or parks it for an operator
```

The ordering on the inbound path is the point of the design: the message is on disk before anything tries to deliver it. [How the suite works](how-it-works.md) explains each step and the limits to plan around.

## Start here

- **Understand the design first.** Read [How the suite works](how-it-works.md).
- **Stand up the relay.** Follow [Deploying the relay](deploying-the-relay.md), then describe each system as a tenant in [Tenants and secrets](reference/tenants.md).
- **Connect a system.** Pick the [Frappe and ERPNext](adapters/frappe-erpnext.md), [Odoo](adapters/odoo.md), [WordPress](adapters/wordpress.md) or [mail server](adapters/mail-servers.md) guide.
- **Something is not arriving.** Go to [Troubleshooting](troubleshooting.md), which starts from the symptom.
- **Operate a running relay.** The [Ops API reference](reference/ops-api.md) lists every route, row field and log event.
- **Connect another system.** The [Inbound contract](reference/inbound-contract.md) specifies the request the relay sends and the answers it understands; the [Outbound contract](reference/outbound-contract.md) specifies how to send through it.

## What you need

- A Cloudflare account with the domains you send and receive for. Email Routing can only hand mail to a Worker in the same account as the zone, which decides between a shared relay and a dedicated Worker for a client who owns their own Cloudflare account.
- The Workers Paid plan for the relay, because it uses Durable Objects. The Odoo and Frappe adapters also list the Workers Paid plan as a requirement for Email Sending.
- For the adapters: Odoo 18, Frappe 16, or WordPress 7.0 with PHP 8.4 (the versions the projects declare today).

> [!NOTE]
> Cloudflare's own documentation covers onboarding a domain for Email Sending and enabling Email Routing: see the [Cloudflare Email Service documentation](https://developers.cloudflare.com/email-service/). These guides cover the Avunu projects and link to Cloudflare for the rest.

## Need it set up?

Avunu runs this suite for clients as part of managed infrastructure and can wire it into an Odoo, ERPNext or WordPress site: see [avunu.net](https://avunu.net).
