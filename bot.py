from __future__ import annotations
from typing import Any, Callable, override
import os
import re
import threading
import subprocess
import sys
import traceback
from pathlib import Path
from flask import Flask, jsonify
from werkzeug.serving import make_server
import discord
from discord import app_commands
from discord.ext import commands
import logging
import asyncio
import aiohttp
import shelve
import math
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


from cogs.logging.logConfig import (
    LogChannels,
    MOD_ROLE_ID,
    EXTERNAL_ALLOWED_COMMANDS,
    EXTERNAL_BLOCK_MESSAGE,
    EXTERNAL_BLOCK_NOTICE_COOLDOWN_SECONDS,
    EXTERNAL_COMMAND_COOLDOWN_SECONDS,
    GUARD_EXEMPT_APP_COMMANDS,
    external_command_allowed,
    external_component_allowed,
    is_restricted_guild,
)
from cogs.community.trollCog import owo_ify

# Commands whose errors get uwu-ified instead of shown straight — matches
# the bit these commands are already messing with.
UWU_ERROR_COMMANDS = {"uwu", "troll"}

# Eastern time (auto-handles EST/EDT) — every log line and any timestamp text
# shown to users should be in this zone rather than the host's local time
# (which may be UTC or anything else depending on where the bot is deployed).
EASTERN = ZoneInfo("America/New_York")


