from __future__ import annotations
import asyncio
import datetime
import logging
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands

from bot import TerrierBot

log = logging.getLogger(__name__)

CLASS_ROLE_ID = 1476639601006481459      # Class of 2031
REQUIRED_ROLE_ID = 1582038235490558113   # must also have this role to be congratulated
WELCOME_CHANNEL_ID = 1565348800690786364
# Only congratulate people who joined at or after 4:00 PM EST on admissions day (Dec 14, 2026)
JOIN_CUTOFF = datetime.datetime(2026, 12, 14, 16, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-5)))

# ── Decision-day countdown ─────────────────────────────────────────────────
ET = ZoneInfo("America/New_York")
COUNTDOWN_CHANNEL_ID = WELCOME_CHANNEL_ID
DECISION_TIME = datetime.datetime(2026, 12, 14, 16, 0, tzinfo=ET)
COUNTDOWN_MESSAGES: list[tuple[datetime.time, str]] = [
    (datetime.time(14, 0), "T minus 2 hours to go until doomsday?"),
    (datetime.time(14, 10), "are your palms sweaty? knees weak? mom's spaghetti?"),
    (datetime.time(14, 20), "chu chuwenty! we getting closerrrr"),
    (datetime.time(14, 30), "OMG IM SO EXCITED!!!! ARE YOU EXCITED???"),
    (datetime.time(14, 40), "im a lil nervous rn"),
    (datetime.time(14, 50), "yippee we are getting closer!"),
    (datetime.time(15, 0), "ONE HOUR UNTIL DOOMSDAY!!!!!!!!"),
    (datetime.time(15, 10), "50 minutes left! that's the length of 1 bu monday, wednesday, friday class!"),
    (datetime.time(15, 20), "admit me please!!!!"),
    (datetime.time(15, 30), "t minus 30 minutes theydies and gentlethems!"),
    (datetime.time(15, 40), "im so fucking scared"),
    (datetime.time(15, 50), "omg omg omg omg omg omg omg omg omg crying and pooping my pants right now"),
    (datetime.time(16, 0), "WAHHHHH HAVE THEY DROPPED YET?????"),
]
# A slot that's already passed still posts if we're within this long of it (e.g. after a reload).
COUNTDOWN_GRACE = datetime.timedelta(minutes=9)


def _countdown_embed(when: datetime.datetime, text: str) -> discord.Embed:
    remaining = DECISION_TIME - when
    minutes = max(0, round(remaining.total_seconds() / 60))
    if minutes == 0:
        left = "🚨 **DECISIONS ARE DROPPING NOW** 🚨"
    else:
        h, m = divmod(minutes, 60)
        left = " ".join(part for part in (f"{h}h" if h else "", f"{m}m" if m else "") if part)
        left = f"**{left}** (<t:{int(DECISION_TIME.timestamp())}:R>)"
    embed = discord.Embed(
        title="🐾 Class of 2031 Decision Countdown",
        description=f"## {text}",
        color=0xCC0000,
        timestamp=when,
    )
    embed.add_field(name="⏳ Time left", value=left, inline=False)
    embed.set_footer(text="Decisions drop at 4:00 PM ET")
    return embed


async def setup(bot: TerrierBot):
    await bot.add_cog(AdmitCog(bot))


class AdmitCog(commands.Cog, name="Admit", description="Congratulates newly admitted Class of 2031 members."):
    def __init__(self, bot: TerrierBot):
        self.bot: TerrierBot = bot
        self.congratulated: set[int] = set()
        self._countdown_task: asyncio.Task[None] | None = None
        print("Admit Cog Ready")

    async def cog_load(self) -> None:
        self._countdown_task = asyncio.create_task(self._run_countdown())

    async def cog_unload(self) -> None:
        if self._countdown_task:
            self._countdown_task.cancel()

    async def _run_countdown(self) -> None:
        await self.bot.wait_until_ready()
        slots = [(datetime.datetime.combine(DECISION_TIME.date(), t, tzinfo=ET), text) for t, text in COUNTDOWN_MESSAGES]
        now = datetime.datetime.now(ET)
        # Drop slots that are too far gone; of the ones within grace, keep only the latest.
        past = [sl for sl in slots if sl[0] <= now and now - sl[0] <= COUNTDOWN_GRACE]
        pending = past[-1:] + [sl for sl in slots if sl[0] > now]
        for when, text in pending:
            await discord.utils.sleep_until(when)
            channel = self.bot.get_channel(COUNTDOWN_CHANNEL_ID)
            if not isinstance(channel, discord.abc.Messageable):
                log.warning("Countdown channel %s not found", COUNTDOWN_CHANNEL_ID)
                continue
            try:
                await channel.send(embed=_countdown_embed(when, text))
            except discord.HTTPException:
                log.exception("Failed to send countdown message for %s", when)

    @staticmethod
    def _qualifies(member: discord.Member) -> bool:
        role_ids = {r.id for r in member.roles}
        return not member.pending and CLASS_ROLE_ID in role_ids and REQUIRED_ROLE_ID in role_ids

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        # Fire the moment a member first has BOTH roles and has finished membership
        # screening (is pingable), whichever of those happens last.
        if after.id in self.congratulated or not self._qualifies(after) or self._qualifies(before):
            return

        if after.joined_at is None or after.joined_at < JOIN_CUTOFF:
            return

        channel = self.bot.get_channel(WELCOME_CHANNEL_ID)
        if not isinstance(channel, discord.abc.Messageable):
            log.warning("Admit welcome channel %s not found", WELCOME_CHANNEL_ID)
            return

        self.congratulated.add(after.id)
        try:
            await channel.send(
                f"Congratulations {after.mention}! Welcome to Boston University class of 2031! 🐾 🎉",
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except discord.HTTPException:
            self.congratulated.discard(after.id)
            log.exception("Failed to send admit congrats for %s", after.id)
