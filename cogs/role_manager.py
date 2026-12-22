
import discord
from discord.ext import commands
from discord import app_commands

# ONLY this user can use the commands
AUTHORIZED_USER_ID = 1127835258839113768


class RoleGroup(app_commands.Group):

    def __init__(self):
        super().__init__(
            name="role",
            description="Give or remove roles from members."
        )

    async def authorized(self, interaction: discord.Interaction):
        if interaction.user.id != AUTHORIZED_USER_ID:
            await interaction.response.send_message(
                "❌ You are not authorized to use these commands.",
                ephemeral=True
            )
            return False
        return True

    @app_commands.command(
        name="give",
        description="Give a role to a member."
    )
    @app_commands.describe(
        member="The member receiving the role",
        role="The role to give"
    )
    async def give(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        role: discord.Role
    ):
        if not await self.authorized(interaction):
            return

        if role.is_default() or role.managed:
            await interaction.response.send_message(
                "❌ This role cannot be assigned.",
                ephemeral=True
            )
            return

        bot_member = interaction.guild.me

        if not bot_member.guild_permissions.manage_roles:
            await interaction.response.send_message(
                "❌ The bot needs Manage Roles permission.",
                ephemeral=True
            )
            return

        if role >= bot_member.top_role:
            await interaction.response.send_message(
                "❌ That role is above or equal to the bot's highest role.",
                ephemeral=True
            )
            return

        try:
            await member.add_roles(
                role,
                reason=f"Authorized role command by {interaction.user}"
            )

            await interaction.response.send_message(
                f"✅ Successfully gave {role.mention} to {member.mention}."
            )

        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ The bot doesn't have permission to assign that role.",
                ephemeral=True
            )

        except discord.HTTPException:
            await interaction.response.send_message(
                "❌ Something went wrong while assigning the role.",
                ephemeral=True
            )

    @app_commands.command(
        name="remove",
        description="Remove a role from a member."
    )
    @app_commands.describe(
        member="The member losing the role",
        role="The role to remove"
    )
    async def remove(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        role: discord.Role
    ):
        if not await self.authorized(interaction):
            return

        if role.is_default() or role.managed:
            await interaction.response.send_message(
                "❌ This role cannot be removed.",
                ephemeral=True
            )
            return

        bot_member = interaction.guild.me

        if not bot_member.guild_permissions.manage_roles:
            await interaction.response.send_message(
                "❌ The bot needs Manage Roles permission.",
                ephemeral=True
            )
            return

        if role >= bot_member.top_role:
            await interaction.response.send_message(
                "❌ That role is above or equal to the bot's highest role.",
                ephemeral=True
            )
            return

        try:
            await member.remove_roles(
                role,
                reason=f"Authorized role command by {interaction.user}"
            )

            await interaction.response.send_message(
                f"✅ Successfully removed {role.mention} from {member.mention}."
            )

        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ The bot doesn't have permission to remove that role.",
                ephemeral=True
            )

        except discord.HTTPException:
            await interaction.response.send_message(
                "❌ Something went wrong while removing the role.",
                ephemeral=True
            )


class RoleManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    role = RoleGroup()


async def setup(bot):
    await bot.add_cog(RoleManager(bot))
