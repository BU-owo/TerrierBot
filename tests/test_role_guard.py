"""Role grants must respect the hierarchy of the person asking, not the bot's."""
import asyncio
import sys
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from discord.ext import commands

# The cogs only need these names from bot.py; importing the real one starts the bot.
if "bot" not in sys.modules:
    stub = types.ModuleType("bot")
    stub.TerrierBot = commands.Bot
    stub.Context = commands.Context
    sys.modules["bot"] = stub

from cogs.community.reactionRoleCog import ReactionRoleCog, RoleButtonView  # noqa: E402
from cogs.community.roleboostCog import BOOST_ROLE_ID, RoleBoostCog  # noqa: E402
from cogs.community.roleGuard import cannot_grant_reason  # noqa: E402
from cogs.logging.logConfig import MOD_ROLE_ID  # noqa: E402

HARDMUTE = 1441111071715758171
P = discord.Permissions


class Guild:
    id = 1
    owner_id = 99

    def __init__(self):
        self.channels = []
        self._roles = {}
        self.default_role = self.add(1, 0)
        self.me = SimpleNamespace(id=50, top_role=self.add(500, 50))

    def add(self, id, position, perms=P.none()):
        role = discord.Role(guild=self, state=None, data={
            "id": id, "name": f"r{id}", "position": position,
            "permissions": str(perms.value), "colors": {"primary_color": 0},
        })
        self._roles[id] = role
        return role

    def get_role(self, id):
        return self._roles.get(id)


@pytest.fixture
def guild():
    return Guild()


def member(top, id=7, roles=()):
    return SimpleNamespace(id=id, top_role=top, roles=[top, *roles], mention=f"<@{id}>",
                           display_name="x", add_roles=AsyncMock(), remove_roles=AsyncMock())


def interaction(guild, user):
    return SimpleNamespace(guild=guild, user=user, channel=SimpleNamespace(send=AsyncMock()),
                           response=SimpleNamespace(send_message=AsyncMock()))


def channel(role, **perms):
    ow = discord.PermissionOverwrite(**perms)
    return SimpleNamespace(mention="#c", overwrites_for=lambda r: ow if r == role else discord.PermissionOverwrite())


def test_hierarchy(guild):
    actor = member(guild.add(10, 10))
    assert cannot_grant_reason(actor, guild.add(11, 5)) is None
    assert cannot_grant_reason(actor, guild.add(12, 20))
    assert cannot_grant_reason(actor, actor.top_role)
    owner = member(guild.default_role, id=Guild.owner_id)
    assert cannot_grant_reason(owner, guild.get_role(12)) is None
    assert cannot_grant_reason(owner, guild.add(13, 60))  # above the bot


def test_powerful_roles_refused(guild):
    owner = member(guild.default_role, id=Guild.owner_id)
    assert cannot_grant_reason(owner, guild.add(20, 5, P(manage_messages=True)))
    assert cannot_grant_reason(owner, guild.add(MOD_ROLE_ID, 5))
    role = guild.add(21, 5)
    guild.channels = [channel(role, view_channel=True)]
    assert cannot_grant_reason(owner, role) is None
    guild.channels = [channel(role, manage_messages=True)]
    assert cannot_grant_reason(owner, role)


def test_permissions_shared_with_everyone_are_ignored(guild):
    everyone = guild.add(1, 0, P(mention_everyone=True))
    guild.default_role = everyone
    actor = member(guild.add(10, 10))
    assert cannot_grant_reason(actor, guild.add(20, 5, P(mention_everyone=True))) is None


@pytest.mark.parametrize("position,saved", [(20, False), (5, True)])
def test_addreactionrole(guild, position, saved):
    cog = SimpleNamespace(presets={}, _save_presets=lambda: None,
                          bot=SimpleNamespace(emojis=[], add_view=lambda v: None))
    itx = interaction(guild, member(guild.add(10, 10)))

    async def go():
        await ReactionRoleCog.addreactionrole.callback(cog, itx, "n", "t", "d", guild.add(30, position), "😀")
    asyncio.run(go())
    assert ("n" in cog.presets) is saved


@pytest.mark.parametrize("position,posted", [(20, False), (5, True)])
def test_reactionrole_posting(guild, position, posted):
    role = guild.add(30, position)
    cog = SimpleNamespace(presets={"n": {"role_id": role.id, "emoji": "😀", "title": "t", "description": "d"}})
    itx = interaction(guild, member(guild.add(10, 10)))
    asyncio.run(ReactionRoleCog.reactionrole.callback(cog, itx, "n"))
    assert itx.channel.send.called is posted


def click(guild, role, user, add):
    async def go():
        await RoleButtonView({"role_id": role.id, "emoji": "😀"})._update(interaction(guild, user), add=add)
    asyncio.run(go())


def test_button_clicks(guild):
    safe = guild.add(40, 5)
    user = member(guild.default_role)
    click(guild, safe, user, True)
    user.add_roles.assert_awaited_once_with(safe)

    # Same posted button after the role was given staff permissions.
    strong = guild.add(40, 5, P(ban_members=True))
    user = member(guild.default_role)
    click(guild, strong, user, True)
    user.add_roles.assert_not_awaited()
    user = member(guild.default_role, roles=[strong])
    click(guild, strong, user, False)
    user.remove_roles.assert_awaited_once_with(strong)


def test_button_cannot_remove_hardmute(guild):
    mute = guild.add(HARDMUTE, 5)
    user = member(guild.default_role, roles=[mute])
    click(guild, mute, user, False)
    user.remove_roles.assert_not_awaited()


@pytest.mark.parametrize("position,granted", [(20, False), (5, True)])
def test_roleboost(guild, position, granted):
    mod = member(guild.add(MOD_ROLE_ID, 10))
    booster = member(guild.add(BOOST_ROLE_ID, 3), id=8)
    cog = SimpleNamespace(assignments={}, _save=lambda: None, _can_use_roleboost=lambda m: True,
                          _has_boost_role=lambda m: True)
    ctx = SimpleNamespace(author=mod, send=AsyncMock(), defer=AsyncMock())
    real, discord.Member = discord.Member, SimpleNamespace
    try:
        asyncio.run(RoleBoostCog.roleboost.callback(cog, ctx, booster, guild.add(60, position)))
    finally:
        discord.Member = real
    assert booster.add_roles.called is granted
    assert (booster.id in cog.assignments) is granted
