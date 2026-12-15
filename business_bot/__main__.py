import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
from threading import Event
import time

from .config import ConfigError, ROOT, Settings, load_flow
from .store import Store, StoreError, worker_lock
from .telegram import Telegram, TelegramError
from .worker import Worker, log


def demo(config):
    # Synthetic Telegram-shaped inputs. No transport object or runtime secret is used.
    chat_id = 101
    actor = {"id": chat_id, "is_bot": False}
    chat = {"id": chat_id, "type": "private"}
    update = {"update_id": 1, "message": {"from": actor, "chat": chat, "text": "/start"}}
    choices = (next(x.key for x in config.services if x.value is True),
               next(x.key for x in config.timing if 0 < x.value <= config.max_days),
               next(x.key for x in config.readiness if x.value is True), "confirm")
    with closing(Store(":memory:")) as store:
        _, result = store.process(1, update, config, 1, 24)
        print("DEMO | " + result.text)
        for update_id, choice in enumerate(choices, start=2):
            action = next(value for _, value in result.buttons if value.endswith(":" + choice))
            update = {"update_id": update_id, "callback_query": {
                "id": f"demo_{update_id}", "from": actor, "message": {"chat": chat}, "data": action,
            }}
            _, result = store.process(1, update, config, update_id, 24)
            print("DEMO | " + (f"Enquiry received. Route: {result.qualification}"
                              if result.qualification else result.text))
        store.process(1, update, config, 9, 24)
        store.process(1, {**update, "update_id": 6}, config, 10, 24)
        print(json.dumps(store.status(), sort_keys=True))


def arguments():
    parser = argparse.ArgumentParser(description="Telegram Business Bot Starter Kit")
    parser.add_argument("--flow", type=Path, default=Path(os.environ.get("BOT_FLOW_CONFIG", ROOT / "config/example.toml")))
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("BOT_DB_PATH") or ROOT / "data/bot.sqlite3"))
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("demo", "check-config", "run", "status", "review"):
        commands.add_parser(name)
    resolve = commands.add_parser("resolve")
    resolve.add_argument("reference")
    resolve.add_argument("decision", choices=("sent", "blocked", "retry"))
    return parser.parse_args()


def main():
    args = arguments()
    os.umask(0o077)
    try:
        if args.command in ("status", "review", "resolve"):
            if not args.db.is_file():
                raise StoreError("No local data file found.")
            with closing(Store(args.db)) as store:
                if args.command == "status":
                    print(json.dumps(store.status()))
                elif args.command == "review":
                    print(json.dumps(store.review()))
                elif not re.fullmatch(r"Q-[0-9a-f]{20}", args.reference) or not store.resolve(
                    args.reference, args.decision, int(time.time())
                ):
                    raise StoreError("No matching notification is awaiting review.")
                else:
                    print("Notification decision recorded.")
            return 0
        config = load_flow(args.flow)
        if args.command == "check-config":
            print("Flow configuration valid.")
            return 0
        if args.command == "demo":
            demo(config)
            return 0

        settings = Settings.load(os.environ)
        args.db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        stop = Event()

        def shutdown(*_):
            stop.set()

        signal.signal(signal.SIGINT, shutdown)
        signal.signal(signal.SIGTERM, shutdown)
        with worker_lock(args.db), closing(Store(args.db)) as store:
            Worker(store, Telegram(settings.token, settings.staff_chat_id, settings.poll_seconds),
                   config, settings, stop).run()
        return 0
    except (ConfigError, StoreError) as exc:
        log("startup_or_operator_error", message=str(exc))
    except TelegramError as exc:
        log("telegram_service_stopped", reason=exc.kind)
    except (OSError, sqlite3.Error):
        log("local_storage_error")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
