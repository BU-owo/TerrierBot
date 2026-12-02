from __future__ import annotations

import json
import logging
import os
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..logging.logConfig import LogChannels, is_restricted_guild
from cogs.logging.logConfig import MOD_ROLE_ID

log = logging.getLogger(__name__)

MODVOTE_RESULTS_CHANNEL_ID = LogChannels.MOD

MAX_OPTIONS = 10  # buttons must stay under Discord's 25-component cap
ABSTAIN_OPTION = "Abstain"  # appended to every vote automatically, not counted toward the outcome
CHECK_INTERVAL_SECONDS = 45
# Once every mod has voted, the remaining time is cut down to this (never
# extended) and a heads-up is posted — a last chance to change a vote before
# check_expired closes it.
FINAL_WARNING_SECONDS = 5 * 60

# modvoteCog.py is two folders below the repo root (cogs/moderation/) — three
# dirname() calls are needed to reach it, matching every other cog's own
# _DATA_DIR (e.g. squadPingCog.py). This used to be two, which quietly
# pointed at a nonexistent cogs/data/ instead of the shared data/ folder.
_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data")
_VOTES_FILE = os.path.join(_DATA_DIR, "modvotes.json")


def _has_mod_role(user: discord.abc.User | discord.Member) -> bool:
    if not isinstance(user, discord.Member):
        return False
    return any(r.id == MOD_ROLE_ID for r in user.roles)


def _mod_role_members(guild: discord.Guild) -> list[discord.Member]:
    role = guild.get_role(MOD_ROLE_ID)
    if role is None:
        return []
    return [m for m in role.members if not m.bot]


# ── Group ─────────────────────────────────────────────────────────────────────

