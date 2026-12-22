from __future__ import annotations

import logging
import re
from typing import Iterable

import discord
from discord import app_commands
from discord.ext import commands

from config import GUILD


logger = logging.getLogger(__name__)
CYAN = discord.Color.from_rgb(223, 0, 0)
GRAY_BOOK_URL = (
    "https://cdn.discordapp.com/emojis/"
    "1524474590745723010.webp?size=160"
)


def clean_rule(line: str) -> str:
    line = line.strip()
    line = re.sub(r"^(?:[-*•‣▪▸]\s+|\d+[.)]\s+)", "", line)
    return line.strip()


def split_into_chunks(lines: Iterable[str], limit: int = 950) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_length = 0

    for line in lines:
        rendered = f"* {line}"
        extra_length = len(rendered) + (1 if current else 0)
        if current and current_length + extra_length > limit:
            chunks.append("\n".join(current))
            current = []
            current_length = 0

        current.append(rendered)
        current_length += extra_length

    if current:
        chunks.append("\n".join(current))
    return chunks


class RulesModal(discord.ui.Modal):
    def __init__(self, panel_name: str) -> None:
        super().__init__(title="Add rules to Vandal panel")
        self.panel_name = panel_name
        self.rules_input = discord.ui.TextInput(
            label="Rules - one rule per line",
            placeholder="Keep conversations respectful | One rule per line",
            style=discord.TextStyle.paragraph,
            max_length=4000,
            required=True,
        )
        self.add_item(self.rules_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        parsed_rules = [
            clean_rule(line)
            for line in self.rules_input.value.splitlines()
            if clean_rule(line)
        ]

        if not parsed_rules:
            await interaction.response.send_message(
                "Please enter at least one rule, with one rule on each line.",
                ephemeral=True,
            )
            return

        embeds: list[discord.Embed] = []
        chunks = split_into_chunks(parsed_rules)
        for index, chunk in enumerate(chunks):
            embed = discord.Embed(color=CYAN)
            embed.set_author(name=self.panel_name, icon_url=GRAY_BOOK_URL)
            embed.description = chunk
            if index == len(chunks) - 1:
                embed.set_footer(text="Please read and follow all Vandal rules.")
            embeds.append(embed)

        await interaction.response.send_message(
            embed=embeds[0],
            allowed_mentions=discord.AllowedMentions.none(),
        )
        for batch_start in range(1, len(embeds)):
            await interaction.followup.send(
                embed=embeds[batch_start],
                allowed_mentions=discord.AllowedMentions.none(),
            )


class Rules(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="vandal-rules",
        description="Choose a Vandal rules panel and publish it in this channel.",
    )
    @app_commands.guilds(GUILD)
    @app_commands.describe(panel="Choose which separate rules panel to publish.")
    @app_commands.choices(
        panel=[
            app_commands.Choice(
                name="Official Discord & Community Rules",
                value="Official Discord & Community Rules",
            ),
            app_commands.Choice(
                name="General In-Game Rules",
                value="General In-Game Rules",
            ),
            app_commands.Choice(
                name="Network & Store Rules",
                value="Network & Store Rules",
            ),
        ]
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def vandal_rules(
        self,
        interaction: discord.Interaction,
        panel: app_commands.Choice[str],
    ) -> None:
        await interaction.response.send_modal(RulesModal(panel.value))

    @vandal_rules.error
    async def storm_rules_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        logger.error(
            "The /vandal-rules command failed.",
            exc_info=(type(error), error, error.__traceback__),
        )
        message = (
            "You need the Administrator permission to publish rules."
            if isinstance(error, app_commands.CheckFailure)
            else "I couldn't open the rules form. Please try again."
        )
        await self.send_error(interaction, message)

    @staticmethod
    async def send_error(
        interaction: discord.Interaction,
        message: str,
    ) -> None:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Rules(bot))
