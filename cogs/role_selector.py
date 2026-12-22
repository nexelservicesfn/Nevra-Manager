# cogs/role_selector.py
from __future__ import annotations

import logging

import discord
from discord.ext import commands

from config.panels import ROLE_SELECTOR
from config.branding import EMBED_COLOR, FOOTER_TEXT

log = logging.getLogger(__name__)


class RoleToggleButton(discord.ui.Button):
    def __init__(self, label: str, emoji: str, role_id: int):
        super().__init__(
            label=label,
            emoji=emoji,
            style=discord.ButtonStyle.primary,
            custom_id=f"role_toggle:{role_id}",
        )
        self.role_id = role_id

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        role = interaction.guild.get_role(self.role_id)
        if not role:
            return await interaction.response.send_message(
                "❌ This role no longer exists.",
                ephemeral=True,
            )

        member = interaction.user

        try:
            if role in member.roles:
                await member.remove_roles(role, reason="Role selector toggle")
                message = f"❌ Removed **{role.name}**."
            else:
                await member.add_roles(role, reason="Role selector toggle")
                message = f"✅ You now have **{role.name}**."
        except discord.Forbidden:
            message = "❌ I cannot manage that role. Move my bot role above it."
        except discord.HTTPException:
            message = "❌ Discord could not update your role. Please try again."

        await interaction.response.send_message(message, ephemeral=True)


class RoleSelectorView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

        for btn in ROLE_SELECTOR["buttons"]:
            self.add_item(
                RoleToggleButton(
                    label=btn["label"],
                    emoji=btn["emoji"],
                    role_id=btn["role_id"],
                )
            )


class RoleSelector(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._persistent_view: RoleSelectorView | None = None

    @staticmethod
    def _is_selector_message(message: discord.Message) -> bool:
        """Only claim messages whose components belong to this cog.

        The old code edited any bot message with components in the selector
        channel.  That included the panel created by /roles post, so a bot
        restart could silently replace the configurable role buttons with the
        static selector panel.
        """
        for row in message.components:
            for component in getattr(row, "children", []):
                custom_id = getattr(component, "custom_id", None) or ""
                if custom_id.startswith("role_toggle:"):
                    return True
        return False

    @commands.Cog.listener()
    async def on_ready(self):
        if self._persistent_view is None:
            self._persistent_view = RoleSelectorView()
            self.bot.add_view(self._persistent_view)

        channel_id = ROLE_SELECTOR["channel_id"]
        if not channel_id:
            return
        channel = self.bot.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return

        embed = discord.Embed(
            title=ROLE_SELECTOR["embed"]["title"],
            description=ROLE_SELECTOR["embed"]["description"],
            color=EMBED_COLOR,
        )
        embed.set_footer(text=FOOTER_TEXT)

        try:
            async for msg in channel.history(limit=25):
                if (
                    msg.author == self.bot.user
                    and msg.components
                    and self._is_selector_message(msg)
                ):
                    await msg.edit(embed=embed, view=self._persistent_view)
                    return

            await channel.send(embed=embed, view=self._persistent_view)
        except discord.Forbidden:
            log.warning(
                "Role selector cannot read or send in channel %s; "
                "check View Channel, Read Message History, Send Messages, "
                "and Embed Links permissions.",
                channel.id,
            )
        except discord.HTTPException:
            log.exception("Discord rejected the role selector update in channel %s", channel.id)


async def setup(bot: commands.Bot):
    await bot.add_cog(RoleSelector(bot))
