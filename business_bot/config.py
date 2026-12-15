from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import re
import tomllib


class ConfigError(ValueError):
    """An operator-facing configuration error with a safe fixed message."""


KEY = re.compile(r"[a-z][a-z0-9_]{0,15}")
TOKEN = re.compile(r"[0-9]{5,16}:[A-Za-z0-9_-]{20,100}")
ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Option:
    key: str
    label: str
    value: bool | int


@dataclass(frozen=True)
class FlowConfig:
    welcome: str
    max_days: int
    services: tuple[Option, ...]
    timing: tuple[Option, ...]
    readiness: tuple[Option, ...]
    revision: str


@dataclass(frozen=True)
class Settings:
    staff_chat_id: int = field(repr=False)
    token: str = field(repr=False)
    poll_seconds: int = 10
    draft_hours: int = 24
    lead_days: int = 30

    @classmethod
    def load(cls, env):
        token = env.get("BOT_TOKEN", "")
        token_file = env.get("BOT_TOKEN_FILE", "")
        if token and token_file:
            raise ConfigError("Set one token source.")
        if token_file:
            try:
                with Path(token_file).open(encoding="utf-8") as handle:
                    token = handle.read(200)
            except (OSError, UnicodeError):
                raise ConfigError("The token file could not be read.") from None
        token = token.strip()
        if not TOKEN.fullmatch(token):
            raise ConfigError("Set a valid bot token through a runtime secret.")
        raw_staff = env.get("BOT_STAFF_CHAT_ID", "")
        if not re.fullmatch(r"-[1-9][0-9]{0,14}", raw_staff):
            raise ConfigError("Set the staff chat ID to a private group ID.")
        staff = int(raw_staff)
        if abs(staff) >= 2**52:
            raise ConfigError("The staff chat ID is out of range.")
        return cls(
            staff_chat_id=staff,
            token=token,
            poll_seconds=bounded(env, "BOT_POLL_SECONDS", 10, 1, 25),
            draft_hours=bounded(env, "BOT_DRAFT_HOURS", 24, 1, 168),
            lead_days=bounded(env, "BOT_LEAD_DAYS", 30, 1, 365),
        )


def bounded(env, key, default, low, high):
    value = str(env.get(key, default))
    if not re.fullmatch(r"[0-9]{1,5}", value) or not low <= int(value) <= high:
        raise ConfigError(f"{key} is out of range.")
    return int(value)


def options(raw, name, field_name, value_type):
    entries = raw.get(name)
    if not isinstance(entries, list) or not 2 <= len(entries) <= 8:
        raise ConfigError(f"Configure two to eight {name} options.")
    result = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"key", "label", field_name}:
            raise ConfigError(f"Invalid {name} option fields.")
        key, label, value = entry["key"], entry["label"], entry[field_name]
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ConfigError(f"Invalid {name} option key.")
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 56 or not label.isprintable():
            raise ConfigError(f"Invalid {name} option label.")
        if type(value) is not value_type or (value_type is int and not 0 <= value <= 365):
            raise ConfigError(f"Invalid {name} option value.")
        result.append(Option(key, label.strip(), value))
    if len({item.key for item in result}) != len(result):
        raise ConfigError(f"Duplicate {name} option key.")
    return tuple(result)


def load_flow(path):
    try:
        with Path(path).open("rb") as handle:
            body = handle.read(32_769)
        if len(body) > 32_768:
            raise ConfigError("Flow configuration is too large.")
        raw = tomllib.loads(body.decode("utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError, RecursionError):
        raise ConfigError("Flow configuration could not be read or parsed.") from None
    if set(raw) != {"welcome", "max_days", "services", "timing", "readiness"}:
        raise ConfigError("Flow configuration contains missing or unexpected fields.")
    welcome, max_days = raw["welcome"], raw["max_days"]
    if not isinstance(welcome, str) or not 1 <= len(welcome.strip()) <= 300 or not welcome.isprintable():
        raise ConfigError("Configure a short welcome message.")
    if type(max_days) is not int or not 1 <= max_days <= 365:
        raise ConfigError("The qualification timeframe is out of range.")
    services = options(raw, "services", "supported", bool)
    timing = options(raw, "timing", "days", int)
    readiness = options(raw, "readiness", "defined", bool)
    if not any(x.value is True for x in services) or {x.value for x in readiness} != {True, False}:
        raise ConfigError("Configure a supported service and both readiness outcomes.")
    if not any(0 < x.value <= max_days for x in timing):
        raise ConfigError("Configure one timing option inside the qualification window.")
    return FlowConfig(welcome.strip(), max_days, services, timing, readiness, hashlib.sha256(body).hexdigest())
