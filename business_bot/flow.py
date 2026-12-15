from dataclasses import dataclass, field, replace
import re
import secrets


CALLBACK = re.compile(r"([A-Za-z0-9_-]{16}):([a-z][a-z0-9_]{0,15})")
DRAFT_STEPS = ("service", "timing", "readiness", "review")


@dataclass(frozen=True)
class Incoming:
    chat_id: int = field(repr=False)
    action: str = field(repr=False)
    token: str = field(default="", repr=False)
    callback_id: str = field(default="", repr=False)


@dataclass(frozen=True)
class Draft:
    chat_id: int = field(repr=False)
    reference: str = field(repr=False)
    token: str = field(repr=False)
    revision: str
    step: str
    updated: int
    service: str = ""
    timing: str = ""
    readiness: str = ""


@dataclass(frozen=True)
class Outcome:
    draft: Draft | None = None
    text: str = ""
    buttons: tuple[tuple[str, str], ...] = ()
    qualification: str = ""


def inbound(update):
    callback = "callback_query" in update
    envelope = update.get("callback_query" if callback else "message")
    if not isinstance(envelope, dict):
        return None
    message = envelope.get("message") if callback else envelope
    actor = envelope.get("from")
    if not isinstance(actor, dict) or actor.get("is_bot") is not False or not isinstance(message, dict):
        return None
    chat = message.get("chat")
    actor_id = actor.get("id")
    if (not isinstance(chat, dict) or chat.get("type") != "private"
            or type(actor_id) is not int or not 0 < actor_id < 2**52 or type(chat.get("id")) is not int or chat["id"] != actor_id):
        return None
    if callback:
        raw, callback_id = envelope.get("data"), envelope.get("id")
        if not isinstance(callback_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", callback_id):
            return None
        match = CALLBACK.fullmatch(raw) if isinstance(raw, str) and len(raw) <= 64 else None
        if match:
            return Incoming(actor_id, match[2], match[1], callback_id)
        return Incoming(actor_id, "invalid", callback_id=callback_id)
    text = message.get("text")
    if not isinstance(text, str) or len(text) > 256:
        return None
    command = text.split(maxsplit=1)[0] if text.strip() else ""
    if command in {"/start", "/cancel", "/status", "/new", "/privacy"}:
        return Incoming(actor_id, command)
    return None


def next_draft(chat_id, revision, now):
    return Draft(chat_id, "Q-" + secrets.token_hex(10), secrets.token_urlsafe(12), revision, "service", now)


def advance(draft, step, now, **choices):
    return replace(draft, step=step, updated=now, token=secrets.token_urlsafe(12), **choices)


def render(draft, config):
    if draft.step == "service":
        text, options = config.welcome + " Choose a service.", config.services
    elif draft.step == "timing":
        text, options = "When do you need to start?", config.timing
    elif draft.step == "readiness":
        text, options = "Is the offer or workflow already defined?", config.readiness
    else:
        labels = (option(config.services, draft.service).label, option(config.timing, draft.timing).label,
                  option(config.readiness, draft.readiness).label)
        text = "Review your choices:\n" + "\n".join(labels) + "\nConfirm to share these choices with staff."
        return Outcome(draft, text, (("Confirm", draft.token + ":confirm"), ("Back", draft.token + ":back")))
    buttons = tuple((entry.label, draft.token + ":" + entry.key) for entry in options)
    return Outcome(draft, text, buttons)


def option(items, key):
    return next((entry for entry in items if entry.key == key), None)


def transition(draft, event, config, now):
    if event.action == "/privacy":
        return Outcome(draft, "This bot uses your selections and a private Telegram identifier for intake. "
                       "Confirming queues a staff alert. Use /cancel before confirmation to discard your draft. "
                       "Contact the operator for access or deletion requests.")
    if draft and draft.step == "accepted" and event.action != "/new":
        if event.action == "/cancel":
            return Outcome(draft, "This enquiry was already sent. Contact the operator to withdraw it.")
        if not event.callback_id or event.token == draft.token:
            return Outcome(draft, f"Enquiry received. Reference {draft.reference}. Use /new for a separate project.")
        return Outcome(draft, "This choice has expired.")
    if event.action in {"/start", "/new"}:
        if not draft or event.action == "/new":
            draft = next_draft(event.chat_id, config.revision, now)
        return render(draft, config)
    if event.action == "/cancel":
        return Outcome(None, "Draft cancelled. Use /start to begin again.")
    if not draft:
        return Outcome(None, "Use /start to begin.")
    if event.action == "/status":
        return render(draft, config)
    if not event.token or event.token != draft.token:
        return Outcome(draft, "This choice has expired. Use /status to resume.")
    if draft.step == "review":
        if event.action == "back":
            return render(advance(draft, "service", now, service="", timing="", readiness=""), config)
        if event.action == "confirm":
            days = option(config.timing, draft.timing).value
            defined = option(config.readiness, draft.readiness).value
            decision = "scope_review" if defined and 0 < days <= config.max_days else "clarification"
            accepted = replace(draft, step="accepted", updated=now)
            return Outcome(accepted, f"Enquiry received. Reference {draft.reference}.", qualification=decision)
    elif draft.step in DRAFT_STEPS:
        names = {"service": "services", "timing": "timing", "readiness": "readiness"}
        selected = option(getattr(config, names[draft.step]), event.action)
        if selected:
            if draft.step == "service" and selected.value is False:
                return Outcome(draft, "This demonstration does not scope that request. Use /status to choose again.")
            following = DRAFT_STEPS[DRAFT_STEPS.index(draft.step) + 1]
            return render(advance(draft, following, now, **{draft.step: selected.key}), config)
    return Outcome(draft, "That choice is unavailable. Use /status to resume.")
