# Release notes

## v1.0.0

- Configurable Telegram onboarding and conditional qualification for opt-in enquiries, with a runnable fictional Workshop Desk demo.
- SQLite persistence for draft recovery, update receipts and a notification outbox. A successful confirmation records one enquiry and one alert intent together.
- Private staff alerts with bounded retry after Telegram throttling and operator review when delivery cannot be confirmed.
- A non-root Docker image based on the official Python Alpine image, an example Compose configuration and standard-library regression tests.

Run `python -m business_bot demo` for the offline example. It records one fictional enquiry and one queued alert after a duplicate update and a repeated confirmation. The starter expects one worker per database. Run a dedicated staging bot and review retention and recovery procedures before accepting real enquiries. The project source is available under the MIT license.
