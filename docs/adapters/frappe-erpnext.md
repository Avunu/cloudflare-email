---
title: Frappe and ERPNext
description: Connect a Frappe or ERPNext site running cloudflare_email_delivery to the relay, and check both directions end to end.
order: 1
tags: [frappe, erpnext, adapter]
updated: 2026-12-31
---

The [cloudflare_email_delivery](https://github.com/Avunu/cloudflare_email_delivery) app sends Frappe and ERPNext mail through the relay, or straight through the Cloudflare Email Sending API, and receives it from the relay as a signed webhook. This page covers the part that spans both projects: connecting a site to the relay and checking that mail arrives. The app's own documentation is the authority for installing and configuring it:

- [Install](https://docs.avunu.net/cloudflare-email-delivery/docs/install/) the app, then [set up sending](https://docs.avunu.net/cloudflare-email-delivery/docs/sending/) on an Email Domain and an Email Account.
- [Turn on receiving](https://docs.avunu.net/cloudflare-email-delivery/docs/receiving/) on the Email Account. Set the site's `host_name` to its public https address first: the webhook URL is built from it.
- The [webhook](https://docs.avunu.net/cloudflare-email-delivery/docs/webhook/) page describes how the app answers the relay, status code by status code.

## Connect the site to the relay

1. On the saved Email Account, use **Copy Webhook URL** and **Copy Webhook Secret** (System Manager only).
2. Add the site to the relay as a [tenant](../reference/tenants.md) with `"platform": "frappe"` and the domains whose mail it should receive. The URL becomes `inboundUrl` and the secret becomes `secret` in its `TENANT_<SLUG>` secret. The URL has the shape `https://<site>/api/method/cloudflare_email_delivery.api.inbound?key=<key>`.
3. In the zone's **Email Routing**, send the addresses (or the catch-all) to the relay Worker.

> [!WARNING]
> The webhook URL embeds a per-account key, and the secret signs every delivery. Treat both as credentials.

## Send through the relay

The relay must have [sending turned on](../deploying-the-relay.md#turn-on-sending).

1. On the Email Domain, tick **Send via Cloudflare** and set **Relay Send URL** to `https://<RELAY_HOST>/send/<SLUG>`.
2. Save. Saving checks the domain's webhook secret with the relay and sends nothing.

Without a **Relay Send URL**, the domain needs a Cloudflare account ID and API token and calls the API itself.

## Rotating the secret

**Regenerate Webhook Secret** changes the secret and keeps the URL, so only the tenant's secret needs updating. Until it is, deliveries are answered 401 and park as `rejected` on the relay, where they can be [retried in bulk](../reference/ops-api.md) once the secret matches. Mail sent through the relay fails with a 401 in the same period.

## Check it end to end

1. Send a message to a routed address. A Communication should appear on the Email Account's _Append To_ document type, and the relay's row should reach `delivered` with the Communication's name as `remoteRef` ([ops API](../reference/ops-api.md)).
2. If nothing arrives, separate the two sides: post a signed test message straight to the webhook with the script in the [Inbound contract](../reference/inbound-contract.md). Use an address on the Email Account's domain as the envelope recipient, or the app answers 422.
3. A row parked as `rejected` carries the site's answer. Match it against the app's [webhook](https://docs.avunu.net/cloudflare-email-delivery/docs/webhook/) page and its [troubleshooting](https://docs.avunu.net/cloudflare-email-delivery/docs/troubleshooting/) page; relay-side symptoms are in [Troubleshooting](../troubleshooting.md).

## Related

- [Adapters overview](README.md): the steps every adapter shares.
- [How replies thread](https://docs.avunu.net/cloudflare-email-delivery/docs/threading/) when Cloudflare rewrites the `Message-ID`.
- [Inbound contract](../reference/inbound-contract.md) and [Outbound contract](../reference/outbound-contract.md): the requests in each direction.
