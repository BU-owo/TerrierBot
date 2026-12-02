"""Offline audit of TerrierBot's guild lockdown (PROTECTED_GUILD_IDS in
cogs/logging/logConfig.py). Not imported by the bot; nothing here runs in
production.

Loads every default cog without connecting to Discord, then drives the real
guard code (process_commands, the global check, the command tree's
interaction_check, dispatch, the INTERACTION_CREATE guard, and
prepare_guild_commands) with a fake non-protected guild and prints what is
ALLOWED vs BLOCKED. Exits 1 if anything is unclassified or unexpected.

    venv/bin/python scripts/check_guild_guard.py

Runs in a temp directory against a COPY of terrierbot.shelve, so loading the
cogs can't touch the real bot state.
"""
from __future__ import annotations

import asyncio
import inspect
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
_tmp = tempfile.mkdtemp(prefix="terrierbot_guard_check_")
for _name in os.listdir(REPO):
    if _name.startswith("terrierbot.shelve"):
        shutil.copy2(REPO / _name, Path(_tmp) / _name)
os.chdir(_tmp)
sys.path.insert(0, str(REPO))

import discord  # noqa: E402
from discord.ext import tasks  # noqa: E402

import bot as bot_module  # noqa: E402
from cogs.logging.logConfig import (  # noqa: E402
    EXTERNAL_ALLOWED_COMMANDS,
    GUARD_EXEMPT_APP_COMMANDS,
    MAIN_GUILD_ID,
    PROTECTED_GUILD_IDS,
)

EXT = 999_999_999_999_999_999  # stand-in for any non-protected guild
PROT = MAIN_GUILD_ID

bot = bot_module.bot
problems: list[str] = []
_uid = iter(range(10_000, 10**9))


def header(title: str) -> None:
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def no_pings(am: Any) -> bool:
    return isinstance(am, discord.AllowedMentions) and am.to_dict() == discord.AllowedMentions.none().to_dict()


def row(verdict: str, name: str, note: str = "") -> None:
    print(f"  {verdict:<10} {name}" + (f"   — {note}" if note else ""))


def bare(cls: type, **attrs: Any) -> Any:
    """Instance of a real discord.py class without running __init__."""
    obj = cls.__new__(cls)
    for key, value in attrs.items():
        object.__setattr__(obj, key, value)
    return obj


# ── 1. prefix commands ───────────────────────────────────────────────────────

