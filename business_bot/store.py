from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
import sqlite3

from .flow import Draft, Outcome, inbound, transition


DAY = 86_400
ROTATE_AFTER = 6 * DAY
RECEIPT_RETENTION = 2 * DAY
OUTBOX_STATES = ("pending", "sending", "retry", "sent", "blocked", "uncertain")

SCHEMA = """
CREATE TABLE IF NOT EXISTS polling (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    bot_id INTEGER,
    epoch INTEGER NOT NULL DEFAULT 1,
    next_offset INTEGER,
    last_update_at INTEGER,
    alert_after INTEGER NOT NULL DEFAULT 0
);
INSERT INTO polling(singleton) VALUES (1) ON CONFLICT(singleton) DO NOTHING;
CREATE TABLE IF NOT EXISTS received (
    epoch INTEGER NOT NULL,
    update_id INTEGER NOT NULL,
    received_at INTEGER NOT NULL,
    PRIMARY KEY (epoch, update_id)
);
CREATE TABLE IF NOT EXISTS draft (
    chat_id INTEGER PRIMARY KEY,
    reference TEXT NOT NULL UNIQUE,
    token TEXT NOT NULL,
    revision TEXT NOT NULL,
    step TEXT NOT NULL CHECK(step IN ('service','timing','readiness','review','accepted')),
    updated INTEGER NOT NULL,
    service TEXT NOT NULL,
    timing TEXT NOT NULL,
    readiness TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_rate (
    chat_id INTEGER PRIMARY KEY,
    last_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lead (
    reference TEXT PRIMARY KEY,
    service TEXT NOT NULL,
    route TEXT NOT NULL CHECK(route IN ('scope_review','clarification')),
    accepted_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    reference TEXT PRIMARY KEY REFERENCES lead(reference) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('pending','sending','retry','sent','blocked','uncertain')),
    attempts INTEGER NOT NULL DEFAULT 0,
    ready_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS outbox_ready ON outbox(status,ready_at);
"""


class StoreError(RuntimeError):
    pass


@contextmanager
def worker_lock(path):
    # Use a second SQLite file so an exclusive worker lease never holds the data database open.
    lock = sqlite3.connect(str(path) + ".worker.sqlite3", timeout=0)
    try:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            raise StoreError("The database already has an active bot worker or its lock is unavailable.") from None
        yield
    finally:
        lock.close()


