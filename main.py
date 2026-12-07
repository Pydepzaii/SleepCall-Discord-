from __future__ import annotations

import argparse
import asyncio
import logging
import os
import subprocess
import sys
from typing import Awaitable, Callable, Sequence

import discord

from config import Settings, load_settings

logger = logging.getLogger("sleepcall")

KickUsersFn = Callable[[Sequence[int], object | None, str], Awaitable[list[int]]]


def shutdown_windows_pc() -> None:
    if os.name != "nt":
        raise RuntimeError(f"Chỉ hỗ trợ tự động tắt máy trên Windows (os.name={os.name!r}).")
    subprocess.run(["shutdown", "/s", "/f", "/t", "0"], check=True)


def _channel_label(channel: object | None) -> str:
    if channel is None:
        return "None"
    name = getattr(channel, "name", None)
    guild = getattr(channel, "guild", None)
    guild_name = getattr(guild, "name", None)
    if name and guild_name:
        return f"{guild_name}/{name}"
    if name:
        return str(name)
    return str(channel)


def _dedupe_ids(user_ids: Sequence[int]) -> list[int]:
    seen: set[int] = set()
    ordered: list[int] = []
    for uid in user_ids:
        if uid not in seen:
            seen.add(uid)
            ordered.append(uid)
    return ordered


def _iter_voice_channels(guild: object) -> list[object]:
    voice_channels = list(getattr(guild, "voice_channels", []) or [])
    stage_channels = list(getattr(guild, "stage_channels", []) or [])
    return voice_channels + stage_channels


def _find_voice_channel_for_user(bot: discord.Bot, user_id: int) -> object | None:
    for guild in bot.guilds:
        for channel in _iter_voice_channels(guild):
            for member in getattr(channel, "members", []) or []:
                if getattr(member, "id", None) == user_id:
                    return channel
    return None


def _refresh_channel(channel: object | None) -> object | None:
    if channel is None:
        return None
    guild = getattr(channel, "guild", None)
    channel_id = getattr(channel, "id", None)
    if guild is not None and channel_id is not None:
        return guild.get_channel(channel_id) or channel
    return channel


async def disconnect_users_in_bot(
        bot: discord.Bot,
        target_user_id: int,
        user_ids: Sequence[int],
        preferred_channel: object | None,
        reason: str,
) -> list[int]:
    remaining = set(_dedupe_ids(user_ids))
    bot_user_id = getattr(getattr(bot, "user", None), "id", None)
    if bot_user_id is not None:
        remaining.discard(bot_user_id)
    if not remaining:
        return []

    kicked: list[int] = []
    channel = _refresh_channel(preferred_channel)
    if channel is None and target_user_id in remaining:
        channel = _find_voice_channel_for_user(bot, target_user_id)

    async def kick_from_channel(vc: object) -> None:
        for member in list(getattr(vc, "members", []) or []):
            member_id = getattr(member, "id", None)
            if member_id not in remaining:
                continue
            try:
                await member.move_to(None, reason=reason)
                kicked.append(member_id)
                remaining.discard(member_id)
                logger.info(
                    "Đã kick %s (ID: %s) khỏi %s.",
                    getattr(member, "display_name", member_id),
                    member_id,
                    _channel_label(vc),
                )
            except discord.Forbidden:
                logger.warning(
                    "Không thể kick %s (ID: %s) khỏi %s: bot thiếu quyền Move Members.",
                    getattr(member, "display_name", member_id),
                    member_id,
                    _channel_label(vc),
                )
            except discord.HTTPException:
                logger.exception(
                    "Lỗi Discord API khi kick %s (ID: %s) khỏi %s.",
                    getattr(member, "display_name", member_id),
                    member_id,
                    _channel_label(vc),
                )

    if channel is not None:
        await kick_from_channel(channel)

    if remaining:
        for guild in bot.guilds:
            for vc in _iter_voice_channels(guild):
                if not remaining:
                    break
                if vc is channel:
                    continue
                await kick_from_channel(vc)

    return kicked