async def check_prefix() -> set[str]:
    header("PREFIX COMMANDS (non-protected guild) — via TerrierBot.process_commands + global check")
    invoked: list[str] = []
    notices: list[str] = []
    current: dict[str, Any] = {}

    async def fake_get_context(message: Any, /, **_: Any) -> Any:
        return types.SimpleNamespace(command=current["cmd"], author=message.author, message=message, interaction=None, guild=message.guild)

    async def fake_invoke(ctx: Any) -> None:
        invoked.append(ctx.command.name)

    async def fake_notify(ctx: Any) -> None:
        notices.append(ctx.command.name)

    real = (bot.get_context, bot.invoke, bot.notify_external_block)
    bot.get_context, bot.invoke, bot.notify_external_block = fake_get_context, fake_invoke, fake_notify  # type: ignore[method-assign]
    allowed: set[str] = set()
    try:
        for cmd in sorted(bot.commands, key=lambda c: c.name):
            current["cmd"] = cmd
            invoked.clear(); notices.clear()
            msg = types.SimpleNamespace(author=types.SimpleNamespace(bot=False, id=next(_uid)), guild=types.SimpleNamespace(id=EXT))
            await bot.process_commands(msg)  # type: ignore[arg-type]
            ran = bool(invoked)
            ctx = types.SimpleNamespace(command=cmd, interaction=None, guild=types.SimpleNamespace(id=EXT))
            try:
                check_ok = await bot_module._external_guild_check(ctx)  # type: ignore[arg-type]
            except bot_module.ExternalGuildBlocked:
                check_ok = False
            if ran != check_ok:
                problems.append(f"prefix {cmd.name}: process_commands and global check disagree")
            kind = "hybrid" if hasattr(cmd, "app_command") and getattr(cmd, "app_command", None) else "prefix"
            if ran:
                allowed.add(cmd.name)
                row("ALLOWED", f"={cmd.name}", kind)
            else:
                row("BLOCKED", f"={cmd.name}", f"{kind}; reply notice sent: {bool(notices)}")

            # Protected guild and DM must still run everything.
            for gid in (PROT, None):
                invoked.clear()
                msg = types.SimpleNamespace(author=types.SimpleNamespace(bot=False, id=next(_uid)),
                                            guild=types.SimpleNamespace(id=gid) if gid else None)
                await bot.process_commands(msg)  # type: ignore[arg-type]
                if not invoked:
                    problems.append(f"prefix {cmd.name} did NOT run in {'protected guild' if gid else 'DM'}")

        # Cooldown: second use within the window is dropped silently.
        current["cmd"] = bot.get_command("mbta")
        invoked.clear(); notices.clear()
        uid = next(_uid)
        for _ in range(3):
            await bot.process_commands(types.SimpleNamespace(author=types.SimpleNamespace(bot=False, id=uid), guild=types.SimpleNamespace(id=EXT)))  # type: ignore[arg-type]
        print(f"\n  cooldown: =mbta x3 within 5s by one user in a non-protected guild -> ran {len(invoked)}x, notices {len(notices)}")
        if len(invoked) != 1 or notices:
            problems.append("per-user cooldown on prefix commands not working")
    finally:
        bot.get_context, bot.invoke, bot.notify_external_block = real  # type: ignore[method-assign]

    # Block-notice rate limit (the real notify_external_block, reply stubbed).
    replies: list[str] = []

    async def fake_reply(content: str, **kwargs: Any) -> None:
        if not no_pings(kwargs.get("allowed_mentions")):
            problems.append("block notice not sent with allowed_mentions none")
        replies.append(content)

    ctx = types.SimpleNamespace(interaction=None, author=types.SimpleNamespace(id=next(_uid)), message=types.SimpleNamespace(reply=fake_reply))
    for _ in range(5):
        await bot.notify_external_block(ctx)  # type: ignore[arg-type]
    print(f"  block notice: 5 blocked commands by one user in a row -> {len(replies)} reply: {replies[:1]}")
    if replies != [bot_module.EXTERNAL_BLOCK_MESSAGE]:
        problems.append("prefix block notice not rate limited to one / wrong text")
    return allowed


# ── 2. app commands + context menus ──────────────────────────────────────────

class _Resp:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def is_done(self) -> bool:
        return bool(self.sent)

    async def send_message(self, content: str, **kwargs: Any) -> None:
        self.sent.append((content, kwargs))


def fake_interaction(name: str, cmd_type: int, guild_id: int | None, itype: discord.InteractionType) -> Any:
    return types.SimpleNamespace(guild_id=guild_id, data={"name": name, "type": cmd_type}, type=itype,
                                 user=types.SimpleNamespace(id=next(_uid)), response=_Resp())


