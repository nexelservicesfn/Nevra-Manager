from __future__ import annotations

import os
import discord
from discord.ext import commands, tasks


class Status(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.interval = int(os.getenv("STATUS_INTERVAL", "180"))
        self.update_status.change_interval(seconds=self.interval)

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.update_status.is_running():
            self.update_status.start()

    def _best_effort_human_count(self) -> int:
        total = 0
        for g in self.bot.guilds:
            if g.chunked and g.members:
                total += sum(1 for m in g.members if not m.bot)
            else:
                total += g.member_count or 0
        return total

    def _boost_count(self) -> int:
        return sum(g.premium_subscription_count or 0 for g in self.bot.guilds)

    @tasks.loop(seconds=180)
    async def update_status(self):
        members = self._best_effort_human_count()
        boosts = self._boost_count()
        activity = discord.Activity(
            type=discord.ActivityType.watching,
            name=f"👥 {members:,} members · 🚀 {boosts:,} boosts",
        )
        await self.bot.change_presence(activity=activity)

    @update_status.before_loop
    async def before_update_status(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Status(bot))
