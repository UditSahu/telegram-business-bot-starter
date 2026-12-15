# Docker deployment

## Verify the image offline

~~~sh
docker build --pull -t telegram-business-bot-starter:local .
docker run --rm --network none --read-only telegram-business-bot-starter:local
docker image inspect telegram-business-bot-starter:local --format '{{.Config.User}}'
~~~

The image starts in offline demo mode as user 10001:10001. Its final JSON reports one fictional lead and one queued alert.
The image uses the official Python Alpine variant with a pinned base digest. The application uses only the Python standard library and the runtime image excludes pip. Use `docker build --pull --no-cache` for security rebuilds so the build resolves current packages from the pinned Alpine release. Rescan the image you intend to distribute.

## Run an authorized staging worker

1. Use a distinct staging bot and put its token in a protected file outside the repository. The container user must be able to read the mounted secret. Verify its actual file ownership and mode on the host.
2. Set BOT_TOKEN_SOURCE to that file, BOT_STAFF_CHAT_ID to an authorized private group ID and BOT_FLOW_SOURCE to your separate approved TOML file. Compose mounts the flow read-only. It mounts a persistent database volume and exposes no network port.
3. Start a single worker. Examine only fixed logs and use test traffic only in a separately authorized staging bot and chat.
4. Stop cleanly before replacing a live worker. The example allows 40 seconds for normal shutdown and an in-flight request. Retain the volume.

~~~sh
docker compose -f compose.example.yml config --quiet
docker compose -f compose.example.yml up --build -d
docker compose -f compose.example.yml exec bot python -m business_bot status
docker compose -f compose.example.yml stop
~~~

Avoid deleting volumes that hold intake records. Use the SQLite Backup API for a live database and test restoring an isolated copy. Keep backups outside Git and analytics. After a crash or backup restore, inspect uncertain delivery by its reference before requeueing. To roll back code, first stop the worker and confirm the previous version can read the current schema. Restore a compatible backup only with authorization and check whether its queued alerts were already sent. Rebuild from reviewed patch releases and rotate staging secrets through the authorized operator.

On Linux, a fresh database, its SQLite sidecar files and the worker lock use mode 0600 when created by the CLI. Verify permissions on any restored data, backups or bind mounts independently. Use filesystem access controls for platforms that do not implement POSIX permissions.

[Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/) · [SQLite backup](https://www.sqlite.org/backup.html)
