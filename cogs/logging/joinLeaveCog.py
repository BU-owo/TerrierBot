from __future__ import annotations

import json
import os

import discord
from discord.ext import commands

from bot import TerrierBot
from .logConfig import LogChannels, LogColors, MAIN_GUILD_ID, format_duration, get_log_channel, user_line


# Persisted so a ban long after the join (or after a bot restart) can still
# report how the member arrived. Same off-repo data dir as the case log.
_JOIN_INVITES_PATH = os.path.join(os.path.expanduser("~/terrierbot_data"), "join_invites.json")


def _load_join_invites() -> dict[str, str]:
    try:
        with open(_JOIN_INVITES_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def record_join_invite(user_id: int, text: str) -> None:
    data = _load_join_invites()
    data[str(user_id)] = text
    try:
        os.makedirs(os.path.dirname(_JOIN_INVITES_PATH), exist_ok=True)
        with open(_JOIN_INVITES_PATH, "w") as f:
            json.dump(data, f)
    except OSError:
        pass


def get_join_invite(user_id: int) -> str | None:
    return _load_join_invites().get(str(user_id))


async def setup(bot: TerrierBot):
    await bot.add_cog(JoinLeaveCog(bot))


class JoinLeaveCog(commands.Cog, name="JoinLeave", description="Logs member joins and leaves."):
    def __init__(self, bot: TerrierBot):
        self.bot = bot
        self.invite_uses: dict[str, int] = {}
        self.invite_cache: dict[str, discord.Invite] = {}
        self.vanity_uses: int | None = None

    async def _snapshot(self, guild: discord.Guild) -> None:
        try:
            invites = await guild.invites()
        except (discord.Forbidden, discord.HTTPException):
            invites = []
        self.invite_cache = {i.code: i for i in invites}
        self.invite_uses = {i.code: i.uses or 0 for i in invites}
        try:
            vanity = await guild.vanity_invite()
            self.vanity_uses = vanity.uses if vanity else None
        except (discord.Forbidden, discord.HTTPException):
            self.vanity_uses = None

    async def _find_used_invite(self, guild: discord.Guild) -> str | None:
        """Diff invite uses against the cached snapshot and describe the invite used."""
        old_uses, old_cache, old_vanity = self.invite_uses, self.invite_cache, self.vanity_uses
        await self._snapshot(guild)

        for code, invite in self.invite_cache.items():
            if invite.uses is not None and invite.uses > old_uses.get(code, 0):
                inviter = f"{invite.inviter} (`{invite.inviter.id}`)" if invite.inviter else "unknown"
                return f"`{code}` by {inviter}"
        # Invites that disappeared (e.g. single-use or last use of a max-uses invite)
        gone = [old_cache[c] for c in old_cache if c not in self.invite_cache]
        if len(gone) == 1:
            invite = gone[0]
            inviter = f"{invite.inviter} (`{invite.inviter.id}`)" if invite.inviter else "unknown"
            return f"`{invite.code}` by {inviter}"
        if self.vanity_uses is not None and old_vanity is not None and self.vanity_uses > old_vanity:
            return "Vanity URL"
        return None

    @commands.Cog.listener()
    async def on_ready(self):
        guild = self.bot.get_guild(MAIN_GUILD_ID)
        if guild is not None:
            await self._snapshot(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if invite.guild and invite.guild.id == MAIN_GUILD_ID:
            self.invite_cache[invite.code] = invite
            self.invite_uses[invite.code] = invite.uses or 0

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        # Keep the cached entry so a just-consumed invite can still be attributed on join.
        pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.guild.id != MAIN_GUILD_ID:
            return

        used = await self._find_used_invite(member.guild)
        record_join_invite(member.id, used or "Unknown")

        channel = get_log_channel(self.bot, LogChannels.JOIN_LEAVE)
        if channel is None:
            return

        account_age = discord.utils.utcnow() - member.created_at
        lines = [
            user_line(member),
            f"**Account created:** <t:{int(member.created_at.timestamp())}:F> (<t:{int(member.created_at.timestamp())}:R>)",
            f"**Invite:** {used or 'Unknown'}",
            f"**Member count:** {member.guild.member_count}",
        ]
        if account_age.days < 7:
            lines.append(f"⚠️ **New account:** {account_age.days} day(s) old")

        embed = discord.Embed(
            title="📥 Member joined",
            description="\n".join(lines),
            color=LogColors.JOIN,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)

        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.guild.id != MAIN_GUILD_ID:
            return

        channel = get_log_channel(self.bot, LogChannels.JOIN_LEAVE)
        if channel is None:
            return

        lines = [f"{member} (`{member.id}`)"]

        if member.joined_at is not None:
            time_in_server = discord.utils.utcnow() - member.joined_at
            lines.append(f"**Time in server:** {format_duration(time_in_server)}")

        roles = [r.mention for r in member.roles if r.name != "@everyone"]
        if roles:
            joined_roles = ", ".join(roles)
            lines.append(
                "**Roles:** " + (joined_roles if len(joined_roles) <= 1024 else f"{len(roles)} role(s)")
            )
        lines.append(f"**Member count:** {member.guild.member_count}")

        embed = discord.Embed(
            title="📤 Member left",
            description="\n".join(lines),
            color=LogColors.LEAVE,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)

        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass
