
# cogs/giveaways.py
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from typing import Optional, List

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config.branding import EMBED_COLOR, FOOTER_TEXT
from utils.checks import has_any_staff_role


# --------------------
# Helpers
# --------------------

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def fmt_ts(dt: datetime) -> str:
    return f"<t:{int(dt.timestamp())}:F>"


def fmt_rel(dt: datetime) -> str:
    return f"<t:{int(dt.timestamp())}:R>"


def setting_key(name: str) -> str:
    return f"giveaways.{name}"


def parse_message_link(link: str) -> Optional[tuple[int, int]]:
    try:
        parts = link.strip().split("/")
        msg_id = int(parts[-1])
        ch_id = int(parts[-2])
        return ch_id, msg_id
    except Exception:
        return None


def build_giveaway_embed(
    *,
    prize: str,
    host_id: int,
    ends_at: datetime,
    entries: int,
    winners: int,
    required_role_id: Optional[int],
    min_days: int,
    ended: bool = False,
) -> discord.Embed:
    title = prize.strip() if prize.strip() else "Giveaway"

    embed = discord.Embed(title=title, color=EMBED_COLOR)

    if ended:
        embed.add_field(name="Ends", value="✅ Ended", inline=False)
    else:
        embed.add_field(name="Ends", value=f"{fmt_rel(ends_at)} ({fmt_ts(ends_at)})", inline=False)

    embed.add_field(name="Hosted by", value=f"<@{host_id}>", inline=True)
    embed.add_field(name="Entries", value=str(entries), inline=True)
    embed.add_field(name="Winners", value=str(winners), inline=True)

    embed.set_footer(text=FOOTER_TEXT)
    return embed


# --------------------
# UI
# --------------------

