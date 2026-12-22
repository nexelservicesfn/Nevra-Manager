from __future__ import annotations

import os
import logging
from pathlib import Path

import discord
from discord.ext import commands
from discord.ext import tasks

from utils.database import Database

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("Vandal")

TOKEN = os.environ.get("DISCORD_TOKEN") or os.environ.get("TOKEN")
GUILD_ID = os.environ.get("MAIN_GUILD_ID") or os.environ.get("GUILD_ID")
DB_PATH = os.environ.get("DB_PATH", "vandal.db")

MEMBER_COUNT_GUILD_ID = 1497680021215514854

if not TOKEN:
    raise RuntimeError(
        "DISCORD_TOKEN is not set. Add it as an environment variable on Railway."
    )

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True


class NYXBot(commands.Bot):
    def __init__(self) -> None:
        super().__init__(command_prefix="!", intents=intents)
        self.db = Database(DB_PATH)

    async def setup_hook(self) -> None:
        await self.db.connect()
        log.info("Database connected: %s", DB_PATH)

        cogs_dir = Path(__file__).parent / "cogs"
        if cogs_dir.is_dir():
            for f in sorted(cogs_dir.glob("*.py")):
                if f.name.startswith("_"):
                    continue
                ext = f"cogs.{f.stem}"
                try:
                    await self.load_extension(ext)
                    log.info("Loaded %s", ext)
                except Exception:
                    log.exception("Failed to load %s", ext)

        try:
            # Register commands globally only. Older versions mirrored some
            # global commands into the main guild, which made Discord show
            # duplicate entries. Clear those stale guild-scoped copies.
            global_synced = await self.tree.sync()
            log.info("Synced %d global commands", len(global_synced))
            if GUILD_ID:
                guild = discord.Object(id=int(GUILD_ID))
                self.tree.clear_commands(guild=guild)
                guild_synced = await self.tree.sync(guild=guild)
                log.info(
                    "Cleared %d stale guild-scoped commands from %s",
                    len(guild_synced),
                    GUILD_ID,
                )
        except Exception:
            log.exception("Failed to sync commands")

    async def update_member_count_presence(self) -> None:
        guild = self.get_guild(MEMBER_COUNT_GUILD_ID)
        if not guild:
            return
        count = sum(1 for m in guild.members if not m.bot)
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name=f"{count} members👥",
            )
        )

    async def on_ready(self) -> None:
        log.info("Logged in as %s (id=%s)", self.user, self.user.id if self.user else "?")
        await self.update_member_count_presence()

    async def on_member_join(self, member: discord.Member) -> None:
        if member.guild.id == MEMBER_COUNT_GUILD_ID:
            await self.update_member_count_presence()

    async def on_member_remove(self, member: discord.Member) -> None:
        if member.guild.id == MEMBER_COUNT_GUILD_ID:
            await self.update_member_count_presence()

    async def close(self) -> None:
        try:
            await self.db.close()
        except Exception:
            log.exception("Error closing database")
        await super().close()


bot = NYXBot()


@bot.tree.command(name="ping", description="Check if the bot is alive")
async def ping(interaction: discord.Interaction):
    latency_ms = round(bot.latency * 1000)
    await interaction.response.send_message(f"Pong! `{latency_ms}ms`")


@bot.tree.command(name="sync", description="Owner-only: re-sync commands")
async def sync_cmd(interaction: discord.Interaction):
    app_info = await bot.application_info()
    if interaction.user.id != app_info.owner.id:
        await interaction.response.send_message(
            "Only the bot owner can run this.", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)
    global_synced = await bot.tree.sync()
    removed = 0
    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        stale = self_tree = bot.tree.get_commands(guild=guild)
        removed = len(stale)
        bot.tree.clear_commands(guild=guild)
        await bot.tree.sync(guild=guild)
    await interaction.followup.send(
        f"Synced {len(global_synced)} global commands and cleared {removed} old guild-specific commands. "
        "Global command updates may take a little while to appear.",
        ephemeral=True,
    )


@bot.command(name="sync", hidden=True)
async def sync_prefix(ctx: commands.Context, guild_id: int | None = None):
    """Owner-only: !sync — sync globally.  !sync <guild_id> — sync to that guild."""
    app_info = await bot.application_info()
    if ctx.author.id != app_info.owner.id:
        await ctx.send("❌ Only the bot owner can run this.")
        return

    async with ctx.typing():
        try:
            synced = await bot.tree.sync()
            target_guild_id = guild_id or (int(GUILD_ID) if GUILD_ID else None)
            removed = 0
            if target_guild_id:
                guild = discord.Object(id=target_guild_id)
                removed = len(bot.tree.get_commands(guild=guild))
                bot.tree.clear_commands(guild=guild)
                await bot.tree.sync(guild=guild)
            await ctx.send(
                f"✅ Synced **{len(synced)}** global commands and cleared **{removed}** "
                "old guild-specific commands. Global updates may take a little while."
            )
        except Exception as e:
            await ctx.send(f"❌ Sync failed: {e}")


if __name__ == "__main__":
    bot.run(TOKEN, log_handler=None)
