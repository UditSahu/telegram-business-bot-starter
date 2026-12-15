# Configuration reference

Copy the example flow to config/local.toml, or keep your staging config in a protected external file. To check it without loading secrets, run python -m business_bot --flow path/to/flow.toml check-config. Set environment variables in the shell or through an approved runtime secret store. The app does not load .env files.

| Variable | Default | Meaning |
| --- | --- | --- |
| BOT_FLOW_CONFIG | config/example.toml | TOML welcome, time window and closed options. |
| BOT_DB_PATH | data/bot.sqlite3 | Private writable local file. Container default is /data/bot.sqlite3. Override with the --db argument before the command. |
| BOT_TOKEN_FILE | Unset | Preferred live token source. A protected local file. |
| BOT_TOKEN | Unset | Alternative environment secret. Set one token source. Keep tokens out of argument lists, tracked files and shell history. |
| BOT_STAFF_CHAT_ID | Required in live mode | Negative ID of an authorized private group or supergroup. The worker rejects a public username. Verify actual visibility and membership before use. |
| BOT_POLL_SECONDS | 10 | Long poll from 1 to 25 seconds. |
| BOT_DRAFT_HOURS | 24 | Draft and private reply association expiry, 1 to 168 hours. |
| BOT_LEAD_DAYS | 30 | Accepted lead and notification retention, 1 to 365 days. Telegram messages and backups have separate retention. |

A flow has two to eight options per group. Use unique lowercase keys and short visible labels. A service option has a supported boolean. Timing uses days with zero reserved for unknown. Readiness has a defined boolean, with both outcomes configured. Enable at least one supported service and one positive timing within max_days. An edited draft gets a different confirmation token. A changed flow invalidates active old drafts, while accepted enquiries remain. Update config by restarting one worker.

The application binds its data file to the verified bot identity. A live bot cannot share polling with a webhook or another worker. This kit never changes webhook settings. [Telegram Bot API](https://core.telegram.org/bots/api#getupdates)