async def check_app() -> set[str]:
    header("APP COMMANDS + CONTEXT MENUS (non-protected guild) — via GuardedCommandTree.interaction_check")
    allowed: set[str] = set()
    tree = bot.tree
    for cmd in sorted(tree.get_commands(), key=lambda c: (type(c).__name__, c.name)):
        if isinstance(cmd, discord.app_commands.ContextMenu):
            cmd_type, label = cmd.type.value, f'context menu "{cmd.name}"'
        else:
            cmd_type, label = 1, f"/{cmd.name}"
        it = fake_interaction(cmd.name, cmd_type, EXT, discord.InteractionType.application_command)
        ok = await tree.interaction_check(it)  # type: ignore[arg-type]
        sent = it.response.sent
        if ok and cmd.name in GUARD_EXEMPT_APP_COMMANDS:
            row("EXEMPT", label, "user-install owner demo; not guild-synced")
        elif ok:
            allowed.add(cmd.name)
            row("ALLOWED", label)
        else:
            ephemeral = bool(sent) and sent[0][1].get("ephemeral") is True
            row("BLOCKED", label, f"ephemeral notice: {ephemeral}")
            if not (ephemeral and sent[0][0] == bot_module.EXTERNAL_BLOCK_MESSAGE and no_pings(sent[0][1].get("allowed_mentions"))):
                problems.append(f"{label}: blocked without the ephemeral block message")
        for gid in (PROT, None):
            it = fake_interaction(cmd.name, cmd_type, gid, discord.InteractionType.application_command)
            if not await tree.interaction_check(it):  # type: ignore[arg-type]
                problems.append(f"{label} blocked in {'protected guild' if gid else 'DM'}")
        it = fake_interaction(cmd.name, cmd_type, EXT, discord.InteractionType.autocomplete)
        if await tree.interaction_check(it) != (ok) or it.response.sent:  # type: ignore[arg-type]
            problems.append(f"{label}: autocomplete gating differs from the command")

    it_name = sorted(EXTERNAL_ALLOWED_COMMANDS)[0]
    uid_it = [fake_interaction(it_name, 1, EXT, discord.InteractionType.application_command) for _ in range(2)]
    uid_it[1].user = uid_it[0].user
    results = [await tree.interaction_check(i) for i in uid_it]  # type: ignore[arg-type]
    print(f"\n  cooldown: /{it_name} twice within 5s by one user -> {results} (second gets an ephemeral 'slow down')")
    if results != [True, False]:
        problems.append("per-user cooldown on slash commands not working")

    header("COMMAND SYNC — what prepare_guild_commands() stages for each guild")
    ext_obj, prot_obj = discord.Object(EXT), discord.Object(PROT)
    bot.prepare_guild_commands(ext_obj)
    staged = sorted(f"{'ctx:' if isinstance(c, discord.app_commands.ContextMenu) else '/'}{c.name}" for c in tree.get_commands(guild=ext_obj))
    print(f"  non-protected guild ({len(staged)}): {', '.join(staged)}")
    if {s.lstrip('/') for s in staged} != set(EXTERNAL_ALLOWED_COMMANDS):
        problems.append(f"non-protected sync set != allowlist: {staged}")
    bot.prepare_guild_commands(prot_obj)
    prot_staged = tree.get_commands(guild=prot_obj)
    print(f"  protected guild: {len(prot_staged)} commands (full set, minus user-install-only)")
    user_only = [c.name for c in bot._user_install_only_commands()]  # type: ignore[attr-defined]
    print(f"  global user-install-only (upserted globally, unchanged): {user_only}")
    return allowed


# ── 3. listeners ─────────────────────────────────────────────────────────────

def sample_args(event: str, gid: int | None) -> tuple[Any, ...] | None:
    """Real discord.py objects shaped like that event's arguments."""
    g = bare(discord.Guild, id=gid) if gid else None
    user = bare(discord.User, id=1)
    member = bare(discord.Member, guild=g)
    message = bare(discord.Message, guild=g)
    raw = {
        "raw_message_delete": discord.RawMessageDeleteEvent,
        "raw_bulk_message_delete": discord.RawBulkMessageDeleteEvent,
        "raw_message_edit": discord.RawMessageUpdateEvent,
        "raw_reaction_add": discord.RawReactionActionEvent,
        "raw_reaction_remove": discord.RawReactionActionEvent,
        "automod_action": discord.AutoModAction,
    }
    if event in raw:
        return (bare(raw[event], guild_id=gid),)
    if g is None and event not in ("message", "ready", "user_update"):
        return None
    table: dict[str, tuple[Any, ...]] = {
        "message": (message,),
        "member_join": (member,), "member_remove": (member,), "member_update": (member, member),
        "member_ban": (g, user), "member_unban": (g, user),
        "guild_channel_create": (bare(discord.TextChannel, guild=g),),
        "guild_channel_delete": (bare(discord.TextChannel, guild=g),),
        "guild_channel_update": (bare(discord.TextChannel, guild=g), bare(discord.TextChannel, guild=g)),
        "guild_role_create": (bare(discord.Role, guild=g),), "guild_role_delete": (bare(discord.Role, guild=g),),
        "guild_role_update": (bare(discord.Role, guild=g), bare(discord.Role, guild=g)),
        "guild_emojis_update": (g, [], []),
        "invite_create": (bare(discord.Invite, guild=g),), "invite_delete": (bare(discord.Invite, guild=g),),
        "command_completion": (bare(bot_module.GuardedContext, message=message, interaction=None),),
        "app_command_completion": (bare(discord.Interaction, guild_id=gid), None),
        "ready": (), "user_update": (user, user),
    }
    return table.get(event)


