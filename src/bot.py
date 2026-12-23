"""Discord bot entrypoint: background polling loops + slash commands.

Run with:  python -m src.bot
"""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .canvas_client import CanvasAuthError, CanvasClient, CanvasError
from .config import Config, ConfigError, load_config
from .formatter import (
    activity_sort_key,
    build_activity_embed,
    build_due_list_embed,
    build_reminder_embed,
    extract_todo_assignment,
)
from .storage import StateStore

log = logging.getLogger("mango_bot")

REMINDER_INTERVAL_MINUTES = 30
RECENT_LIMIT = 5
DUE_LIMIT = 10


@dataclass(frozen=True)
class PollResult:
    posted: int = 0
    baseline: int = 0  # >0 only on first run (items recorded silently)
    failed: int = 0


def is_allowed_channel(channel_id: int | None, allowed_channel_id: int) -> bool:
    """Slash commands are only accepted in the configured notification channel."""
    return channel_id is not None and channel_id == allowed_channel_id


def canvas_error_message(exc: Exception) -> str:
    if isinstance(exc, CanvasAuthError):
        return "CANVAS_TOKEN ไม่ถูกต้องหรือหมดอายุ (401) กรุณาตรวจสอบไฟล์ `.env`"
    return "ไม่สามารถเชื่อมต่อ Mango Canvas ได้ในขณะนี้ กรุณาลองใหม่ภายหลัง"


