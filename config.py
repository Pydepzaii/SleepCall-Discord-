"""Configuration loading and validation for SleepCall."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}
_PLACEHOLDER_TOKENS = {"YOUR_BOT_TOKEN", "your_bot_token_here"}


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the SleepCall Discord bot."""

    bot_token: str
    target_user_id: int
    shutdown_delay_seconds: int = 5
    dry_run: bool = True
    friend_user_ids: tuple[int, ...] = ()
    friend_kick: bool = False


def load_dotenv_file(path: Path) -> dict[str, str]:
    """Parse key=value pairs from a .env file without extra dependencies."""
    if not path.is_file():
        return {}

    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def parse_bool(value: str | None, *, default: bool, name: str) -> bool:
    """Parse a boolean environment variable with explicit validation."""
    if value is None or value.strip() == "":
        return default
    normalized = value.strip().lower()
    if normalized in _TRUTHY:
        return True
    if normalized in _FALSY:
        return False
    raise ValueError(f"Giá trị {name} không hợp lệ: {value!r} (dùng true/false).")


def parse_user_id_list(value: str | None, *, name: str) -> tuple[int, ...]:
    """Parse a comma/whitespace-separated list of Discord user IDs."""
    if value is None or value.strip() == "":
        return ()

    seen: set[int] = set()
    result: list[int] = []
    for raw_token in value.replace(",", " ").split():
        try:
            user_id = int(raw_token)
        except ValueError as exc:
            raise ValueError(
                f"{name} phải gồm các Discord User ID dạng số, ngăn cách bằng dấu phẩy; "
                f"giá trị lỗi: {raw_token!r}"
            ) from exc
        if user_id <= 0:
            raise ValueError(f"{name} chỉ chấp nhận ID lớn hơn 0, nhận được: {user_id}")
        if user_id not in seen:
            seen.add(user_id)
            result.append(user_id)
    return tuple(result)


def load_settings(
    env_path: Path | None = None,
    *,
    dry_run_override: bool | None = None,
) -> Settings:
    """Load and validate settings from environment variables and .env."""
    file_values = load_dotenv_file(env_path or Path(".env"))

    def get_value(key: str) -> str | None:
        return os.environ.get(key, file_values.get(key))

    bot_token = (get_value("DISCORD_BOT_TOKEN") or "").strip()
    if not bot_token or bot_token in _PLACEHOLDER_TOKENS:
        raise ValueError(
            "Thiếu DISCORD_BOT_TOKEN hợp lệ. Hãy tạo file .env từ .env.example và điền token bot."
        )

    raw_user_id = (get_value("TARGET_USER_ID") or "").strip()
    if not raw_user_id:
        raise ValueError(
            "Thiếu TARGET_USER_ID. Hãy điền Discord User ID của bạn vào file .env."
        )
    try:
        target_user_id = int(raw_user_id)
    except ValueError as exc:
        raise ValueError(
            f"TARGET_USER_ID phải là số nguyên Discord ID hợp lệ, nhận được: {raw_user_id!r}"
        ) from exc
    if target_user_id <= 0:
        raise ValueError("TARGET_USER_ID phải lớn hơn 0.")

    raw_delay = (get_value("SHUTDOWN_DELAY_SECONDS") or "").strip()
    if not raw_delay:
        shutdown_delay_seconds = 5
    else:
        try:
            shutdown_delay_seconds = int(raw_delay)
        except ValueError as exc:
            raise ValueError(
                f"SHUTDOWN_DELAY_SECONDS phải là số nguyên, nhận được: {raw_delay!r}"
            ) from exc
        if shutdown_delay_seconds < 0:
            raise ValueError("SHUTDOWN_DELAY_SECONDS không được âm.")

    dry_run = (
        dry_run_override
        if dry_run_override is not None
        else parse_bool(get_value("DRY_RUN"), default=True, name="DRY_RUN")
    )

    friend_user_ids = parse_user_id_list(
        get_value("FRIEND_USER_IDS"),
        name="FRIEND_USER_IDS",
    )
    friend_kick = parse_bool(
        get_value("FRIEND_KICK"),
        default=False,
        name="FRIEND_KICK",
    )

    return Settings(
        bot_token=bot_token,
        target_user_id=target_user_id,
        shutdown_delay_seconds=shutdown_delay_seconds,
        dry_run=dry_run,
        friend_user_ids=friend_user_ids,
        friend_kick=friend_kick,
    )