# Listeners that receive events with no guild in them, so dispatch can't filter
# them; each was audited by hand. The token must appear in the listener source.
GLOBAL_LISTENER_AUDIT = {
    ("JoinLeave", "on_ready"): ("MAIN_GUILD_ID", "only snapshots Terrier Hub's invites"),
    ("MemberLog", "on_user_update"): ("MAIN_GUILD_ID", "only logs if the user is in Terrier Hub, to a Terrier Hub channel"),
}


def check_listeners() -> None:
    header("COG LISTENERS (non-protected guild) — via TerrierBot.dispatch")
    scheduled: list[Any] = []
    real_schedule = bot._schedule_event
    bot._schedule_event = lambda coro, event_name, *a, **k: scheduled.append(coro)  # type: ignore[method-assign]
    core_seen: set[str] = set()
    try:
        for cog_name, cog in sorted(bot.cogs.items()):
            for method_name, func in cog.get_listeners():
                event = method_name.removeprefix("on_")
                label = f"{cog_name}.{func.__name__} ({method_name})"
                results: dict[str, bool | None] = {}
                for scope, gid in (("ext", EXT), ("prot", PROT), ("dm", None)):
                    args = sample_args(event, gid)
                    if args is None:
                        results[scope] = None
                        continue
                    scheduled.clear()
                    bot.dispatch(event, *args)
                    results[scope] = any(getattr(s, "__func__", s) is getattr(func, "__func__", func) for s in scheduled)
                    if scope == "ext" and event == "message":
                        core_seen.update(getattr(s, "__name__", "") for s in scheduled)
                if results["ext"] is None:
                    row("UNCLASSIFIED", label, "no sample args for this event — add one to the script")
                    problems.append(f"listener {label} unclassified")
                    continue
                if results["ext"]:
                    audit = GLOBAL_LISTENER_AUDIT.get((cog_name, method_name))
                    if audit and audit[0] in inspect.getsource(func):
                        row("GLOBAL", label, f"no guild in event; audited: {audit[1]}")
                    else:
                        row("UNCLASSIFIED", label, "runs for non-protected guilds and has no audit entry")
                        problems.append(f"listener {label} runs for non-protected guilds")
                else:
                    row("BLOCKED", label)
                if results["prot"] is False:
                    problems.append(f"listener {label} no longer runs for the protected guild")
                if results["dm"] is False:
                    problems.append(f"listener {label} no longer runs for DMs")
    finally:
        bot._schedule_event = real_schedule  # type: ignore[method-assign]
    print(f"\n  core handlers still dispatched for a non-protected guild message: {sorted(core_seen)}")
    if "on_message" not in core_seen:
        problems.append("TerrierBot.on_message not dispatched for non-protected guilds (prefix commands would break)")
    unknown = bot_module.cog_listeners_allowed("some_future_event", (bare(discord.User, id=1),))
    print(f"  unknown future event with no guild info -> cog listeners allowed: {unknown} (fail closed)")
    if unknown:
        problems.append("unknown events are not fail-closed")


# ── 4. components / modals ───────────────────────────────────────────────────

def interaction_payload(itype: int, custom_id: str, guild_id: int | None) -> dict[str, Any]:
    user = {"id": "1", "username": "u", "discriminator": "0", "avatar": None, "global_name": None}
    data: dict[str, Any] = {
        "id": "2", "application_id": "3", "type": itype, "token": "t", "version": 1,
        "channel_id": "4", "locale": "en-US", "app_permissions": "0", "entitlements": [],
        "authorizing_integration_owners": {}, "attachment_size_limit": 0,
        "data": {"custom_id": custom_id, "component_type": 2} if itype == 3 else {"custom_id": custom_id, "components": []},
    }
    if guild_id:
        data["guild_id"] = str(guild_id)
        data["member"] = {"user": user, "roles": [], "joined_at": None, "deaf": False, "mute": False, "flags": 0, "permissions": "0"}
    else:
        data["user"] = user
    return data


