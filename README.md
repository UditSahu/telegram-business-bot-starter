# Telegram Business Bot Starter Kit

A small Python and SQLite reference project for receiving and qualifying inbound Telegram enquiries. The fictional Workshop Desk demo proceeds from /start to a confirmed submission and one queued staff alert. It shows how to recover conversation state and prevent duplicate enquiries when Telegram repeats an update.

Built by AdFasten, an independent Telegram marketing and development agency serving international clients. If your workflow needs different forms, approvals or integrations, see [AdFasten's custom Telegram bot development service](https://www.adfasten.com/services/telegram-bot-development).

## Installation and offline quick start

Use a supported Python 3.12 or later release. Open the source directory containing this README. No package installation is required.

~~~sh
python -m business_bot check-config
python -m business_bot demo
python -m unittest discover -s tests -v
~~~

The demo uses an in-memory database, a fictional participant and locally generated Telegram-shaped updates. It needs no account, secrets, network or private infrastructure. The final JSON shows one lead and one pending staff alert after replaying a duplicate update and a second confirmation. The suite skips the Docker smoke test unless you specify a local image.

![Offline Workshop Desk demo output showing one qualified enquiry and one pending alert after duplicate confirmations](docs/demo/fictional-onboarding.png)

## Example qualification workflow

1. Select **Campaign onboarding** or **Workshop signup**. Pick a start window and state whether the workflow is defined.
2. Review the choices. A defined project within the configured window goes to scope review. Other supported projects go to clarification.
3. **Confirm** creates the lead and queues a staff notification. **Back** invalidates the old confirmation. Use /cancel to discard a draft, /status to resume and /new for a separate project.
4. A staff alert contains only an opaque reference, the selected category and the suggested next step. The example route is advisory intake, not a paid or qualified sales outcome.

## Run an authorized staging bot

Read [configuration](docs/configuration.md), [deployment](docs/deployment.md) and [architecture](docs/architecture.md). Use a staging bot, a staff group whose membership you control, a protected token file and a database dedicated to that bot. Live execution verifies the bot and staff chat before polling.

~~~sh
python -m business_bot status
python -m business_bot review
python -m business_bot resolve Q-REPLACE_WITH_REFERENCE sent
~~~

The review command lists blocked and uncertain alerts for authorized local review. Resolve with a generated reference and a decision of sent, blocked or retry. Check for a previously delivered staff message before authorizing retry.

The [recovery and retry demonstration](docs/demo/recovery-and-retry.png) shows the local test results for a resumed draft, a replayed confirmation, a provider-requested delay and clean shutdown. The [architecture diagram](docs/architecture.md) shows where Telegram delivery and the local transaction meet.

## Docker and testing

~~~sh
docker build --pull -t telegram-business-bot-starter:local .
docker run --rm --network none --read-only telegram-business-bot-starter:local
~~~

Set BOT_TEST_IMAGE to the local image tag before running the test command to include container startup. See [deployment](docs/deployment.md) for volume and shutdown checks and [troubleshooting](docs/troubleshooting.md) for failure recovery.

The starter assumes one worker. Review retention, current patch levels, notification recipients and operator handling before use with real enquiries. See [security reporting](SECURITY.md), [contributing](CONTRIBUTING.md), [release notes](CHANGELOG.md) and the [MIT license](LICENSE).
