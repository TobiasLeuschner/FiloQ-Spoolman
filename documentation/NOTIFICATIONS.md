# Notifications

FiloQ Spoolman watches your inventory and tells you when something needs attention. Every
notification appears in the web client (bell in the top bar, page *Notifications*) and in the FiloQ
app (*More → Server notifications*). Administrators can additionally send them to other channels:
a webhook, ntfy, Gotify, Discord, Telegram, e-mail or Home Assistant.

No cloud service is involved: the server sends directly to the channels you configure.

## What is reported

| Event | Severity | Kind | When |
| --- | --- | --- | --- |
| `low_stock` | warning | condition | A filament's stock (all its active spools) is below its minimum stock. The minimum is the filament's extra field `filoq_min_stock`, the same field the FiloQ app uses for its restock list. |
| `spool_low` | info | condition | A spool has less than its nearly-empty threshold left (see [Thresholds](#thresholds)). |
| `spool_empty` | info | condition | A spool is used up but not archived. |
| `stocktake_due` | info | condition | A location's stocktake interval has passed. |
| `drying_due` | info | condition | A spool's last drying (extra field `filoq_last_dried`) is longer ago than its material's drying interval (setting `drying_intervals`, weeks per material; the app's defaults when empty). |
| `weight_deviation` | warning | event | A scale reading cannot be right: more than `weight_deviation_tolerance` (default 20 g) above the expected gross weight (filament does not grow back), or below the empty spool's weight. The reading is still applied. |
| `update_available` | info | condition | A newer FiloQ Spoolman release exists (only with `SPOOLMAN_UPDATE_CHECK` on). |
| `backup_succeeded` | info | event | A backup was made. |
| `backup_failed` | error | event | A backup failed, or a copy to a backup target failed. |
| `integration_failed` | error | event | A notification channel gave up after its retries. Sent to the *other* channels. |
| `workflow` | chosen per step | event | A workflow's *Notification* step (see [WORKFLOWS.md](WORKFLOWS.md)). Title and message are the workflow's; the step can choose the channels. |
| `workflow_failed` | error | event | A workflow failed, if its option *Notify when it fails* is on. |

A **condition** is reported once when it starts, stays *active* while it holds and is resolved when
it clears (the spool is refilled, archived or deleted). Only then can it be reported again. So a
nearly empty spool produces one notification, not one every five minutes. Conditions are checked
every five minutes and shortly after any spool change.

An **event** is reported when it happens.

The very first check after installing does not send anything to channels: it would otherwise
announce every spool that has been nearly empty for months. Those notifications only appear in
the web client and the app.

## Settings

*Notifications → Server* in the web client (administrators):

| Setting | Default | |
| --- | --- | --- |
| Events | all on | Switch event types off for everyone (`notification_events`). |
| Language | English | Language of texts sent to channels (`notification_language`, `en` or `de`). The web client and the app always show texts in their own language. |
| Time zone | UTC | For the daily digest and the backup schedule (`notification_time_zone`). |
| Keep notifications | 90 days | Older notifications whose condition no longer holds are deleted (`notification_retention_days`). |
| Nearly empty below | 100 g | Global threshold (`low_spool_threshold`). |
| Weight tolerance | 20 g | For `weight_deviation`. |

*Notifications → Preferences* (every signed-in user): which events this user does not want to see.
Muted events are hidden from the user's list and unread count; channels are not affected.

### Thresholds
A spool is nearly empty below its threshold. The first one that exists wins:

1. the spool's own threshold,
2. its filament's,
3. its material's (e.g. all `TPU`),
4. the global setting.

Set them under *Notifications → Thresholds* or with `PUT /api/v1/notification/thresholds`
(`edit` level). The statistics use the same thresholds, so a spool is nearly empty in both or in
neither.

## Channels

*Notifications → Channels* (administrators only). Each channel has:

* **Events**: all, or a selection.
* **Minimum severity**: info, warning or error.
* **Mode**: *instant*, or *daily digest* at a chosen hour (in the notification time zone): one
  message listing everything since the last digest.
* **Test**: sends a test message right away and shows the answer.

| Provider | Fields (secret ones in bold) |
| --- | --- |
| Webhook | URL, method (POST/PUT), **Authorization header**, **signing secret** |
| ntfy | server URL (default https://ntfy.sh), topic, **access token** or username and **password** |
| Gotify | server URL, **app token** |
| Discord | **webhook URL** (discord.com only) |
| Telegram | **bot token**, chat id, API URL (default https://api.telegram.org) |
| E-mail (SMTP) | host, port (587), security (STARTTLS, TLS, none), username, **password**, from, to (one or more) |
| Home Assistant | URL, **long-lived access token**, mode: persistent notification, a `notify` service, or an event `filoq_spoolman_notification` |

ntfy and Gotify priorities follow the severity (info → default/4, warning → high/6, error →
urgent/8).

### Webhook payload

```json
{
  "source": "filoq-spoolman",
  "notification_id": 42,
  "event": "spool_low",
  "severity": "info",
  "title": "Spool #12 is nearly empty",
  "message": "Prusament PLA Galaxy Black: 83 g left (threshold 100 g).",
  "created": "2026-11-18T22:44:21Z",
  "link": "https://spoolman.example/?sel=spool:12",
  "data": {"spool_id": 12, "filament": "Prusament PLA Galaxy Black", "remaining": 83.2, "threshold": 100.0}
}
```

With a signing secret, the request carries `X-FiloQ-Signature: sha256=<hex>`, the HMAC-SHA256 of
the raw body with the secret. Compare it in constant time before trusting the request.
`link` points to the spool, filament or notification page and is only set when the setting
`base_url` (the base URL for labels) is configured.

### Delivery, retries and history
Every notification is queued for every matching channel. A failed delivery is retried after 1, 5
and 30 minutes, 2 and 6 hours (six attempts). Rate limits and timeouts (408, 425, 429, 5xx,
network errors) are retried; an answer the other side reports as final (401, 403, 404, …) is not.
A channel that gives up is reported as `integration_failed` to the other channels.

The delivery status per channel (pending, sent, failed, skipped, in digest) with the number of
attempts and the last error is shown with each notification in the web client
(`include_deliveries=true` in the API).

### Security
* Secrets (tokens, passwords, webhook URLs that contain a token) are encrypted at rest with a key
  derived from the instance secret. The API never returns them, only whether they are set; to
  change one, enter it again. A channel's secrets can only be decrypted by the instance that stored
  them: after moving the database to a new instance without its secret, enter them again.
* Secrets never appear in logs or stored error texts: tokens, passwords and URL credentials are
  replaced by `***` before an error is stored or logged.
* Channels can only reach `http` and `https` addresses. Redirects are not followed. The cloud
  metadata and link-local ranges are always refused. Loopback addresses (`localhost`, `127.0.0.1`)
  are refused too, unless `SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK=TRUE` (for a Gotify or ntfy on the same
  host). Private network addresses are allowed: that is where Home Assistant and self-hosted
  servers live.
* Only administrators can see and change channels. Everybody with the read level sees the
  notifications themselves.

## Native push for the app (prepared, not active)

The FiloQ app shows server notifications when it is opened. Push notifications while the app is
closed would need Apple's and Google's push services (APNs, FCM), which require credentials of the
app's publisher and a cloud round trip. They are deliberately not built in. The provider interface
(`spoolman/notifications/providers.py`) is designed for it: a push provider would be one more
class that the app registers a device token with, and nothing else in the server would change.

Until then, ntfy is a good fit for phones: install the ntfy app, subscribe to a topic and add an
ntfy channel with that topic.