async def check_components() -> None:
    header("PERSISTENT VIEWS / DYNAMIC ITEMS / MODALS (non-protected guild) — via the INTERACTION_CREATE guard")
    samples: list[tuple[str, str, int]] = []
    for view in bot.persistent_views:
        for item in view.children:
            cid = getattr(item, "custom_id", None)
            if cid:
                samples.append((f"{type(view).__name__}: {cid}", cid, 3))
    store = bot._connection._view_store  # type: ignore[attr-defined]
    dyn_samples = {
        r"advent:(?P<kind>open|test):(?P<day>\d{1,2})": "advent:open:1",
        r"advent:demo:(?P<day>\d{1,2})": "advent:demo:1",
    }
    for pattern, item_cls in store._dynamic_items.items():
        sample = dyn_samples.get(pattern.pattern) or pattern.pattern.split("(")[0] + "1"
        samples.append((f"dynamic {item_cls.__name__}: {pattern.pattern}", sample, 3))
    from cogs.utility.reminderCog import CancelSelect
    sel = CancelSelect(bot.get_cog("Reminder"), [{"id": 1, "due": 0, "message": "x"}])  # type: ignore[arg-type]
    samples.append(("reminder CancelSelect (non-persistent, /remindercancel)", sel.custom_id, 3))
    samples.append(("any modal (e.g. feedback/appeal/thankful forms)", "feedbackcog:modal", 5))
    samples.append(("non-persistent view w/ auto custom_id (e.g. a paginator)", "4f3c2a1b0e9d8c7b6a5f4e3d2c1b0a99", 3))

    dispatched: list[str] = []
    notices: list[str] = []
    real_view, real_modal = store.dispatch_view, store.dispatch_modal
    real_notice = bot_module._send_ephemeral_notice
    store.dispatch_view = lambda ctype, cid, inter: dispatched.append(cid)
    store.dispatch_modal = lambda cid, inter, comps, resolved: dispatched.append(cid)

    async def fake_notice(inter: Any, msg: str) -> None:
        notices.append(msg)

    bot_module._send_ephemeral_notice = fake_notice  # type: ignore[assignment]
    parser = bot._connection.parsers["INTERACTION_CREATE"]  # type: ignore[attr-defined]
    try:
        for label, cid, itype in samples:
            results = {}
            for scope, gid in (("ext", EXT), ("prot", PROT), ("dm", None)):
                dispatched.clear(); notices.clear()
                parser(interaction_payload(itype, cid, gid))
                await asyncio.sleep(0)
                results[scope] = (bool(dispatched), list(notices))
            reached, notice = results["ext"]
            if reached:
                row("ALLOWED", label)
            else:
                row("BLOCKED", label, f"ephemeral notice: {notice == [bot_module.EXTERNAL_BLOCK_MESSAGE]}")
                if notice != [bot_module.EXTERNAL_BLOCK_MESSAGE]:
                    problems.append(f"component {label} blocked without notice")
            if not results["prot"][0] or not results["dm"][0]:
                problems.append(f"component {label} broken in protected guild or DM")
    finally:
        store.dispatch_view, store.dispatch_modal = real_view, real_modal
        bot_module._send_ephemeral_notice = real_notice  # type: ignore[assignment]


# ── 5. background tasks ──────────────────────────────────────────────────────

