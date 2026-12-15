import json
import random
import time
from datetime import datetime, timezone

from .telegram import TelegramError


MAX_ALERT_ATTEMPTS = 5


def log(event, **fields):
    # Call sites supply only safe categories, numbers and booleans.
    print(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "event": event, **fields}, separators=(",", ":")), flush=True)


class Worker:
    def __init__(self, store, api, config, settings, stop, clock=time.time):
        self.store = store
        self.api = api
        self.config = config
        self.settings = settings
        self.stop = stop
        self.clock = clock
        self.paused_until = 0

    def notify_once(self, now):
        item = self.store.claim(now)
        if not item:
            return
        reference = item["reference"]
        try:
            self.api.notify(item)
        except TelegramError as exc:
            if exc.kind == "throttled":
                when = now + exc.retry_after + random.randint(0, 2)
                exhausted = item["attempts"] + 1 >= MAX_ALERT_ATTEMPTS
                status = "blocked" if exhausted else "retry"
                self.store.settle(reference, status, when, when)
                self.paused_until = max(self.paused_until, when)
            else:
                status = "uncertain" if exc.kind == "uncertain" else "blocked"
                self.store.settle(reference, status, now)
            log("alert_attempt", result=status, attempts=item["attempts"] + 1)
        else:
            self.store.settle(reference, "sent", now)
            log("alert_attempt", result="sent", attempts=item["attempts"] + 1)

    def respond(self, event, outcome):
        if not event:
            return
        try:
            if event.callback_id:
                self.api.answer(event, "" if outcome.text else "Please wait a moment.")
        except TelegramError as exc:
            if exc.kind == "throttled":
                self.paused_until = max(self.paused_until, int(self.clock()) + exc.retry_after)
                log("visitor_reply_issue", result=exc.kind)
                return
            log("callback_ack_issue", result=exc.kind)
        try:
            if outcome.text and not self.stop.wait(0.08):
                self.api.reply(event, outcome)
        except TelegramError as exc:
            if exc.kind == "throttled":
                self.paused_until = max(self.paused_until, int(self.clock()) + exc.retry_after)
            log("visitor_reply_issue", result=exc.kind)

    def run(self):
        self.store.bind_bot(self.api.verify())
        recovering = self.store.recover_sending()
        log("worker_started", uncertain_alerts=recovering)
        retry = 1
        last_cleanup = -3600
        while not self.stop.is_set():
            now = int(self.clock())
            if now - last_cleanup >= 3600:
                self.store.purge(now, self.settings.draft_hours, self.settings.lead_days)
                last_cleanup = now
            if now < self.paused_until:
                self.stop.wait(min(self.paused_until - now, 5))
                continue
            self.notify_once(now)
            if self.stop.is_set() or int(self.clock()) < self.paused_until:
                continue
            epoch, offset = self.store.prepare_poll(int(self.clock()))
            try:
                batch = self.api.updates(offset, self.settings.poll_seconds)
            except TelegramError as exc:
                if exc.kind in ("conflict", "blocked"):
                    raise
                pause = exc.retry_after if exc.kind == "throttled" else retry + random.random()
                log("poll_retry", reason=exc.kind, delay_seconds=round(pause))
                self.stop.wait(pause)
                retry = min(30, retry * 2)
                continue
            retry = 1
            for update in batch:
                if self.stop.is_set() or int(self.clock()) < self.paused_until:
                    break
                event, outcome = self.store.process(epoch, update, self.config,
                                                    int(self.clock()), self.settings.draft_hours)
                if outcome.qualification:
                    log("enquiry_accepted", route=outcome.qualification)
                self.respond(event, outcome)
                if self.stop.wait(0.08):
                    break
        log("worker_stopped")