class MangoBot(commands.Bot):
    def __init__(self, config: Config) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.default(),
            help_command=None,
        )
        self.config = config
        self.canvas = CanvasClient(config.canvas_base_url, config.canvas_token)
        self.state = StateStore(config.state_file)
        self._poll_lock = asyncio.Lock()
        self._reminder_lock = asyncio.Lock()
        self._channel: discord.abc.Messageable | None = None
        self.poll_loop: tasks.Loop | None = None
        self.reminder_loop: tasks.Loop | None = None

    # ------------------------------------------------------------------ lifecycle
    async def setup_hook(self) -> None:
        await self.add_cog(CanvasCommands(self))
        await self._sync_commands()

        self.poll_loop = tasks.loop(minutes=self.config.poll_interval_minutes)(self._poll_tick)
        self.poll_loop.before_loop(self._wait_ready)
        self.reminder_loop = tasks.loop(minutes=REMINDER_INTERVAL_MINUTES)(self._reminder_tick)
        self.reminder_loop.before_loop(self._wait_ready)
        self.poll_loop.start()
        self.reminder_loop.start()

    async def _sync_commands(self) -> None:
        try:
            if self.config.discord_guild_id:
                guild = discord.Object(id=self.config.discord_guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("Synced %d slash commands to guild %s", len(synced), guild.id)
            else:
                synced = await self.tree.sync()
                log.info("Synced %d slash commands globally (may take up to 1h)", len(synced))
        except discord.HTTPException:
            log.exception(
                "Slash command sync failed - is the bot in the guild and invited with "
                "the 'applications.commands' scope?"
            )

    async def _wait_ready(self) -> None:
        await self.wait_until_ready()

    async def on_ready(self) -> None:
        log.info("Logged in as %s (id=%s) in %d guild(s)", self.user, self.user and self.user.id, len(self.guilds))

    async def close(self) -> None:
        for loop in (self.poll_loop, self.reminder_loop):
            if loop is not None and loop.is_running():
                loop.cancel()
        await self.canvas.close()
        await super().close()

    # ------------------------------------------------------------------ helpers
    async def get_target_channel(self) -> discord.abc.Messageable:
        if self._channel is not None:
            return self._channel
        cid = self.config.discord_channel_id
        channel = self.get_channel(cid) or await self.fetch_channel(cid)
        if not isinstance(channel, discord.abc.Messageable):
            raise RuntimeError(f"Channel {cid} is not a text channel")
        self._channel = channel
        return channel

    async def course_names(self) -> dict[int, str]:
        try:
            return await self.canvas.get_course_names()
        except CanvasError as exc:
            log.warning("Could not fetch course names: %s", exc)
            return {}

    def course_name_for(self, item: dict[str, Any], names: dict[int, str]) -> str | None:
        cid = item.get("course_id")
        try:
            return names.get(int(cid)) if cid is not None else None
        except (TypeError, ValueError):
            return None

    # ------------------------------------------------------------------ activity polling
    async def run_poll_cycle(self) -> PollResult:
        async with self._poll_lock:
            items = [i for i in await self.canvas.get_activity_stream() if i.get("id") is not None]

            if self.state.is_first_run:
                added = self.state.record_baseline(i["id"] for i in items)
                log.info("First run: recorded %d existing items as baseline (no posts)", added)
                return PollResult(baseline=len(items))

            new_items = sorted(
                (i for i in items if not self.state.has_seen(i["id"])), key=activity_sort_key
            )
            if not new_items:
                return PollResult()

            channel = await self.get_target_channel()
            names = await self.course_names()
            posted = failed = 0
            try:
                for item in new_items:  # oldest first
                    embed = build_activity_embed(item, self.course_name_for(item, names))
                    try:
                        await channel.send(embed=embed)
                    except discord.Forbidden:
                        log.error("Missing permission to post in channel %s", self.config.discord_channel_id)
                        raise
                    except discord.HTTPException as exc:
                        failed += 1
                        if 400 <= exc.status < 500:
                            # Malformed embed etc. - skip permanently to avoid retry loops.
                            log.error("Discord rejected item %s (%s); skipping", item["id"], exc)
                            self.state.mark_seen([item["id"]])
                            continue
                        log.warning("Discord error for item %s (%s); will retry next cycle", item["id"], exc)
                        break
                    self.state.mark_seen([item["id"]])
                    posted += 1
            finally:
                self.state.save()
            log.info("Posted %d new notification(s)", posted)
            return PollResult(posted=posted, failed=failed)

    async def _poll_tick(self) -> None:
        try:
            await self.run_poll_cycle()
        except CanvasAuthError as exc:
            log.error("Activity poll failed: %s", exc)
        except Exception:
            log.exception("Activity poll cycle failed")

    # ------------------------------------------------------------------ deadline reminders
    async def run_reminder_cycle(self) -> int:
        async with self._reminder_lock:
            todos = await self.canvas.get_todo()
            now = datetime.now(timezone.utc)
            sent = 0
            try:
                for todo in todos:
                    a = extract_todo_assignment(todo)
                    if a is None or a.due_at is None:
                        continue
                    threshold = self.state.pending_reminder(a.id, a.due_at - now)
                    if threshold is None:
                        continue
                    channel = await self.get_target_channel()
                    try:
                        await channel.send(embed=build_reminder_embed(a, threshold, now))
                    except discord.HTTPException as exc:
                        log.error("Failed to send reminder for %s: %s", a.id, exc)
                        continue
                    self.state.record_reminder(a.id, threshold)
                    sent += 1
            finally:
                if sent:
                    self.state.save()
            if sent:
                log.info("Sent %d deadline reminder(s)", sent)
            return sent

    async def _reminder_tick(self) -> None:
        try:
            await self.run_reminder_cycle()
        except CanvasAuthError as exc:
            log.error("Reminder cycle failed: %s", exc)
        except Exception:
            log.exception("Reminder cycle failed")


class CanvasCommands(commands.Cog):
    def __init__(self, bot: MangoBot) -> None:
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Applied to every slash command in this cog: allow only the configured channel."""
        allowed = self.bot.config.discord_channel_id
        if is_allowed_channel(interaction.channel_id, allowed):
            return True
        log.info(
            "Rejected /%s from user %s in channel %s (allowed: %s)",
            interaction.command.name if interaction.command else "?",
            interaction.user.id, interaction.channel_id, allowed,
        )
        await interaction.response.send_message(
            f"ใช้คำสั่งนี้ได้เฉพาะในช่อง <#{allowed}> เท่านั้น", ephemeral=True
        )
        return False

    @app_commands.command(name="due", description="แสดงงานที่ใกล้ถึงกำหนดส่ง (สูงสุด 10 รายการ)")
    async def due(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            todos = await self.bot.canvas.get_todo()
        except CanvasError as exc:
            log.warning("/due failed: %s", exc)
            await interaction.followup.send(canvas_error_message(exc), ephemeral=True)
            return
        await interaction.followup.send(
            embed=build_due_list_embed(todos, limit=DUE_LIMIT), ephemeral=True
        )

    @app_commands.command(name="recent", description="แสดงการแจ้งเตือนล่าสุด 5 รายการจาก Mango Canvas")
    async def recent(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            items = await self.bot.canvas.get_activity_stream()
        except CanvasError as exc:
            log.warning("/recent failed: %s", exc)
            await interaction.followup.send(canvas_error_message(exc), ephemeral=True)
            return
        latest = sorted(items, key=activity_sort_key, reverse=True)[:RECENT_LIMIT]
        if not latest:
            await interaction.followup.send("ยังไม่มีการแจ้งเตือนในรายวิชาที่กำลังเรียน", ephemeral=True)
            return
        names = await self.bot.course_names()
        embeds = [build_activity_embed(i, self.bot.course_name_for(i, names)) for i in latest]
        await interaction.followup.send(
            content=f"การแจ้งเตือนล่าสุด {len(embeds)} รายการ", embeds=embeds, ephemeral=True
        )

    @app_commands.command(name="checknow", description="ตรวจสอบการแจ้งเตือนใหม่จาก Mango Canvas ทันที")
    async def checknow(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = await self.bot.run_poll_cycle()
        except CanvasError as exc:
            log.warning("/checknow failed: %s", exc)
            await interaction.followup.send(canvas_error_message(exc), ephemeral=True)
            return
        channel_mention = f"<#{self.bot.config.discord_channel_id}>"
        if result.baseline:
            msg = (
                f"รันครั้งแรก: บันทึกการแจ้งเตือนเดิม {result.baseline} รายการเป็นจุดเริ่มต้น "
                "(ไม่ส่งซ้ำ) รายการใหม่หลังจากนี้จะถูกส่งอัตโนมัติ"
            )
        elif result.posted:
            msg = f"ส่งการแจ้งเตือนใหม่ {result.posted} รายการไปที่ {channel_mention}"
        else:
            msg = "ตรวจสอบแล้ว ไม่มีการแจ้งเตือนใหม่"
        if result.failed:
            msg += f"\nส่งไม่สำเร็จ {result.failed} รายการ (ดู log)"
        await interaction.followup.send(msg, ephemeral=True)

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.CheckFailure):
            return  # already answered in interaction_check
        log.error("Slash command error: %s", error, exc_info=error)
        msg = "เกิดข้อผิดพลาดภายในบอท กรุณาลองใหม่อีกครั้ง"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass


def setup_logging(level: str) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("discord.http").setLevel(logging.WARNING)


def main() -> None:
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"[config error] {exc}\nCopy .env.example to .env and fill in the values.", file=sys.stderr)
        sys.exit(2)

    setup_logging(config.log_level)
    log.info("Starting CMU Mango Canvas bot: %s", config.safe_summary())
    bot = MangoBot(config)
    try:
        bot.run(config.discord_token, log_handler=None)
    except discord.LoginFailure:
        log.error("Discord login failed - DISCORD_TOKEN is invalid")
        sys.exit(1)
    except discord.PrivilegedIntentsRequired:
        log.error("Privileged intents are not enabled for this bot")
        sys.exit(1)


if __name__ == "__main__":
    main()

