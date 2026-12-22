from __future__ import annotations

import asyncio
import json
import io
import os
import re
from typing import Any

import discord
from discord.ext import commands

from config.branding import EMBED_COLOR, FOOTER_TEXT
from utils.transcripts import create_html_transcript

DM_TIMEOUT_SECONDS = 5 * 60
TICKET_CATEGORY_NAME = "Ascend Tickets"


TICKET_TYPES: dict[str, dict[str, Any]] = {
    "general": {
        "label": "Ticket General",
        "description": "General questions or requests.",
        "emoji": "📄",
        "questions": [
            ("What is your IGN?", "short", 32),
            ("How can we help you?", "paragraph", 700),
        ],
    },
    "base": {
        "label": "Ticket Base",
        "description": "Base or area related issues.",
        "emoji": "🏠",
        "questions": [
            ("What is your IGN?", "short", 32),
            ("Where is your base? (grid/landmark)", "short", 100),
            ("What is the issue with your base?", "paragraph", 700),
        ],
    },
    "zorp": {
        "label": "Ticket Zorp",
        "description": "Report a Zorp or decayed-base issue.",
        "emoji": "🌀",
        "questions": [
            ("What grid is it located at?", "short", 100),
            ("Any proof? (clips, screenshots, or links)", "paragraph", 1000),
            ("What is the issue?", "paragraph", 700),
        ],
    },
    "shop": {
        "label": "Ticket Shop",
        "description": "Store or purchase questions.",
        "emoji": "💎",
        "questions": [
            ("What is your IGN?", "short", 32),
            ("Order / Transaction ID", "short", 100),
            ("What is the issue with your purchase?", "paragraph", 700),
        ],
    },
    "player_report": {
        "label": "Ticket Player Report",
        "description": "Report a player issue or rule violation.",
        "emoji": "🚨",
        "questions": [
            ("What is the issue?", "paragraph", 700),
            ("Player username", "short", 50),
            ("Discord user", "short", 100),
            ("Clips / proof", "paragraph", 1000),
        ],
    },
    "raid": {
        "label": "Ticket Raid Request",
        "description": "Ask about a raid request.",
        "emoji": "⚔️",
        "questions": [
            ("What is your team name?", "short", 32),
            ("What bounty team are you wanting to raid?", "short", 100),
        ],
    },
    "bug": {
        "label": "Ticket Bug",
        "description": "Bug or glitch reports.",
        "emoji": "🐛",
        "questions": [
            ("What is your IGN?", "short", 32),
            ("Steps to reproduce", "paragraph", 500),
            ("What happens / expected vs actual", "paragraph", 500),
        ],
    },



}