class ConfirmLeaveGiveaway(discord.ui.View):
    """
    Confirmation prompt for leaving a giveaway.
    giveaway_msg_id must be the ID of the actual giveaway message,
    NOT the ephemeral confirmation message.
    """

    def __init__(self, giveaway_msg_id: str):
        super().__init__(timeout=60)
        self.giveaway_msg_id = giveaway_msg_id

    @discord.ui.button(label="Yes, leave", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild:
            return

        guild = interaction.guild

        await interaction.client.db.execute(
            "DELETE FROM giveaway_entries WHERE guild_id = ? AND message_id = ? AND user_id = ?;",
            (str(guild.id), self.giveaway_msg_id, str(interaction.user.id)),
        )

        count_row = await interaction.client.db.fetchone(
            "SELECT COUNT(*) AS c FROM giveaway_entries WHERE guild_id = ? AND message_id = ?;",
            (str(guild.id), self.giveaway_msg_id),
        )
        entries = int(count_row["c"] if count_row else 0)

        row = await interaction.client.db.fetchone(
            "SELECT * FROM giveaways WHERE guild_id = ? AND message_id = ?;",
            (str(guild.id), self.giveaway_msg_id),
        )
        if row:
            # Try to update the giveaway embed entry count
            giveaway_channel = guild.get_channel(int(row["channel_id"]))
            if isinstance(giveaway_channel, discord.TextChannel):
                try:
                    giveaway_msg = await giveaway_channel.fetch_message(int(self.giveaway_msg_id))
                    ends_at = datetime.fromisoformat(row["ends_at"])
                    embed = build_giveaway_embed(
                        prize=row["prize"],
                        host_id=int(row["host_id"]),
                        ends_at=ends_at,
                        entries=entries,
                        winners=int(row["winner_count"]),
                        required_role_id=int(row["required_role_id"]) if row["required_role_id"] else None,
                        min_days=int(row["min_account_age_days"] or 7),
                        ended=bool(int(row["ended"])),
                    )
                    await giveaway_msg.edit(embed=embed, view=GiveawayView())
                except Exception:
                    pass

        # Disable the Yes/No buttons so they can't be clicked again
        for child in self.children:
            child.disabled = True  # type: ignore[attr-defined]

        await interaction.response.edit_message(
            content="✅ You have left the giveaway.",
            view=self,
        )

    @discord.ui.button(label="No, stay", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True  # type: ignore[attr-defined]
        await interaction.response.edit_message(content="Cancelled — you're still in!", view=self)


class GiveawayEnterButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Enter Giveaway",
            style=discord.ButtonStyle.primary,
            custom_id="giveaway:enter",
        )

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild or not interaction.message:
            return
        if not isinstance(interaction.user, discord.Member):
            return

        guild = interaction.guild
        msg_id = str(interaction.message.id)  # this is the giveaway message

        row = await interaction.client.db.fetchone(
            "SELECT * FROM giveaways WHERE guild_id = ? AND message_id = ?;",
            (str(guild.id), msg_id),
        )
        if not row:
            return await interaction.response.send_message("This giveaway is not tracked.", ephemeral=True)

        if int(row["ended"]) == 1:
            return await interaction.response.send_message("This giveaway has ended.", ephemeral=True)

        existing = await interaction.client.db.fetchone(
            "SELECT 1 FROM giveaway_entries WHERE guild_id = ? AND message_id = ? AND user_id = ?;",
            (str(guild.id), msg_id, str(interaction.user.id)),
        )
        if existing:
            # Pass the giveaway message ID so the leave view can use it directly
            return await interaction.response.send_message(
                "Do you want to leave this giveaway?",
                view=ConfirmLeaveGiveaway(msg_id),
                ephemeral=True,
            )

        bl = await interaction.client.db.fetchone(
            "SELECT reason FROM giveaway_blacklist WHERE guild_id = ? AND user_id = ?;",
            (str(guild.id), str(interaction.user.id)),
        )
        if bl:
            return await interaction.response.send_message(
                f"You are not eligible to enter.\nReason: {bl['reason'] or 'No reason provided.'}",
                ephemeral=True,
            )

        req_role_id = row["required_role_id"]
        if req_role_id:
            role = guild.get_role(int(req_role_id))
            if role and role not in interaction.user.roles:
                return await interaction.response.send_message(
                    f"You must have {role.mention} to enter this giveaway.",
                    ephemeral=True,
                )

        min_days = int(row["min_account_age_days"] or 7)
        if (utcnow() - interaction.user.created_at) < timedelta(days=min_days):
            return await interaction.response.send_message(
                f"Your account must be at least **{min_days} days** old.",
                ephemeral=True,
            )

        await interaction.client.db.execute(
            "INSERT INTO giveaway_entries (guild_id, message_id, user_id) VALUES (?, ?, ?);",
            (str(guild.id), msg_id, str(interaction.user.id)),
        )

        count_row = await interaction.client.db.fetchone(
            "SELECT COUNT(*) AS c FROM giveaway_entries WHERE guild_id = ? AND message_id = ?;",
            (str(guild.id), msg_id),
        )
        entries = int(count_row["c"] if count_row else 0)

        ends_at = datetime.fromisoformat(row["ends_at"])

        embed = build_giveaway_embed(
            prize=row["prize"],
            host_id=int(row["host_id"]),
            ends_at=ends_at,
            entries=entries,
            winners=int(row["winner_count"]),
            required_role_id=int(row["required_role_id"]) if row["required_role_id"] else None,
            min_days=int(row["min_account_age_days"] or 7),
            ended=False,
        )

        try:
            await interaction.message.edit(embed=embed, view=GiveawayView())
        except Exception:
            pass

        return await interaction.response.send_message("✅ You've entered the giveaway! Good luck!", ephemeral=True)


class GiveawayParticipantsButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="👥 View Participants",
            style=discord.ButtonStyle.secondary,
            custom_id="giveaway:participants",
        )

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild or not interaction.message:
            return

        guild = interaction.guild
        msg_id = str(interaction.message.id)

        row = await interaction.client.db.fetchone(
            "SELECT prize, ended FROM giveaways WHERE guild_id = ? AND message_id = ?;",
            (str(guild.id), msg_id),
        )
        if not row:
            return await interaction.response.send_message(
                "❌ This giveaway is not tracked.", ephemeral=True
            )

        entries = await interaction.client.db.fetchall(
            "SELECT user_id FROM giveaway_entries WHERE guild_id = ? AND message_id = ? ORDER BY rowid ASC;",
            (str(guild.id), msg_id),
        )

        prize = row["prize"]
        status = "✅ Ended" if int(row["ended"]) == 1 else "🟢 Active"
        total = len(entries) if entries else 0

        if not entries:
            embed = discord.Embed(
                title=f"👥 Participants — {prize}",
                description="No one has entered yet.",
                color=EMBED_COLOR,
            )
            embed.set_footer(text=f"{status} • 0 entries | {FOOTER_TEXT}")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        mentions = [f"<@{int(r['user_id'])}>" for r in entries]
        display = mentions[:50]
        overflow = total - len(display)

        description = " ".join(display)
        if overflow > 0:
            description += f"\n*... and {overflow} more*"

        embed = discord.Embed(
            title=f"👥 Participants — {prize}",
            description=description,
            color=EMBED_COLOR,
        )
        embed.set_footer(text=f"{status} • {total} entr{'y' if total == 1 else 'ies'} | {FOOTER_TEXT}")
        await interaction.response.send_message(embed=embed, ephemeral=True)


