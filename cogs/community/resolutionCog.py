"""New Year's resolutions: a button opens a private form, and the answers are
kept in ~/terrierbot_data/resolutions.db until the December follow-up."""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands

from bot import Context, TerrierBot
from ..logging.logConfig import MOD_ROLE_ID

EASTERN = ZoneInfo("America/New_York")

RESOLUTION_YEAR = 2027
# The form stops opening and saving at 11:59 PM ET on January 15.
CLOSES_AT = datetime(2027, 1, 15, 23, 59, tzinfo=EASTERN)

DB_DIR = os.path.expanduser("~/terrierbot_data")
DB_PATH = os.path.join(DB_DIR, "resolutions.db")

MAX_CHARS = 1000

EMBED_TITLE = "Set your 2027 New Year's Resolution!"
EMBED_TEXT = (
    "Privately share your goals and hopes for 2027 before January 15th, and Terrier Bot "
    "will follow up with you in December of 2027!\n\n"
    "Moderators and server members will NOT be able to see it, as it will be stored "
    "privately on the bot's server."
)
CLOSED_MESSAGE = "Resolutions for 2027 are locked in now! See you in December 👀"


async def setup(bot: TerrierBot):
    _init_db()
    # Persistent view so the button keeps working after restarts.
    bot.add_view(ResolutionView())
    await bot.add_cog(ResolutionCog(bot))


def _is_open() -> bool:
    return datetime.now(EASTERN) < CLOSES_AT


# ── Storage ───────────────────────────────────────────────────────────────────
# Never log or post what people write: the embed promises mods can't see it.


def _init_db() -> None:
    os.makedirs(DB_DIR, exist_ok=True)
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS resolutions (
                user_id INTEGER NOT NULL,
                year INTEGER NOT NULL,
                resolution TEXT NOT NULL,
                future_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, year)
            )"""
        )
    os.chmod(DB_PATH, 0o600)  # only the bot's own account can read the file


def _load(user_id: int) -> tuple[str, str] | None:
    """(resolution, message to future self), or None if they haven't set one."""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        return conn.execute(
            "SELECT resolution, future_message FROM resolutions WHERE user_id = ? AND year = ?",
            (user_id, RESOLUTION_YEAR),
        ).fetchone()


def _save(user_id: int, resolution: str, future_message: str) -> None:
    now = datetime.now(EASTERN).isoformat(timespec="seconds")
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.execute(
            """INSERT INTO resolutions (user_id, year, resolution, future_message, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (user_id, year) DO UPDATE SET
                   resolution = excluded.resolution,
                   future_message = excluded.future_message,
                   updated_at = excluded.updated_at""",
            (user_id, RESOLUTION_YEAR, resolution, future_message, now, now),
        )


def build_followup_embed(resolution: str, future_message: str) -> discord.Embed:
    """The December DM: what someone wrote back in January."""
    embed = discord.Embed(
        title=f"Your {RESOLUTION_YEAR} New Year's resolution is back! 🐾",
        description=f"**In {RESOLUTION_YEAR}...**\n{resolution}",
        color=discord.Color.gold(),
    )
    if future_message:
        embed.add_field(name="Your message to yourself", value=future_message, inline=False)
    return embed


# ── Form UI ───────────────────────────────────────────────────────────────────


class ResolutionModal(discord.ui.Modal, title="Your 2027 New Year's Resolution"):
    def __init__(self, saved: tuple[str, str] | None) -> None:
        super().__init__()
        resolution, future_message = saved or ("", "")
        self.resolution: discord.ui.TextInput = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder="I want to...",
            default=resolution or None,
            max_length=MAX_CHARS,
            required=True,
        )
        self.future_message: discord.ui.TextInput = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default=future_message or None,
            max_length=MAX_CHARS,
            required=False,
        )
        self.add_item(
            discord.ui.Label(
                text="My 2027 New Year's resolution!",
                description="In 2027...",
                component=self.resolution,
            )
        )
        # Labels cap at 45 characters, so the full prompt goes in the description.
        self.add_item(
            discord.ui.Label(
                text="Message to future you (optional)",
                description="Write a motivational message to yourself in December of 2027!",
                component=self.future_message,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        # The form may have been opened before the deadline and sent after it.
        if not _is_open():
            await interaction.response.send_message(CLOSED_MESSAGE, ephemeral=True)
            return
        resolution = self.resolution.value.strip()
        if not resolution:
            await interaction.response.send_message(
                "Your resolution was blank, so I didn't save anything. Give it another go!", ephemeral=True
            )
            return
        _save(interaction.user.id, resolution, self.future_message.value.strip())
        await interaction.response.send_message(
            "Saved! You can click the button again to change it until January 15th at 11:59 PM ET. "
            "After that, I'll see you in December 🐾",
            ephemeral=True,
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logging.error("resolutionCog: modal submit failed", exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "Something went wrong saving that, please try again!", ephemeral=True
            )


class ResolutionView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Add or edit your resolution",
        emoji="✨",
        style=discord.ButtonStyle.primary,
        custom_id="resolutioncog:edit",
    )
    async def edit_button(
        self, interaction: discord.Interaction, button: discord.ui.Button  # type: ignore[type-arg]
    ) -> None:
        if not _is_open():
            await interaction.response.send_message(CLOSED_MESSAGE, ephemeral=True)
            return
        await interaction.response.send_modal(ResolutionModal(_load(interaction.user.id)))


# ── Cog ───────────────────────────────────────────────────────────────────────


class ResolutionCog(
    commands.Cog,
    name="Resolution",
    description="Private New Year's resolutions, saved for a December follow-up.",
):
    def __init__(self, bot: TerrierBot):
        self.bot = bot

    @app_commands.command(
        name="resolutionsetup",
        description="Post the New Year's resolution embed in this channel. Mods only.",
    )
    @app_commands.guild_only()
    async def resolutionsetup(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member) or not any(
            r.id == MOD_ROLE_ID for r in interaction.user.roles
        ):
            await interaction.response.send_message("Oops! You can't run that... mods only!", ephemeral=True)
            return
        if not _is_open():
            await interaction.response.send_message(CLOSED_MESSAGE, ephemeral=True)
            return
        embed = discord.Embed(title=EMBED_TITLE, description=EMBED_TEXT, color=discord.Color.gold())
        await interaction.response.send_message(embed=embed, view=ResolutionView())

    @commands.command(name="resolutiontest")
    @commands.is_owner()
    async def resolutiontest(self, ctx: Context) -> None:
        """DM yourself your own saved resolution, to test the December DM. (Owner only)"""
        saved = _load(ctx.author.id)
        if saved is None:
            await ctx.send("You haven't saved a resolution yet! Click the button on the embed first.")
            return
        try:
            await ctx.author.send(embed=build_followup_embed(*saved))
        except discord.Forbidden:
            await ctx.send("I couldn't DM you. Check that your DMs are open for this server!")
            return
        await ctx.send("Sent! Check your DMs 🐾")
