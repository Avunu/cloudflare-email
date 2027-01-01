---
title: Odoo
description: Connect an Odoo 18 database running mail_cloudflare to the relay, and check both directions end to end.
order: 2
tags: [odoo, adapter]
updated: 2026-12-31
---

The [mail_cloudflare](https://github.com/Avunu/mail-addons/tree/18.0/mail_cloudflare) module, part of [mail-addons](https://github.com/Avunu/mail-addons), sends Odoo mail through the relay, or straight through the Cloudflare Email Sending API, and receives it from the relay as a signed webhook. This page covers the part that spans both projects: connecting a database to the relay and checking that mail arrives. The module's [own documentation](https://docs.avunu.net/mail-addons/docs/mail-cloudflare/) is the authority for installing it, configuring the outgoing and incoming mail servers, the status codes it answers and its limitations.

## Before you connect

- The company's alias domain (_Settings > General > Discuss > Alias Domain_) is the domain you will route, so `catchall@`, `bounce@` and `notifications@` exist on it.
- `web.base.url` is the database's public `https://` address and is frozen with `web.base.url.freeze`. The webhook URL is built from it.
- On a host that serves several databases, `dbfilter` or `db_name` picks the database from the request. A `?db=` redirect would drop the POST body.

## Connect the database to the relay

1. Create an incoming mail server of type **Cloudflare Email Worker** and click _Test & Confirm_. The form shows the **Webhook URL** and **Webhook Secret**.
2. Add the database to the relay as a [tenant](../reference/tenants.md) with `"platform": "odoo"` and the alias domain. The URL becomes `inboundUrl` and the secret becomes `secret` in its `TENANT_<SLUG>` secret. The URL has the shape `https://<odoo>/mail_cloudflare/inbound/<key>`.
3. In the zone's **Email Routing**, send the alias domain's addresses (or the catch-all) to the relay Worker.

> [!WARNING]
> The webhook URL embeds the server's key, and the secret signs every delivery. Treat both as credentials.

## Send through the relay

The relay must have [sending turned on](../deploying-the-relay.md#turn-on-sending).

1. On the outgoing mail server, set **Authenticate with** to _Cloudflare Email Sending_ and **FROM Filtering** to the onboarded domain.
2. Set **Relay Send URL** to `https://<RELAY_HOST>/send/<SLUG>` and **Relay Incoming Server** to the incoming server above, whose secret signs what is sent. It is filled in for you when there is only one.
3. Click _Test Connection_. It checks the secret with the relay and sends nothing.

Without a **Relay Send URL**, the server needs a Cloudflare account ID and API token and calls the API itself.

## Rotating the secret

_Regenerate Secret_ changes the secret and keeps the URL, so only the tenant's secret needs updating. Requests signed with the old secret are refused from that moment and park as `rejected` on the relay, where they can be [retried in bulk](../reference/ops-api.md) once the secret matches. Mail sent through the relay fails with a 401 in the same period.

## Check it end to end

1. Send a message to a routed address and watch for a new record or a chatter reply. The relay's row should reach `delivered` with the record's ID as `remoteRef` ([ops API](../reference/ops-api.md)).
2. To test Odoo on its own, post a signed request with the script in the [Inbound contract](../reference/inbound-contract.md), using the Webhook URL and Webhook Secret from the server form. A 422 means no alias matched and the server has no fallback model, which is the correct answer for an unknown address. The same `Message-ID` sent twice answers 200 with a `null` `remote_ref` the second time.
3. Relay-side symptoms are in [Troubleshooting](../troubleshooting.md).

## Related

- [Adapters overview](README.md): the steps every adapter shares.
- [Inbound contract](../reference/inbound-contract.md) and [Outbound contract](../reference/outbound-contract.md): the requests in each direction.