class ModVoteGroup(app_commands.Group):
    """All /modvote subcommands are mod-role-only; enforced once here."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not _has_mod_role(interaction.user):
            await interaction.response.send_message(
                "Oops! You can't run that... mods only!", ephemeral=True
            )
            return False
        return True


# ── Voting view ───────────────────────────────────────────────────────────────

class ModVoteOptionButton(discord.ui.Button):
    def __init__(self, cog: "ModVoteCog", vote_id: str, option_index: int, label: str):
        super().__init__(
            label=label[:80],
            style=discord.ButtonStyle.primary,
            custom_id=f"modvote:{vote_id}:opt:{option_index}",
        )
        self.cog = cog
        self.vote_id = vote_id
        self.option_index = option_index

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.cog.handle_vote_click(interaction, self.vote_id, self.option_index)


class ModVoteView(discord.ui.View):
    def __init__(self, cog: "ModVoteCog", vote_id: str, options: list[str]):
        super().__init__(timeout=None)
        for i, opt in enumerate(options):
            self.add_item(ModVoteOptionButton(cog, vote_id, i, opt))


# ── Cog ───────────────────────────────────────────────────────────────────────

class ModVoteCog(commands.Cog, name="ModVote", description="Anonymous mod votes on a proposal."):

    modvote = ModVoteGroup(name="modvote", description="Start and manage anonymous mod votes.")

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data: dict = {"votes": {}, "sticky_by_channel": {}, "next_vote_num": 0}
        self._load()

        # Re-register persistent views for votes that were still open at last shutdown.
        for vote_id, vote in self.data["votes"].items():
            if vote.get("closed") or not vote.get("message_id"):
                continue
            view = ModVoteView(self, vote_id, vote["options"])
            self.bot.add_view(view, message_id=vote["message_id"])

        self.check_expired.start()

    def cog_unload(self) -> None:
        self.check_expired.cancel()

    # ── Persistence ────────────────────────────────────────────────────────────

    def _load(self) -> None:
        if not os.path.exists(_VOTES_FILE):
            os.makedirs(_DATA_DIR, exist_ok=True)
            self._save()
            return
        with open(_VOTES_FILE, "r", encoding="utf-8") as f:
            self.data = json.load(f)
        self.data.setdefault("votes", {})
        self.data.setdefault("sticky_by_channel", {})
        self.data.setdefault("next_vote_num", 0)

    def _save(self) -> None:
        os.makedirs(_DATA_DIR, exist_ok=True)
        with open(_VOTES_FILE, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _compute_counts(self, vote: dict) -> list[int]:
        counts = [0] * len(vote["options"])
        for option_index in vote["votes"].values():
            if 0 <= option_index < len(counts):
                counts[option_index] += 1
        return counts

    def _build_open_vote_embed(self, vote: dict) -> discord.Embed:
        # While a vote is open, only the total count is ever shown — never a
        # per-option breakdown. The breakdown is revealed once, in the
        # results embed posted to the results channel when the vote closes.
        option_lines = "\n".join(f"• {opt}" for opt in vote["options"])
        total = len(vote["votes"])

        embed = discord.Embed(
            title="🗳️ Mod Vote",
            description=f"Proposal: {vote['proposal']}",
            color=discord.Color.orange(),
        )
        embed.add_field(name="Options", value=option_lines or "—", inline=False)
        # Who has voted is shown, never what they voted — the ballot stays anonymous.
        votes_cast = f"{total} votes cast so far"
        guild = self.bot.get_guild(vote["guild_id"])
        mods = sorted(_mod_role_members(guild), key=lambda m: m.display_name.lower()) if guild else []
        if mods:
            mod_lines = [f"{'🗳️' if str(m.id) in vote['votes'] else '➖'} {m.mention}" for m in mods]
            votes_cast += "\n" + "\n".join(mod_lines)
            if len(votes_cast) > 1024:  # Discord embed field value cap
                votes_cast = votes_cast[:1020].rsplit("\n", 1)[0] + "\n…"
        embed.add_field(name="Votes cast", value=votes_cast, inline=False)
        embed.add_field(name="Closes", value=f"<t:{vote['close_ts']}:R>", inline=False)
        embed.set_footer(text=f"Vote ID: {vote['vote_id']}")
        return embed

    def _build_closed_sticky_embed(self, vote: dict) -> discord.Embed:
        # No counts here either — just a pointer to the results embed.
        embed = discord.Embed(
            title="🗳️ Mod Vote (Closed)",
            description=f"Proposal: {vote['proposal']}",
            color=discord.Color.dark_grey(),
        )
        embed.add_field(
            name="Status",
            value="Voting closed — see the results posted below.",
            inline=False,
        )
        embed.set_footer(text=f"Vote ID: {vote['vote_id']}")
        return embed

    # ── Vote lifecycle ────────────────────────────────────────────────────────

    async def _get_vote_channel(self, vote: dict):
        """Resolve the channel a vote was started in, including archived
        threads/forum posts, which aren't in the cache."""
        channel = self.bot.get_channel(vote["channel_id"])
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(vote["channel_id"])
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        return channel

    async def _close_vote(self, vote_id: str) -> None:
        vote = self.data["votes"].get(vote_id)
        if vote is None or vote["closed"]:
            return

        vote["closed"] = True
        vote["closed_ts"] = int(time.time())
        self._save()

        channel = await self._get_vote_channel(vote)
        if channel is not None and vote.get("message_id"):
            try:
                msg = await channel.fetch_message(vote["message_id"])
            except (discord.NotFound, discord.HTTPException):
                msg = None
            if msg is not None:
                try:
                    await msg.edit(embed=self._build_closed_sticky_embed(vote), view=None)
                except discord.HTTPException:
                    pass

        ch_key = str(vote["channel_id"])
        if self.data["sticky_by_channel"].get(ch_key) == vote_id:
            del self.data["sticky_by_channel"][ch_key]

        self._save()
        await self._post_results(vote)

    def _build_results_embed(self, vote: dict) -> discord.Embed:
        options = vote["options"]
        counts = self._compute_counts(vote)
        total = sum(counts)

        option_lines = "\n".join(
            f"**{opt}** — {counts[i]} vote(s)" for i, opt in enumerate(options)
        )

        # Abstain is tallied and shown above like any other option, but never
        # decides the outcome — a vote "won" by Abstain isn't an actionable
        # moderation decision.
        decisive_counts = [c for i, c in enumerate(counts) if options[i].lower() != ABSTAIN_OPTION.lower()]
        max_count = max(decisive_counts) if decisive_counts else 0
        leaders = [
            options[i] for i, c in enumerate(counts)
            if c == max_count and options[i].lower() != ABSTAIN_OPTION.lower()
        ]
        if max_count == 0:
            outcome = "Everyone abstained — no decisive votes." if total > 0 else "No votes were cast for any option."
        elif len(leaders) > 1:
            outcome = "Tied — no clear outcome, mod judgment required."
        else:
            outcome = f"**{leaders[0]}**"

        embed = discord.Embed(
            title="🗳️ Mod Vote Results",
            description=f"Proposal: {vote['proposal']}",
            color=discord.Color.green() if max_count > 0 and len(leaders) == 1 else discord.Color.dark_grey(),
        )
        embed.add_field(name="Options", value=option_lines or "—", inline=False)
        embed.add_field(name="Total votes", value=str(total), inline=True)
        embed.add_field(name="Outcome", value=outcome, inline=False)
        embed.set_footer(text=f"Vote ID: {vote['vote_id']}")
        return embed

    async def _post_results(self, vote: dict) -> None:
        embed = self._build_results_embed(vote)

        # Mod-logs is for record-keeping, not where mods actually read results —
        # always post there, but also post the same results back in the channel
        # the vote was run in so mods see them without hunting through logs.
        log_channel = self.bot.get_channel(MODVOTE_RESULTS_CHANNEL_ID)
        if log_channel is not None:
            try:
                await log_channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                log.warning("modvoteCog: failed to post results for vote %s", vote["vote_id"])
        else:
            log.warning("modvoteCog: results channel %s not found/visible", MODVOTE_RESULTS_CHANNEL_ID)

        if vote["channel_id"] != MODVOTE_RESULTS_CHANNEL_ID:
            origin_channel = await self._get_vote_channel(vote)
            if origin_channel is not None:
                try:
                    await origin_channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    log.warning(
                        "modvoteCog: failed to post results in origin channel for vote %s", vote["vote_id"]
                    )

    @tasks.loop(seconds=CHECK_INTERVAL_SECONDS)
    async def check_expired(self) -> None:
        now = int(time.time())
        expired = [
            vote_id for vote_id, vote in self.data["votes"].items()
            if not vote["closed"] and vote["close_ts"] <= now and not is_restricted_guild(vote.get("guild_id"))
        ]
        for vote_id in expired:
            # One bad vote must not stop the others (or the loop itself) from closing.
            try:
                await self._close_vote(vote_id)
            except Exception:
                log.exception("modvoteCog: failed to close expired vote %s", vote_id)

    @check_expired.error
    async def check_expired_error(self, error: BaseException) -> None:
        # An unhandled exception permanently stops a tasks.loop, which would
        # leave every future vote open forever — log it and start it again.
        log.error("modvoteCog: check_expired crashed, restarting", exc_info=error)
        if not self.check_expired.is_running():
            self.check_expired.restart()

    @check_expired.before_loop
    async def before_check_expired(self) -> None:
        await self.bot.wait_until_ready()

    # ── Button callbacks ──────────────────────────────────────────────────────

    async def handle_vote_click(self, interaction: discord.Interaction, vote_id: str, option_index: int) -> None:
        if not _has_mod_role(interaction.user):
            await interaction.response.send_message("You don't have permission to vote.", ephemeral=True)
            return

        vote = self.data["votes"].get(vote_id)
        if vote is None or vote["closed"] or not (0 <= option_index < len(vote["options"])):
            await interaction.response.send_message("This vote has closed.", ephemeral=True)
            return

        vote["votes"][str(interaction.user.id)] = option_index

        # First time every mod has a vote in — pull the close time in to a
        # final 5-minute window (never push it back out) and flag the vote so
        # this only fires once, not on every subsequent vote change.
        just_completed = False
        if not vote.get("all_voted_notified"):
            guild = self.bot.get_guild(vote["guild_id"])
            if guild is not None:
                mods = _mod_role_members(guild)
                if mods and all(str(m.id) in vote["votes"] for m in mods):
                    vote["all_voted_notified"] = True
                    just_completed = True
                    new_close_ts = int(time.time()) + FINAL_WARNING_SECONDS
                    if new_close_ts < vote["close_ts"]:
                        vote["close_ts"] = new_close_ts

        self._save()

        try:
            await interaction.response.edit_message(embed=self._build_open_vote_embed(vote))
        except discord.HTTPException:
            pass

        option_label = vote["options"][option_index]
        try:
            await interaction.followup.send(f"Your vote has been recorded: {option_label}.", ephemeral=True)
        except discord.HTTPException:
            pass

        if just_completed:
            channel = await self._get_vote_channel(vote)
            if channel is not None:
                try:
                    await channel.send(
                        f"🗳️ Everyone has voted! You have {FINAL_WARNING_SECONDS // 60} minutes to change your "
                        f"vote before this closes <t:{vote['close_ts']}:R>.",
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                except discord.HTTPException:
                    log.warning("modvoteCog: failed to post all-voted warning for vote %s", vote_id)

    # ── /modvote start ────────────────────────────────────────────────────────

    @modvote.command(name="start", description="Start an anonymous mod vote on a proposal.")
    @app_commands.describe(
        proposal="What the vote is about, e.g. \"Ban @user for rule 6\"",
        options="Comma-separated choices, e.g. \"Warn, Timeout, No action\" — an Abstain option is added automatically",
        duration_minutes="How long the vote stays open, in minutes",
    )
    async def modvote_start(
        self,
        interaction: discord.Interaction,
        proposal: str,
        options: str,
        duration_minutes: int,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        if interaction.guild is None or not isinstance(interaction.channel, discord.abc.Messageable):
            await interaction.followup.send("This command can only be used in a server text channel.", ephemeral=True)
            return

        parsed_options = [o.strip() for o in options.split(",")]
        parsed_options = [o for o in parsed_options if o]
        # Abstain is added automatically below — drop a redundant one the mod
        # may have typed themselves rather than ending up with two.
        parsed_options = [o for o in parsed_options if o.lower() != ABSTAIN_OPTION.lower()]
        if len(parsed_options) < 2:
            await interaction.followup.send("Provide at least two comma-separated options.", ephemeral=True)
            return
        if len(parsed_options) > MAX_OPTIONS - 1:
            await interaction.followup.send(
                f"Too many options — max {MAX_OPTIONS - 1} (an \"{ABSTAIN_OPTION}\" option is added automatically).",
                ephemeral=True,
            )
            return
        if duration_minutes < 1:
            await interaction.followup.send("Duration must be at least 1 minute.", ephemeral=True)
            return
        parsed_options.append(ABSTAIN_OPTION)

        channel = interaction.channel
        ch_key = str(channel.id)
        existing_vote_id = self.data["sticky_by_channel"].get(ch_key)
        if existing_vote_id is not None:
            existing = self.data["votes"].get(existing_vote_id)
            if existing is not None and not existing["closed"]:
                await interaction.followup.send(
                    "There's already an active modvote in this channel — close it before starting another.",
                    ephemeral=True,
                )
                return
            # Stale entry (vote closed but map wasn't cleared) — safe to drop.
            del self.data["sticky_by_channel"][ch_key]

        self.data["next_vote_num"] += 1
        vote_id = f"vote-{self.data['next_vote_num']}"
        close_ts = int(time.time()) + duration_minutes * 60

        vote = {
            "vote_id": vote_id,
            "guild_id": interaction.guild.id,
            "channel_id": channel.id,
            "message_id": None,
            "proposal": proposal,
            "options": parsed_options,
            "votes": {},
            "close_ts": close_ts,
            "created_by": interaction.user.id,
            "closed": False,
            "closed_ts": None,
            "all_voted_notified": False,
        }
        self.data["votes"][vote_id] = vote

        view = ModVoteView(self, vote_id, parsed_options)
        try:
            msg = await channel.send(
                embed=self._build_open_vote_embed(vote),
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            del self.data["votes"][vote_id]
            await interaction.followup.send("Failed to post the vote message.", ephemeral=True)
            return

        vote["message_id"] = msg.id
        self.bot.add_view(view, message_id=msg.id)

        self.data["sticky_by_channel"][ch_key] = vote_id
        self._save()

        await interaction.followup.send(
            f"Started modvote `{vote_id}` in {channel.mention}, closing <t:{close_ts}:R>.", ephemeral=True
        )

    # ── /modvote close ────────────────────────────────────────────────────────

    async def _open_vote_id_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        choices: list[app_commands.Choice[str]] = []
        for vote_id, vote in self.data["votes"].items():
            if vote["closed"]:
                continue
            label = f"{vote_id} — {vote['proposal']}"[:100]
            if current.lower() in vote_id.lower():
                choices.append(app_commands.Choice(name=label, value=vote_id))
        return choices[:25]

    @modvote.command(name="close", description="Manually close an open mod vote early.")
    @app_commands.describe(vote_id="The vote to close — leave blank to close this channel's active vote.")
    @app_commands.autocomplete(vote_id=_open_vote_id_autocomplete)
    async def modvote_close(self, interaction: discord.Interaction, vote_id: str | None = None) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        if vote_id is None:
            if interaction.channel is None:
                await interaction.followup.send("Specify a vote_id.", ephemeral=True)
                return
            vote_id = self.data["sticky_by_channel"].get(str(interaction.channel.id))
            if vote_id is None:
                await interaction.followup.send(
                    "No active modvote in this channel — specify a vote_id.", ephemeral=True
                )
                return

        vote = self.data["votes"].get(vote_id)
        if vote is None:
            await interaction.followup.send("Unknown vote_id.", ephemeral=True)
            return
        if vote["closed"]:
            await interaction.followup.send("That vote is already closed.", ephemeral=True)
            return

        await self._close_vote(vote_id)
        await interaction.followup.send(f"Closed vote `{vote_id}` and posted results.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(ModVoteCog(bot))