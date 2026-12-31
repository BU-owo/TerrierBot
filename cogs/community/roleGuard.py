"""Shared safety checks for commands that hand out a role someone picked.

The bot assigns roles with its OWN permissions, so Discord only checks the
bot's place in the role list, not the person who asked. These helpers put
that missing check back. Each returns a reason to refuse, or None if it's fine.
"""
from __future__ import annotations

from typing import Optional

import discord

from cogs.logging.logConfig import JUNIOR_MOD_ROLE_ID, MOD_ROLE_ID

# Roles the bot itself treats as special. They can be powerful (or, for
# hardmute, a punishment) even with no Discord permissions ticked on them.
RESERVED_ROLE_IDS = frozenset({
    MOD_ROLE_ID,
    JUNIOR_MOD_ROLE_ID,
    1548747637166055425,  # politics mod (kickPoliticsCog)
    1403879675679215827,  # pollee access (polleeCog)
    1441111071715758171,  # hardmute (hardmuteCog)
})

# Anything Discord counts as a staff-level permission, plus a few it doesn't.
_STAFF_PERMISSIONS = discord.Permissions.elevated() | discord.Permissions(
    mention_everyone=True,
    view_audit_log=True,
    manage_nicknames=True,
    manage_events=True,
    mute_members=True,
    deafen_members=True,
    move_members=True,
)


def unsafe_role_reason(role: discord.Role) -> Optional[str]:
    """Why [role] should never be handed out by a button or /roleboost."""
    if role.id in RESERVED_ROLE_IDS:
        return f"{role.mention} is a staff or moderation role, so I can't hand it out."

    # New roles start as a copy of @everyone's permissions, so only count
    # what this role adds on top.
    extra = role.permissions.value & ~role.guild.default_role.permissions.value
    if extra & _STAFF_PERMISSIONS.value:
        return f"{role.mention} has mod-type permissions, so I can't hand it out."

    for channel in role.guild.channels:
        allow, _ = channel.overwrites_for(role).pair()
        if allow.value & _STAFF_PERMISSIONS.value:
            return f"{role.mention} has mod-type permissions in {channel.mention}, so I can't hand it out."
    return None


def cannot_grant_reason(actor: discord.Member, role: discord.Role) -> Optional[str]:
    """Why [actor] can't have the bot hand out [role]. Same rule Discord uses
    for people: only roles below your own highest role, unless you're the owner."""
    if actor.id != role.guild.owner_id and role >= actor.top_role:
        return f"{role.mention} isn't below your highest role, so you can't hand it out."
    reason = unsafe_role_reason(role)
    if reason is not None:
        return reason
    if not role.is_assignable():
        return f"I can't assign {role.mention}. It's either above my own role or managed by Discord or another bot."
    return None