# (verdict, why, [(module-level function/method qualname to read, token that must appear)])
TASK_AUDIT: dict[str, tuple[str, str, list[tuple[str, str]]]] = {
    "Weather.daily_weather": ("FIXED", "posts only to WEATHER_ANNOUNCE_CHANNEL_ID (Terrier Hub)", [("daily_weather", "WEATHER_ANNOUNCE_CHANNEL_ID")]),
    "Start.morning_task": ("FIXED", "posts only to GENERAL_CHANNEL_ID (Terrier Hub)", [("_post_scheduled", "GENERAL_CHANNEL_ID")]),
    "Start.evening_task": ("FIXED", "posts only to GENERAL_CHANNEL_ID (Terrier Hub)", [("_post_scheduled", "GENERAL_CHANNEL_ID")]),
    "End.announcement_task": ("FIXED", "posts only to GENERAL_CHANNEL_ID (Terrier Hub)", [("announcement_task", "GENERAL_CHANNEL_ID")]),
    "End.hourly_task": ("FIXED", "posts only to GENERAL_CHANNEL_ID (Terrier Hub)", [("hourly_task", "GENERAL_CHANNEL_ID")]),
    "Banner.weekly_banner": ("GUARDED", "BANNER_CHANNELS + skips any channel not in a protected guild", [("weekly_banner", "is_restricted_guild")]),
    "Advent.scheduler": ("FIXED", "POST/UPLOAD channels are Terrier Hub's", [("_tick", "POST_CHANNEL_ID")]),
    "Birthday.birthday_task": ("FIXED", "only get_guild(MAIN_GUILD_ID)", [("_assign_todays_birthdays", "MAIN_GUILD_ID"), ("_remove_expired_holders", "MAIN_GUILD_ID")]),
    "LockinCog.check_lockins": ("GUARDED", "skips stored entries from non-protected guilds", [("check_lockins", "is_restricted_guild")]),
    "Positivity.tuesday_task": ("GUARDED", "state only; never re-enables a non-protected guild", [("_auto_enable_all", "is_restricted_guild")]),
    "ModQueueReminder.check_stale_items": ("GUARDED", "skips queue items outside protected guilds", [("check_stale_items", "is_restricted_guild")]),
    "ModVote.check_expired": ("GUARDED", "only closes votes from protected guilds", [("check_expired", "is_restricted_guild")]),
    "Ban._tempban_check": ("GUARDED", "never unbans in a non-protected guild", [("_tempban_check", "is_restricted_guild")]),
    "ModLockin.check_lockins": ("GUARDED", "skips stored entries from non-protected guilds", [("check_lockins", "is_restricted_guild")]),
    "ExportAll._save_loop": ("NO-DISCORD", "flushes Terrier Hub activity counts to the shelve", [("_save_loop", "self._save()")]),
    "Reminder.check_reminders": ("ALLOWED", "allowlisted /reminder: fires where it was set (one-user ping) + DM", [("_fire", "AllowedMentions(users=[user]")]),
}


def check_tasks() -> None:
    header("BACKGROUND TASKS (audited; source tokens verified)")
    for cog_name, cog in sorted(bot.cogs.items()):
        for attr_name, attr in vars(type(cog)).items():
            if not isinstance(attr, tasks.Loop):
                continue
            key = f"{cog_name}.{attr_name}"
            audit = TASK_AUDIT.get(key)
            if audit is None:
                row("UNCLASSIFIED", key, "new loop — audit it and add it to TASK_AUDIT")
                problems.append(f"task {key} unclassified")
                continue
            verdict, why, needs = audit
            missing = []
            for fn_name, token in needs:
                fn = getattr(type(cog), fn_name, None)
                fn = getattr(fn, "coro", fn)
                if fn is None or token not in inspect.getsource(fn):
                    missing.append(f"{fn_name}∌{token}")
            if missing:
                row("UNVERIFIED", key, f"audit token missing: {missing}")
                problems.append(f"task {key}: {missing}")
            else:
                row(verdict, key, why)
    print("\n  FIXED channel IDs (confirm these are Terrier Hub channels):")
    for mod, const in [("cogs.campus.weatherCog", "WEATHER_ANNOUNCE_CHANNEL_ID"), ("cogs.campus.startCog", "GENERAL_CHANNEL_ID"),
                       ("cogs.campus.endCog", "GENERAL_CHANNEL_ID"), ("cogs.community.adventCog", "POST_CHANNEL_ID"),
                       ("cogs.community.adventCog", "UPLOAD_CHANNEL_ID"), ("cogs.community.birthdayCog", "BIRTHDAY_ANNOUNCE_CHANNEL_ID"),
                       ("cogs.community.bannerCog", "BANNER_CHANNELS")]:
        print(f"    {mod}.{const} = {getattr(sys.modules[mod], const)}")


# ── 6. mention hardening ─────────────────────────────────────────────────────

