# cogs/minigames.py
from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config.branding import EMBED_COLOR, FOOTER_TEXT

log = logging.getLogger("MiniGames")

GAME_DURATION_HOURS = 24
NUMBER_GUESS_MAX = 100
NUMBER_GUESS_DURATION_MINUTES = 30

# ── Gambling constants ────────────────────────────────────────────────────────

DAILY_AMOUNT   = 500       # coins from /daily
STARTING_COINS = 1_000     # given on first balance check
MIN_BET        = 10
MAX_BET        = 10_000

# Slot reels
SLOT_SYMBOLS = ["🍒", "🍋", "🍇", "🍀", "💎", "7️⃣"]
SLOT_WEIGHTS = [35, 25, 20, 10, 6, 4]   # rarer = more weight toward left

# Slot payouts (multiplier of bet)
SLOT_PAYOUTS: Dict[str, int] = {
    "7️⃣": 50,
    "💎": 20,
    "🍀": 10,
    "🍇": 5,
    "🍋": 4,
    "🍒": 3,
}
SLOT_TWO_MATCH = 1   # two of any symbol returns the bet (break-even)

# Blackjack card values
CARD_SUITS  = ["♠", "♥", "♦", "♣"]
CARD_RANKS  = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
CARD_VALUES = {"A": 11, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7,
               "8": 8, "9": 9, "10": 10, "J": 10, "Q": 10, "K": 10}


def setting_key(name: str) -> str:
    return f"minigames.{name}"


# ── Deck helpers ──────────────────────────────────────────────────────────────

def _new_deck() -> List[Tuple[str, str]]:
    deck = [(rank, suit) for suit in CARD_SUITS for rank in CARD_RANKS]
    random.shuffle(deck)
    return deck


def _card_str(card: Tuple[str, str]) -> str:
    return f"{card[0]}{card[1]}"


def _hand_value(hand: List[Tuple[str, str]]) -> int:
    total = sum(CARD_VALUES[c[0]] for c in hand)
    aces  = sum(1 for c in hand if c[0] == "A")
    while total > 21 and aces:
        total -= 10
        aces  -= 1
    return total


def _hand_str(hand: List[Tuple[str, str]], hide_second: bool = False) -> str:
    if hide_second and len(hand) >= 2:
        return f"{_card_str(hand[0])}  🂠"
    return "  ".join(_card_str(c) for c in hand)


# ── Counting game ─────────────────────────────────────────────────────────────

class CountingGame:
    """Holds the live state of a counting game for one guild."""

    def __init__(self, channel_id: int, end_time: datetime):
        self.channel_id: int = channel_id
        self.end_time: datetime = end_time
        self.current: int = 1
        self.last_user_id: Optional[int] = None

    @property
    def expired(self) -> bool:
        return datetime.now(timezone.utc) >= self.end_time

    def time_remaining(self) -> str:
        delta = self.end_time - datetime.now(timezone.utc)
        total = max(int(delta.total_seconds()), 0)
        h, rem = divmod(total, 3600)
        m, s   = divmod(rem, 60)
        return f"{h}h {m}m {s}s"


# ── Number guess game ─────────────────────────────────────────────────────────

class NumberGuessGame:
    """Holds one hidden-number game for everyone in one channel."""

    def __init__(
        self,
        channel_id: int,
        prize: Optional[str],
        duration_minutes: int,
    ):
        self.channel_id = channel_id
        self.prize = prize
        self.duration_minutes = duration_minutes
        self.target = random.randint(1, NUMBER_GUESS_MAX)
        self.started_at = datetime.now(timezone.utc)
        self.attempts = 0

    @property
    def expired(self) -> bool:
        return datetime.now(timezone.utc) >= self.started_at + timedelta(
            minutes=self.duration_minutes
        )


# ── Blackjack view ────────────────────────────────────────────────────────────