def slugify(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return value or "ticket"


def parse_optional_id(name: str) -> int | None:
    value = os.getenv(name, "").strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


class TicketTypeSelect(discord.ui.Select):
    def __init__(self) -> None:
        super().__init__(
            custom_id="ticket:type",
            placeholder="Select a support option...",
            options=[
                discord.SelectOption(
                    label=info["label"],
                    description=info["description"],
                    value=key,
                    emoji=info["emoji"],
                )
                for key, info in TICKET_TYPES.items()
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message(
                "Please use this panel inside the server.",
                ephemeral=True,
            )
            return

        cog = interaction.client.get_cog("Tickets")
        if not isinstance(cog, Tickets):
            await interaction.response.send_message(
                "The ticket system is not loaded.",
                ephemeral=True,
            )
            return

        ticket_type = self.values[0]
        session_key = (interaction.guild.id, interaction.user.id)
        if session_key in cog.active_sessions:
            await interaction.response.send_message(
                "You already have a ticket questionnaire running in DMs. "
                "Type `cancel` there or finish it first.",
                ephemeral=True,
            )
            return

        cog.active_sessions.add(session_key)
        await interaction.response.send_message(
            "I sent the ticket questions to your DMs. "
            "Type `cancel` at any time to stop. You have 5 minutes per question.",
            ephemeral=True,
        )
        asyncio.create_task(
            cog.run_questionnaire(interaction.guild, interaction.user, ticket_type)
        )


class TicketPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect())


class TicketCloseView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Claim Ticket",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="storm:tickets:claim",
    )
    async def claim_ticket(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ) -> None:
        channel = interaction.channel
        cog = interaction.client.get_cog("Tickets")
        if not isinstance(channel, discord.TextChannel) or not isinstance(cog, Tickets):
            await interaction.response.send_message(
                "The ticket system is currently unavailable.",
                ephemeral=True,
            )
            return

        if not isinstance(interaction.user, discord.Member) or not await cog.is_staff(
            interaction.user
        ):
            await interaction.response.send_message(
                "Only staff can claim tickets.",
                ephemeral=True,
            )
            return

        current = cog.ticket_claimed_by(channel)
        if current and current != interaction.user.id:
            await interaction.response.send_message(
                "This ticket is already claimed by another staff member.",
                ephemeral=True,
            )
            return

        await cog.claim_ticket_channel(channel, interaction.user)
        await interaction.response.send_message(
            f"✅ Ticket claimed by {interaction.user.mention}.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Close Ticket",
        style=discord.ButtonStyle.danger,
        emoji="🔒",
        custom_id="storm:tickets:close",
    )
    async def close_ticket(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ) -> None:
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "This is not a ticket channel.",
                ephemeral=True,
            )
            return

        cog = interaction.client.get_cog("Tickets")
        if not isinstance(cog, Tickets):
            return

        owner_id = cog.ticket_owner_id(channel)
        is_staff = (
            isinstance(interaction.user, discord.Member)
            and await cog.is_staff(interaction.user)
        )
        if interaction.user.id != owner_id and not is_staff:
            await interaction.response.send_message(
                "Only the ticket owner or staff can close this ticket.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            "⏳ Creating transcript and sending it to the ticket owner and logs "
            "channel. This ticket will close in **3 seconds**.",
        )
        await cog.send_ticket_transcript(channel, interaction.user)
        await asyncio.sleep(3)
        await channel.delete(reason=f"Ticket closed by {interaction.user}")