async def check_mentions() -> None:
    header("MENTIONS — GuardedContext.send default (all prefix/hybrid output of allowed commands)")
    captured: list[Any] = []

    async def fake_send(self: Any, content: Any = None, **kwargs: Any) -> None:
        captured.append(kwargs.get("allowed_mentions"))

    real = discord.ext.commands.Context.send
    discord.ext.commands.Context.send = fake_send  # type: ignore[method-assign]
    try:
        for label, gid, explicit, expect_none in [
            ("non-protected guild, no allowed_mentions given", EXT, None, True),
            ("protected guild, no allowed_mentions given", PROT, None, False),
            ("DM, no allowed_mentions given", None, None, False),
        ]:
            captured.clear()
            g = bare(discord.Guild, id=gid) if gid else None
            ctx = bare(bot_module.GuardedContext, message=bare(discord.Message, guild=g), interaction=None)
            await ctx.send("@everyone <@1>", allowed_mentions=explicit)
            got_none = no_pings(captured[0])
            row("OK" if got_none == expect_none else "WRONG", label, f"pings suppressed: {got_none}")
            if got_none != expect_none:
                problems.append(f"GuardedContext.send: {label}")
    finally:
        discord.ext.commands.Context.send = real  # type: ignore[method-assign]
    from cogs.logging.logConfig import external_mentions
    print(f"  uwu repost mentions: non-protected -> {external_mentions(EXT, None).to_dict()}, protected -> bot default (users only)")  # type: ignore[union-attr]


async def main() -> int:
    await bot._async_setup_hook()  # loop + ready event, no network
    # Pretend to be logged in, so discord.Interaction(...) can be built offline.
    bot._connection.user = discord.ClientUser(  # type: ignore[attr-defined]
        state=bot._connection,  # type: ignore[attr-defined]
        data={"id": "42", "username": "TerrierBot", "discriminator": "0", "avatar": None, "global_name": None, "bot": True},  # type: ignore[typeddict-item]
    )
    failed = []
    # Every *Cog.py on disk, not just defaultCogs: the rest can still be
    # loaded at runtime with =cog load, so they get audited too.
    on_disk = sorted(str(p.relative_to(REPO / "cogs").with_suffix("")).replace("/", ".").removesuffix("Cog")
                     for p in (REPO / "cogs").glob("*/*Cog.py"))
    extra = [c for c in on_disk if c not in bot_module.defaultCogs]
    for cog in [*bot_module.defaultCogs, *extra]:
        try:
            await bot.load_extension(f"cogs.{cog}Cog")
        except Exception as exc:  # noqa: BLE001
            failed.append(f"{cog}: {type(exc).__name__}: {exc}")
    header(f"Loaded {len(bot.cogs)} cogs ({len(bot_module.defaultCogs)} default + not-default-but-loadable: {extra}); "
           f"protected = {sorted(PROTECTED_GUILD_IDS)}")
    for f in failed:
        row("NOT LOADED", f)
        problems.append(f"cog failed to load offline (not enumerated): {f}")

    prefix_allowed = await check_prefix()
    app_allowed = await check_app()
    check_listeners()
    await check_components()
    check_tasks()
    await check_mentions()

    header("SUMMARY")
    print(f"  allowed prefix commands ({len(prefix_allowed)}): {sorted(prefix_allowed)}")
    print(f"  allowed slash commands  ({len(app_allowed)}): {sorted(app_allowed)}")
    if prefix_allowed != set(EXTERNAL_ALLOWED_COMMANDS):
        problems.append(f"prefix allowed set != allowlist (diff {prefix_allowed ^ set(EXTERNAL_ALLOWED_COMMANDS)})")
    if app_allowed != set(EXTERNAL_ALLOWED_COMMANDS):
        problems.append(f"slash allowed set != allowlist (diff {app_allowed ^ set(EXTERNAL_ALLOWED_COMMANDS)})")
    if problems:
        print(f"\n  {len(problems)} PROBLEM(S):")
        for p in problems:
            print(f"   ✗ {p}")
    else:
        print("\n  ✓ exactly the 10 allowlisted commands are allowed; no unclassified listeners, tasks, or components")

    for t in asyncio.all_tasks():
        if t is not asyncio.current_task():
            t.cancel()
    return 1 if problems else 0


if __name__ == "__main__":
    code = asyncio.run(main())
    shutil.rmtree(_tmp, ignore_errors=True)
    sys.exit(code)
