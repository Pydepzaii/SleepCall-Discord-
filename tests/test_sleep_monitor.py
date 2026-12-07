"""Unit tests for SleepCall config, voice monitor, sleeptime, and friendkick."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import discord

from config import Settings, load_settings
from main import (
    SleepMonitor,
    create_bot,
    disconnect_users_in_bot,
    main,
    shutdown_windows_pc,
)


class DummyMember:
    def __init__(self, member_id: int, display_name: str | None = None) -> None:
        self.id = member_id
        self.display_name = display_name or f"User-{member_id}"
        self.move_to = AsyncMock()


class DummyChannel:
    def __init__(
        self,
        name: str,
        guild_name: str = "TestGuild",
        members: list[DummyMember] | None = None,
        channel_id: int = 1,
    ) -> None:
        self.id = channel_id
        self.name = name
        self.members = members or []
        self.guild = type(
            "DummyGuild",
            (),
            {
                "name": guild_name,
                "get_channel": lambda _self, cid: self if cid == self.id else None,
            },
        )()


class ConfigTests(unittest.TestCase):
    def test_load_settings_from_dotenv(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "# comment\n"
                'DISCORD_BOT_TOKEN="secret-token-123"\n'
                "TARGET_USER_ID=987654321012345678\n"
                "SHUTDOWN_DELAY_SECONDS=5\n"
                "DRY_RUN=false\n"
                "FRIEND_USER_IDS=111111111111111111, 222222222222222222, 111111111111111111\n"
                "FRIEND_KICK=true\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                settings = load_settings(env_file)

        self.assertEqual(settings.bot_token, "secret-token-123")
        self.assertEqual(settings.target_user_id, 987654321012345678)
        self.assertEqual(settings.shutdown_delay_seconds, 5)
        self.assertFalse(settings.dry_run)
        self.assertEqual(
            settings.friend_user_ids,
            (111111111111111111, 222222222222222222),
        )
        self.assertTrue(settings.friend_kick)

    def test_dry_run_override_takes_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "DISCORD_BOT_TOKEN=secret-token-123\n"
                "TARGET_USER_ID=987654321012345678\n"
                "DRY_RUN=false\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                settings = load_settings(env_file, dry_run_override=True)

        self.assertTrue(settings.dry_run)
        self.assertEqual(settings.friend_user_ids, ())
        self.assertFalse(settings.friend_kick)

    def test_rejects_placeholder_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "DISCORD_BOT_TOKEN=your_bot_token_here\n"
                "TARGET_USER_ID=987654321012345678\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    load_settings(env_file)

    def test_rejects_invalid_user_id_friend_id_and_negative_delay(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "DISCORD_BOT_TOKEN=secret-token-123\n"
                "TARGET_USER_ID=not-a-number\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    load_settings(env_file)

            env_file.write_text(
                "DISCORD_BOT_TOKEN=secret-token-123\n"
                "TARGET_USER_ID=987654321012345678\n"
                "SHUTDOWN_DELAY_SECONDS=-1\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    load_settings(env_file)

            env_file.write_text(
                "DISCORD_BOT_TOKEN=secret-token-123\n"
                "TARGET_USER_ID=987654321012345678\n"
                "FRIEND_USER_IDS=123,abc\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    load_settings(env_file)


class SleepMonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_leaving_voice_triggers_shutdown_after_delay(self) -> None:
        called = 0

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=0.05,
            dry_run=False,
            shutdown_fn=fake_shutdown,
        )
        ch1 = DummyChannel("General")
        await monitor.handle_voice_state_update(111, ch1, None)

        self.assertTrue(monitor.is_countdown_active)
        self.assertEqual(called, 0)

        await asyncio.sleep(0.08)
        self.assertEqual(called, 1)
        self.assertFalse(monitor.is_countdown_active)

    async def test_switching_channels_does_not_trigger_shutdown(self) -> None:
        called = 0

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=0.03,
            dry_run=False,
            shutdown_fn=fake_shutdown,
        )
        ch1 = DummyChannel("Room 1")
        ch2 = DummyChannel("Room 2")
        await monitor.handle_voice_state_update(111, ch1, ch2)

        self.assertFalse(monitor.is_countdown_active)
        await asyncio.sleep(0.05)
        self.assertEqual(called, 0)

    async def test_mute_or_deafen_same_channel_does_not_trigger_shutdown(self) -> None:
        called = 0

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=0.03,
            dry_run=False,
            shutdown_fn=fake_shutdown,
        )
        ch1 = DummyChannel("Room 1")
        await monitor.handle_voice_state_update(111, ch1, ch1)

        self.assertFalse(monitor.is_countdown_active)
        await asyncio.sleep(0.05)
        self.assertEqual(called, 0)

    async def test_other_user_leaving_does_not_trigger_shutdown(self) -> None:
        called = 0

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=0.03,
            dry_run=False,
            shutdown_fn=fake_shutdown,
        )
        ch1 = DummyChannel("Room 1")
        await monitor.handle_voice_state_update(222, ch1, None)

        self.assertFalse(monitor.is_countdown_active)
        await asyncio.sleep(0.05)
        self.assertEqual(called, 0)

    async def test_rejoining_within_delay_cancels_shutdown(self) -> None:
        called = 0

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=0.08,
            dry_run=False,
            shutdown_fn=fake_shutdown,
        )
        ch1 = DummyChannel("Room 1")
        await monitor.handle_voice_state_update(111, ch1, None)
        self.assertTrue(monitor.is_countdown_active)

        await asyncio.sleep(0.02)
        await monitor.handle_voice_state_update(111, None, ch1)
        self.assertFalse(monitor.is_countdown_active)

        await asyncio.sleep(0.1)
        self.assertEqual(called, 0)

    async def test_manual_cancel_stops_countdown(self) -> None:
        called = 0

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=0.08,
            dry_run=False,
            shutdown_fn=fake_shutdown,
        )
        ch1 = DummyChannel("Room 1")
        await monitor.handle_voice_state_update(111, ch1, None)
        self.assertTrue(monitor.cancel_pending_shutdown())
        self.assertFalse(monitor.cancel_pending_shutdown())

        await asyncio.sleep(0.1)
        self.assertEqual(called, 0)

    async def test_dry_run_skips_kick_and_shutdown_callback(self) -> None:
        called = 0
        kicked_batches: list[list[int]] = []

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        async def fake_kick(user_ids, _channel, _reason) -> list[int]:
            kicked_batches.append(list(user_ids))
            return list(user_ids)

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=0.03,
            dry_run=True,
            friend_user_ids=(222, 333),
            friend_kick_enabled=True,
            shutdown_fn=fake_shutdown,
            kick_users_fn=fake_kick,
        )
        ch1 = DummyChannel("Room 1")
        await monitor.handle_voice_state_update(111, ch1, None)

        await asyncio.sleep(0.06)
        self.assertEqual(called, 0)
        self.assertEqual(kicked_batches, [])

    async def test_friendkick_kicks_friends_on_disconnect_when_enabled(self) -> None:
        called = 0
        kicked_batches: list[tuple[list[int], object | None]] = []

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        async def fake_kick(user_ids, channel, _reason) -> list[int]:
            kicked_batches.append((list(user_ids), channel))
            return list(user_ids)

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=0.03,
            dry_run=False,
            friend_user_ids=(222, 333),
            friend_kick_enabled=False,
            shutdown_fn=fake_shutdown,
            kick_users_fn=fake_kick,
        )
        ch1 = DummyChannel("Room 1")
        await monitor.handle_voice_state_update(111, ch1, None)
        await asyncio.sleep(0.06)
        self.assertEqual(called, 1)
        self.assertEqual(kicked_batches, [])

        monitor.set_friend_kick(True)
        await monitor.handle_voice_state_update(111, ch1, None)
        await asyncio.sleep(0.06)
        self.assertEqual(called, 2)
        self.assertEqual(kicked_batches, [([222, 333], ch1)])

    async def test_sleeptime_kicks_user_and_friends_then_shuts_down(self) -> None:
        events: list[str] = []
        ch1 = DummyChannel("SleepRoom")

        def fake_shutdown() -> None:
            events.append("shutdown")

        async def fake_kick(user_ids, _channel, _reason) -> list[int]:
            events.append(f"kick:{list(user_ids)}")
            # Simulate Discord firing on_voice_state_update while kicking user
            await monitor.handle_voice_state_update(111, ch1, None)
            return list(user_ids)

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=5,
            dry_run=False,
            friend_user_ids=(222, 333),
            friend_kick_enabled=True,
            shutdown_fn=fake_shutdown,
            kick_users_fn=fake_kick,
        )
        monitor.schedule_sleeptime(0.04)
        self.assertTrue(monitor.is_sleeptime_active)
        self.assertIsNotNone(monitor.sleeptime_remaining_seconds())

        await asyncio.sleep(0.08)
        self.assertEqual(events, ["kick:[111, 222, 333]", "shutdown"])
        self.assertFalse(monitor.is_sleeptime_active)
        self.assertFalse(monitor.is_countdown_active)

    async def test_cancel_sleeptime_prevents_kick_and_shutdown(self) -> None:
        called = 0
        kicked = 0

        def fake_shutdown() -> None:
            nonlocal called
            called += 1

        async def fake_kick(user_ids, _channel, _reason) -> list[int]:
            nonlocal kicked
            kicked += len(user_ids)
            return list(user_ids)

        monitor = SleepMonitor(
            target_user_id=111,
            delay_seconds=5,
            dry_run=False,
            shutdown_fn=fake_shutdown,
            kick_users_fn=fake_kick,
        )
        monitor.schedule_sleeptime(0.06)
        self.assertEqual(monitor.cancel_all(), (False, True))
        await asyncio.sleep(0.09)
        self.assertEqual(called, 0)
        self.assertEqual(kicked, 0)

    async def test_disconnect_users_in_bot_moves_matching_members_to_none(self) -> None:
        m_target = DummyMember(111)
        m_friend = DummyMember(222)
        m_other = DummyMember(999)
        m_bot = DummyMember(777)
        ch = DummyChannel("Sleep", members=[m_target, m_friend, m_other, m_bot], channel_id=10)
        guild = type(
            "FakeGuild",
            (),
            {
                "name": "G1",
                "voice_channels": [ch],
                "stage_channels": [],
                "get_channel": lambda _self, cid: ch if cid == 10 else None,
            },
        )()
        ch.guild = guild
        fake_bot = type("FakeBot", (), {"user": m_bot, "guilds": [guild]})()

        kicked = await disconnect_users_in_bot(
            fake_bot,  # type: ignore[arg-type]
            target_user_id=111,
            user_ids=[111, 222, 777],
            preferred_channel=None,
            reason="test",
        )
        self.assertEqual(kicked, [111, 222])
        m_target.move_to.assert_awaited_once_with(None, reason="test")
        m_friend.move_to.assert_awaited_once_with(None, reason="test")
        m_other.move_to.assert_not_called()
        m_bot.move_to.assert_not_called()


class BotSetupAndShutdownCommandTests(unittest.TestCase):
    def test_create_bot_registers_expected_slash_commands(self) -> None:
        settings = Settings(
            bot_token="secret-token-123",
            target_user_id=123456789012345678,
            shutdown_delay_seconds=5,
            dry_run=True,
            friend_user_ids=(222, 333),
            friend_kick=True,
        )
        bot, monitor = create_bot(settings)
        cmd_map = {cmd.name: cmd for cmd in bot.pending_application_commands}
        self.assertEqual(
            set(cmd_map.keys()),
            {"status", "cancel", "sleeptime", "friendkick"},
        )
        self.assertEqual([opt.name for opt in cmd_map["sleeptime"].options], ["seconds"])
        self.assertEqual([opt.name for opt in cmd_map["friendkick"].options], ["enabled"])
        self.assertTrue(monitor.friend_kick_enabled)
        self.assertEqual(monitor.friend_user_ids, (222, 333))

    def test_shutdown_windows_pc_invokes_shutdown_exe(self) -> None:
        with patch("main.os.name", "nt"), patch("main.subprocess.run") as mock_run:
            shutdown_windows_pc()

        mock_run.assert_called_once_with(["shutdown", "/s", "/t", "0"], check=True)

    def test_main_handles_login_failure_cleanly(self) -> None:
        fake_settings = Settings(
            bot_token="bad-token",
            target_user_id=123456789012345678,
            shutdown_delay_seconds=5,
            dry_run=True,
        )

        class FakeBot:
            def run(self, token: str) -> None:
                raise discord.LoginFailure("Improper token has been passed.")

        with (
            patch("main.load_settings", return_value=fake_settings),
            patch("main.create_bot", return_value=(FakeBot(), SleepMonitor(123456789012345678))),
        ):
            exit_code = main(["--dry-run"])

        self.assertEqual(exit_code, 1)


if __name__ == "__main__":
    unittest.main()
