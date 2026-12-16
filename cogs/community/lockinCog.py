from __future__ import annotations
import asyncio
import discord
from discord import app_commands
from discord.ext import commands, tasks
import re
import shelve
import time
from typing import Any, Awaitable, Callable

from ..logging.logConfig import LogChannels, LogColors, MAIN_GUILD_ID, MOD_ROLE_ID, get_log_channel, is_restricted_guild, suppress_role_log, user_line

LOCKIN_ROLE_ID = 1410344839718895716
LOCKIN_ANNOUNCE_CHANNEL_ID = 1410345159186714796
SHELVE_FILE = "terrierbot.shelve"
SHELVE_KEY = "lockins"

# The Nitro-booster role is Discord-managed — a bot can't add/remove it via
# the API at all (the request fails outright), and since current_roles is
# stripped in one batched remove_roles() call, including it there fails the
# *entire* call and the lock-in never happens for boosters. Exclude it from
# what gets stashed/stripped so it's simply left alone, same as @everyone.
BOOST_ROLE_ID = 1415488019435098152

MIN_SECONDS = 5 * 60          # 5 minutes
MAX_SECONDS = 7 * 24 * 60 * 60  # 7 days

# matches combos like "1d2h30m", "90m", "2h", "1d"
DURATION_PATTERN = re.compile(
    r"^(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?$", re.IGNORECASE
)


def parse_duration(duration_str: str) -> int | None:
    """Parse a duration string into seconds. Returns None if invalid or empty."""
    duration_str = duration_str.strip().lower().replace(" ", "")
    if not duration_str:
        return None

    match = DURATION_PATTERN.match(duration_str)
    if not match or not any(match.groups()):
        return None

    days, hours, minutes = (int(g) if g else 0 for g in match.groups())
    total_seconds = days * 86400 + hours * 3600 + minutes * 60

    if total_seconds <= 0:
        return None

    return total_seconds


def format_duration(seconds: int) -> str:
    """Turn a seconds count into a human-readable string like '1d 2h 5m'."""
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)

    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes or not parts:
        parts.append(f"{minutes}m")
    return " ".join(parts)


class LockinCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.lockins: dict[str, dict[str, Any]] = self._load_lockins()
        # Per-user locks so two concurrent /lockin invocations for the same
        # user can't both pass the "already locked in" check before either
        # has written to self.lockins — see _lockin_lock().
        self._lockin_locks: dict[str, asyncio.Lock] = {}
        self.check_lockins.start()

    def cog_unload(self):
        self.check_lockins.cancel()

    def _lockin_lock(self, user_id: str) -> asyncio.Lock:
        return self._lockin_locks.setdefault(user_id, asyncio.Lock())

    # ---------- storage helpers ----------

    def _load_lockins(self) -> dict[str, dict[str, Any]]:
        with shelve.open(SHELVE_FILE) as sh:
            return sh.get(SHELVE_KEY, {})

    def _save_lockins(self):
        with shelve.open(SHELVE_FILE) as sh:
            sh[SHELVE_KEY] = self.lockins

    # ---------- announcement ----------

    async def _get_announce_channel(self) -> discord.TextChannel | None:
        channel = self.bot.get_channel(LOCKIN_ANNOUNCE_CHANNEL_ID)
        if isinstance(channel, discord.TextChannel):
            return channel

        try:
            fetched_channel = await self.bot.fetch_channel(LOCKIN_ANNOUNCE_CHANNEL_ID)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            return None

        return fetched_channel if isinstance(fetched_channel, discord.TextChannel) else None

    async def _announce_lockin(self, member: discord.Member, *, end_ts: int) -> None:
        channel = await self._get_announce_channel()
        if channel is None:
            return
        try:
            await channel.send(
                f"{member.mention} is locked in until <t:{end_ts}:F> (<t:{end_ts}:R>).",
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except discord.HTTPException:
            pass

    # ---------- member-log ----------

    async def _log_lockin_start(
        self, member: discord.Member, *, seconds: int, end_ts: int, removed_roles: list[discord.Role]
    ) -> None:
        if member.guild.id != MAIN_GUILD_ID:
            return

        channel = get_log_channel(self.bot, LogChannels.MEMBER)
        if channel is None:
            return

        lines = [
            user_line(member),
            f"**Duration:** {format_duration(seconds)}",
            f"**Roles removed:** {', '.join(r.mention for r in removed_roles) if removed_roles else '*None*'}",
            f"**Roles restored:** <t:{end_ts}:F> (<t:{end_ts}:R>)",
        ]

        embed = discord.Embed(
            title="🔒 Lock-in started",
            description="\n".join(lines),
            color=LogColors.MEMBER,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)

        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    async def _log_lockin_end(self, member: discord.Member, *, restored_roles: list[discord.Role]) -> None:
        if member.guild.id != MAIN_GUILD_ID:
            return

        channel = get_log_channel(self.bot, LogChannels.MEMBER)
        if channel is None:
            return

        embed = discord.Embed(
            title="🔓 Lock-in ended",
            description=(
                f"{user_line(member)}\n"
                f"**Roles restored:** {', '.join(r.mention for r in restored_roles) if restored_roles else '*None*'}"
            ),
            color=LogColors.MEMBER,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)

        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    # ---------- role swaps ----------
    # Member.add_roles()/remove_roles() default to atomic=True, which sends
    # one HTTP request PER ROLE, back to back — for a member with a dozen
    # roles that's a dozen sequential calls on a rate-limited route, which
    # is what made /lockin hang for several seconds. Member.edit(roles=...)
    # replaces the whole role set in a single PATCH (and fires a single
    # on_member_update, so one suppress_role_log() covers it).

    @staticmethod
    def _is_untouchable(role: discord.Role) -> bool:
        """Roles a bot can't add/remove (or that can't be assigned at all):
        @everyone, the Discord-managed booster role, and any other managed
        (integration/bot) role. These are left in place through a lock-in."""
        return role.is_default() or role.managed or role.id == BOOST_ROLE_ID

    async def _restore_roles(
        self, member: discord.Member, *, lockin_role_id: int, roles_to_restore: list[discord.Role]
    ) -> None:
        kept = [r for r in member.roles if not r.is_default() and r.id != lockin_role_id]
        new_roles = list({r.id: r for r in kept + roles_to_restore}.values())

        suppress_role_log(member.id)
        try:
            await member.edit(roles=new_roles, reason="Lock-in period ended — restoring roles")
            return
        except discord.HTTPException:
            pass

        # The single PATCH is all-or-nothing, so one saved role the bot can no
        # longer assign (e.g. moved above the bot's top role since) would
        # block the whole restore. Fall back to one call per role so every
        # role that CAN come back does.
        lockin_role = member.guild.get_role(lockin_role_id)
        if lockin_role is not None and lockin_role in member.roles:
            suppress_role_log(member.id)
            try:
                await member.remove_roles(lockin_role, reason="Lock-in period ended")
            except discord.HTTPException:
                pass
        for role in roles_to_restore:
            if role in member.roles:
                continue
            suppress_role_log(member.id)
            try:
                await member.add_roles(role, reason="Lock-in period ended — restoring roles")
            except discord.HTTPException:
                pass

    # ---------- background task ----------

    @tasks.loop(seconds=60)
    async def check_lockins(self):
        now = time.time()
        expired_ids = [
            user_id for user_id, entry in self.lockins.items()
            if entry["end_timestamp"] <= now and not is_restricted_guild(entry.get("guild_id"))
        ]

        for user_id in expired_ids:
            entry = self.lockins.pop(user_id)
            guild = self.bot.get_guild(entry["guild_id"])
            if guild is None:
                continue

            member = guild.get_member(int(user_id))
            if member is None:
                try:
                    member = await guild.fetch_member(int(user_id))
                except discord.NotFound:
                    continue

            # Restore whatever roles were stashed when the lock-in started.
            # A saved role ID that no longer resolves (deleted since then) is
            # skipped rather than erroring.
            saved_role_ids = entry.get("saved_role_ids", [])
            roles_to_restore = [
                r for rid in saved_role_ids if (r := guild.get_role(rid)) is not None
            ]
            await self._restore_roles(member, lockin_role_id=entry["role_id"], roles_to_restore=roles_to_restore)

            await self._log_lockin_end(member, restored_roles=roles_to_restore)

            try:
                await member.send("WOO HOO! Your lock-in is over-- welcome back! 🔓")
            except discord.HTTPException:
                pass  # DMs closed, no big deal

        if expired_ids:
            self._save_lockins()

    @check_lockins.before_loop
    async def before_check_lockins(self):
        await self.bot.wait_until_ready()

    # ---------- commands ----------
    # =lockin and /lockin share _run_lockin(); each just supplies how to
    # acknowledge (once all checks pass, before the role swap) and how to
    # reply. Slash replies are ephemeral; prefix replies are public, which is
    # fine — the invocation itself was public.

    async def _run_lockin(
        self,
        member: discord.Member,
        guild: discord.Guild,
        duration: str,
        *,
        ack: Callable[[], Awaitable[None]],
        respond: Callable[[str], Awaitable[None]],
    ) -> None:
        # Mods get a longer-duration, mod-only lock-in with its own early-stop
        # command — point them there instead of the self-service version.
        if any(r.id == MOD_ROLE_ID for r in member.roles):
            await respond("mods should use `/modlockin` instead.")
            return

        user_id = str(member.id)

        # Held from the "already locked in" check through the write to
        # self.lockins below, so two concurrent lock-in invocations for the
        # same user can't both pass the check before either has written —
        # without this, the second call's shorter saved_role_ids would
        # overwrite the first's, losing roles on restore.
        async with self._lockin_lock(user_id):
            if user_id in self.lockins:
                end_ts = int(self.lockins[user_id]["end_timestamp"])
                await respond(
                    f"you're already locked in — ends <t:{end_ts}:R> (<t:{end_ts}:F>). "
                    f"can't stack or extend it, gotta ride it out."
                )
                return

            seconds = parse_duration(duration)
            if seconds is None:
                await respond("couldn't understand that duration. try something like `30m`, `2h`, `1d`, or `1d2h30m`.")
                return
            if seconds < MIN_SECONDS:
                await respond("minimum lock-in is 5 minutes.")
                return
            if seconds > MAX_SECONDS:
                await respond("maximum lock-in is 7 days.")
                return

            role = guild.get_role(LOCKIN_ROLE_ID)
            if role is None:
                await respond("lock-in role not found on this server — ping a mod.")
                return

            # All checks passed — acknowledge right away so the user knows it
            # registered before the (network-bound) role swap.
            await ack()

            end_ts = int(time.time() + seconds)

            # Stash the member's current roles so they can be restored when
            # the lock-in ends, then swap them all for the lock-in role in a
            # single request — otherwise other roles' channel access would
            # defeat the point of locking out server access. Roles the bot
            # can't touch (@everyone, booster, other managed roles) stay put.
            current_roles = [r for r in member.roles if not self._is_untouchable(r)]
            saved_role_ids = [r.id for r in current_roles]
            kept_roles = [r for r in member.roles if not r.is_default() and self._is_untouchable(r)]

            suppress_role_log(member.id)
            try:
                await member.edit(
                    roles=kept_roles + [role],
                    reason="Lock-in requested — roles stashed until lock-in ends",
                )
            except discord.HTTPException:
                await respond("couldn't assign the role — ping a mod.")
                return

            self.lockins[user_id] = {
                "guild_id": guild.id,
                "role_id": LOCKIN_ROLE_ID,
                "end_timestamp": end_ts,
                "saved_role_ids": saved_role_ids,
            }
            self._save_lockins()

        # Confirm first; the log embed and announcement are bookkeeping the
        # user doesn't need to wait on.
        await respond(
            f"locked in for {format_duration(seconds)}. ends <t:{end_ts}:F> (<t:{end_ts}:R>). "
            f"no take-backs, good luck 🔒"
        )

        await asyncio.gather(
            self._log_lockin_start(member, seconds=seconds, end_ts=end_ts, removed_roles=current_roles),
            self._announce_lockin(member, end_ts=end_ts),
        )

    @commands.command(name="lockin")
    @commands.guild_only()
    async def lockin_prefix(self, ctx: commands.Context, *, duration: str = ""):
        """Lock yourself out of server access for a set time to focus. Cannot be undone early."""
        async def ack() -> None:
            # Instant visual feedback while the role swap runs.
            try:
                await ctx.message.add_reaction("🔒")
            except discord.HTTPException:
                pass

        async def respond(text: str) -> None:
            try:
                await ctx.reply(text, mention_author=False)
            except discord.HTTPException:
                pass

        if not duration.strip():
            await respond("usage: `=lockin <duration>` — e.g. `=lockin 30m`, `=lockin 2h`, `=lockin 1d2h30m`.")
            return

        await self._run_lockin(ctx.author, ctx.guild, duration, ack=ack, respond=respond)

    @app_commands.command(
        name="lockin",
        description="Lock yourself out of server access for a set time to focus. Cannot be undone early."
    )
    @app_commands.describe(duration="e.g. 30m, 2h, 1d, 1d2h30m")
    @app_commands.guild_only()
    async def lockin(self, interaction: discord.Interaction, duration: str):
        member = interaction.user
        guild = interaction.guild
        if not isinstance(member, discord.Member) or guild is None:
            await interaction.response.send_message("this only works in the server.", ephemeral=True)
            return

        async def ack() -> None:
            # Visible text instead of a silent defer's "thinking…"; edited
            # into the final confirmation (or error) by respond() below.
            await interaction.response.send_message("locking you in… 🔒", ephemeral=True)

        async def respond(text: str) -> None:
            try:
                if interaction.response.is_done():
                    await interaction.edit_original_response(content=text)
                else:
                    await interaction.response.send_message(text, ephemeral=True)
            except discord.HTTPException:
                pass

        await self._run_lockin(member, guild, duration, ack=ack, respond=respond)

    @commands.hybrid_command(
        name="lockinleft",
        description="Check how much time is left on your current lock-in."
    )
    async def lockinleft(self, ctx: commands.Context):
        user_id = str(ctx.author.id)
        entry = self.lockins.get(user_id)

        if entry is None:
            await ctx.reply("you're not locked in right now.", ephemeral=True)
            return

        end_ts = int(entry["end_timestamp"])
        remaining = end_ts - time.time()

        await ctx.reply(
            f"{format_duration(remaining)} left — ends <t:{end_ts}:R> (<t:{end_ts}:F>).",
            ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(LockinCog(bot))