class SleepMonitor:
    """Tracks target user's voice state, sleeptime timer, and optional friendkick."""

    def __init__(
            self,
            target_user_id: int,
            delay_seconds: float = 5,
            dry_run: bool = True,
            friend_user_ids: Sequence[int] = (),
            friend_kick_enabled: bool = False,
            shutdown_fn: Callable[[], None] = shutdown_windows_pc,
            kick_users_fn: KickUsersFn | None = None,
    ) -> None:
        self.target_user_id = target_user_id
        self.delay_seconds = delay_seconds
        self.dry_run = dry_run
        self.friend_user_ids: tuple[int, ...] = tuple(
            uid for uid in _dedupe_ids(friend_user_ids) if uid != target_user_id
        )
        self.friend_kick_enabled = friend_kick_enabled
        self._shutdown_fn = shutdown_fn
        self._kick_users_fn = kick_users_fn
        self._pending_task: asyncio.Task[None] | None = None
        self._sleeptime_task: asyncio.Task[None] | None = None
        self._sleeptime_deadline: float | None = None
        self._suppress_disconnect_trigger = False

    @property
    def is_countdown_active(self) -> bool:
        """Return True while a disconnect shutdown countdown task is running."""
        return self._pending_task is not None and not self._pending_task.done()

    @property
    def is_sleeptime_active(self) -> bool:
        """Return True while a /sleeptime timer is running."""
        return self._sleeptime_task is not None and not self._sleeptime_task.done()

    def sleeptime_remaining_seconds(self) -> float | None:
        """Return remaining seconds for the active /sleeptime timer, if any."""
        if not self.is_sleeptime_active or self._sleeptime_deadline is None:
            return None
        return max(0.0, self._sleeptime_deadline - asyncio.get_running_loop().time())

    def set_friend_kick(self, enabled: bool) -> bool:
        """Enable or disable kicking friends alongside the target user."""
        self.friend_kick_enabled = enabled
        logger.info("Đã %s chế độ friendkick.", "BẬT" if enabled else "TẮT")
        return self.friend_kick_enabled

    def cancel_pending_shutdown(self) -> bool:
        """Cancel an active disconnect shutdown countdown if one is scheduled."""
        if self._pending_task is not None and not self._pending_task.done():
            self._pending_task.cancel()
            self._pending_task = None
            return True
        return False

    def cancel_sleeptime(self) -> bool:
        """Cancel an active /sleeptime timer if one is scheduled."""
        if self._sleeptime_task is not None and not self._sleeptime_task.done():
            self._sleeptime_task.cancel()
            self._sleeptime_task = None
            self._sleeptime_deadline = None
            return True
        return False

    def cancel_all(self) -> tuple[bool, bool]:
        """Cancel both disconnect countdown and /sleeptime timer."""
        return self.cancel_pending_shutdown(), self.cancel_sleeptime()

    def schedule_sleeptime(self, seconds: float) -> None:
        """Schedule kicking target user (and friends if enabled) plus PC shutdown."""
        if seconds <= 0:
            raise ValueError("Số giây hẹn giờ /sleeptime phải lớn hơn 0.")
        self.cancel_sleeptime()
        loop = asyncio.get_running_loop()
        self._sleeptime_deadline = loop.time() + seconds
        logger.info("Đã hẹn giờ /sleeptime sau %ss.", seconds)
        self._sleeptime_task = asyncio.create_task(self._run_sleeptime(seconds))

    async def handle_voice_state_update(
            self,
            member_id: int,
            before_channel: object | None,
            after_channel: object | None,
    ) -> None:
        """React to a Discord voice state change for the monitored user."""
        if member_id != self.target_user_id:
            return

        if self._suppress_disconnect_trigger and after_channel is None:
            return

        if after_channel is not None:
            if self.cancel_pending_shutdown():
                logger.info(
                    "Người dùng đã vào lại voice (%s) — đã hủy đếm ngược tắt máy.",
                    _channel_label(after_channel),
                )
            elif before_channel is None:
                logger.info("Đã vào voice channel: %s", _channel_label(after_channel))
            elif before_channel != after_channel:
                logger.info(
                    "Đã chuyển voice channel: %s -> %s (không tắt máy).",
                    _channel_label(before_channel),
                    _channel_label(after_channel),
                )
            return

        if before_channel is not None and after_channel is None:
            if self.is_countdown_active:
                return
            logger.warning(
                "Đã thoát hẳn voice channel (%s). Bắt đầu đếm ngược %ds để tắt máy...",
                _channel_label(before_channel),
                self.delay_seconds,
            )
            self._pending_task = asyncio.create_task(
                self._countdown_and_shutdown(before_channel)
            )

    async def _kick_if_needed(
            self,
            user_ids: Sequence[int],
            preferred_channel: object | None,
            reason: str,
    ) -> None:
        unique_ids = _dedupe_ids(user_ids)
        if not unique_ids:
            return
        if self.dry_run:
            logger.info(
                "[DRY-RUN] Bỏ qua kick khỏi voice đối với user ID: %s (lý do: %s).",
                ", ".join(str(uid) for uid in unique_ids),
                reason,
            )
            return
        if self._kick_users_fn is None:
            logger.warning("Không có hàm kick voice được cấu hình.")
            return
        await self._kick_users_fn(unique_ids, preferred_channel, reason)

    def _perform_shutdown(self, context_label: str) -> None:
        if self.dry_run:
            logger.info(
                "[DRY-RUN] %s — bỏ qua lệnh tắt máy thật (shutdown /s /t 0).",
                context_label,
            )
            return

        logger.warning("%s — đang thực thi lệnh tắt máy...", context_label)
        try:
            self._shutdown_fn()
        except Exception:
            logger.exception("Không thể thực thi lệnh tắt máy.")

    async def _countdown_and_shutdown(self, left_channel: object | None) -> None:
        current = asyncio.current_task()
        try:
            await asyncio.sleep(self.delay_seconds)
            if self.friend_kick_enabled and self.friend_user_ids:
                await self._kick_if_needed(
                    self.friend_user_ids,
                    left_channel,
                    "SleepCall friendkick",
                )
            self._perform_shutdown(f"Đã hết {self.delay_seconds}s")
        except asyncio.CancelledError:
            logger.info("Đã hủy đếm ngược tắt máy.")
            raise
        finally:
            if self._pending_task is current:
                self._pending_task = None

    async def _run_sleeptime(self, seconds: float) -> None:
        current = asyncio.current_task()
        try:
            await asyncio.sleep(seconds)
            self.cancel_pending_shutdown()
            users_to_kick = [self.target_user_id]
            if self.friend_kick_enabled and self.friend_user_ids:
                users_to_kick.extend(self.friend_user_ids)

            self._suppress_disconnect_trigger = True
            try:
                await self._kick_if_needed(
                    users_to_kick,
                    None,
                    f"SleepCall /sleeptime ({seconds}s)",
                )
            finally:
                self._suppress_disconnect_trigger = False

            self._perform_shutdown(f"Hết giờ /sleeptime ({seconds}s)")
        except asyncio.CancelledError:
            logger.info("Đã hủy hẹn giờ /sleeptime.")
            raise
        finally:
            if self._sleeptime_task is current:
                self._sleeptime_task = None
                self._sleeptime_deadline = None