class GiveawayView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(GiveawayEnterButton())
        self.add_item(GiveawayParticipantsButton())


# --------------------
# Cog
# --------------------

DURATION_CHOICES = [
    ("10 minutes", 600),
    ("30 minutes", 1800),
    ("1 hour", 3600),
    ("2 hours", 7200),
    ("6 hours", 21600),
    ("12 hours", 43200),
    ("1 day", 86400),
    ("3 days", 259200),
    ("7 days", 604800),
]
DURATION_CHOICES_APP = [app_commands.Choice(name=n, value=v) for n, v in DURATION_CHOICES]


class Giveaways(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.add_view(GiveawayView())
        # end_watcher is started only after schema creation completes (see ensure_schema_task)
        self.ensure_schema_task.start()

    giveaway = app_commands.Group(name="giveaway", description="Giveaway system.", guild_only=True)

    # --------------------
    # Settings helpers
    # --------------------

    async def get_setting(self, guild_id: int, name: str, default=None):
        row = await self.bot.db.fetchone(
            "SELECT value FROM guild_settings WHERE guild_id = ? AND key = ?;",
            (str(guild_id), setting_key(name)),
        )
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]

    async def set_setting(self, guild_id: int, name: str, value) -> None:
        await self.bot.db.execute(
            "INSERT OR REPLACE INTO guild_settings (guild_id, key, value) VALUES (?, ?, ?);",
            (str(guild_id), setting_key(name), json.dumps(value)),
        )

    async def log_to_channel(self, guild: discord.Guild, text: str) -> None:
        log_channel_id = await self.get_setting(guild.id, "log_channel_id", None)
        if not log_channel_id:
            return
        ch = guild.get_channel(int(log_channel_id))
        if isinstance(ch, discord.TextChannel):
            try:
                await ch.send(text)
            except Exception:
                pass

    # --------------------
    # Permissions
    # --------------------

    async def can_manage(self, guild: discord.Guild, member: discord.Member) -> bool:
        """Return True if the member can manage giveaways.

        Grants access to:
        - Server administrators
        - Members with the global staff role (has_any_staff_role)
        - Members with the giveaway-specific staff role set via /giveaway staff set
        """
        if member.guild_permissions.administrator:
            return True
        if has_any_staff_role(member):
            return True
        # Check giveaway-specific staff role
        staff_role_id = await self.get_setting(guild.id, "staff_role_id", None)
        if staff_role_id:
            role = guild.get_role(int(staff_role_id))
            if role and role in member.roles:
                return True
        return False

    # --------------------
    # DB schema
    # --------------------

    @tasks.loop(count=1)
    async def ensure_schema_task(self):
        await self.bot.db.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaways (
                guild_id TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                host_id TEXT NOT NULL,
                server_key TEXT NOT NULL DEFAULT '',
                prize TEXT NOT NULL,
                winner_count INTEGER NOT NULL,
                required_role_id TEXT,
                min_account_age_days INTEGER NOT NULL DEFAULT 7,
                ends_at TEXT NOT NULL,
                ended INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, message_id)
            );
            """
        )
        await self.bot.db.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_entries (
                guild_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                PRIMARY KEY (guild_id, message_id, user_id)
            );
            """
        )
        await self.bot.db.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_blacklist (
                guild_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                reason TEXT,
                added_by TEXT,
                added_at TEXT,
                PRIMARY KEY (guild_id, user_id)
            );
            """
        )

    @ensure_schema_task.before_loop
    async def _before_schema(self):
        await self.bot.wait_until_ready()

    @ensure_schema_task.after_loop
    async def _after_schema(self):
        # Start the watcher only once schema tables are guaranteed to exist
        if not self.end_watcher.is_running():
            self.end_watcher.start()

    # --------------------
    # Commands
    # --------------------

    @giveaway.command(name="create", description="Create a giveaway (auto picks winners at end).")
    @app_commands.describe(
        channel="Where to post the giveaway.",
        prize="Prize name (shows in title).",
        winners="How many winners (1-10).",
        duration="How long until it ends.",
        required_role="Optional role required to enter.",
        min_account_age_days="Minimum account age (days). Default: from /setup (or 7)",
    )
    @app_commands.choices(duration=DURATION_CHOICES_APP)
    async def giveaway_create(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        prize: str,
        winners: app_commands.Range[int, 1, 10],
        duration: app_commands.Choice[int],
        required_role: Optional[discord.Role] = None,
        min_account_age_days: Optional[app_commands.Range[int, 0, 365]] = None,
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        if not await self.can_manage(interaction.guild, interaction.user):
            return await interaction.response.send_message("❌ Staff only.", ephemeral=True)

        default_days = await self.get_setting(interaction.guild.id, "default_min_account_age_days", 7)
        min_days = int(min_account_age_days if min_account_age_days is not None else int(default_days or 7))

        ends_at = utcnow() + timedelta(seconds=int(duration.value))

        embed = build_giveaway_embed(
            prize=prize,
            host_id=interaction.user.id,
            ends_at=ends_at,
            entries=0,
            winners=int(winners),
            required_role_id=required_role.id if required_role else None,
            min_days=min_days,
            ended=False,
        )

        msg = await channel.send(embed=embed, view=GiveawayView())

        await self.bot.db.execute(
            "INSERT OR REPLACE INTO giveaways "
            "(guild_id, channel_id, message_id, host_id, server_key, prize, winner_count, required_role_id, min_account_age_days, ends_at, ended) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0);",
            (
                str(interaction.guild.id),
                str(channel.id),
                str(msg.id),
                str(interaction.user.id),
                "",
                prize,
                int(winners),
                str(required_role.id) if required_role else None,
                min_days,
                ends_at.isoformat(),
            ),
        )

        await self.log_to_channel(
            interaction.guild,
            f"✅ Giveaway created by {interaction.user.mention} | Prize: **{prize}** | Winners: **{int(winners)}** | Ends: {fmt_ts(ends_at)}",
        )

        await interaction.response.send_message(f"✅ Giveaway posted: {msg.jump_url}", ephemeral=True)

    @giveaway.command(name="participants", description="View the participants list for a giveaway.")
    @app_commands.describe(message_link="Paste the giveaway message link.")
    async def giveaway_participants(self, interaction: discord.Interaction, message_link: str):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        if not await self.can_manage(interaction.guild, interaction.user):
            return await interaction.response.send_message("❌ Staff only.", ephemeral=True)

        parsed = parse_message_link(message_link)
        if not parsed:
            return await interaction.response.send_message("❌ Invalid message link.", ephemeral=True)

        _, msg_id = parsed

        row = await self.bot.db.fetchone(
            "SELECT * FROM giveaways WHERE guild_id = ? AND message_id = ?;",
            (str(interaction.guild.id), str(msg_id)),
        )
        if not row:
            return await interaction.response.send_message("❌ Giveaway not found in database.", ephemeral=True)

        entries = await self.bot.db.fetchall(
            "SELECT user_id FROM giveaway_entries WHERE guild_id = ? AND message_id = ? ORDER BY rowid ASC;",
            (str(interaction.guild.id), str(msg_id)),
        )

        prize = row["prize"]
        status = "✅ Ended" if int(row["ended"]) == 1 else "🟢 Active"
        total = len(entries) if entries else 0

        if not entries:
            embed = discord.Embed(
                title=f"🎟️ Participants — {prize}",
                description="No participants yet.",
                color=EMBED_COLOR,
            )
            embed.set_footer(text=f"{status} • 0 entries | {FOOTER_TEXT}")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        # Build mention list — cap display at 50 to keep embed under limits
        mentions = [f"<@{int(r['user_id'])}>" for r in entries]
        display = mentions[:50]
        overflow = total - len(display)

        description = " ".join(display)
        if overflow > 0:
            description += f"\n*... and {overflow} more*"

        embed = discord.Embed(
            title=f"🎟️ Participants — {prize}",
            description=description,
            color=EMBED_COLOR,
        )
        embed.set_footer(text=f"{status} • {total} entr{'y' if total == 1 else 'ies'} | {FOOTER_TEXT}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @giveaway.command(name="forceend", description="Immediately end an active giveaway and pick winners.")
    @app_commands.describe(message_link="Paste the giveaway message link.")
    async def giveaway_forceend(self, interaction: discord.Interaction, message_link: str):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        if not await self.can_manage(interaction.guild, interaction.user):
            return await interaction.response.send_message("❌ Staff only.", ephemeral=True)

        parsed = parse_message_link(message_link)
        if not parsed:
            return await interaction.response.send_message("❌ Invalid message link.", ephemeral=True)

        _, msg_id = parsed

        row = await self.bot.db.fetchone(
            "SELECT * FROM giveaways WHERE guild_id = ? AND message_id = ?;",
            (str(interaction.guild.id), str(msg_id)),
        )
        if not row:
            return await interaction.response.send_message("❌ Giveaway not found.", ephemeral=True)

        if int(row["ended"]) == 1:
            return await interaction.response.send_message("❌ This giveaway has already ended.", ephemeral=True)

        await interaction.response.defer(ephemeral=True, thinking=True)

        # Mark ended immediately so the watcher doesn't also fire
        await self.bot.db.execute(
            "UPDATE giveaways SET ended = 1 WHERE guild_id = ? AND message_id = ?;",
            (str(interaction.guild.id), str(msg_id)),
        )

        channel = interaction.guild.get_channel(int(row["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            return await interaction.followup.send("❌ Could not find the giveaway channel.", ephemeral=True)

        # Update the giveaway embed to show ended
        count_row = await self.bot.db.fetchone(
            "SELECT COUNT(*) AS c FROM giveaway_entries WHERE guild_id = ? AND message_id = ?;",
            (str(interaction.guild.id), str(msg_id)),
        )
        entries = int(count_row["c"] if count_row else 0)
        ends_at = datetime.fromisoformat(row["ends_at"])

        ended_embed = build_giveaway_embed(
            prize=row["prize"],
            host_id=int(row["host_id"]),
            ends_at=ends_at,
            entries=entries,
            winners=int(row["winner_count"]),
            required_role_id=int(row["required_role_id"]) if row["required_role_id"] else None,
            min_days=int(row["min_account_age_days"] or 7),
            ended=True,
        )
        try:
            giveaway_msg = await channel.fetch_message(int(msg_id))
            await giveaway_msg.edit(embed=ended_embed, view=GiveawayView())
        except Exception:
            pass

        # Pick and announce winners
        winners_list = await self.pick_winners(interaction.guild, str(msg_id), int(row["winner_count"]))
        if not winners_list:
            await channel.send(f"⏳ Giveaway force-ended with **no valid entries**.\n🎁 **Prize:** {row['prize']}")
            await self.log_to_channel(
                interaction.guild,
                f"🛑 Giveaway force-ended by {interaction.user.mention} (no entries) | Prize: **{row['prize']}**",
            )
            return await interaction.followup.send("✅ Giveaway ended — no valid entries.", ephemeral=True)

        mentions = ", ".join(f"<@{u}>" for u in winners_list)
        await channel.send(f"🏆 **Winners:** {mentions}\n🎁 **Prize:** {row['prize']}")

        await self.log_to_channel(
            interaction.guild,
            f"🛑 Giveaway force-ended by {interaction.user.mention} | Prize: **{row['prize']}** | Winners: {mentions}",
        )

        await interaction.followup.send(
            f"✅ Giveaway ended early. Winners: {mentions}", ephemeral=True
        )

    @giveaway.command(name="reroll", description="Reroll winners (ended giveaways only).")
    @app_commands.describe(message_link="Paste the giveaway message link.", count="How many winners (1-10).")
    async def giveaway_reroll(self, interaction: discord.Interaction, message_link: str, count: app_commands.Range[int, 1, 10]):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        parsed = parse_message_link(message_link)
        if not parsed:
            return await interaction.response.send_message("❌ Invalid message link.", ephemeral=True)

        ch_id, msg_id = parsed

        row = await self.bot.db.fetchone(
            "SELECT * FROM giveaways WHERE guild_id = ? AND message_id = ?;",
            (str(interaction.guild.id), str(msg_id)),
        )
        if not row:
            return await interaction.response.send_message("❌ Giveaway not found.", ephemeral=True)

        if not await self.can_manage(interaction.guild, interaction.user):
            return await interaction.response.send_message("❌ Staff only.", ephemeral=True)

        if int(row["ended"]) != 1:
            return await interaction.response.send_message("❌ Giveaway hasn't ended yet.", ephemeral=True)

        winners_list = await self.pick_winners(interaction.guild, str(msg_id), int(count))
        if not winners_list:
            return await interaction.response.send_message("❌ Not enough entries.", ephemeral=True)

        # Always use the channel stored in the DB — never trust the link's channel segment
        channel = interaction.guild.get_channel(int(row["channel_id"]))
        mentions = ", ".join(f"<@{u}>" for u in winners_list)

        if isinstance(channel, discord.TextChannel):
            await channel.send(f"🔁 **Reroll Winners:** {mentions}\n🎁 **Prize:** {row['prize']}")

        await self.log_to_channel(
            interaction.guild,
            f"🔁 Reroll by {interaction.user.mention} | Prize: **{row['prize']}** | Winners: {mentions}",
        )

        await interaction.response.send_message("✅ Rerolled.", ephemeral=True)

    # --------------------
    # Blacklist commands
    # --------------------

    @giveaway.command(name="blacklist_add", description="Blacklist a user from entering giveaways.")
    @app_commands.describe(user="User to blacklist", reason="Reason (optional)")
    async def giveaway_blacklist_add(self, interaction: discord.Interaction, user: discord.Member, reason: Optional[str] = None):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Admin only.", ephemeral=True)

        await self.bot.db.execute(
            "INSERT OR REPLACE INTO giveaway_blacklist (guild_id, user_id, reason, added_by, added_at) VALUES (?, ?, ?, ?, ?);",
            (str(interaction.guild.id), str(user.id), (reason or "").strip(), str(interaction.user.id), utcnow().isoformat()),
        )
        await interaction.response.send_message(f"✅ Blacklisted {user.mention} from giveaways.", ephemeral=True)

    @giveaway.command(name="blacklist_remove", description="Remove a user from giveaway blacklist.")
    @app_commands.describe(user="User to unblacklist")
    async def giveaway_blacklist_remove(self, interaction: discord.Interaction, user: discord.Member):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Admin only.", ephemeral=True)

        await self.bot.db.execute(
            "DELETE FROM giveaway_blacklist WHERE guild_id = ? AND user_id = ?;",
            (str(interaction.guild.id), str(user.id)),
        )
        await interaction.response.send_message(f"✅ Removed {user.mention} from giveaway blacklist.", ephemeral=True)

    @giveaway.command(name="blacklist_list", description="List giveaway blacklisted users.")
    async def giveaway_blacklist_list(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Admin only.", ephemeral=True)

        rows = await self.bot.db.fetchall(
            "SELECT user_id, reason, added_at FROM giveaway_blacklist WHERE guild_id = ? ORDER BY added_at DESC;",
            (str(interaction.guild.id),),
        )
        if not rows:
            return await interaction.response.send_message("✅ Giveaway blacklist is empty.", ephemeral=True)

        lines = []
        for r in rows[:25]:
            uid = int(r["user_id"])
            reason = r["reason"] or "—"
            lines.append(f"<@{uid}> — {reason}")

        embed = discord.Embed(title="🚫 Giveaway Blacklist", description="\n".join(lines), color=EMBED_COLOR)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # --------------------
    # Staff role commands
    # --------------------

    giveaway_staff = app_commands.Group(
        name="staff",
        description="Manage the giveaway staff role.",
        parent=None,  # attached to the giveaway group below
        guild_only=True,
    )

    @giveaway.command(name="staff_set", description="Set the role that can manage giveaways. (Admin only)")
    @app_commands.describe(role="Role to grant giveaway staff permissions.")
    async def giveaway_staff_set(self, interaction: discord.Interaction, role: discord.Role):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Admin only.", ephemeral=True)

        await self.set_setting(interaction.guild.id, "staff_role_id", str(role.id))

        await self.log_to_channel(
            interaction.guild,
            f"⚙️ Giveaway staff role set to {role.mention} by {interaction.user.mention}",
        )

        await interaction.response.send_message(
            f"✅ Giveaway staff role set to {role.mention}. Members with this role can now create, end, reroll, and view participants for giveaways.",
            ephemeral=True,
        )

    @giveaway.command(name="staff_remove", description="Remove the giveaway staff role. (Admin only)")
    async def giveaway_staff_remove(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Admin only.", ephemeral=True)

        current = await self.get_setting(interaction.guild.id, "staff_role_id", None)
        if not current:
            return await interaction.response.send_message(
                "ℹ️ No giveaway staff role is currently set.", ephemeral=True
            )

        await self.bot.db.execute(
            "DELETE FROM guild_settings WHERE guild_id = ? AND key = ?;",
            (str(interaction.guild.id), setting_key("staff_role_id")),
        )

        await self.log_to_channel(
            interaction.guild,
            f"⚙️ Giveaway staff role removed by {interaction.user.mention}",
        )

        await interaction.response.send_message(
            "✅ Giveaway staff role removed. Only server admins and global staff can manage giveaways now.",
            ephemeral=True,
        )

    @giveaway.command(name="staff_view", description="Show the current giveaway staff role. (Admin only)")
    async def giveaway_staff_view(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Admin only.", ephemeral=True)

        staff_role_id = await self.get_setting(interaction.guild.id, "staff_role_id", None)

        if not staff_role_id:
            return await interaction.response.send_message(
                "ℹ️ No giveaway staff role is set. Use `/giveaway staff_set` to configure one.",
                ephemeral=True,
            )

        role = interaction.guild.get_role(int(staff_role_id))
        if not role:
            return await interaction.response.send_message(
                "⚠️ The configured giveaway staff role no longer exists. Use `/giveaway staff_set` to set a new one.",
                ephemeral=True,
            )

        await interaction.response.send_message(
            f"🎟️ Current giveaway staff role: {role.mention}",
            ephemeral=True,
        )

    # --------------------
    # Auto end + winners
    # --------------------

    async def pick_winners(self, guild: discord.Guild, msg_id: str, count: int) -> Optional[List[int]]:
        entries = await self.bot.db.fetchall(
            "SELECT user_id FROM giveaway_entries WHERE guild_id = ? AND message_id = ?;",
            (str(guild.id), msg_id),
        )
        users = [int(r["user_id"]) for r in entries]
        if len(users) < 1:
            return None
        k = min(int(count), len(users))
        return random.sample(users, k=k)

    @tasks.loop(seconds=15)
    async def end_watcher(self):
        now_iso = utcnow().isoformat()
        rows = await self.bot.db.fetchall(
            "SELECT * FROM giveaways WHERE ended = 0 AND ends_at <= ?;",
            (now_iso,),
        )

        for row in rows:
            guild = self.bot.get_guild(int(row["guild_id"]))
            if not guild:
                continue

            channel = guild.get_channel(int(row["channel_id"]))
            if not isinstance(channel, discord.TextChannel):
                await self.bot.db.execute(
                    "UPDATE giveaways SET ended = 1 WHERE guild_id = ? AND message_id = ?;",
                    (row["guild_id"], row["message_id"]),
                )
                continue

            try:
                msg = await channel.fetch_message(int(row["message_id"]))
            except Exception:
                await self.bot.db.execute(
                    "UPDATE giveaways SET ended = 1 WHERE guild_id = ? AND message_id = ?;",
                    (row["guild_id"], row["message_id"]),
                )
                continue

            await self.bot.db.execute(
                "UPDATE giveaways SET ended = 1 WHERE guild_id = ? AND message_id = ?;",
                (row["guild_id"], row["message_id"]),
            )

            count_row = await self.bot.db.fetchone(
                "SELECT COUNT(*) AS c FROM giveaway_entries WHERE guild_id = ? AND message_id = ?;",
                (row["guild_id"], row["message_id"]),
            )
            entries = int(count_row["c"] if count_row else 0)

            ends_at = datetime.fromisoformat(row["ends_at"])
            embed = build_giveaway_embed(
                prize=row["prize"],
                host_id=int(row["host_id"]),
                ends_at=ends_at,
                entries=entries,
                winners=int(row["winner_count"]),
                required_role_id=int(row["required_role_id"]) if row["required_role_id"] else None,
                min_days=int(row["min_account_age_days"] or 7),
                ended=True,
            )
            try:
                await msg.edit(embed=embed, view=GiveawayView())
            except Exception:
                pass

            winners_list = await self.pick_winners(guild, row["message_id"], int(row["winner_count"]))
            if not winners_list:
                await channel.send(f"⏳ Giveaway ended with **no valid entries**.\n🎁 **Prize:** {row['prize']}")
                await self.log_to_channel(guild, f"⚠️ Giveaway ended (no entries) | Prize: **{row['prize']}**")
                continue

            mentions = ", ".join(f"<@{u}>" for u in winners_list)
            await channel.send(f"🏆 **Winners:** {mentions}\n🎁 **Prize:** {row['prize']}")

            await self.log_to_channel(
                guild,
                f"🏆 Giveaway ended | Prize: **{row['prize']}** | Winners: {mentions}",
            )

    @end_watcher.before_loop
    async def _before_watcher(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Giveaways(bot))
