# Architecture and data handling

The intake worker commits a draft, lead and alert intent to SQLite before advancing the polling offset. Staff delivery is a separate step that can require operator review.

```mermaid
flowchart LR
    Visitor["Opted-in private chat"] <-->|"Commands, callbacks, replies"| API["Telegram Bot API"]
    API <-->|"HTTPS long polling"| Worker["Single Python worker"]
    Worker <-->|"Draft, lead, offset and alert transaction"| DB[("Restricted SQLite volume")]
    Worker -->|"Minimal alert via Bot API"| Staff["Private staff group"]
    Operator["Authorized local operator"] <-->|"Review or resolve exceptions"| DB
```

The CLI selects demo, validation, worker or operator commands. The worker reads Telegram updates by HTTPS long polling. It reacts to inbound private chat commands and to opaque callbacks bound to the same draft, Telegram user and chat. It does not store Telegram names, raw messages or raw provider payloads.

The SQLite transaction inserts the update receipt, changes the draft, inserts an accepted lead and creates one alert intent when confirmed. Only a commit advances the next offset. The next poll acknowledges preceding updates. The persisted epoch allows an offset reset after extended inactivity, in line with Telegram's update ID behavior. Recovery beyond the provider's limited update retention is unavailable. A separate local file lock prevents two workers using one database.

The lead stores a random reference, service category, qualification route and acceptance time. A Telegram ID is held in expiring draft and rate records so the bot can resume private responses. Treat the DB, backup and local review output as restricted. Cleanup prunes expired drafts, one-hour rate records, two-day update receipts and leads past configured retention. Telegram staff messages and backups require separate retention and deletion procedures.

Local acceptance is distinct from staff delivery. The outbox classifies alerts as pending, sending, sent, retry, blocked or uncertain. Confirmed throttling uses the provider delay plus bounded jitter, with at most five automatic attempts. Permission failures are blocked. An ambiguous send or interrupted in-flight attempt is uncertain. An authorized operator may confirm the reference was delivered, block it, or explicitly retry after checking the staff destination. Local uniqueness cannot guarantee exactly one remote Telegram send.

The worker applies per-chat action pacing, staff alert pacing, client-side HTTPS request limits and fixed structured log fields. It permits only inbound replies and staff alerts to a configured private group. No free-form outgoing send command, paid API, GA4 or CRM integration is included.
