from __future__ import annotations
import datetime
import logging

import discord
from discord.ext import commands

from bot import TerrierBot

log = logging.getLogger(__name__)

CLASS_ROLE_ID = 1476639601006481459      # Class of 2031
REQUIRED_ROLE_ID = 1582038235490558113   # must also have this role to be congratulated
WELCOME_CHANNEL_ID = 1565348800690786364
# Only congratulate people who joined at or after 4:00 PM EST on admissions day (Dec 14, 2026)
JOIN_CUTOFF = datetime.datetime(2026, 12, 14, 16, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-5)))


async def setup(bot: TerrierBot):
    await bot.add_cog(AdmitCog(bot))


class AdmitCog(commands.Cog, name="Admit", description="Congratulates newly admitted Class of 2031 members."):
    def __init__(self, bot: TerrierBot):
        self.bot: TerrierBot = bot
        self.congratulated: set[int] = set()
        print("Admit Cog Ready")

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