class Tickets(commands.Cog):
    """DM questionnaire flow that creates private Discord ticket channels."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.active_sessions: set[tuple[int, int]] = set()

    @staticmethod
    def ticket_claimed_by(channel: discord.TextChannel) -> int | None:
        parts = (channel.topic or "").split("|")
        for part in parts[3:]:
            if not part.startswith("claimed:"):
                continue
            try:
                return int(part.removeprefix("claimed:"))
            except ValueError:
                return None
        return None

    @staticmethod
    def _ticket_channel_name(channel: discord.TextChannel) -> str:
        name = channel.name
        if name.startswith("claimed-"):
            name = name.removeprefix("claimed-")
        elif name.startswith("unclaimed-"):
            name = name.removeprefix("unclaimed-")

        # Repair names created by the old formatter, such as
        # ticket-ticket-general-1.
        if name.startswith("ticket-ticket-"):
            name = name.removeprefix("ticket-")
        if not name.startswith("ticket-"):
            name = f"ticket-{name}"

        return name[:100]

    async def update_ticket_status_message(
        self,
        channel: discord.TextChannel,
        status: str,
    ) -> None:
        """Update the original ticket message so everyone can see its status."""
        if not self.bot.user:
            return

        async for message in channel.history(limit=50, oldest_first=True):
            if message.author.id != self.bot.user.id or not message.embeds:
                continue

            embed = message.embeds[0].copy()
            embed.set_footer(
                text=(
                    f"Ascend Tickets • Status: {status} • "
                    "Use the buttons to manage this ticket."
                )
            )
            await message.edit(embed=embed)
            return

    async def claim_ticket_channel(
        self,
        channel: discord.TextChannel,
        member: discord.Member,
    ) -> None:
        parts = (channel.topic or "").split("|")
        if len(parts) < 3 or parts[0] != "storm-ticket":
            raise RuntimeError("This is not a ticket channel.")

        current = self.ticket_claimed_by(channel)
        if current and current != member.id:
            raise RuntimeError("This ticket is already claimed.")

        topic = "|".join(parts[:3] + [f"claimed:{member.id}"])
        await channel.edit(
            name=self._ticket_channel_name(channel),
            topic=topic,
            reason=f"Ticket claimed by {member}",
        )
        await self.update_ticket_status_message(
            channel,
            f"Claimed by {member.display_name}",
        )

    async def unclaim_ticket_channel(self, channel: discord.TextChannel) -> None:
        parts = (channel.topic or "").split("|")
        if len(parts) < 3 or parts[0] != "storm-ticket":
            raise RuntimeError("This is not a ticket channel.")

        await channel.edit(
            name=self._ticket_channel_name(channel),
            topic="|".join(parts[:3]),
            reason="Ticket unclaimed",
        )
        await self.update_ticket_status_message(channel, "Unclaimed")

    async def get_configured_role(
        self,
        guild: discord.Guild,
        key: str,
    ) -> discord.Role | None:
        row = await self.bot.db.fetchone(
            "SELECT value FROM guild_settings "
            "WHERE guild_id = ? AND key = ?;",
            (str(guild.id), key),
        )
        if not row:
            return None
        try:
            role_id = json.loads(row["value"])
            if role_id is None:
                return None
            return guild.get_role(int(role_id))
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

    async def get_ping_role(self, guild: discord.Guild) -> discord.Role | None:
        return await self.get_configured_role(guild, "tickets.ping_role_id")

    async def get_support_role(self, guild: discord.Guild) -> discord.Role | None:
        return await self.get_configured_role(guild, "tickets.staff_role_id")

    async def get_configured_text_channel(
        self,
        guild: discord.Guild,
        key: str,
    ) -> discord.TextChannel | None:
        row = await self.bot.db.fetchone(
            "SELECT value FROM guild_settings "
            "WHERE guild_id = ? AND key = ?;",
            (str(guild.id), key),
        )
        if not row:
            return None
        try:
            channel_id = json.loads(row["value"])
            if channel_id is None:
                return None
            channel = guild.get_channel(int(channel_id))
            return channel if isinstance(channel, discord.TextChannel) else None
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

    async def send_ticket_transcript(
        self,
        channel: discord.TextChannel,
        closed_by: discord.Member | discord.User,
    ) -> None:
        """Send the transcript to the owner and configured logs channel."""
        try:
            html = await create_html_transcript(channel)
        except Exception:
            html = (
                "<html><body><h2>Transcript unavailable</h2>"
                "<p>The transcript could not be generated.</p></body></html>"
            )

        filename = f"{slugify(channel.name)}-transcript.html"
        owner_id = self.ticket_owner_id(channel)
        owner: discord.Member | None = None
        if owner_id:
            owner = channel.guild.get_member(owner_id)
            if owner is None:
                try:
                    owner = await channel.guild.fetch_member(owner_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    owner = None

        if owner:
            try:
                await owner.send(
                    f"🧾 Transcript for `{channel.name}` "
                    f"(closed by {closed_by}).",
                    file=discord.File(
                        io.BytesIO(html.encode("utf-8")),
                        filename=filename,
                    ),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

        logs_channel = await self.get_configured_text_channel(
            channel.guild,
            "tickets.logs_channel_id",
        )
        if logs_channel:
            try:
                await logs_channel.send(
                    f"🧾 Transcript for `{channel.name}` "
                    f"(closed by {closed_by.mention}).",
                    file=discord.File(
                        io.BytesIO(html.encode("utf-8")),
                        filename=filename,
                    ),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not isinstance(message.channel, discord.TextChannel):
            return
        if not isinstance(message.author, discord.Member):
            return
        if self.ticket_owner_id(message.channel) is None:
            return
        if not await self.is_staff(message.author):
            return
        if self.ticket_claimed_by(message.channel) is not None:
            return

        try:
            await self.claim_ticket_channel(message.channel, message.author)
            await message.channel.send(
                f"✅ Ticket claimed by {message.author.mention}.",
                allowed_mentions=discord.AllowedMentions(users=True),
            )
        except discord.HTTPException:
            pass

    async def open_ticket_count(self, guild: discord.Guild) -> int:
        try:
            row = await self.bot.db.fetchone(
                "SELECT COUNT(*) AS c FROM tickets "
                "WHERE guild_id = ? AND is_closed = 0;",
                (str(guild.id),),
            )
            return int(row["c"]) if row else 0
        except Exception:
            return 0

    @staticmethod
    def panel_embed(open_tickets: int = 0) -> discord.Embed:
        response_speed = "High" if open_tickets >= 20 else "Fast"
        eta_minutes = min(55, 12 + (open_tickets * 2))
        embed = discord.Embed(
            title="Support Tickets",
            description=(
                "Select a support option below to open a ticket."
            ),
            color=EMBED_COLOR,
        )
        eta = (
            f"{eta_minutes} mins"
            if eta_minutes < 60
            else f"{eta_minutes // 60}h {eta_minutes % 60}m"
        )
        embed.add_field(
            name="Support Status",
            value=(
                f"**Open Tickets:** {open_tickets}\n"
                f"**Response Speed:** {response_speed}\n"
                f"**Estimated Help Time:** {eta}"
            ),
            inline=False,
        )
        embed.set_footer(text=FOOTER_TEXT)
        return embed

    async def refresh_panel_now(self, guild: discord.Guild) -> discord.Message:
        """Create or update the configured ticket panel."""
        row = await self.bot.db.fetchone(
            "SELECT value FROM guild_settings "
            "WHERE guild_id = ? AND key = ?;",
            (str(guild.id), "tickets.panel_channel_id"),
        )
        if not row:
            raise RuntimeError("No ticket panel channel has been configured.")

        try:
            channel_id = int(json.loads(row["value"]))
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise RuntimeError("The configured ticket panel channel is invalid.") from error

        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            raise RuntimeError("The configured ticket panel channel was not found.")

        open_tickets = await self.open_ticket_count(guild)
        message: discord.Message | None = None
        state = await self.bot.db.fetchone(
            "SELECT channel_id, message_id FROM ticket_panel_state "
            "WHERE guild_id = ?;",
            (str(guild.id),),
        )
        if state and str(state["channel_id"]) == str(channel.id):
            try:
                message = await channel.fetch_message(int(state["message_id"]))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = None

        if message is None:
            message = await channel.send(
                embed=self.panel_embed(open_tickets),
                view=TicketPanelView(),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            await message.edit(
                embed=self.panel_embed(open_tickets),
                view=TicketPanelView(),
            )

        await self.bot.db.execute(
            "INSERT OR REPLACE INTO ticket_panel_state "
            "(guild_id, channel_id, message_id) VALUES (?, ?, ?);",
            (str(guild.id), str(channel.id), str(message.id)),
        )
        return message

    async def is_staff(self, member: discord.Member) -> bool:
        if member.guild_permissions.administrator:
            return True

        configured_role = await self.get_support_role(member.guild)
        if configured_role and any(role.id == configured_role.id for role in member.roles):
            return True

        staff_role_id = parse_optional_id("TICKET_STAFF_ROLE_ID")
        return bool(staff_role_id and any(role.id == staff_role_id for role in member.roles))

    @staticmethod
    def ticket_owner_id(channel: discord.TextChannel) -> int | None:
        # Topics created by this cog look like: storm-ticket|owner|type
        topic = channel.topic or ""
        parts = topic.split("|")
        if len(parts) >= 3 and parts[0] == "storm-ticket":
            try:
                return int(parts[1])
            except ValueError:
                return None
        return None

    async def get_ticket_category(
        self,
        guild: discord.Guild,
    ) -> discord.CategoryChannel:
        configured_id = parse_optional_id("TICKET_CATEGORY_ID")
        if configured_id:
            configured = guild.get_channel(configured_id)
            if isinstance(configured, discord.CategoryChannel):
                return configured

        existing = discord.utils.find(
            lambda channel: isinstance(channel, discord.CategoryChannel)
            and channel.name.lower() == TICKET_CATEGORY_NAME.lower(),
            guild.categories,
        )
        if existing:
            return existing

        return await guild.create_category(TICKET_CATEGORY_NAME)

    async def find_existing_ticket(
        self,
        guild: discord.Guild,
        user_id: int,
    ) -> discord.TextChannel | None:
        for channel in guild.text_channels:
            if self.ticket_owner_id(channel) == user_id:
                return channel
        return None

    async def run_questionnaire(
        self,
        guild: discord.Guild,
        user: discord.Member | discord.User,
        ticket_type: str,
    ) -> None:
        session_key = (guild.id, user.id)
        info = TICKET_TYPES[ticket_type]

        try:
            existing = await self.find_existing_ticket(guild, user.id)
            if existing:
                await user.send(
                    f"You already have an open ticket: {existing.mention}\n"
                    "I canceled this questionnaire."
                )
                return

            await user.send(
                f"**{info['emoji']} {info['label']}**\n"
                "Answer each question below in this DM. "
                "Type `cancel` at any time to stop creating the ticket.\n"
                "You have **5 minutes per question**."
            )

            answers: list[tuple[str, str]] = []
            for question, style, _max_length in info["questions"]:
                await user.send(f"**{question}**")

                def check(message: discord.Message) -> bool:
                    return (
                        message.author.id == user.id
                        and isinstance(message.channel, discord.DMChannel)
                    )

                try:
                    answer_message = await self.bot.wait_for(
                        "message",
                        timeout=DM_TIMEOUT_SECONDS,
                        check=check,
                    )
                except asyncio.TimeoutError:
                    await user.send(
                        "Your ticket questionnaire was canceled because "
                        "you did not answer within 5 minutes."
                    )
                    return

                answer = answer_message.content.strip()
                if answer.lower() == "cancel":
                    await user.send("Canceled. No ticket was created.")
                    return
                if not answer:
                    await user.send("That answer was blank, so this questionnaire was canceled.")
                    return

                answers.append((question, answer))

            channel = await self.create_ticket_channel(
                guild,
                user,
                ticket_type,
                answers,
            )
            await user.send(
                f"Your ticket was created in **{guild.name}**: {channel.mention}\n"
                "Staff will respond there."
            )
        except discord.Forbidden:
            # This usually means the user has DMs disabled or the bot lacks
            # Manage Channels. Keep the message useful without crashing.
            try:
                await user.send(
                    "I couldn't complete the ticket because I cannot send DMs "
                    "or create the server channel."
                )
            except discord.HTTPException:
                pass
        except Exception:
            try:
                await user.send(
                    "Something went wrong while creating your ticket. "
                    "Please start again from the ticket panel."
                )
            except discord.HTTPException:
                pass
        finally:
            self.active_sessions.discard(session_key)

    async def create_ticket_channel(
        self,
        guild: discord.Guild,
        user: discord.Member | discord.User,
        ticket_type: str,
        answers: list[tuple[str, str]],
    ) -> discord.TextChannel:
        category = await self.get_ticket_category(guild)
        info = TICKET_TYPES[ticket_type]

        owner = user if isinstance(user, discord.Member) else guild.get_member(user.id)
        if owner is None:
            owner = await guild.fetch_member(user.id)

        overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            owner: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            ),
        }

        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
            )

        staff_role_id = parse_optional_id("TICKET_STAFF_ROLE_ID")
        if staff_role_id:
            staff_role = guild.get_role(staff_role_id)
            if staff_role:
                overwrites[staff_role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                )

        support_role = await self.get_support_role(guild)
        if support_role:
            overwrites[support_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )

        ping_role = await self.get_ping_role(guild)
        if ping_role:
            overwrites[ping_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )

        type_slug = slugify(info["label"])
        if type_slug.startswith("ticket-"):
            type_slug = type_slug.removeprefix("ticket-")
        channel_name = f"ticket-{type_slug}"[:100]

        channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            topic=f"storm-ticket|{owner.id}|{ticket_type}",
            overwrites=overwrites,
            reason=f"Ascend ticket opened by {owner}",
        )

        embed = discord.Embed(
            title=f"{info['emoji']} {info['label']}",
            description=f"Ticket opened by {owner.mention}.",
            color=EMBED_COLOR,
        )
        for question, answer in answers:
            embed.add_field(
                name=question[:256],
                value=answer[:1024],
                inline=False,
            )
        embed.set_footer(
            text=(
                "Ascend Tickets • Status: Unclaimed • "
                "Use the buttons to manage this ticket."
            )
        )

        content = owner.mention
        if ping_role:
            content = f"{ping_role.mention} {content}"

        await channel.send(
            content=content,
            embed=embed,
            view=TicketCloseView(),
            allowed_mentions=discord.AllowedMentions(users=True, roles=True),
        )
        return channel

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Tickets(bot))
    bot.add_view(TicketPanelView())
    bot.add_view(TicketCloseView())