def create_bot(settings: Settings) -> tuple[discord.Bot, SleepMonitor]:
    """Create and configure the Discord bot instance and SleepMonitor."""
    intents = discord.Intents.default()
    bot = discord.Bot(intents=intents)

    async def kick_users(
            user_ids: Sequence[int],
            preferred_channel: object | None,
            reason: str,
    ) -> list[int]:
        return await disconnect_users_in_bot(
            bot,
            settings.target_user_id,
            user_ids,
            preferred_channel,
            reason,
        )

    monitor = SleepMonitor(
        target_user_id=settings.target_user_id,
        delay_seconds=settings.shutdown_delay_seconds,
        dry_run=settings.dry_run,
        friend_user_ids=settings.friend_user_ids,
        friend_kick_enabled=settings.friend_kick,
        kick_users_fn=kick_users,
    )

    @bot.event
    async def on_ready() -> None:
        mode = "DRY-RUN (chỉ log, không kick/tắt máy)" if settings.dry_run else "LIVE (sẽ kick/tắt máy thật)"
        logger.info(
            "Đã đăng nhập với tên: %s | Theo dõi User ID: %s | Chế độ: %s | Trễ: %ds | FriendKick: %s (%d bạn)",
            bot.user,
            settings.target_user_id,
            mode,
            settings.shutdown_delay_seconds,
            "BẬT" if monitor.friend_kick_enabled else "TẮT",
            len(monitor.friend_user_ids),
        )

    @bot.event
    async def on_voice_state_update(
            member: discord.Member,
            before: discord.VoiceState,
            after: discord.VoiceState,
    ) -> None:
        await monitor.handle_voice_state_update(
            member.id,
            before.channel,
            after.channel,
        )

    @bot.slash_command(description="Kiểm tra trạng thái bot theo dõi tắt máy")
    async def status(ctx: discord.ApplicationContext) -> None:
        if ctx.author.id != settings.target_user_id:
            await ctx.respond("Bạn không có quyền sử dụng lệnh này.", ephemeral=True)
            return

        mode = "DRY-RUN (test)" if settings.dry_run else "LIVE (tắt máy thật)"
        countdown = "Đang đếm ngược tắt máy" if monitor.is_countdown_active else "Đang chờ"
        remaining = monitor.sleeptime_remaining_seconds()
        sleeptime_info = (
            f"Còn **{int(round(remaining))} giây**"
            if remaining is not None
            else "Chưa hẹn giờ"
        )
        friend_status = "BẬT" if monitor.friend_kick_enabled else "TẮT"
        await ctx.respond(
            f"Trạng thái thoát call: **{countdown}** (trễ {settings.shutdown_delay_seconds} giây)\n"
            f"Hẹn giờ `/sleeptime`: **{sleeptime_info}**\n"
            f"Chế độ `/friendkick`: **{friend_status}** ({len(monitor.friend_user_ids)} ID bạn bè trong `.env`)\n"
            f"Chế độ vận hành: **{mode}**",
            ephemeral=True,
        )

    @bot.slash_command(description="Hủy đếm ngược tắt máy hoặc hẹn giờ /sleeptime đang chạy")
    async def cancel(ctx: discord.ApplicationContext) -> None:
        if ctx.author.id != settings.target_user_id:
            await ctx.respond("Bạn không có quyền sử dụng lệnh này.", ephemeral=True)
            return

        cancelled_disconnect, cancelled_sleeptime = monitor.cancel_all()
        if not cancelled_disconnect and not cancelled_sleeptime:
            await ctx.respond("Hiện không có lệnh tắt máy hay hẹn giờ nào đang chạy.", ephemeral=True)
            return

        parts: list[str] = []
        if cancelled_disconnect:
            parts.append("đếm ngược tắt máy")
        if cancelled_sleeptime:
            parts.append("hẹn giờ `/sleeptime`")
        await ctx.respond(f"Đã hủy: {', '.join(parts)}.", ephemeral=True)

    @bot.slash_command(
        description="Hẹn giờ kick bạn khỏi voice và tắt máy tính sau số giây",
        options=[
            discord.Option(
                int,
                name="seconds",
                description="Số giây chờ trước khi kick khỏi voice và tắt máy",
                min_value=1,
            )
        ],
    )
    async def sleeptime(ctx: discord.ApplicationContext, seconds: int) -> None:
        if ctx.author.id != settings.target_user_id:
            await ctx.respond("Bạn không có quyền sử dụng lệnh này.", ephemeral=True)
            return

        try:
            monitor.schedule_sleeptime(seconds)
        except ValueError as exc:
            await ctx.respond(str(exc), ephemeral=True)
            return

        extra = (
            f" (sẽ kick kèm **{len(monitor.friend_user_ids)}** bạn bè)"
            if monitor.friend_kick_enabled and monitor.friend_user_ids
            else ""
        )
        prefix = "[DRY-RUN] " if settings.dry_run else ""
        await ctx.respond(
            f"{prefix}Đã hẹn giờ: sau **{seconds} giây** bot sẽ kick bạn khỏi voice{extra} và tắt máy. "
            "Dùng `/cancel` để hủy nếu đổi ý.",
            ephemeral=True,
        )

    @bot.slash_command(
        description="Bật hoặc tắt chế độ kick bạn bè trong FRIEND_USER_IDS cùng lúc",
        options=[
            discord.Option(
                bool,
                name="enabled",
                description="Chọn True để bật hoặc False để tắt kick bạn bè",
            )
        ],
    )
    async def friendkick(ctx: discord.ApplicationContext, enabled: bool) -> None:
        if ctx.author.id != settings.target_user_id:
            await ctx.respond("Bạn không có quyền sử dụng lệnh này.", ephemeral=True)
            return

        monitor.set_friend_kick(enabled)
        state_text = "BẬT" if enabled else "TẮT"
        note = ""
        if enabled and not monitor.friend_user_ids:
            note = "\nLưu ý: `FRIEND_USER_IDS` trong `.env` đang trống — hãy điền ID bạn bè rồi khởi động lại bot."
        elif enabled:
            note = f" (áp dụng cho **{len(monitor.friend_user_ids)}** ID bạn bè trong `.env`)."
        await ctx.respond(
            f"Đã **{state_text}** chế độ `/friendkick`{note}",
            ephemeral=True,
        )

    return bot, monitor


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Discord bot theo dõi voice call và tự tắt máy khi thoát call."
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Chạy chế độ test (không kick/tắt máy thật, ghi đè DRY_RUN trong .env).",
    )
    mode_group.add_argument(
        "--live",
        action="store_true",
        help="Chạy chế độ thật (sẽ kick/tắt máy khi thoát call, ghi đè DRY_RUN trong .env).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Entrypoint for running SleepCall."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    args = parse_args(argv)
    dry_run_override: bool | None = None
    if args.dry_run:
        dry_run_override = True
    elif args.live:
        dry_run_override = False

    try:
        settings = load_settings(dry_run_override=dry_run_override)
    except ValueError as exc:
        logger.error("Lỗi cấu hình: %s", exc)
        return 1

    bot, monitor = create_bot(settings)
    try:
        bot.run(settings.bot_token)
    except discord.LoginFailure:
        logger.error(
            "Đăng nhập Discord thất bại (DISCORD_BOT_TOKEN không hợp lệ). "
            "Hãy vào Discord Developer Portal -> mục Bot -> Reset Token để lấy Bot Token "
            "(dạng 3 phần ngăn cách bởi 2 dấu chấm), không dùng OAuth2 Client Secret."
        )
        return 1
    except KeyboardInterrupt:
        monitor.cancel_all()
        logger.info("Đã dừng bot.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
