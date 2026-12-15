from contextlib import redirect_stdout
from dataclasses import replace
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from urllib.error import HTTPError, URLError
from unittest.mock import Mock, patch
import json
import os
import sqlite3
import subprocess
import sys
import unittest

from business_bot.config import ConfigError, ROOT, Settings, load_flow
from business_bot.flow import inbound
from business_bot.store import DAY, ROTATE_AFTER, Store, StoreError, worker_lock
from business_bot.telegram import NoRedirect, Telegram, TelegramError
from business_bot.worker import Worker


FLOW = ROOT / "config/example.toml"


def message(identifier, text="/start", visitor=101):
    return {"update_id": identifier, "message": {
        "from": {"id": visitor, "is_bot": False},
        "chat": {"id": visitor, "type": "private"},
        "text": text,
    }}


def click(identifier, action, visitor=101):
    return {"update_id": identifier, "callback_query": {
        "id": f"fixture_{identifier}", "from": {"id": visitor, "is_bot": False},
        "message": {"chat": {"id": visitor, "type": "private"}}, "data": action,
    }}


def action(outcome, key):
    return next(value for _, value in outcome.buttons if value.endswith(":" + key))


def synthetic_env():
    return {"BOT_TOKEN": "123456" + ":" + ("x" * 35), "BOT_STAFF_CHAT_ID": "-101"}


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.config = load_flow(FLOW)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "fixture.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.close())

    def process(self, update, now=None, epoch=1):
        return self.store.process(epoch, update, self.config, now or update["update_id"], 24)[1]

    def choices(self, start=1, visitor=101, timing="soon", ready="defined"):
        stage = self.process(message(start, visitor=visitor))
        for offset, key in enumerate(("workshop", timing, ready), 1):
            stage = self.process(click(start + offset, action(stage, key), visitor))
        return stage

    def accept(self, start=1, **kw):
        review = self.choices(start, **kw)
        return self.process(click(start + 4, action(review, "confirm"), kw.get("visitor", 101)))

    def test_qualification_and_persistence(self):
        accepted = self.accept()
        self.assertEqual(accepted.qualification, "scope_review")
        self.assertEqual(self.store.status()["alerts"]["pending"], 1)
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.status()["leads"], 1)
        self.assertEqual(self.store.prepare_poll(12), (1, 6))
        self.assertIn(accepted.draft.reference, self.process(message(6, "/status")).text)

    def test_clarification_and_other_service(self):
        self.assertEqual(self.accept(timing="unknown", ready="exploring").qualification, "clarification")
        start = self.process(message(6, "/new"))
        self.assertEqual(self.process(click(7, action(start, "other"))).draft.step, "service")
        self.assertEqual(self.store.status()["leads"], 1)

    def test_replayed_update_and_second_confirmation(self):
        review = self.choices()
        token = action(review, "confirm")
        self.process(click(5, token))
        self.assertFalse(self.process(click(5, token)).text)
        self.assertIn("Enquiry received", self.process(click(6, token)).text)
        self.assertEqual(self.store.status()["leads"], 1)
        self.assertEqual(self.store.status()["alerts"]["pending"], 1)
        self.process(message(7, "/new"))
        self.assertEqual(self.accept(8, visitor=102).qualification, "scope_review")
        self.assertEqual(self.store.status()["leads"], 2)

    def test_old_callbacks_and_cross_chat_callbacks(self):
        review = self.choices()
        confirm = action(review, "confirm")
        other = self.process(click(5, confirm, visitor=102))
        self.assertFalse(other.qualification)
        updated = self.process(click(6, action(review, "back")))
        self.assertEqual(updated.draft.step, "service")
        self.assertIn("expired", self.process(click(7, confirm)).text)
        self.assertEqual(self.store.status()["leads"], 0)

    def test_restart_resumes_active_draft(self):
        stage = self.process(message(1))
        timing = self.process(click(2, action(stage, "workshop")))
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.process(message(3)).draft.token, timing.draft.token)
        self.assertEqual(self.process(click(4, action(timing, "soon"))).draft.step, "readiness")

    def test_cancel_discards_draft(self):
        review = self.choices()
        confirm = action(review, "confirm")
        self.assertIsNone(self.process(message(5, "/cancel")).draft)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM draft").fetchone()[0], 0)
        self.assertFalse(self.process(click(6, confirm)).qualification)

    def test_configuration_change_or_expiration_invalidates_draft(self):
        draft = self.process(message(1)).draft
        self.config = replace(self.config, revision="another revision")
        self.assertIsNone(self.process(message(2, "/status")).draft)
        replacement = self.process(message(3)).draft
        self.assertNotEqual(draft.token, replacement.token)
        self.assertIsNone(self.process(message(4, "/status"), now=DAY + 4).draft)

    def test_invalid_inputs_are_ignored_and_cursor_advances(self):
        invalid = message(1)
        invalid["message"]["chat"]["type"] = "group"
        self.assertIsNone(inbound(invalid))
        self.assertIsNone(inbound(message(2, "free text never persisted")))
        self.assertIsNone(inbound(message(3, "/" + "x" * 8192)))
        self.assertIsNone(inbound({"message": {"from": "invalid", "text": "/start"}}))
        self.assertFalse(self.process(invalid).text)
        self.assertFalse(self.process(message(2, "no form data")).text)
        self.assertEqual(self.store.prepare_poll(9), (1, 3))
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM draft").fetchone()[0], 0)

    def test_rate_limit(self):
        first = self.process(message(1), now=1)
        self.assertTrue(first.text)
        self.assertFalse(self.process(message(2, "/status"), now=1).text)
        self.assertTrue(self.process(message(3, "/status"), now=2).text)

    def test_acceptance_rolls_back_when_alert_creation_fails(self):
        review = self.choices()
        self.store.db.execute("""
            CREATE TRIGGER fixture_failure BEFORE INSERT ON outbox
            BEGIN SELECT RAISE(ABORT,'fixture rollback'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.process(click(5, action(review, "confirm")))
        self.assertEqual(self.store.status()["leads"], 0)
        self.assertEqual(self.store.prepare_poll(6), (1, 5))
        self.store.db.execute("DROP TRIGGER fixture_failure")
        self.assertEqual(self.process(click(5, action(review, "confirm"))).qualification, "scope_review")

    def test_inactive_bot_resets_offset_and_epoch(self):
        self.process(message(500))
        self.assertEqual(self.store.prepare_poll(500 + ROTATE_AFTER), (2, None))
        self.assertFalse(self.process(message(501), epoch=1).text)
        self.assertTrue(self.process(message(12, visitor=102), now=501 + ROTATE_AFTER, epoch=2).text)

    def test_bot_binding_and_single_worker_lock(self):
        self.store.bind_bot(123456)
        self.store.bind_bot(123456)
        with self.assertRaises(StoreError):
            self.store.bind_bot(123457)
        with worker_lock(self.path):
            with self.assertRaises(StoreError), worker_lock(self.path):
                pass
        with worker_lock(self.path):
            pass

    def test_retention_cascades_and_removes_drafts(self):
        self.accept()
        self.store.purge(2 * DAY + 7, 24, 1)
        self.assertEqual(self.store.status()["leads"], 0)
        for table in ("draft", "received", "chat_rate", "outbox"):
            self.assertEqual(self.store.db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_outbox_retry_after(self):
        accepted = self.accept()
        mock = Mock()
        mock.notify.side_effect = [TelegramError("throttled", 10), None]
        worker = Worker(self.store, mock, self.config, Settings.load(synthetic_env()), Event())
        with redirect_stdout(StringIO()), patch("business_bot.worker.random.randint", return_value=0):
            worker.notify_once(10)
            worker.notify_once(19)
            self.assertEqual(mock.notify.call_count, 1)
            self.assertEqual(self.store.status()["alerts"]["retry"], 1)
            worker.notify_once(20)
        self.assertEqual(mock.notify.call_count, 2)
        self.assertEqual(mock.notify.call_args.args[0]["reference"], accepted.draft.reference)
        self.assertEqual(self.store.status()["alerts"]["sent"], 1)

    def test_retry_attempt_cap(self):
        self.accept()
        mock = Mock()
        mock.notify.side_effect = TelegramError("throttled", 1)
        worker = Worker(self.store, mock, self.config, Settings.load(synthetic_env()), Event())
        with redirect_stdout(StringIO()), patch("business_bot.worker.random.randint", return_value=0):
            for now in range(10, 17):
                worker.notify_once(now)
        self.assertEqual(mock.notify.call_count, 5)
        self.assertEqual(self.store.status()["alerts"]["blocked"], 1)

    def test_uncertain_alert_is_not_automatically_retried_and_no_ids_in_log(self):
        accepted = self.accept()
        mock = Mock()
        mock.notify.side_effect = TelegramError("uncertain")
        worker = Worker(self.store, mock, self.config, Settings.load(synthetic_env()), Event())
        buffer = StringIO()
        with redirect_stdout(buffer):
            worker.notify_once(10)
            worker.notify_once(999)
        self.assertEqual(mock.notify.call_count, 1)
        self.assertEqual(self.store.review()[0]["reference"], accepted.draft.reference)
        self.assertNotIn(accepted.draft.reference, buffer.getvalue())
        self.assertNotIn("staff_chat", buffer.getvalue())
        self.assertTrue(self.store.resolve(accepted.draft.reference, "sent", 1000))
        self.assertEqual(self.store.status()["alerts"]["sent"], 1)

    def test_staff_permission_failure_leaves_an_accepted_lead(self):
        self.accept()
        mock = Mock()
        mock.notify.side_effect = TelegramError("blocked")
        worker = Worker(self.store, mock, self.config, Settings.load(synthetic_env()), Event())
        with redirect_stdout(StringIO()):
            worker.notify_once(10)
            worker.notify_once(900)
        self.assertEqual(mock.notify.call_count, 1)
        self.assertEqual(self.store.status()["alerts"]["blocked"], 1)
        self.assertEqual(self.store.status()["leads"], 1)

    def test_interrupted_send_after_restart_requires_review(self):
        self.accept()
        self.assertIsNotNone(self.store.claim(10))
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.recover_sending(), 1)
        self.assertIsNone(self.store.claim(20))
        self.assertEqual(self.store.status()["alerts"]["uncertain"], 1)

    def test_worker_clean_stop(self):
        mock, stop = Mock(), Event()
        mock.verify.return_value = 123456
        mock.updates.side_effect = lambda *_: (stop.set() or [])
        with redirect_stdout(StringIO()) as output:
            Worker(self.store, mock, self.config, Settings.load(synthetic_env()), stop).run()
        self.assertIn('"event":"worker_stopped"', output.getvalue())
        mock.updates.assert_called_once()


class ConfigAndTransportTests(unittest.TestCase):
    def test_bad_config_values(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "invalid.toml"
            base = FLOW.read_text(encoding="utf-8")
            for bad in (base.replace("max_days = 90", "max_days = false"),
                        base.replace('key = "workshop"', 'key = "onboarding"'),
                        base + "\n[unknown]\nkey = 5", "x" * 32769):
                path.write_text(bad, encoding="utf-8")
                with self.assertRaises(ConfigError):
                    load_flow(path)

    def test_secrets_and_numeric_config(self):
        self.assertEqual(Settings.load(synthetic_env()).poll_seconds, 10)
        for update in ({"BOT_TOKEN": ""}, {"BOT_STAFF_CHAT_ID": "123"},
                       {"BOT_POLL_SECONDS": "99"}, {"BOT_DRAFT_HOURS": "-1"}):
            with self.assertRaises(ConfigError):
                Settings.load(synthetic_env() | update)
        with TemporaryDirectory() as temp:
            token = Path(temp) / "fake.secret"
            token.write_text(synthetic_env()["BOT_TOKEN"], encoding="utf-8")
            setup = synthetic_env() | {"BOT_TOKEN_FILE": str(token)}
            with self.assertRaises(ConfigError):
                Settings.load(setup)
            settings = Settings.load(setup | {"BOT_TOKEN": ""})
            self.assertNotIn(settings.token, repr(settings))

    def test_http_429_not_a_general_send_retry(self):
        api = Telegram(synthetic_env()["BOT_TOKEN"], -101, 2)
        api._opener = Mock()
        error = HTTPError("https://fixture.invalid/", 429, "fake", {}, BytesIO(b'{"parameters":{"retry_after":9}}'))
        api._opener.open.side_effect = error
        with self.assertRaises(TelegramError) as result:
            api._request("getMe", {})
        self.assertEqual((result.exception.kind, result.exception.retry_after), ("throttled", 9))
        api._opener.open.side_effect = URLError("sensitive diagnostic fixture")
        with self.assertRaises(TelegramError) as result:
            api._request("getMe", {})
        self.assertEqual(result.exception.kind, "uncertain")
        self.assertNotIn("sensitive diagnostic", str(result.exception))

    def test_bot_identity_and_private_staff_chat(self):
        api = Telegram(synthetic_env()["BOT_TOKEN"], -101, 2)
        with patch.object(api, "_request", side_effect=[{"id":123456,"is_bot":True},
                    {"id":-101,"type":"supergroup"}]):
            self.assertEqual(api.verify(), 123456)
        with patch.object(api, "_request", side_effect=[{"id":123456,"is_bot":True},
                    {"id":-101,"type":"supergroup","username":"public"}]):
            with self.assertRaises(TelegramError):
                api.verify()

    def test_redirects_denied(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 307, "", {}, "https://fixture.invalid/"))

    def test_offline_entrypoint_without_secrets(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("BOT_")}
        run = subprocess.run([sys.executable, "-m", "business_bot", "demo"], cwd=ROOT, env=env,
                             capture_output=True, text=True, timeout=10, check=True)
        status = json.loads(run.stdout.splitlines()[-1])
        self.assertEqual((status["leads"], status["alerts"]["pending"]), (1, 1))


@unittest.skipUnless(os.environ.get("BOT_TEST_IMAGE"), "Build the Docker image and set BOT_TEST_IMAGE.")
class ContainerTests(unittest.TestCase):
    def test_non_root_container_boots_with_network_disabled(self):
        image = os.environ["BOT_TEST_IMAGE"]
        result = subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only", image],
                                capture_output=True, text=True, check=True, timeout=45)
        self.assertEqual(json.loads(result.stdout.splitlines()[-1])["leads"], 1)
        user = subprocess.run(["docker", "image", "inspect", image, "--format", "{{.Config.User}}"],
                              capture_output=True, text=True, check=True, timeout=15)
        self.assertEqual(user.stdout.strip(), "10001:10001")