class Store:
    def __init__(self, path):
        if path != ":memory:":
            Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys = ON")
            self.db.execute("PRAGMA secure_delete = ON")
            self.db.execute("PRAGMA journal_mode = WAL")
            self.db.execute("PRAGMA synchronous = FULL")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise StoreError("The database schema version is unsupported.")
            self.db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nPRAGMA user_version = 1;\nCOMMIT;")
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def bind_bot(self, bot_id):
        with self.transaction():
            saved = self.db.execute("SELECT bot_id FROM polling").fetchone()[0]
            if saved is not None and saved != bot_id:
                raise StoreError("The database is bound to another bot. Choose a new data directory.")
            self.db.execute("UPDATE polling SET bot_id = ?", (bot_id,))

    def prepare_poll(self, now):
        with self.transaction():
            epoch, offset, last = self.db.execute(
                "SELECT epoch, next_offset, last_update_at FROM polling"
            ).fetchone()
            if last is not None and now - last >= ROTATE_AFTER:
                epoch, offset = epoch + 1, None
                self.db.execute(
                    "UPDATE polling SET epoch = ?, next_offset = NULL, last_update_at = NULL", (epoch,)
                )
            return epoch, offset

    def process(self, epoch, update, config, now, draft_hours):
        update_id = update.get("update_id") if isinstance(update, dict) else None
        if type(update_id) is not int or not 0 <= update_id < 2**52:
            return None, Outcome()
        with self.transaction():
            current_epoch, offset = self.db.execute("SELECT epoch, next_offset FROM polling").fetchone()
            if current_epoch != epoch or (offset is not None and update_id < offset):
                return None, Outcome()
            received = self.db.execute(
                "INSERT INTO received VALUES (?,?,?) ON CONFLICT(epoch,update_id) DO NOTHING",
                (epoch, update_id, now),
            )
            if not received.rowcount:
                return None, Outcome()
            event = inbound(update)
            result = self._handle(event, config, now, draft_hours) if event else Outcome()
            self.db.execute(
                "UPDATE polling SET next_offset = ?, last_update_at = ?", (update_id + 1, now)
            )
            return event, result

    def _handle(self, event, config, now, draft_hours):
        rate = self.db.execute("SELECT last_at FROM chat_rate WHERE chat_id = ?", (event.chat_id,)).fetchone()
        if rate and now - rate[0] < 1:
            return Outcome()
        self.db.execute(
            "INSERT INTO chat_rate VALUES (?,?) ON CONFLICT(chat_id) DO UPDATE SET last_at=excluded.last_at",
            (event.chat_id, now),
        )
        row = self.db.execute("SELECT * FROM draft WHERE chat_id = ?", (event.chat_id,)).fetchone()
        draft = Draft(**dict(row)) if row else None
        if draft and (now - draft.updated >= draft_hours * 3600
                      or (draft.step != "accepted" and draft.revision != config.revision)):
            self.db.execute("DELETE FROM draft WHERE chat_id = ?", (event.chat_id,))
            draft = None
        outcome = transition(draft, event, config, now)
        if outcome.draft is None:
            self.db.execute("DELETE FROM draft WHERE chat_id = ?", (event.chat_id,))
        elif outcome.draft != draft:
            next_state = asdict(outcome.draft)
            self.db.execute("""
                INSERT INTO draft VALUES (:chat_id,:reference,:token,:revision,:step,:updated,:service,:timing,:readiness)
                ON CONFLICT(chat_id) DO UPDATE SET reference=excluded.reference,token=excluded.token,
                revision=excluded.revision,step=excluded.step,updated=excluded.updated,service=excluded.service,
                timing=excluded.timing,readiness=excluded.readiness
            """, next_state)
        if outcome.qualification:
            accepted = outcome.draft
            self.db.execute(
                "INSERT INTO lead VALUES (?,?,?,?)",
                (accepted.reference, accepted.service, outcome.qualification, now),
            )
            self.db.execute("INSERT INTO outbox(reference,status,ready_at) VALUES (?,'pending',?)",
                            (accepted.reference, now))
        return outcome

    def recover_sending(self):
        with self.transaction():
            return self.db.execute("UPDATE outbox SET status = 'uncertain' WHERE status = 'sending'").rowcount

    def claim(self, now):
        with self.transaction():
            if self.db.execute("SELECT alert_after FROM polling").fetchone()[0] > now:
                return None
            row = self.db.execute("""
                SELECT reference,service,route,attempts FROM outbox JOIN lead USING(reference)
                WHERE status IN ('pending','retry') AND ready_at <= ?
                ORDER BY ready_at,reference LIMIT 1
            """, (now,)).fetchone()
            if row:
                self.db.execute("UPDATE outbox SET status='sending', attempts=attempts+1 WHERE reference=?",
                                (row["reference"],))
                self.db.execute("UPDATE polling SET alert_after = ?", (now + 1,))
            return row

    def settle(self, reference, status, ready_at, pause_until=0):
        if status not in ("retry", "sent", "blocked", "uncertain"):
            raise StoreError("Invalid notification result.")
        with self.transaction():
            changed = self.db.execute(
                "UPDATE outbox SET status=?, ready_at=? WHERE reference=? AND status='sending'",
                (status, ready_at, reference),
            )
            if not changed.rowcount:
                raise StoreError("No notification is in progress.")
            if pause_until:
                self.db.execute("UPDATE polling SET alert_after=max(alert_after,?)", (pause_until,))

    def review(self):
        return [dict(row) for row in self.db.execute("""
            SELECT reference,service,route,status,attempts FROM outbox JOIN lead USING(reference)
            WHERE status IN ('uncertain','blocked') ORDER BY accepted_at LIMIT 100
        """)]

    def resolve(self, reference, decision, now):
        if decision not in ("sent", "blocked", "retry"):
            raise StoreError("Invalid review action.")
        with self.transaction():
            changed = self.db.execute("""
                UPDATE outbox SET status=?, ready_at=?, attempts=CASE WHEN ?='retry' THEN 0 ELSE attempts END
                WHERE reference=? AND status IN ('uncertain','blocked')
            """, (decision, now, decision, reference))
            return bool(changed.rowcount)

    def status(self):
        counts = {state: 0 for state in OUTBOX_STATES}
        counts.update(dict(self.db.execute("SELECT status,count(*) FROM outbox GROUP BY status")))
        return {"leads": self.db.execute("SELECT count(*) FROM lead").fetchone()[0], "alerts": counts}

    def purge(self, now, draft_hours, lead_days):
        with self.transaction():
            self.db.execute("DELETE FROM draft WHERE updated <= ?", (now - draft_hours * 3600,))
            self.db.execute("DELETE FROM chat_rate WHERE last_at <= ?", (now - 3600,))
            self.db.execute("DELETE FROM received WHERE received_at <= ?", (now - RECEIPT_RETENTION,))
            self.db.execute("DELETE FROM lead WHERE accepted_at <= ?", (now - lead_days * DAY,))