class _EasternFormatter(logging.Formatter):
    """logging.Formatter that renders %(asctime)s in US Eastern time
    (EST/EDT) regardless of the host machine's own timezone."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        dt = datetime.fromtimestamp(record.created, EASTERN)
        return dt.strftime(datefmt) if datefmt else dt.strftime("%Y-%m-%d %H:%M:%S %Z")


_log_handler = logging.StreamHandler()
_log_handler.setFormatter(_EasternFormatter("%(asctime)s %(levelname)s:%(name)s:%(message)s"))
logging.basicConfig(level=logging.INFO, handlers=[_log_handler])

ERROR_CHANNEL_ID = LogChannels.DOOMER
STATUS_ROLE_ID = MOD_ROLE_ID
ALERT_COOLDOWN_SECONDS = 10 * 60
STARTUP_FAILURE_WINDOW_SECONDS = 5 * 60
STARTUP_FAILURE_THRESHOLD = 5
STARTUP_SUPPRESSION_CATEGORY_PREFIX = "startup"
STARTUP_FAILURE_CATEGORIES = {"startup", "startup:cog_load"}
SHELVE_FILE = "terrierbot.shelve"
UPTIMEROBOT_API_URL = "https://api.uptimerobot.com/v2/getMonitors"
UPTIMEROBOT_MONITOR_URL_FRAGMENT = "158.101.102.156:8080"  # used to pick the right monitor out of the account
RECENT_ERROR_LIMIT = 15


def _safe_read_token_file() -> str | None:
    try:
        with open("token.txt") as f:
            return f.read().strip()
    except OSError:
        return None


def _get_git_commit_hash() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception:
        return "unknown"

    if result.returncode != 0:
        return "unknown"
    return result.stdout.strip() or "unknown"


type Context = commands.Context[TerrierBot]


#============================================
#Guild lockdown
#============================================
# Outside PROTECTED_GUILD_IDS (logConfig.py) TerrierBot fails closed. The
# chokepoints, all in this file:
#   - TerrierBot.dispatch: cog listeners never see events from those guilds
#     (core handlers below still run, so allowlisted prefix commands work).
#   - TerrierBot.process_commands + the global check: prefix commands.
#   - GuardedCommandTree.interaction_check: slash/hybrid/context menus.
#   - TerrierBot._guard_interaction_create: buttons, selects, modals.
#   - TerrierBot.prepare_guild_commands: what gets synced to each guild.
#   - GuardedContext.send: no pings from allowlisted command output.

class ExternalGuildBlocked(commands.CheckFailure):
    """A non-allowlisted command was invoked outside the protected guilds."""


# Events with no guild in their arguments that cog listeners may still get.
# Any other event whose guild can't be worked out is fail-closed: TerrierBot's
# own handlers run, cog listeners don't (and a warning is logged once).
GLOBAL_EVENTS: frozenset[str] = frozenset({
    "ready", "connect", "disconnect", "resumed",
    "shard_connect", "shard_disconnect", "shard_ready", "shard_resumed",
    "user_update",
})

_UNKNOWN_GUILD = object()


def _guild_of(obj: object, depth: int = 0) -> object:
    """An event argument's guild id (int), None if it's explicitly not in a
    guild (a DM), or _UNKNOWN_GUILD if it carries no guild information."""
    if obj is None or depth > 2:
        return _UNKNOWN_GUILD
    try:
        if isinstance(obj, discord.Guild):
            return obj.id
        if isinstance(obj, discord.abc.PrivateChannel):  # DMChannel, GroupChannel
            return None
        if isinstance(obj, commands.Context):
            if obj.interaction is not None:
                return obj.interaction.guild_id
            return _guild_of(obj.message, depth + 1)
        guild_id = getattr(obj, "guild_id", _UNKNOWN_GUILD)  # raw payloads, Interaction, AutoModAction
        if guild_id is None or isinstance(guild_id, int):
            return guild_id
        guild = getattr(obj, "guild", _UNKNOWN_GUILD)  # Message, Member, Role, channels, Invite, ...
        if guild is None:
            return None
        if guild is not _UNKNOWN_GUILD:
            gid = getattr(guild, "id", None)
            return gid if isinstance(gid, int) else _UNKNOWN_GUILD
        for attr in ("message", "channel"):  # Reaction -> message, etc.
            sub = getattr(obj, attr, _UNKNOWN_GUILD)
            if sub is not _UNKNOWN_GUILD:
                found = _guild_of(sub, depth + 1)
                if found is not _UNKNOWN_GUILD:
                    return found
        if isinstance(obj, (list, tuple)) and obj:  # bulk message delete
            return _guild_of(obj[0], depth + 1)
    except Exception:
        return _UNKNOWN_GUILD
    return _UNKNOWN_GUILD


def event_guild_scope(args: tuple[object, ...]) -> object:
    """The guild id an event belongs to, None for a DM, else _UNKNOWN_GUILD."""
    saw_dm = False
    for arg in args:
        found = _guild_of(arg)
        if isinstance(found, int):
            return found
        if found is None:
            saw_dm = True
    return None if saw_dm else _UNKNOWN_GUILD


_warned_unknown_events: set[str] = set()


def cog_listeners_allowed(event_name: str, args: tuple[object, ...]) -> bool:
    """Whether cog listeners (Bot.extra_events) may receive this event."""
    scope = event_guild_scope(args)
    if scope is _UNKNOWN_GUILD:
        if event_name in GLOBAL_EVENTS:
            return True
        if event_name not in _warned_unknown_events:
            _warned_unknown_events.add(event_name)
            logging.warning("Guild guard: can't tell which guild event %r is from; cog listeners skipped (fail closed)", event_name)
        return False
    return not is_restricted_guild(scope)  # pyright: ignore[reportArgumentType]


async def _send_ephemeral_notice(interaction: discord.Interaction, msg: str) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        else:
            await interaction.response.send_message(msg, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass


class GuardedContext(commands.Context["TerrierBot"]):
    """Context whose send() defaults to no pings outside the protected guilds.
    Callers that pass allowed_mentions themselves are left as they are."""

    def _guard_guild_id(self) -> int | None:
        if self.interaction is not None:
            return self.interaction.guild_id
        return self.guild.id if self.guild is not None else None

    @override
    async def send(self, content: str | None = None, **kwargs: Any) -> discord.Message:  # pyright: ignore[reportIncompatibleMethodOverride]
        if kwargs.get("allowed_mentions") is None and is_restricted_guild(self._guard_guild_id()):
            kwargs["allowed_mentions"] = discord.AllowedMentions.none()
        return await super().send(content, **kwargs)


class GuardedCommandTree(app_commands.CommandTree["TerrierBot"]):
    """Blocks app commands and context menus outside the protected guilds,
    except the allowlist (rate-limited per user) and /owodvent."""

    @override
    async def interaction_check(self, interaction: discord.Interaction[TerrierBot], /) -> bool:
        guild_id = interaction.guild_id
        if not is_restricted_guild(guild_id):
            return True
        data: dict[str, Any] = interaction.data or {}  # pyright: ignore[reportAssignmentType]
        name = str(data.get("name", ""))
        is_slash = data.get("type", 1) == 1  # 2/3 are user/message context menus
        if is_slash and name in GUARD_EXEMPT_APP_COMMANDS:
            return True
        allowed = is_slash and name in EXTERNAL_ALLOWED_COMMANDS
        if interaction.type is discord.InteractionType.autocomplete:
            return allowed  # can't send a message to an autocomplete
        if not allowed:
            await _send_ephemeral_notice(interaction, EXTERNAL_BLOCK_MESSAGE)
            return False
        remaining = self.client.external_cooldown_remaining(interaction.user.id, name)
        if remaining > 0:
            await _send_ephemeral_notice(interaction, f"Slow down! Try again in {math.ceil(remaining)}s.")
            return False
        return True


class TerrierBot(commands.Bot):

    def __init__(self, command_prefix : Callable[[TerrierBot, discord.Message], list[str]], **options : Any) -> None: # pyright: ignore[reportAny, reportExplicitAny]
        options.setdefault("tree_cls", GuardedCommandTree)
        super().__init__(command_prefix, **options) # pyright: ignore[reportAny]

        # Guild lockdown state (see the section above this class).
        self._external_cooldowns: dict[tuple[int, str], float] = {}
        self._block_notice_last: dict[int, float] = {}
        self._guard_tasks: set[asyncio.Task[None]] = set()
        parsers = self._connection.parsers  # pyright: ignore[reportPrivateUsage]
        parsers["INTERACTION_CREATE"] = self._guard_interaction_create(parsers["INTERACTION_CREATE"])

        self.prefixes : dict[int, str] = {}
        self._first_ready : bool = True
        self._did_startup_sync : bool = False
        self._commit_hash: str = _get_git_commit_hash()
        self._started_at: datetime = datetime.now(timezone.utc)
        self._pending_error_reports: list[str] = []
        self._recent_errors: list[dict[str, str]] = []
        self._alert_state: dict[str, dict[str, int]] = {}
        self._startup_failure_timestamps: list[int] = []
        self._startup_alerts_suppressed: bool = False
        self._startup_loop_alert_sent: bool = False
        self._secrets_to_redact: set[str] = set()
        env_token = os.environ.get("DISCORD_TOKEN")
        if env_token:
            self._secrets_to_redact.add(env_token)
        file_token = _safe_read_token_file()
        if file_token:
            self._secrets_to_redact.add(file_token)
        with shelve.open(SHELVE_FILE) as sh:
            if "prefixes" in sh:
                self.prefixes = sh["prefixes"]
            self._alert_state = sh.get("error_alert_state", {})
            self._startup_failure_timestamps = sh.get("startup_failure_timestamps", [])
            self._startup_alerts_suppressed = sh.get("startup_alerts_suppressed", False)
            self._startup_loop_alert_sent = sh.get("startup_loop_alert_sent", False)

    #--------------------------------------------
    # Guild lockdown hooks
    #--------------------------------------------

    @override
    def dispatch(self, event_name: str, /, *args: Any, **kwargs: Any) -> None:
        if cog_listeners_allowed(event_name, args):
            super().dispatch(event_name, *args, **kwargs)
        else:
            # Core handlers only (on_message -> process_commands, on_guild_join,
            # on_command_error, wait_for futures). No cog listener runs.
            discord.Client.dispatch(self, event_name, *args, **kwargs)

    @override
    async def get_context(self, origin: discord.Message | discord.Interaction, /, *, cls: Any = discord.utils.MISSING) -> Any:  # pyright: ignore[reportIncompatibleMethodOverride]
        if cls is discord.utils.MISSING:
            cls = GuardedContext
        return await super().get_context(origin, cls=cls)

    @override
    async def process_commands(self, message: discord.Message, /) -> None:
        if message.author.bot:
            return
        ctx = await self.get_context(message)
        guild_id = message.guild.id if message.guild is not None else None
        if ctx.command is not None and is_restricted_guild(guild_id):
            root = ctx.command.root_parent or ctx.command
            if not external_command_allowed(guild_id, root.name):
                await self.notify_external_block(ctx)
                return
            if self.external_cooldown_remaining(message.author.id, root.name) > 0:
                return  # dropped silently, so there's nothing to spam
        await self.invoke(ctx)

    def external_cooldown_remaining(self, user_id: int, command_name: str) -> float:
        """Per-user cooldown for allowlisted commands outside protected guilds.
        Returns 0 and starts the cooldown if the user isn't on it."""
        now = time.monotonic()
        key = (user_id, command_name)
        last = self._external_cooldowns.get(key)
        if last is not None and now - last < EXTERNAL_COMMAND_COOLDOWN_SECONDS:
            return EXTERNAL_COMMAND_COOLDOWN_SECONDS - (now - last)
        self._external_cooldowns[key] = now
        if len(self._external_cooldowns) > 5000:
            self._external_cooldowns = {
                k: t for k, t in self._external_cooldowns.items() if now - t < EXTERNAL_COMMAND_COOLDOWN_SECONDS
            }
        return 0.0

    async def notify_external_block(self, ctx: Context) -> None:
        """Tell the user a command is Terrier Hub only. Ephemeral for slash;
        for prefix, at most once per user per cooldown window, with no pings."""
        if ctx.interaction is not None:
            await _send_ephemeral_notice(ctx.interaction, EXTERNAL_BLOCK_MESSAGE)
            return
        now = time.monotonic()
        last = self._block_notice_last.get(ctx.author.id)
        if last is not None and now - last < EXTERNAL_BLOCK_NOTICE_COOLDOWN_SECONDS:
            return
        self._block_notice_last[ctx.author.id] = now
        if len(self._block_notice_last) > 5000:
            self._block_notice_last = {
                k: t for k, t in self._block_notice_last.items() if now - t < EXTERNAL_BLOCK_NOTICE_COOLDOWN_SECONDS
            }
        try:
            await ctx.message.reply(
                EXTERNAL_BLOCK_MESSAGE, mention_author=False, allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.HTTPException:
            pass

    def _guard_interaction_create(self, original: Callable[[Any], None]) -> Callable[[Any], None]:
        """Wraps the INTERACTION_CREATE parser so component (type 3) and modal
        (type 5) interactions from non-protected guilds never reach a view,
        dynamic item, or modal unless their custom_id is allowlisted. App
        commands (types 2/4) go through GuardedCommandTree instead."""

        def guarded(data: Any) -> None:
            if data.get("type") in (3, 5):
                raw_guild_id = data.get("guild_id")
                guild_id = int(raw_guild_id) if raw_guild_id is not None else None
                custom_id = str((data.get("data") or {}).get("custom_id", ""))
                if not external_component_allowed(guild_id, custom_id):
                    try:
                        interaction: discord.Interaction = discord.Interaction(data=data, state=self._connection)  # pyright: ignore[reportPrivateUsage]
                    except Exception:
                        # Still blocked (fail closed); just can't tell the user.
                        logging.exception("Guild guard: couldn't build blocked interaction %r", custom_id)
                        return
                    task = asyncio.get_running_loop().create_task(_send_ephemeral_notice(interaction, EXTERNAL_BLOCK_MESSAGE))
                    self._guard_tasks.add(task)
                    task.add_done_callback(self._guard_tasks.discard)
                    return
            original(data)

        return guarded

    def prepare_guild_commands(self, guild: discord.abc.Snowflake) -> None:
        """Stage the app commands a guild should have before tree.sync(guild=...):
        everything (as before) for protected guilds, only the allowlist elsewhere."""
        if not is_restricted_guild(guild.id):
            self.copy_global_to_guild(guild)
            return
        self.tree.clear_commands(guild=guild)
        user_install_only = {cmd.name for cmd in self._user_install_only_commands()}
        for cmd in self.tree.get_commands():
            if (
                isinstance(cmd, (app_commands.Command, app_commands.Group))
                and cmd.name in EXTERNAL_ALLOWED_COMMANDS
                and cmd.name not in user_install_only
            ):
                self.tree.add_command(cmd, guild=guild, override=True)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        if is_restricted_guild(guild.id):
            try:
                await self._report_external_guild_join(guild)
            except Exception:
                logging.exception("Failed to report join of guild %s (%d)", guild.name, guild.id)
        try:
            self.prepare_guild_commands(guild)
            synced = await self.tree.sync(guild=guild)
            logging.info("Synced %d app command(s) to newly joined guild %s (%d)", len(synced), guild.name, guild.id)
        except Exception as exc:
            await self.report_exception(category="command_sync", affected=f"guild:{guild.id}", error=exc)

    async def _report_external_guild_join(self, guild: discord.Guild) -> None:
        added_by = "unknown (no View Audit Log permission)"
        me = guild.me
        if me is not None and me.guild_permissions.view_audit_log and self.user is not None:
            added_by = "unknown (no matching audit log entry)"
            try:
                async for entry in guild.audit_logs(limit=10, action=discord.AuditLogAction.bot_add):
                    target = entry.target
                    if target is not None and target.id == self.user.id and entry.user is not None:
                        added_by = f"{discord.utils.escape_markdown(str(entry.user))} (`{entry.user.id}`)"
                        break
            except discord.HTTPException:
                added_by = "unknown (audit log fetch failed)"

        owner: discord.abc.User | None = guild.owner
        if owner is None and guild.owner_id is not None:
            try:
                owner = await self.fetch_user(guild.owner_id)
            except discord.HTTPException:
                owner = None
        owner_text = f"{discord.utils.escape_markdown(str(owner))} (`{owner.id}`)" if owner is not None else f"`{guild.owner_id}`"

        text = (
            "📥 **TerrierBot was added to a non-Terrier Hub server** (locked down: allowlisted commands only)\n"
            f"**Server:** {discord.utils.escape_markdown(guild.name)} (`{guild.id}`)\n"
            f"**Owner:** {owner_text}\n"
            f"**Members:** {guild.member_count}\n"
            f"**Added by:** {added_by}"
        )
        channel = self.get_channel(ERROR_CHANNEL_ID) or await self.fetch_channel(ERROR_CHANNEL_ID)
        if isinstance(channel, discord.abc.Messageable):
            await channel.send(text, allowed_mentions=discord.AllowedMentions.none())

    def _save_monitoring_state(self) -> None:
        with shelve.open(SHELVE_FILE) as sh:
            sh["error_alert_state"] = self._alert_state
            sh["startup_failure_timestamps"] = self._startup_failure_timestamps
            sh["startup_alerts_suppressed"] = self._startup_alerts_suppressed
            sh["startup_loop_alert_sent"] = self._startup_loop_alert_sent

    def _error_signature(self, *, category: str, affected: str, error: BaseException) -> str:
        exc_name = type(error).__name__
        exc_msg = self._redact_secrets(str(error))
        tb = traceback.extract_tb(error.__traceback__)
        if tb:
            last = tb[-1]
            location = f"{Path(last.filename).name}:{last.lineno}:{last.name}"
        else:
            location = "unknown"
        return f"{category}|{affected}|{exc_name}|{exc_msg}|{location}"

    def _now_ts(self) -> int:
        return int(datetime.now(timezone.utc).timestamp())

    def _prune_startup_failures(self, now_ts: int) -> None:
        cutoff = now_ts - STARTUP_FAILURE_WINDOW_SECONDS
        self._startup_failure_timestamps = [ts for ts in self._startup_failure_timestamps if ts >= cutoff]

    def _register_startup_failure(self) -> tuple[bool, int]:
        now_ts = self._now_ts()
        self._prune_startup_failures(now_ts)
        self._startup_failure_timestamps.append(now_ts)

        if len(self._startup_failure_timestamps) > STARTUP_FAILURE_THRESHOLD:
            self._startup_alerts_suppressed = True

        should_send_loop_alert = self._startup_alerts_suppressed and not self._startup_loop_alert_sent
        if should_send_loop_alert:
            self._startup_loop_alert_sent = True

        self._save_monitoring_state()
        return should_send_loop_alert, len(self._startup_failure_timestamps)

    def _resolve_startup_loop_if_needed(self) -> bool:
        if not self._startup_alerts_suppressed and not self._startup_failure_timestamps:
            return False

        self._startup_failure_timestamps = []
        self._startup_alerts_suppressed = False
        self._startup_loop_alert_sent = False
        self._save_monitoring_state()
        return True

    def _record_recent_error(self, *, category: str, affected: str, error: BaseException) -> None:
        entry = {
            "timestamp": datetime.now(EASTERN).strftime("%Y-%m-%d %H:%M:%S %Z"),
            "category": category,
            "affected": affected,
            "error": self._redact_secrets(f"{type(error).__name__}: {error}"),
        }
        self._recent_errors.append(entry)
        if len(self._recent_errors) > RECENT_ERROR_LIMIT:
            self._recent_errors = self._recent_errors[-RECENT_ERROR_LIMIT:]

    def _uptime_string(self) -> str:
        delta = datetime.now(timezone.utc) - self._started_at
        total = int(delta.total_seconds())
        days, rem = divmod(total, 86400)
        hours, rem = divmod(rem, 3600)
        mins, secs = divmod(rem, 60)
        if days:
            return f"{days}d {hours}h {mins}m {secs}s"
        if hours:
            return f"{hours}h {mins}m {secs}s"
        return f"{mins}m {secs}s"

    def _redact_secrets(self, text: str) -> str:
        redacted = text
        for secret in self._secrets_to_redact:
            redacted = redacted.replace(secret, "[REDACTED]")

        redacted = re.sub(r"mfa\.[A-Za-z0-9_-]{20,}", "[REDACTED]", redacted)
        redacted = re.sub(r"[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{20,}", "[REDACTED]", redacted)
        return redacted

    def _build_error_report(
        self,
        *,
        category: str,
        affected: str,
        error: BaseException,
        tb_text: str,
        repeat_count: int,
        high_priority: bool,
    ) -> str:
        timestamp = datetime.now(EASTERN).strftime("%Y-%m-%d %H:%M:%S %Z")
        safe_error = self._redact_secrets(f"{type(error).__name__}: {error}")
        safe_tb = self._redact_secrets(tb_text)
        if len(safe_tb) > 1400:
            safe_tb = safe_tb[:1400] + "\n... <traceback truncated>"

        priority_label = "HIGH PRIORITY" if high_priority else "Error"
        repeat_line = ""
        if repeat_count > 1:
            repeat_line = f"TerrierBot has crashed {repeat_count} times with this same error since the last alert.\n"

        return (
            f"🚨 TerrierBot {priority_label}\n"
            f"Timestamp (ET): {timestamp}\n"
            f"Category: {category}\n"
            f"Affected: {affected}\n"
            f"Git commit: {self._commit_hash}\n"
            f"{repeat_line}"
            f"Error: {safe_error}\n"
            f"Traceback:\n```py\n{safe_tb}\n```"
        )

    async def _deliver_error_report(self, report: str) -> None:
        original_report = report
        try:
            channel = self.get_channel(ERROR_CHANNEL_ID)
            if channel is None:
                channel = await self.fetch_channel(ERROR_CHANNEL_ID)

            if not hasattr(channel, "send"):
                raise TypeError(f"Channel {ERROR_CHANNEL_ID} is not sendable")

            while report:
                chunk = report[:1900]
                report = report[1900:]
                await channel.send(chunk)
        except Exception:
            logging.exception("Failed to send error report to Discord")
            self._pending_error_reports.append(original_report)

    async def report_exception(self, *, category: str, affected: str, error: BaseException) -> None:
        now_ts = self._now_ts()
        self._record_recent_error(category=category, affected=affected, error=error)
        logging.error(
            "%s | %s | %s",
            category,
            affected,
            self._redact_secrets(str(error)),
            exc_info=(type(error), error, error.__traceback__),
        )
        if category in STARTUP_FAILURE_CATEGORIES:
            send_loop_alert, fail_count = self._register_startup_failure()
            if self._startup_alerts_suppressed and not send_loop_alert:
                logging.warning(
                    "Suppressed startup alert due to crash loop mode (%d startup failures in %d seconds)",
                    fail_count,
                    STARTUP_FAILURE_WINDOW_SECONDS,
                )
                return

            if send_loop_alert:
                loop_error = RuntimeError(
                    f"TerrierBot failed to start more than {STARTUP_FAILURE_THRESHOLD} times within 5 minutes. "
                    "Normal crash alerts are now suppressed until startup succeeds."
                )
                loop_tb = "Startup crash loop detector triggered."
                loop_report = self._build_error_report(
                    category="startup:crash_loop",
                    affected=affected,
                    error=loop_error,
                    tb_text=loop_tb,
                    repeat_count=fail_count,
                    high_priority=True,
                )
                logging.critical("Startup crash loop detected: %d failures in window", fail_count)
                await self._deliver_error_report(loop_report)
                return

        if self._startup_alerts_suppressed and category != "startup:resolved":
            logging.warning("Suppressed alert during startup crash loop: %s | %s", category, affected)
            return

        signature = self._error_signature(category=category, affected=affected, error=error)
        state = self._alert_state.get(signature, {"last_alert_ts": 0, "suppressed_count": 0})
        last_alert_ts = int(state.get("last_alert_ts", 0))
        suppressed_count = int(state.get("suppressed_count", 0))

        if last_alert_ts and (now_ts - last_alert_ts) < ALERT_COOLDOWN_SECONDS:
            state["suppressed_count"] = suppressed_count + 1
            self._alert_state[signature] = state
            self._save_monitoring_state()
            logging.info("Alert cooldown active for signature; notification suppressed")
            return

        repeat_count = suppressed_count + 1 if last_alert_ts else 1
        tb_text = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        report = self._build_error_report(
            category=category,
            affected=affected,
            error=error,
            tb_text=tb_text,
            repeat_count=repeat_count,
            high_priority=False,
        )
        state["last_alert_ts"] = now_ts
        state["suppressed_count"] = 0
        self._alert_state[signature] = state
        self._save_monitoring_state()
        await self._deliver_error_report(report)

    async def _load_default_cogs(self) -> None:
        for cog in defaultCogs:
            module_name = "cogs." + cog + "Cog"
            try:
                await self.load_extension(module_name)
            except Exception as exc:
                await self.report_exception(category="startup:cog_load", affected=module_name, error=exc)
                raise

    @override
    async def setup_hook(self) -> None:
        await self._load_default_cogs()

    @override
    async def on_error(self, event_method: str, *args: object, **kwargs: object) -> None:
        _ = args
        _ = kwargs
        _exc_type, exc, _tb = sys.exc_info()
        _ = _exc_type
        _ = _tb
        if exc is None:
            logging.error("Unhandled event error in %s with no active exception", event_method)
            return
        await self.report_exception(category="event", affected=event_method, error=exc)

    def _user_install_only_commands(self) -> list[app_commands.Command[Any, ..., Any] | app_commands.Group]:
        """Global commands installable only to a user's account (not guilds)."""
        return [
            cmd for cmd in self.tree.get_commands()
            if isinstance(cmd, (app_commands.Command, app_commands.Group))
            and cmd.allowed_installs is not None
            and cmd.allowed_installs.user
            and not cmd.allowed_installs.guild
        ]

    def copy_global_to_guild(self, guild: discord.abc.Snowflake) -> None:
        """copy_global_to, minus user-install-only commands (those stay global)."""
        self.tree.copy_global_to(guild=guild)
        for cmd in self._user_install_only_commands():
            _ = self.tree.remove_command(cmd.name, guild=guild)

    async def _sync_user_install_commands(self) -> None:
        """Upsert user-install-only commands globally, one by one, so other
        global commands are left as they are."""
        assert self.application_id is not None
        for cmd in self._user_install_only_commands():
            try:
                _ = await self.http.upsert_global_command(self.application_id, cmd.to_dict(self.tree))  # pyright: ignore[reportArgumentType]
                logging.info("Synced user-install command /%s globally", cmd.name)
            except Exception as exc:
                logging.exception("Failed to sync user-install command /%s", cmd.name)
                await self.report_exception(category="startup:command_sync", affected=f"global:{cmd.name}", error=exc)

    async def _sync_app_commands_to_joined_guilds(self) -> None:
        """Copy global app commands into each joined guild for fast availability."""
        await self._sync_user_install_commands()
        total_synced = 0
        for guild in self.guilds:
            try:
                self.prepare_guild_commands(guild)
                synced = await self.tree.sync(guild=guild)
                total_synced += len(synced)
                logging.info(
                    "Synced %d app command(s) to guild %s (%d)",
                    len(synced),
                    guild.name,
                    guild.id,
                )
            except Exception as exc:
                logging.exception(
                    "Failed to sync app commands for guild %s (%d)",
                    guild.name,
                    guild.id,
                )
                await self.report_exception(
                    category="startup:command_sync",
                    affected=f"guild:{guild.id}",
                    error=exc,
                )

        logging.info("Startup app command sync complete across %d guild(s), %d command(s) synced.", len(self.guilds), total_synced)

    async def on_ready(self):
        # We know this to be true and this satisfies the type checker
        assert self.user is not None

        if self._resolve_startup_loop_if_needed():
            resolved_error = RuntimeError("Startup recovered; normal crash notifications resumed.")
            resolved_report = self._build_error_report(
                category="startup:resolved",
                affected="bot_ready",
                error=resolved_error,
                tb_text="Startup completed and on_ready executed successfully.",
                repeat_count=1,
                high_priority=True,
            )
            await self._deliver_error_report(resolved_report)

        logging.info('Logged in as')
        logging.info(self.user.name)
        logging.info(self.user.id)
        logging.info('------')

        # One-time startup sync so slash commands are available without manual =sync.
        if not self._did_startup_sync:
            self._did_startup_sync = True
            await self._sync_app_commands_to_joined_guilds()

        if self._first_ready:
            self._first_ready = False
            now = datetime.now(timezone.utc)
            with shelve.open("terrierbot.shelve") as sh:
                last_startup = sh.get("last_startup_msg")
                if last_startup is None or (now - last_startup) > timedelta(hours=1):
                    sh["last_startup_msg"] = now
                    channel = self.get_channel(1396542256445391069)
                    if isinstance(channel, discord.TextChannel):
                        await channel.send("Hello, I have restarted and am ready to help! 🐾")

        if self._pending_error_reports:
            pending = list(self._pending_error_reports)
            self._pending_error_reports.clear()
            for report in pending:
                await self._deliver_error_report(report)



    #============================================
    #Error Handling
    #============================================

    @staticmethod
    def _unwrap_invoke_error(error: commands.CommandError) -> BaseException:
        """Get the real exception underneath a CommandInvokeError or
        HybridCommandError. A hybrid command invoked as a slash command
        fails inside the app_commands layer first, so
        HybridCommandError.original is an app_commands.CommandInvokeError
        wrapping the real exception, not the real exception itself — that
        needs one more level of unwrapping than a plain CommandInvokeError
        does. Returns `error` unchanged if it's neither."""
        if isinstance(error, commands.CommandInvokeError):
            return error.original
        if isinstance(error, commands.HybridCommandError):
            original = error.original
            if isinstance(original, app_commands.AppCommandError):
                original = getattr(original, "original", original)
            return original
        return error

    @staticmethod
    def _uwuify_error(ctx: Context, msg: str) -> str:
        """uwu-ify error text for =uwu/=troll (and their hybrid /uwu, /troll
        forms) — errors from those commands should look the part."""
        if ctx.command is not None and ctx.command.qualified_name in UWU_ERROR_COMMANDS:
            return owo_ify(msg)
        return msg

    @override
    async def on_command_error(self, ctx : Context, error : commands.CommandError):
        http_error = None
        if isinstance(error, discord.HTTPException):
            http_error = error
        elif isinstance(error, (commands.CommandInvokeError, commands.HybridCommandError)):
            unwrapped = self._unwrap_invoke_error(error)
            if isinstance(unwrapped, discord.HTTPException):
                http_error = unwrapped

        if http_error is not None and http_error.status == 429:
            logging.warning("Discord rate limit hit (429) in command error handler; skipping ctx.send")
            return

        # Unknown interaction (10062) — the interaction already died (e.g. a
        # slow hybrid command outran the 3s ack window), so any further
        # ctx.send() attempt below to report the error would just raise the
        # same NotFound a second time instead of reporting anything useful.
        if isinstance(http_error, discord.NotFound) and http_error.code == 10062:
            logging.warning("Unknown interaction (10062) in command error handler; skipping ctx.send")
            return

        if isinstance(error, commands.CommandNotFound):
            logging.debug(f"command not found {ctx.message.content} (by {ctx.author})")
            return
        if isinstance(error, ExternalGuildBlocked):
            await self.notify_external_block(ctx)
            return
        if isinstance(error, commands.MaxConcurrencyReached):
            _ = await ctx.send(self._uwuify_error(ctx, "Too many people running this command at a time"))
            return
        if isinstance(error, (commands.CommandInvokeError, commands.HybridCommandError)):
            real_error = self._unwrap_invoke_error(error)
            await self.report_exception(category="command", affected=ctx.command.qualified_name if ctx.command else "unknown", error=real_error)
            _ = await ctx.send(self._uwuify_error(ctx, f"{type(real_error).__name__}: {real_error}"))
            return
        if isinstance(error, commands.NotOwner):
            _ = await ctx.send(self._uwuify_error(ctx, "Sorry, you can't run that!"))
            if isinstance(ctx.channel, discord.DMChannel):
                logging.info(f"{ctx.author.display_name} is trying to run the owner-only command \"{ctx.message.content}\" in a DM")
            else:
                if ctx.guild is not None and isinstance(ctx.channel, SENDABLE_CHANNEL):
                    location = f"in \"{ctx.guild.name}: #{ctx.channel.name}\""
                else:
                    location = ""
                logging.info(f"{ctx.author.display_name} is trying to run the owner-only command \"{ctx.message.content}\" {location}")
            return
        if isinstance(error, commands.MemberNotFound) or isinstance(error, commands.UserNotFound):
            _ = await ctx.send(self._uwuify_error(ctx, "That's not a real person."))
            return
        if isinstance(error, commands.CommandOnCooldown):
            _ = await ctx.send(self._uwuify_error(ctx, f"You are on cooldown. Chill out for {error.retry_after}s"))
            return
        if isinstance(error, commands.MissingRequiredArgument):
            _ = await ctx.send(self._uwuify_error(ctx, f"Missing argument {error.param}"))
            return
        # NotOwner is a CheckFailure subclass but is already handled above
        # with its own message/logging, so this only catches the rest —
        # has_permissions/has_role/custom checks failing is an expected user
        # mistake, not a bug worth paging the error channel over.
        if isinstance(error, commands.CheckFailure):
            _ = await ctx.send(self._uwuify_error(ctx, "You don't have permission to use this command."))
            return

        if isinstance(ctx.channel, discord.DMChannel):
            logging.error(f"{type(error).__name__}: {error} on command \"{ctx.message.content}\" from \"{ctx.author.display_name}\" in a DM")
        else:
            if ctx.guild is not None and isinstance(ctx.channel, SENDABLE_CHANNEL):
                location = f"in \"{ctx.guild.name}: #{ctx.channel.name}\""
            else:
                location = ""
            logging.error(f"{type(error).__name__}: {error} on command \"{ctx.message.content}\" from \"{ctx.author.display_name}\" {location}")
        await self.report_exception(category="command", affected=ctx.command.qualified_name if ctx.command else "unknown", error=error)
        _ = await ctx.send(self._uwuify_error(ctx, f"Error - {type(error).__name__}: {error}"))


#============================================
#Bot Initialization
#============================================

description = '''Terrier Bot'''

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

def prefix_for(bot : TerrierBot, guild : discord.Guild | None):
    if guild:
        return bot.prefixes.get(guild.id, "=")
    else:
        return "="

def command_prefix(bot : TerrierBot, msg : discord.Message):
    return commands.when_mentioned_or(prefix_for(bot, msg.guild))(bot, msg)
bot = TerrierBot(
    command_prefix=command_prefix,
    description=description,
    intents=intents,
    # Safe global default: any cog that omits explicit allowed_mentions will still
    # suppress @everyone and role pings while preserving user mentions.
    allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
)

bot.help_command = None


@bot.check
async def _external_guild_check(ctx: Context) -> bool:
    """Backstop for the guild lockdown: process_commands and the command tree
    already stop non-allowlisted commands outside the protected guilds before
    they get here, but anything that invokes a command another way still hits
    this (bot checks also run for hybrid commands invoked as slash commands)."""
    if ctx.command is None:
        return True
    guild_id = ctx.interaction.guild_id if ctx.interaction is not None else (ctx.guild.id if ctx.guild is not None else None)
    root = ctx.command.root_parent or ctx.command
    if external_command_allowed(guild_id, root.name):
        return True
    raise ExternalGuildBlocked(EXTERNAL_BLOCK_MESSAGE)



async def _send_app_command_reply(interaction: discord.Interaction, msg: str) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        pass


def _uwuify_app_error(interaction: discord.Interaction, msg: str) -> str:
    """Same as TerrierBot._uwuify_error, but for the slash-command error
    path — errors from /uwu and /troll should look the part."""
    command = interaction.command
    if command is not None and command.qualified_name in UWU_ERROR_COMMANDS:
        return owo_ify(msg)
    return msg


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    # CommandOnCooldown is a CheckFailure subclass on the app_commands side,
    # so it's checked first for its own retry_after-based message; anything
    # else under CheckFailure (has_permissions/has_role/custom checks failing)
    # is an expected user mistake, not a bug worth paging the error channel
    # over — most commands already have their own local .error handler for
    # this, but this is the safety net for ones that don't.
    if isinstance(error, app_commands.CommandOnCooldown):
        await _send_app_command_reply(interaction, _uwuify_app_error(interaction, f"You're on cooldown. Try again in {error.retry_after:.0f}s."))
        return
    if isinstance(error, app_commands.CheckFailure):
        await _send_app_command_reply(interaction, _uwuify_app_error(interaction, "You don't have permission to use this command."))
        return

    msg = (
        f"{type(error.original).__name__}: {error.original}"
        if isinstance(error, app_commands.CommandInvokeError)
        else str(error)
    )
    logging.error("App command error: %s", error)
    underlying_error: BaseException = error.original if isinstance(error, app_commands.CommandInvokeError) else error
    await bot.report_exception(
        category="app_command",
        affected=interaction.command.qualified_name if interaction.command else "unknown",
        error=underlying_error,
    )
    await _send_app_command_reply(interaction, _uwuify_app_error(interaction, msg))


@bot.tree.command(name="status", description="Show TerrierBot runtime status.")
async def status_command(interaction: discord.Interaction) -> None:
    if not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return

    has_status_role = any(role.id == STATUS_ROLE_ID for role in interaction.user.roles)
    if not has_status_role:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    # Defer immediately — _fetch_uptime_ratios() below makes an external API call
    # that can take longer than Discord's 3-second initial-response window.
    await interaction.response.defer(ephemeral=True)

    loaded = sorted(name.removeprefix("cogs.").removesuffix("Cog") for name in bot.extensions.keys())
    loaded_display = ", ".join(loaded) if loaded else "none"

    recent_errors = bot._recent_errors[-5:]
    if recent_errors:
        recent_lines = [
            f"[{entry['timestamp']}] {entry['category']} ({entry['affected']}): {entry['error']}"
            for entry in reversed(recent_errors)
        ]
        recent_display = "\n".join(recent_lines)
    else:
        recent_display = "No recent errors in this runtime."

    uptime_ratios = await _fetch_uptime_ratios()
    if uptime_ratios:
        uptime_display = (
            f"24h: {uptime_ratios['24h']}%  •  "
            f"7d: {uptime_ratios['7d']}%  •  "
            f"30d: {uptime_ratios['30d']}%"
        )
    else:
        uptime_display = "Unavailable"

    embed = discord.Embed(
        title="TerrierBot Status",
        color=discord.Color.blurple(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Uptime (this run)", value=bot._uptime_string(), inline=False)
    embed.add_field(name="Uptime % (UptimeRobot)", value=uptime_display, inline=False)
    embed.add_field(name="Git Commit", value=bot._commit_hash, inline=True)
    embed.add_field(name="Python", value=sys.version.split()[0], inline=True)
    embed.add_field(
        name="Last Restart (ET)",
        value=bot._started_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M:%S %Z"),
        inline=False,
    )
    embed.add_field(name="Loaded Cogs", value=loaded_display[:1024], inline=False)
    embed.add_field(name="Recent Errors", value=(recent_display[:1021] + "...") if len(recent_display) > 1024 else recent_display, inline=False)

    await interaction.followup.send(embed=embed, ephemeral=True)


#============================================
#Utility
#============================================

@bot.command()
@commands.is_owner()
async def sync(ctx: Context):
    """Sync slash commands to this server. (Owner only)"""
    assert ctx.guild is not None
    bot.prepare_guild_commands(ctx.guild)
    synced = await bot.tree.sync(guild=ctx.guild)
    await bot._sync_user_install_commands()  # pyright: ignore[reportPrivateUsage]
    await ctx.send(f"Synced {len(synced)} slash command(s) to this server.")

@bot.command()
@commands.is_owner()
async def disconnect(ctx : Context):
    """Shut down TerrierBot. (Owner only)"""
    _ = await ctx.send("Bye!")
    await bot.close()

@bot.command()
@commands.is_owner()
async def delete(ctx : Context):
    """Delete the bot's most recent message in this channel. (Owner only)"""
    msg = await discord.utils.get(ctx.channel.history(), author=bot.user)
    if msg is None:
        error_msg = await ctx.send("I've never spoken here!")
        await error_msg.delete(delay=3)
        return
    await msg.delete()
    if ctx.guild is not None and ctx.channel.permissions_for(ctx.guild.me).manage_messages:
        await ctx.message.delete()

SENDABLE_CHANNEL = (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.Thread, discord.GroupChannel, discord.DMChannel)


#============================================
#Cog Management
#============================================

@bot.group()
@commands.is_owner()
async def cog(ctx : Context):
    """Manage cogs: load, unload, reload, and list. (Owner only)"""
    if ctx.invoked_subcommand is None:
        _ = await ctx.send("Invalid cog command")

@cog.command(name="load")
async def loadCog(ctx : Context, cogName : str):
    """Load a cog by name, like: =cog load members."""
    full = (cogName if cogName.endswith("Cog") else cogName + "Cog")
    module_name = "cogs." + full
    try:
        await bot.load_extension(module_name)
    except commands.ExtensionError as exc:
        _ = await ctx.send(f"Couldn't load cog \"{cogName}\": {exc}")
        return
    except Exception as exc:
        await bot.report_exception(category="cog_load", affected=module_name, error=exc)
        raise
    logging.info("Loaded Cog \"{}\"".format(cogName))
    _ = await ctx.send("Loaded Cog \"{}\"".format(cogName))

@cog.command(name="unload")
async def unloadCog(ctx : Context, cogName : str):
    """Unload a cog by name, like: =cog unload members."""
    full = (cogName if cogName.endswith("Cog") else cogName + "Cog")
    module_name = "cogs." + full
    try:
        await bot.unload_extension(module_name)
    except commands.ExtensionError as exc:
        _ = await ctx.send(f"Couldn't unload cog \"{cogName}\": {exc}")
        return
    except Exception as exc:
        await bot.report_exception(category="cog_unload", affected=module_name, error=exc)
        raise
    logging.info("Unloaded Cog \"{}\"".format(cogName))
    _ = await ctx.send("Unloaded Cog \"{}\"".format(cogName))

@cog.command(name="reload")
async def reloadCog(ctx : Context, cogName : str):
    """Reload a cog by name, like: =cog reload members."""
    full = (cogName if cogName.endswith("Cog") else cogName + "Cog")
    module_name = "cogs." + full
    try:
        await bot.reload_extension(module_name)
    except commands.ExtensionError as exc:
        _ = await ctx.send(f"Couldn't reload cog \"{cogName}\": {exc}")
        return
    except Exception as exc:
        await bot.report_exception(category="cog_reload", affected=module_name, error=exc)
        raise
    logging.info("Reloaded Cog \"{}\"".format(cogName))
    _ = await ctx.send("Reloaded Cog \"{}\"".format(cogName))

@cog.command(name="list")
async def listCogs(ctx : Context):
    """Show loaded and unloaded cogs."""
    loadedCogs = list(map(lambda x: x.removeprefix("cogs.").split("Cog")[0], bot.extensions.keys()))
    _ = await ctx.send(
        "**Loaded Cogs:**\n{}\n**Unloaded Cogs:**\n{}".format(
            "\n".join(loadedCogs), "\n".join([x for x in cogList if x not in loadedCogs])
        )
    )
    
#============================================
#Make bot go
#============================================
cogList = ["utility.test", "community.hello", "community.goodbye", "community.love", "community.boost", "community.positivity", "utility.members", "campus.end", "campus.start", "community.banner", "community.reaction", "campus.rmp", "campus.class", "utility.embed", "community.starboard", "community.towoken", "campus.club", "campus.mbta", "campus.weather", "moderation.scamImage", "community.feedback", "community.rolePing", "community.troll", "moderation.warnings", "community.roleboost", "moderation.ticket", "community.lockin", "logging.joinLeave", "logging.memberLog", "logging.serverLog", "logging.messageLog", "logging.modLog", "community.leavePolitics", "community.joinPolitics", "moderation.modvote", "moderation.lockdown", "logging.caseLog", "moderation.modCommands", "moderation.purge", "moderation.timeout", "moderation.ban", "moderation.kick", "moderation.kickPolitics", "moderation.snitch", "community.reactionRole", "moderation.appealServer", "moderation.warnAppeal", "moderation.hardmute", "community.birthday", "community.classChat", "moderation.automodWarn", "moderation.unserious", "community.squadPing", "logging.modQueueReminder", "utility.help", "moderation.modTracker", "community.rule", "moderation.deleteUserData", "moderation.viewEdits", "moderation.modLockin", "community.pollee", "campus.emergency", "moderation.export", "community.bean", "utility.reminder", "moderation.exportUserMessages", "moderation.exportAll", "community.thankful", "community.advent", "campus.dining", "community.quote", "community.coinflip", "community.admit", "community.resolution"]
defaultCogs = ["utility.test", "community.hello", "community.goodbye", "community.love", "community.boost", "community.positivity", "utility.members", "community.banner", "community.reaction", "campus.rmp", "campus.class", "utility.embed", "community.starboard", "community.towoken", "campus.club", "campus.mbta", "campus.weather", "moderation.scamImage", "community.feedback", "community.rolePing", "community.troll", "moderation.warnings", "community.roleboost", "moderation.ticket", "community.lockin", "logging.joinLeave", "logging.memberLog", "logging.serverLog", "logging.messageLog", "logging.modLog", "community.leavePolitics", "community.joinPolitics", "moderation.modvote", "moderation.lockdown", "logging.caseLog", "moderation.modCommands", "moderation.purge", "moderation.timeout", "moderation.ban", "moderation.kick", "moderation.kickPolitics", "moderation.snitch", "community.reactionRole", "moderation.appealServer", "moderation.warnAppeal", "moderation.hardmute", "community.birthday", "community.classChat", "moderation.automodWarn", "moderation.unserious", "community.squadPing", "logging.modQueueReminder", "utility.help","moderation.modTracker", "community.rule", "moderation.deleteUserData", "moderation.viewEdits", "moderation.modLockin", "community.pollee", "campus.emergency", "moderation.export", "community.bean", "utility.reminder", "moderation.exportUserMessages", "moderation.exportAll", "community.thankful", "community.advent", "campus.dining", "community.quote", "community.coinflip", "community.resolution"]


def _get_token() -> str:
    token = os.environ.get("DISCORD_TOKEN")
    if token:
        return token
    with open("token.txt") as f:
        return f.read().strip()


def _get_reload_secret() -> str | None:
    secret = os.environ.get("RELOAD_SECRET")
    if secret:
        return secret
    try:
        with open("reload_secret.txt") as f:
            return f.read().strip()
    except OSError:
        return None


def _get_uptimerobot_key() -> str | None:
    key = os.environ.get("UPTIMEROBOT_API_KEY")
    if key:
        return key
    try:
        with open("uptimerobot_key.txt") as f:
            return f.read().strip()
    except OSError:
        return None


async def _fetch_uptime_ratios() -> dict[str, str] | None:
    """Returns {'24h': '99.98', '7d': '99.50', '30d': '98.00'} or None on any failure."""
    api_key = _get_uptimerobot_key()
    if not api_key:
        return None

    payload = {
        "api_key": api_key,
        "format": "json",
        "custom_uptime_ratios": "1-7-30",
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(UPTIMEROBOT_API_URL, data=payload, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
    except Exception:
        logging.exception("Failed to fetch UptimeRobot data")
        return None

    if data.get("stat") != "ok":
        return None

    monitors = data.get("monitors", [])
    target = None
    for m in monitors:
        if UPTIMEROBOT_MONITOR_URL_FRAGMENT in m.get("url", ""):
            target = m
            break
    if target is None and monitors:
        target = monitors[0]  # fall back to first monitor if URL match fails
    if target is None:
        return None

    ratios = target.get("custom_uptime_ratio", "")
    parts = ratios.split("-")
    if len(parts) != 3:
        return None

    return {"24h": parts[0], "7d": parts[1], "30d": parts[2]}


async def main():
    async with bot:
        await bot.start(_get_token())

def run_web_server(stop_event: threading.Event, bot_loop: asyncio.AbstractEventLoop) -> None:
    app = Flask(__name__)
    reload_secret = _get_reload_secret()

    @app.route("/")
    def index():
        ready = bot.is_ready()
        return jsonify(latency=bot.latency), (200 if ready else 503)

    @app.route("/reload/<path:cog_name>", methods=["POST"])
    def reload_cog(cog_name: str):
        from flask import request
        if not reload_secret or request.headers.get("X-Reload-Secret") != reload_secret:
            return "Unauthorized", 401

        dotted = cog_name.replace("/", ".")
        full = dotted if dotted.endswith("Cog") else dotted + "Cog"
        module_name = "cogs." + full
        if module_name not in bot.extensions:
            return f"Cog {module_name} not currently loaded", 404

        future = asyncio.run_coroutine_threadsafe(bot.reload_extension(module_name), bot_loop)
        try:
            future.result(timeout=15)
        except Exception as e:
            logging.error(f"Reload of {module_name} failed: {e}")
            return f"Reload failed: {e}", 500

        logging.info(f"Hot-reloaded cog {module_name} via deploy webhook")
        return f"Reloaded {module_name}", 200

    port = int(os.environ.get("PORT", 8080))
    server = make_server("0.0.0.0", port, app)
    server.timeout = 1
    while not stop_event.is_set():
        server.handle_request()
    server.server_close()


async def run_services() -> None:
    loop = asyncio.get_running_loop()

    def _loop_exception_handler(loop: asyncio.AbstractEventLoop, context: dict[str, object]) -> None:
        err = context.get("exception")
        if isinstance(err, BaseException):
            loop.create_task(bot.report_exception(category="asyncio", affected="event_loop", error=err))
            return

        msg = str(context.get("message", "Unknown asyncio exception"))
        loop.create_task(
            bot.report_exception(
                category="asyncio",
                affected="event_loop",
                error=RuntimeError(msg),
            )
        )

    loop.set_exception_handler(_loop_exception_handler)

    stop_event = threading.Event()
    web_task = asyncio.create_task(asyncio.to_thread(run_web_server, stop_event, loop))
    try:
        await main()
    except Exception as exc:
        await bot.report_exception(category="startup", affected="run_services", error=exc)
        raise
    finally:
        stop_event.set()
        await web_task


if __name__ == "__main__":
    def _global_excepthook(exc_type: type[BaseException], exc_value: BaseException, exc_tb: object) -> None:
        logging.critical("Uncaught top-level exception", exc_info=(exc_type, exc_value, exc_tb))

    def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
        logging.critical(
            "Uncaught thread exception in %s",
            args.thread.name if args.thread else "unknown",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _global_excepthook
    threading.excepthook = _thread_excepthook
    asyncio.run(run_services())
    