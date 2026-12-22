from __future__ import annotations

from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands

from config import GUILD


CYAN = discord.Color.from_rgb(223, 0, 0)


def is_http_url(value: str) -> bool:
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


class StoreButtons(discord.ui.View):
    def __init__(self, store_url: str) -> None:
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Button(
                label="Visit Store",
                style=discord.ButtonStyle.link,
                url=store_url,
            )
        )


class Store(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="vandal-store",
        description="Publish the cyan Vandal store embed.",
    )
    @app_commands.guilds(GUILD)
    @app_commands.describe(
        store_link="The public Vandal store URL.",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def vandal_store(
        self,
        interaction: discord.Interaction,
        store_link: str,
    ) -> None:
        store_link = store_link.strip()

        if not is_http_url(store_link):
            await interaction.response.send_message(
                "The store link must be a valid `http://` or `https://` URL.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="Vandal Store",
            description=(
                "Support the server and get ranks, VIP kits, and queue skips."
            ),
            color=CYAN,
        )
        embed.add_field(
            name="Kits Vip & Queue Skip",
            value="One-time delivery · Instant in-game",
            inline=False,
        )
        embed.set_footer(
            text="All purchases are final. By purchasing you agree to our terms."
        )

        await interaction.response.send_message(
            embed=embed,
            view=StoreButtons(store_link),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @vandal_store.error
    async def storm_store_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        message = (
            "You need the Administrator permission to publish the store."
            if isinstance(error, app_commands.MissingPermissions)
            else "I couldn't publish the store embed. Please try again."
        )
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Store(bot))
