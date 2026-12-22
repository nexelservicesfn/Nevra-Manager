from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils.checks import has_any_staff_role

log = logging.getLogger("Bounty")
BOARD_TITLE = "💎 Bounty Board 💎"
MAX_BOUNTY_SLOTS = 9


class Bounty(commands.Cog):
    """Maintain one persistent, editable bounty board per server."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._board_lock = asyncio.Lock()

    bounty = app_commands.Group(
        name="bounty",
        description="Add, edit, or remove entries on the server bounty board.",
        guild_only=True,
    )

    async def cog_load(self) -> None:
        await self.bot.db.execute(
            """
            CREATE TABLE IF NOT EXISTS bounty_boards (
                guild_id TEXT PRIMARY KEY,
                channel_id TEXT NOT NULL,
                message_id TEXT NOT NULL
            );
            """
        )
        await self.bot.db.execute(
            """
            CREATE TABLE IF NOT EXISTS bounty_entries (
                guild_id TEXT NOT NULL,
                slot INTEGER NOT NULL,
                role_id TEXT NOT NULL,
                grid TEXT NOT NULL,
                amount INTEGER NOT NULL,
                PRIMARY KEY (guild_id, slot)
            );
            """
        )

    @staticmethod
    def _can_manage(interaction: discord.Interaction) -> bool:
        member = interaction.user
        return isinstance(member, discord.Member) and (
            member.guild_permissions.administrator or has_any_staff_role(member)
        )

    @staticmethod
    def _allowed_mentions() -> discord.AllowedMentions:
        return discord.AllowedMentions(
            users=False,
            roles=False,
            everyone=False,
            replied_user=False,
        )

    def _build_embed(
        self,
        guild: discord.Guild,
        entries: list,
    ) -> discord.Embed:
        lines = []
        total = 0

        for entry in entries:
            role_id = int(entry["role_id"])
            role = guild.get_role(role_id)
            role_label = role.mention if role else f"@Deleted role ({role_id})"
            grid = str(entry["grid"]).strip()
            amount = int(entry["amount"])
            total += amount
            lines.append(
                f"**{role_label}** — **{grid}** — 💵 **£{amount:,}**"
            )

        description = "\n".join(lines) if lines else "No active bounties yet."
        description += (
            f"\n\n💵 **Total: £{total:,} GBP**"
            "\n\nDM an admin or make a ticket before raiding."
        )
        return discord.Embed(
            title=BOARD_TITLE,
            description=description,
            color=discord.Color(0x8F00FF),
        )

    async def _resolve_channel(
        self,
        guild: discord.Guild,
        channel_id: int,
    ) -> discord.TextChannel | discord.Thread | None:
        channel = guild.get_channel(channel_id)
        if channel is None and hasattr(guild, "get_thread"):
            channel = guild.get_thread(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.NotFound:
                return None
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            return channel
        return None

    async def _find_existing_panel(
        self,
        channel: discord.TextChannel | discord.Thread,
    ) -> discord.Message | None:
        bot_user = self.bot.user
        if bot_user is None:
            return None

        async for message in channel.history(limit=100):
            if (
                message.author.id == bot_user.id
                and any(embed.title == BOARD_TITLE for embed in message.embeds)
            ):
                return message
        return None

    async def _save_panel_reference(
        self,
        guild_id: int,
        channel_id: int,
        message_id: int,
    ) -> None:
        await self.bot.db.execute(
            """
            INSERT OR REPLACE INTO bounty_boards (guild_id, channel_id, message_id)
            VALUES (?, ?, ?);
            """,
            (str(guild_id), str(channel_id), str(message_id)),
        )

    async def _refresh_board(
        self,
        guild: discord.Guild,
        fallback_channel: discord.TextChannel | discord.Thread,
    ) -> None:
        entries = await self.bot.db.fetchall(
            "SELECT slot, role_id, grid, amount FROM bounty_entries "
            "WHERE guild_id = ? ORDER BY slot ASC;",
            (str(guild.id),),
        )
        embed = self._build_embed(guild, entries)
        board = await self.bot.db.fetchone(
            "SELECT channel_id, message_id FROM bounty_boards WHERE guild_id = ?;",
            (str(guild.id),),
        )

        channel = fallback_channel
        if board:
            saved_channel = await self._resolve_channel(
                guild,
                int(board["channel_id"]),
            )
            if saved_channel is not None:
                channel = saved_channel
                try:
                    message = await channel.fetch_message(int(board["message_id"]))
                except discord.NotFound:
                    message = None
                else:
                    await message.edit(
                        embed=embed,
                        allowed_mentions=self._allowed_mentions(),
                    )
                    return

        if not board:
            # Adopt a board created by the previous cog instead of making a
            # duplicate when the first add/remove command is used after upgrade.
            existing = await self._find_existing_panel(channel)
            if existing:
                await existing.edit(
                    embed=embed,
                    allowed_mentions=self._allowed_mentions(),
                )
                await self._save_panel_reference(
                    guild.id,
                    channel.id,
                    existing.id,
                )
                return

        message = await channel.send(
            embed=embed,
            allowed_mentions=self._allowed_mentions(),
        )
        await self._save_panel_reference(guild.id, channel.id, message.id)

    async def _report_board_error(
        self,
        interaction: discord.Interaction,
        action: str,
        error: Exception,
    ) -> None:
        log.error(
            "Could not %s the bounty board",
            action,
            exc_info=(type(error), error, error.__traceback__),
        )
        await interaction.followup.send(
            f"The bounty entry was saved, but I couldn't {action} the board. "
            "Check that the bot can view the board channel, read message history, "
            "and send or edit messages there.",
            ephemeral=True,
        )

    @bounty.command(name="add", description="Add a bounty to a chosen board slot.")
    @app_commands.describe(
        slot="Board position, from 1 to 20. Remove an occupied slot first.",
        role="Role the bounty is for.",
        grid="Grid location, such as S3.",
        amount="Reward amount in GBP.",
    )
    async def bounty_add(
        self,
        interaction: discord.Interaction,
        slot: app_commands.Range[int, 1, MAX_BOUNTY_SLOTS],
        role: discord.Role,
        grid: app_commands.Range[str, 1, 50],
        amount: app_commands.Range[int, 1, 2_147_483_647],
    ) -> None:
        if not self._can_manage(interaction):
            await interaction.response.send_message(
                "❌ Only admins and staff can post bounties.",
                ephemeral=True,
            )
            return

        location = grid.strip()
        if not location:
            await interaction.response.send_message(
                "❌ Enter a grid, such as `S3`.",
                ephemeral=True,
            )
            return

        channel = interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                "❌ Use this command in a text channel or thread.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            await interaction.followup.send("❌ This command requires a server.", ephemeral=True)
            return

        async with self._board_lock:
            occupied = await self.bot.db.fetchone(
                "SELECT role_id, grid, amount FROM bounty_entries "
                "WHERE guild_id = ? AND slot = ?;",
                (str(guild.id), int(slot)),
            )
            if occupied:
                same_entry = (
                    str(occupied["role_id"]) == str(role.id)
                    and str(occupied["grid"]) == location
                    and int(occupied["amount"]) == int(amount)
                )
                if not same_entry:
                    await interaction.followup.send(
                        f"❌ Slot **{slot}** is already occupied. Remove it first, then add the new bounty.",
                        ephemeral=True,
                    )
                    return
            else:
                await self.bot.db.execute(
                    """
                    INSERT INTO bounty_entries (guild_id, slot, role_id, grid, amount)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (str(guild.id), int(slot), str(role.id), location, int(amount)),
                )
            try:
                await self._refresh_board(guild, channel)
            except (discord.Forbidden, discord.HTTPException, ValueError) as error:
                await self._report_board_error(interaction, "update", error)
                return

        await interaction.followup.send(
            f"✅ Added **{role.name}** to board slot **{slot}**.",
            ephemeral=True,
        )

    @bounty.command(name="remove", description="Remove a bounty from a board slot.")
    @app_commands.describe(slot="Board position to remove, from 1 to 20.")
    async def bounty_remove(
        self,
        interaction: discord.Interaction,
        slot: app_commands.Range[int, 1, MAX_BOUNTY_SLOTS],
    ) -> None:
        if not self._can_manage(interaction):
            await interaction.response.send_message(
                "❌ Only admins and staff can manage bounties.",
                ephemeral=True,
            )
            return

        channel = interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                "❌ Use this command in a text channel or thread.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            await interaction.followup.send("❌ This command requires a server.", ephemeral=True)
            return

        async with self._board_lock:
            existing = await self.bot.db.fetchone(
                "SELECT role_id FROM bounty_entries WHERE guild_id = ? AND slot = ?;",
                (str(guild.id), int(slot)),
            )
            if not existing:
                await interaction.followup.send(
                    f"❌ There is no bounty in slot **{slot}**.",
                    ephemeral=True,
                )
                return

            await self.bot.db.execute(
                "DELETE FROM bounty_entries WHERE guild_id = ? AND slot = ?;",
                (str(guild.id), int(slot)),
            )
            try:
                await self._refresh_board(guild, channel)
            except (discord.Forbidden, discord.HTTPException, ValueError) as error:
                await self._report_board_error(interaction, "update", error)
                return

        await interaction.followup.send(
            f"✅ Removed the bounty from slot **{slot}**.",
            ephemeral=True,
        )


    @bounty.command(name="edit", description="Edit an existing bounty on the board.")
    @app_commands.describe(
        slot="Board position of the bounty to edit.",
        role="New role the bounty is for.",
        grid="New grid location, such as S3.",
        amount="New reward amount in GBP.",
    )
    async def bounty_edit(
        self,
        interaction: discord.Interaction,
        slot: app_commands.Range[int, 1, MAX_BOUNTY_SLOTS],
        role: discord.Role,
        grid: app_commands.Range[str, 1, 50],
        amount: app_commands.Range[int, 1, 2_147_483_647],
    ) -> None:
        if not self._can_manage(interaction):
            await interaction.response.send_message(
                "❌ Only admins and staff can edit bounties.",
                ephemeral=True,
            )
            return

        location = grid.strip()
        if not location:
            await interaction.response.send_message(
                "❌ Enter a grid, such as `S3`.",
                ephemeral=True,
            )
            return

        channel = interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                "❌ Use this command in a text channel or thread.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            await interaction.followup.send(
                "❌ This command requires a server.",
                ephemeral=True,
            )
            return

        async with self._board_lock:
            existing = await self.bot.db.fetchone(
                "SELECT role_id, grid, amount FROM bounty_entries "
                "WHERE guild_id = ? AND slot = ?;",
                (str(guild.id), int(slot)),
            )
            if not existing:
                await interaction.followup.send(
                    f"❌ There is no bounty in slot **{slot}** to edit.",
                    ephemeral=True,
                )
                return

            await self.bot.db.execute(
                """
                UPDATE bounty_entries
                SET role_id = ?, grid = ?, amount = ?
                WHERE guild_id = ? AND slot = ?;
                """,
                (str(role.id), location, int(amount), str(guild.id), int(slot)),
            )

            try:
                await self._refresh_board(guild, channel)
            except (discord.Forbidden, discord.HTTPException, ValueError) as error:
                await self._report_board_error(interaction, "update", error)
                return

        await interaction.followup.send(
            f"✅ Updated bounty in slot **{slot}**: **{role.name}** — "
            f"**{location}** — 💵 **£{int(amount):,}**.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Bounty(bot))