class BlackjackView(discord.ui.View):
    def __init__(
        self,
        cog:         "MiniGames",
        guild_id:    int,
        user_id:     int,
        bet:         int,
        player_hand: List[Tuple[str, str]],
        dealer_hand: List[Tuple[str, str]],
        deck:        List[Tuple[str, str]],
    ):
        super().__init__(timeout=60)
        self.cog         = cog
        self.guild_id    = guild_id
        self.user_id     = user_id
        self.bet         = bet
        self.player_hand = player_hand
        self.dealer_hand = dealer_hand
        self.deck        = deck
        self._done       = False

    def _build_embed(self, result_line: str = "", show_dealer: bool = False) -> discord.Embed:
        p_val = _hand_value(self.player_hand)
        d_val = _hand_value(self.dealer_hand)

        embed = discord.Embed(title="🃏 Blackjack", color=EMBED_COLOR)
        embed.add_field(
            name=f"Your hand ({p_val})",
            value=_hand_str(self.player_hand),
            inline=False,
        )
        if show_dealer:
            embed.add_field(
                name=f"Dealer's hand ({d_val})",
                value=_hand_str(self.dealer_hand),
                inline=False,
            )
        else:
            embed.add_field(
                name="Dealer's hand (?)",
                value=_hand_str(self.dealer_hand, hide_second=True),
                inline=False,
            )
        embed.add_field(name="Bet", value=f"🪙 {self.bet:,}", inline=True)
        if result_line:
            embed.add_field(name="Result", value=result_line, inline=False)
        embed.set_footer(text=FOOTER_TEXT)
        return embed

    async def _finish(self, interaction: discord.Interaction, result_line: str, payout: int):
        self._done = True
        for item in self.children:
            item.disabled = True  # type: ignore[attr-defined]

        new_bal = await self.cog._add_balance(self.guild_id, self.user_id, payout)
        result_line += f"\n**Balance:** 🪙 {new_bal:,}"
        embed = self._build_embed(result_line, show_dealer=True)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary, emoji="👊")
    async def hit(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("This isn't your game!", ephemeral=True)
        if self._done:
            return

        self.player_hand.append(self.deck.pop())
        p_val = _hand_value(self.player_hand)

        if p_val > 21:
            await self._finish(interaction, f"💥 Bust! You went over 21 and lost **{self.bet:,}** coins.", -self.bet)
        elif p_val == 21:
            # Auto-stand on 21
            await self._dealer_play(interaction)
        else:
            embed = self._build_embed()
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary, emoji="✋")
    async def stand(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("This isn't your game!", ephemeral=True)
        if self._done:
            return
        await self._dealer_play(interaction)

    async def _dealer_play(self, interaction: discord.Interaction):
        # Dealer draws until 17+
        while _hand_value(self.dealer_hand) < 17:
            self.dealer_hand.append(self.deck.pop())

        p_val = _hand_value(self.player_hand)
        d_val = _hand_value(self.dealer_hand)

        if d_val > 21:
            await self._finish(interaction, f"🎉 Dealer bust! You won **{self.bet:,}** coins!", self.bet)
        elif p_val > d_val:
            await self._finish(interaction, f"🎉 You win! You beat the dealer and won **{self.bet:,}** coins!", self.bet)
        elif p_val < d_val:
            await self._finish(interaction, f"😞 Dealer wins. You lost **{self.bet:,}** coins.", -self.bet)
        else:
            await self._finish(interaction, "🤝 Push — it's a tie! Your bet is returned.", 0)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True  # type: ignore[attr-defined]


# ── Cog ───────────────────────────────────────────────────────────────────────

class MiniGames(commands.Cog):
    """Mini-games: Counting, Number Guess, Slots, Coinflip, Blackjack."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._counting: Dict[int, CountingGame] = {}
        self._number_guess: Dict[Tuple[int, int], NumberGuessGame] = {}
        self._expiry_task.start()

    def cog_unload(self):
        self._expiry_task.cancel()

    # ------------------------------------------------------------------ #
    # DB helpers
    # ------------------------------------------------------------------ #

    async def _ensure_gambling_tables(self):
        try:
            await self.bot.db.execute(
                """CREATE TABLE IF NOT EXISTS gambling_balances (
                    guild_id   TEXT NOT NULL,
                    user_id    TEXT NOT NULL,
                    balance    INTEGER NOT NULL DEFAULT 0,
                    last_daily TEXT,
                    PRIMARY KEY (guild_id, user_id)
                );"""
            )
        except Exception:
            log.exception("Failed to create gambling_balances table")

    async def _get_balance(self, guild_id: int, user_id: int) -> int:
        try:
            row = await self.bot.db.fetchone(
                "SELECT balance FROM gambling_balances WHERE guild_id = ? AND user_id = ?;",
                (str(guild_id), str(user_id)),
            )
            if row:
                return int(row["balance"])
            # First visit — seed with starting coins
            await self.bot.db.execute(
                "INSERT OR IGNORE INTO gambling_balances (guild_id, user_id, balance) VALUES (?, ?, ?);",
                (str(guild_id), str(user_id), STARTING_COINS),
            )
            return STARTING_COINS
        except Exception:
            return 0

    async def _set_balance(self, guild_id: int, user_id: int, amount: int) -> int:
        amount = max(0, amount)
        try:
            await self.bot.db.execute(
                "INSERT INTO gambling_balances (guild_id, user_id, balance) VALUES (?, ?, ?) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET balance = excluded.balance;",
                (str(guild_id), str(user_id), amount),
            )
        except Exception:
            pass
        return amount

    async def _add_balance(self, guild_id: int, user_id: int, delta: int) -> int:
        current = await self._get_balance(guild_id, user_id)
        return await self._set_balance(guild_id, user_id, current + delta)

    async def _get_last_daily(self, guild_id: int, user_id: int) -> Optional[datetime]:
        try:
            row = await self.bot.db.fetchone(
                "SELECT last_daily FROM gambling_balances WHERE guild_id = ? AND user_id = ?;",
                (str(guild_id), str(user_id)),
            )
            if row and row["last_daily"]:
                dt = datetime.fromisoformat(row["last_daily"])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
        except Exception:
            pass
        return None

    async def _set_last_daily(self, guild_id: int, user_id: int):
        try:
            await self.bot.db.execute(
                "UPDATE gambling_balances SET last_daily = ? WHERE guild_id = ? AND user_id = ?;",
                (datetime.now(timezone.utc).isoformat(), str(guild_id), str(user_id)),
            )
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # Counting helpers
    # ------------------------------------------------------------------ #

    async def _get_core(self):
        return self.bot.get_cog("Core")

    async def _get_counting_channel_id(self, guild_id: int) -> Optional[int]:
        core = await self._get_core()
        if not core:
            return None
        return await core.get_setting(guild_id, setting_key("counting_channel_id"))

    # ------------------------------------------------------------------ #
    # Background task — expire counting games
    # ------------------------------------------------------------------ #

    @tasks.loop(minutes=1)
    async def _expiry_task(self):
        expired_guilds = [gid for gid, g in self._counting.items() if g.expired]
        for gid in expired_guilds:
            game = self._counting.pop(gid)
            guild = self.bot.get_guild(gid)
            if not guild:
                continue
            channel = guild.get_channel(game.channel_id)
            if not isinstance(channel, discord.TextChannel):
                continue
            embed = discord.Embed(
                title="⏰ Counting Game Over!",
                description=(
                    f"The 24-hour counting game has ended.\n"
                    f"You reached **{game.current - 1}** before time ran out. Well played! 🎉"
                ),
                color=EMBED_COLOR,
            )
            embed.set_footer(text=FOOTER_TEXT)
            try:
                await channel.send(embed=embed)
            except Exception:
                pass

        expired_number_games = [
            key for key, game in self._number_guess.items() if game.expired
        ]
        for key in expired_number_games:
            self._number_guess.pop(key, None)

    @_expiry_task.before_loop
    async def _before_expiry(self):
        await self.bot.wait_until_ready()
        await self._ensure_gambling_tables()

    # ------------------------------------------------------------------ #
    # Slash command groups
    # ------------------------------------------------------------------ #

    minigames = app_commands.Group(
        name="minigames",
        description="Mini-games for Cherrys Services.",
    )

    counting_group = app_commands.Group(
        name="counting",
        description="Counting mini-game commands.",
        parent=minigames,
    )

    gambling_group = app_commands.Group(
        name="gambling",
        description="Gambling mini-games.",
        parent=minigames,
    )

    # ------------------------------------------------------------------ #
    # Counting commands
    # ------------------------------------------------------------------ #

    @counting_group.command(name="start", description="Start the counting mini-game. (Admin only)")
    async def counting_start(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Admin only.", ephemeral=True)

        gid = interaction.guild.id

        if gid in self._counting:
            game = self._counting[gid]
            return await interaction.response.send_message(
                f"⚠️ A counting game is already running in <#{game.channel_id}>. "
                f"Use `/minigames counting stop` to end it first.",
                ephemeral=True,
            )

        channel_id = await self._get_counting_channel_id(gid)
        if not channel_id:
            return await interaction.response.send_message(
                "❌ No counting channel set. Run `/setup minigames` first.",
                ephemeral=True,
            )

        channel = interaction.guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return await interaction.response.send_message(
                "❌ The configured counting channel could not be found. Re-run `/setup minigames`.",
                ephemeral=True,
            )

        end_time = datetime.now(timezone.utc) + timedelta(hours=GAME_DURATION_HOURS)
        self._counting[gid] = CountingGame(channel_id=channel_id, end_time=end_time)

        embed = discord.Embed(
            title="🔢 Counting Mini-Game Started!",
            description=(
                "The counting mini-game has begun! 🎉\n\n"
                "**How to play:**\n"
                "• Type **`1`** to start, then keep counting up one at a time.\n"
                "• Everyone takes turns — you can't count twice in a row!\n"
                "• If someone sends the wrong number the count **resets to 1**.\n"
                "• The game runs for **24 hours** — see how high you can get! 🚀\n\n"
                f"⏰ **Ends:** <t:{int(end_time.timestamp())}:R>"
            ),
            color=EMBED_COLOR,
        )
        embed.set_footer(text=FOOTER_TEXT)

        await interaction.response.send_message(f"✅ Counting game started in {channel.mention}!", ephemeral=True)
        await channel.send(embed=embed)

    @counting_group.command(name="stop", description="Stop the counting mini-game early. (Admin only)")
    async def counting_stop(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Admin only.", ephemeral=True)

        gid = interaction.guild.id

        if gid not in self._counting:
            return await interaction.response.send_message(
                "❌ No counting game is currently running.",
                ephemeral=True,
            )

        game = self._counting.pop(gid)
        channel = interaction.guild.get_channel(game.channel_id)

        embed = discord.Embed(
            title="🛑 Counting Game Stopped",
            description=(
                f"The counting game was stopped by {interaction.user.mention}.\n"
                f"You reached **{game.current - 1}** before it ended."
            ),
            color=discord.Color.red(),
        )
        embed.set_footer(text=FOOTER_TEXT)

        await interaction.response.send_message("✅ Counting game stopped.", ephemeral=True)
        if isinstance(channel, discord.TextChannel):
            await channel.send(embed=embed)

    @counting_group.command(name="status", description="Check the status of the current counting game.")
    async def counting_status(self, interaction: discord.Interaction):
        if not interaction.guild:
            return

        gid = interaction.guild.id
        game = self._counting.get(gid)

        if not game:
            return await interaction.response.send_message(
                "❌ No counting game is currently running.",
                ephemeral=True,
            )

        embed = discord.Embed(
            title="🔢 Counting Game Status",
            description=(
                f"**Channel:** <#{game.channel_id}>\n"
                f"**Next number:** `{game.current}`\n"
                f"**Time remaining:** `{game.time_remaining()}`\n"
                f"⏰ **Ends:** <t:{int(game.end_time.timestamp())}:R>"
            ),
            color=EMBED_COLOR,
        )
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @minigames.command(
        name="numberguess",
        description="Start a number guessing game in this channel.",
    )
    @app_commands.describe(
        prize="Optional prize shown to the winner.",
        duration="How many minutes the game should stay open (1-1440, defaults to 30).",
        ping_role="Optional role to notify when the game starts.",
    )
    async def number_guess_start(
        self,
        interaction: discord.Interaction,
        prize: Optional[str] = None,
        duration: app_commands.Range[int, 1, 1_440] = NUMBER_GUESS_DURATION_MINUTES,
        ping_role: Optional[discord.Role] = None,
    ):
        if not interaction.guild or not interaction.channel:
            return await interaction.response.send_message(
                "This game can only be started in a server channel.",
                ephemeral=True,
            )

        key = (interaction.guild.id, interaction.channel.id)
        existing_game = self._number_guess.get(key)
        if existing_game and not existing_game.expired:
            return await interaction.response.send_message(
                f"⚠️ You already have a number guessing game running here. "
                f"Guess a number from **1** to **{NUMBER_GUESS_MAX}**.",
                ephemeral=True,
            )

        self._number_guess[key] = NumberGuessGame(
            channel_id=interaction.channel.id,
            prize=prize,
            duration_minutes=duration,
        )

        prize_line = f"\n**Prize:** {prize}" if prize else ""
        embed = discord.Embed(
            title="🔢 Number Game Has Started!",
            description=(
                "Pick a number from **1** to "
                f"**{NUMBER_GUESS_MAX}** by typing your guess in this channel."
                f"{prize_line}\n\n"
                f"**Duration:** {duration} minutes"
            ),
            color=EMBED_COLOR,
        )
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.send_message(
            content=ping_role.mention if ping_role else None,
            embed=embed,
            allowed_mentions=discord.AllowedMentions(roles=True),
        )

    # ------------------------------------------------------------------ #
    # Gambling commands
    # ------------------------------------------------------------------ #

    @gambling_group.command(name="balance", description="Check your coin balance.")
    async def gambling_balance(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Server only.", ephemeral=True)

        bal = await self._get_balance(interaction.guild.id, interaction.user.id)
        embed = discord.Embed(
            title="🪙 Your Balance",
            description=f"{interaction.user.mention} has **{bal:,}** coins.",
            color=EMBED_COLOR,
        )
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @gambling_group.command(name="daily", description="Claim your daily coin reward.")
    async def gambling_daily(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Server only.", ephemeral=True)

        gid = interaction.guild.id
        uid = interaction.user.id

        last = await self._get_last_daily(gid, uid)
        now  = datetime.now(timezone.utc)

        if last and (now - last) < timedelta(hours=24):
            next_claim = last + timedelta(hours=24)
            ts = int(next_claim.timestamp())
            return await interaction.response.send_message(
                f"⏳ You already claimed today! Next daily: <t:{ts}:R>",
                ephemeral=True,
            )

        new_bal = await self._add_balance(gid, uid, DAILY_AMOUNT)
        await self._set_last_daily(gid, uid)

        embed = discord.Embed(
            title="🎁 Daily Reward Claimed!",
            description=(
                f"You received **{DAILY_AMOUNT:,}** coins!\n"
                f"New balance: 🪙 **{new_bal:,}**"
            ),
            color=0x23A55A,
        )
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.send_message(embed=embed)

    @gambling_group.command(name="slots", description="Spin the slot machine and try your luck!")
    @app_commands.describe(bet="How many coins to bet")
    async def gambling_slots(self, interaction: discord.Interaction, bet: int):
        if not interaction.guild:
            return await interaction.response.send_message("Server only.", ephemeral=True)

        gid = interaction.guild.id
        uid = interaction.user.id

        if bet < MIN_BET or bet > MAX_BET:
            return await interaction.response.send_message(
                f"❌ Bet must be between **{MIN_BET:,}** and **{MAX_BET:,}** coins.",
                ephemeral=True,
            )

        bal = await self._get_balance(gid, uid)
        if bal < bet:
            return await interaction.response.send_message(
                f"❌ You only have **{bal:,}** coins.", ephemeral=True
            )

        reels = random.choices(SLOT_SYMBOLS, weights=SLOT_WEIGHTS, k=3)
        display = "  ".join(reels)

        if reels[0] == reels[1] == reels[2]:
            # Three of a kind
            multiplier = SLOT_PAYOUTS.get(reels[0], 3)
            winnings   = bet * multiplier
            payout     = winnings - bet   # net gain
            result     = f"🎰 **JACKPOT — three {reels[0]}!**\nYou won **{winnings:,}** coins! (+{payout:,})"
            color      = 0xFFD700
        elif reels[0] == reels[1] or reels[1] == reels[2] or reels[0] == reels[2]:
            # Two of a kind — return the bet (break-even)
            payout = 0
            result = f"🎰 Two of a kind! Your bet of **{bet:,}** is returned."
            color  = EMBED_COLOR
        else:
            # No match
            payout = -bet
            result = f"🎰 No match. You lost **{bet:,}** coins."
            color  = 0xED4245

        new_bal = await self._add_balance(gid, uid, payout)

        embed = discord.Embed(title="🎰 Slot Machine", color=color)
        embed.add_field(name="Reels", value=f"[ {display} ]", inline=False)
        embed.add_field(name="Result", value=result, inline=False)
        embed.add_field(name="Balance", value=f"🪙 {new_bal:,}", inline=True)
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.send_message(embed=embed)

    @gambling_group.command(name="coinflip", description="Flip a coin — double your bet or lose it!")
    @app_commands.describe(
        bet="How many coins to bet",
        choice="Heads or Tails",
    )
    @app_commands.choices(choice=[
        app_commands.Choice(name="Heads", value="heads"),
        app_commands.Choice(name="Tails", value="tails"),
    ])
    async def gambling_coinflip(self, interaction: discord.Interaction, bet: int, choice: str):
        if not interaction.guild:
            return await interaction.response.send_message("Server only.", ephemeral=True)

        gid = interaction.guild.id
        uid = interaction.user.id

        if bet < MIN_BET or bet > MAX_BET:
            return await interaction.response.send_message(
                f"❌ Bet must be between **{MIN_BET:,}** and **{MAX_BET:,}** coins.",
                ephemeral=True,
            )

        bal = await self._get_balance(gid, uid)
        if bal < bet:
            return await interaction.response.send_message(
                f"❌ You only have **{bal:,}** coins.", ephemeral=True
            )

        flip   = random.choice(["heads", "tails"])
        won    = flip == choice
        payout = bet if won else -bet
        emoji  = "🪙" if flip == "heads" else "🪙"
        coin   = "🟡 **Heads!**" if flip == "heads" else "⚫ **Tails!**"

        new_bal = await self._add_balance(gid, uid, payout)

        if won:
            result = f"✅ You called **{choice}** and won! +**{bet:,}** coins."
            color  = 0x23A55A
        else:
            result = f"❌ You called **{choice}** but it was {flip}. -**{bet:,}** coins."
            color  = 0xED4245

        embed = discord.Embed(title="🪙 Coin Flip", color=color)
        embed.add_field(name="Result", value=coin, inline=True)
        embed.add_field(name="Your pick", value=f"**{choice.capitalize()}**", inline=True)
        embed.add_field(name="Outcome", value=result, inline=False)
        embed.add_field(name="Balance", value=f"🪙 {new_bal:,}", inline=True)
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.send_message(embed=embed)

    @gambling_group.command(name="blackjack", description="Play a hand of blackjack against the dealer.")
    @app_commands.describe(bet="How many coins to bet")
    async def gambling_blackjack(self, interaction: discord.Interaction, bet: int):
        if not interaction.guild:
            return await interaction.response.send_message("Server only.", ephemeral=True)

        gid = interaction.guild.id
        uid = interaction.user.id

        if bet < MIN_BET or bet > MAX_BET:
            return await interaction.response.send_message(
                f"❌ Bet must be between **{MIN_BET:,}** and **{MAX_BET:,}** coins.",
                ephemeral=True,
            )

        bal = await self._get_balance(gid, uid)
        if bal < bet:
            return await interaction.response.send_message(
                f"❌ You only have **{bal:,}** coins.", ephemeral=True
            )

        # Deduct bet upfront; payout or refund happens on game end
        await self._add_balance(gid, uid, -bet)

        deck        = _new_deck()
        player_hand = [deck.pop(), deck.pop()]
        dealer_hand = [deck.pop(), deck.pop()]

        view = BlackjackView(self, gid, uid, bet, player_hand, dealer_hand, deck)
        embed = view._build_embed()

        # Check for natural blackjack
        if _hand_value(player_hand) == 21:
            winnings    = int(bet * 1.5)
            await self._add_balance(gid, uid, bet + winnings)
            new_bal = await self._get_balance(gid, uid)
            for item in view.children:
                item.disabled = True  # type: ignore[attr-defined]
            embed = view._build_embed(
                f"🃏 **Blackjack!** You win **{winnings:,}** bonus coins!\n**Balance:** 🪙 {new_bal:,}",
                show_dealer=True,
            )
            return await interaction.response.send_message(embed=embed, view=view)

        await interaction.response.send_message(embed=embed, view=view)

    @gambling_group.command(name="leaderboard", description="Show the top coin holders in this server.")
    async def gambling_leaderboard(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Server only.", ephemeral=True)

        try:
            rows = await self.bot.db.fetchall(
                "SELECT user_id, balance FROM gambling_balances WHERE guild_id = ? ORDER BY balance DESC LIMIT 10;",
                (str(interaction.guild.id),),
            )
        except Exception:
            rows = []

        if not rows:
            return await interaction.response.send_message(
                "No balances recorded yet. Use `/minigames gambling daily` to get started!",
                ephemeral=True,
            )

        medals = ["🥇", "🥈", "🥉"]
        lines  = []
        for i, row in enumerate(rows):
            prefix = medals[i] if i < 3 else f"**{i + 1}.**"
            lines.append(f"{prefix} <@{row['user_id']}> — 🪙 {int(row['balance']):,}")

        embed = discord.Embed(
            title="🏆 Gambling Leaderboard",
            description="\n".join(lines),
            color=EMBED_COLOR,
        )
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.send_message(embed=embed)

    # ------------------------------------------------------------------ #
    # Message listener — counting logic
    # ------------------------------------------------------------------ #

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return

        gid  = message.guild.id

        number_game_key = (gid, message.channel.id)
        number_game = self._number_guess.get(number_game_key)
        if number_game and await self._handle_number_guess_message(
            message, number_game_key, number_game
        ):
            return

        game = self._counting.get(gid)

        if not game:
            return

        if message.channel.id != game.channel_id:
            return

        if game.expired:
            self._counting.pop(gid, None)
            embed = discord.Embed(
                title="⏰ Counting Game Over!",
                description=(
                    f"The 24-hour counting game has ended.\n"
                    f"You reached **{game.current - 1}** before time ran out. Well played! 🎉"
                ),
                color=EMBED_COLOR,
            )
            embed.set_footer(text=FOOTER_TEXT)
            try:
                await message.channel.send(embed=embed)
            except Exception:
                pass
            return

        content = message.content.strip()

        if content == str(game.current):
            if message.author.id == game.last_user_id:
                await message.add_reaction("❌")
                await self._reset_count(message, game, reason="You can't count twice in a row!")
                return
            game.last_user_id = message.author.id
            game.current     += 1
            await message.add_reaction("✅")
        elif content.lstrip("-").isdigit():
            await message.add_reaction("❌")
            await self._reset_count(message, game, reason=f"`{content}` is wrong — expected `{game.current}`.")

    async def _handle_number_guess_message(
        self,
        message: discord.Message,
        game_key: Tuple[int, int],
        game: NumberGuessGame,
    ) -> bool:
        """Handle one player's number guess and return whether it was a guess."""
        if game.expired:
            self._number_guess.pop(game_key, None)
            return True

        content = message.content.strip()
        if not content.lstrip("-").isdigit():
            return False

        guess = int(content)
        if guess < 1 or guess > NUMBER_GUESS_MAX:
            await message.add_reaction("❌")
            return True

        game.attempts += 1

        if guess == game.target:
            await message.add_reaction("✅")
            self._number_guess.pop(game_key, None)
            prize_line = f"\n**Prize:** {game.prize}" if game.prize else ""
            embed = discord.Embed(
                title="🎉 Number Game Winner!",
                description=(
                    f"{message.author.mention} found the number **{game.target:,}** "
                    f"in **{game.attempts}** "
                    f"{'guess' if game.attempts == 1 else 'guesses'}!"
                    f"{prize_line}"
                ),
                color=0x23A55A,
            )
            embed.set_footer(text=FOOTER_TEXT)
            await message.channel.send(embed=embed)
            return True

        await message.add_reaction("❌")
        return True

    async def _reset_count(
        self,
        message: discord.Message,
        game:    CountingGame,
        reason:  str = "Wrong number!",
    ):
        wrong_number     = game.current
        game.current     = 1
        game.last_user_id = None

        embed = discord.Embed(
            title="💥 Wrong Number — Count Reset!",
            description=(
                f"{message.author.mention} messed up the count! {reason}\n\n"
                f"**Expected:** `{wrong_number}`\n"
                f"**Count restarted from `1`** — type `1` to begin again!"
            ),
            color=discord.Color.red(),
        )
        embed.set_footer(text=FOOTER_TEXT)
        await message.channel.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(MiniGames(bot))