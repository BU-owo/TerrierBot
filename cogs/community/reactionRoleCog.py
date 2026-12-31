import re
import shelve
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from bot import TerrierBot, Context
from ..logging.logConfig import MOD_ROLE_ID
from .roleGuard import RESERVED_ROLE_IDS, cannot_grant_reason, unsafe_role_reason

MESSAGE_LINK_PATTERN = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)"
)


def _is_mod(interaction: discord.Interaction) -> bool:
    return isinstance(interaction.user, discord.Member) and any(
        r.id == MOD_ROLE_ID for r in interaction.user.roles
    )

# Seed preset — only used the first time the bot ever runs with no shelve
# data yet. After that, self.presets (loaded from shelve) is the source of
# truth and this constant is ignored. The old "Freshmen" reaction-based
# preset has been dropped along with reaction-role support entirely.
_SEED_PRESETS = {
    "Scavenger": {
        "role_id": 1420106696222703636,
        "emoji": "<:e:1421470279355338813>",
        "title": "🔍 Scavenger Hunt Alerts",
        "description": (
            "Get alerted to our energy drink (and more) scavenger hunt hides! "
            "Celsius, Monster, Stickers, Dunkin, and more!\n\n"
            "**Use the buttons below to add or remove the role.**"
        ),
    },
}


class RoleButtonView(discord.ui.View):
    def __init__(self, data: dict):
        super().__init__(timeout=None)
        self.role_id: int = data["role_id"]
        emoji = discord.PartialEmoji.from_str(data["emoji"])
        add_button = discord.ui.Button(
            label="Add role",
            style=discord.ButtonStyle.success,
            emoji=emoji,
            custom_id=f"reactionrole:{self.role_id}:add",
        )
        add_button.callback = self._add
        remove_button = discord.ui.Button(
            label="Remove role",
            style=discord.ButtonStyle.secondary,
            custom_id=f"reactionrole:{self.role_id}:remove",
        )
        remove_button.callback = self._remove
        self.add_item(add_button)
        self.add_item(remove_button)


    async def _add(self, interaction: discord.Interaction):
        await self._update(interaction, add=True)

    async def _remove(self, interaction: discord.Interaction):
        await self._update(interaction, add=False)

    async def _update(self, interaction: discord.Interaction, add: bool):
        role = interaction.guild.get_role(self.role_id)
        if role is None:
            await interaction.response.send_message("That role no longer exists.", ephemeral=True)
            return

        # Checked on every click, since a role can gain permissions after its
        # buttons were posted. Removing is fine unless the role is reserved
        # (nobody should be able to click their way out of a hardmute).
        if (add or role.id in RESERVED_ROLE_IDS) and unsafe_role_reason(role) is not None:
            await interaction.response.send_message(
                f"The {role.mention} role can't be changed with a button right now. Please let a mod know.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        has_role = role in interaction.user.roles
        try:
            if add and has_role:
                message = f"You already have the {role.mention} role!"
            elif add:
                await interaction.user.add_roles(role)
                message = f"You now have the {role.mention} role!"
            elif has_role:
                await interaction.user.remove_roles(role)
                message = f"You removed the {role.mention} role."
            else:
                message = f"You don't have the {role.mention} role."
        except (discord.Forbidden, discord.HTTPException):
            message = "I couldn't update your role. Please let a mod know."

        await interaction.response.send_message(message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class EditPresetModal(discord.ui.Modal):
    """Pre-filled with the preset's current text so fixing a typo is a
    one-word change, and so the description can keep its line breaks
    (slash-command string options can't contain newlines)."""

    def __init__(self, cog: "ReactionRoleCog", preset: str, link_ids: Optional[tuple[int, int, int]]):
        super().__init__(title=f"Edit preset: {preset}"[:45])
        self.cog = cog
        self.preset = preset
        self.link_ids = link_ids
        data = cog.presets[preset]

        self.title_input = discord.ui.TextInput(
            label="Embed title", default=data.get("title") or "", max_length=256, required=False
        )
        self.description_input = discord.ui.TextInput(
            label="Embed description", style=discord.TextStyle.paragraph,
            default=data["description"], max_length=4000,
        )
        self.emoji_input = discord.ui.TextInput(
            label="Add-role button emoji", default=data["emoji"], max_length=100
        )
        self.add_item(self.title_input)
        self.add_item(self.description_input)
        self.add_item(self.emoji_input)

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog._apply_preset_edit(
            interaction,
            self.preset,
            self.link_ids,
            title=self.title_input.value.strip(),
            description=self.description_input.value,
            emoji=self.emoji_input.value.strip(),
        )


async def setup(bot: TerrierBot):
    await bot.add_cog(ReactionRoleCog(bot))


class ReactionRoleCog(commands.Cog, name="ReactionRole", description="Self-assignable button roles. Requires Manage Roles to configure."):
    def __init__(self, bot: TerrierBot):
        self.bot: TerrierBot = bot

        with shelve.open("terrierbot.shelve") as sh:
            self.presets: dict[str, dict] = sh.get("reactionrole_presets")
            if self.presets is None:
                self.presets = dict(_SEED_PRESETS)
                sh["reactionrole_presets"] = self.presets

        print("ReactionRole Cog Ready")

    async def cog_load(self) -> None:
        for data in self.presets.values():
            self.bot.add_view(RoleButtonView(data))

    def _save_presets(self) -> None:
        with shelve.open("terrierbot.shelve") as sh:
            sh["reactionrole_presets"] = self.presets

    async def _preset_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=name, value=name)
            for name in self.presets
            if current.lower() in name.lower()
        ][:25]

    @app_commands.command(name="reactionrole", description="Post a button role message from a preset.")
    @app_commands.describe(preset="Which preset message to post")
    @app_commands.autocomplete(preset=_preset_autocomplete)
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_roles=True)
    async def reactionrole(self, interaction: discord.Interaction, preset: str):
        data = self.presets.get(preset)
        if data is None:
            await interaction.response.send_message(f"No preset named `{preset}`.", ephemeral=True)
            return

        role = interaction.guild.get_role(data["role_id"])
        if role is None:
            await interaction.response.send_message("That preset's role no longer exists.", ephemeral=True)
            return
        reason = cannot_grant_reason(interaction.user, role)
        if reason is not None:
            await interaction.response.send_message(
                reason, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
            )
            return

        embed = discord.Embed(title=data.get("title"), description=data["description"], color=discord.Color.blurple())
        await interaction.channel.send(embed=embed, view=RoleButtonView(data))
        await interaction.response.send_message("Reaction role posted.", ephemeral=True)

    @app_commands.command(name="addreactionrole", description="Register a new button role preset (does not post it).")
    @app_commands.describe(
        name="Unique key for this preset, used with /reactionrole",
        title="Embed title",
        description="Embed description",
        role="Role granted/removed by the buttons",
        emoji="Emoji shown on the Add role button — normal or custom",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_roles=True)
    async def addreactionrole(
        self,
        interaction: discord.Interaction,
        name: str,
        title: str,
        description: str,
        role: discord.Role,
        emoji: str,
    ):
        if name in self.presets:
            await interaction.response.send_message(f"A preset named `{name}` already exists.", ephemeral=True)
            return

        reason = cannot_grant_reason(interaction.user, role)
        if reason is not None:
            await interaction.response.send_message(
                reason, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
            )
            return

        parsed_emoji = discord.PartialEmoji.from_str(emoji)
        # Custom emoji: validate it's actually usable by the bot (from_str will
        # happily parse a well-formed <:name:id> string even if the emoji
        # doesn't exist/isn't accessible).
        if parsed_emoji.id is not None and discord.utils.get(self.bot.emojis, id=parsed_emoji.id) is None:
            await interaction.response.send_message(
                "I can't find that custom emoji — make sure it's from a server I'm in.", ephemeral=True
            )
            return

        data = {
            "role_id": role.id,
            "emoji": str(parsed_emoji),
            "title": title,
            "description": description,
        }
        self.presets[name] = data
        self._save_presets()
        self.bot.add_view(RoleButtonView(data))

        await interaction.response.send_message(
            f"Registered preset `{name}`. Post it with `/reactionrole preset:{name}`.", ephemeral=True
        )

    @app_commands.command(
        name="editreactionrole",
        description="Edit a button role preset's text/emoji, and optionally an already-posted message (mod only).",
    )
    @app_commands.describe(
        preset="Which preset to edit",
        message_link="Link to a posted message for this preset to update too (right-click it → Copy Message Link)",
    )
    @app_commands.autocomplete(preset=_preset_autocomplete)
    @app_commands.guild_only()
    @app_commands.check(_is_mod)
    async def editreactionrole(
        self, interaction: discord.Interaction, preset: str, message_link: Optional[str] = None
    ):
        if preset not in self.presets:
            await interaction.response.send_message(f"No preset named `{preset}`.", ephemeral=True)
            return

        # Only the link's format is checked here — a modal has to be the
        # interaction's first response, so fetching the message waits until
        # the form is submitted.
        link_ids = None
        if message_link:
            match = MESSAGE_LINK_PATTERN.search(message_link)
            if match is None:
                await interaction.response.send_message(
                    "that doesn't look like a message link — right-click the message → **Copy Message Link**.",
                    ephemeral=True,
                )
                return
            link_ids = tuple(int(g) for g in match.groups())
            if link_ids[0] != interaction.guild_id:
                await interaction.response.send_message("that message isn't in this server.", ephemeral=True)
                return

        await interaction.response.send_modal(EditPresetModal(self, preset, link_ids))

    async def _apply_preset_edit(
        self,
        interaction: discord.Interaction,
        preset: str,
        link_ids: Optional[tuple[int, int, int]],
        *,
        title: str,
        description: str,
        emoji: str,
    ) -> None:
        data = self.presets.get(preset)
        if data is None:
            await interaction.response.send_message(f"preset `{preset}` no longer exists.", ephemeral=True)
            return

        parsed_emoji = discord.PartialEmoji.from_str(emoji)
        if parsed_emoji.id is not None and discord.utils.get(self.bot.emojis, id=parsed_emoji.id) is None:
            await interaction.response.send_message(
                "I can't find that custom emoji — make sure it's from a server I'm in. Nothing was changed.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)

        # role_id is deliberately not editable: the buttons' custom_ids are
        # built from it, so changing it would break every posted message.
        new_data = {**data, "title": title or None, "description": description, "emoji": str(parsed_emoji)}
        self.presets[preset] = new_data
        self._save_presets()
        # Re-register so the persistent view's button emoji matches on future posts.
        self.bot.add_view(RoleButtonView(new_data))

        if link_ids is None:
            await interaction.followup.send(
                f"updated preset `{preset}`. future `/reactionrole` posts will use the new text. "
                f"(already-posted messages weren't touched — rerun with `message_link` to fix one.)",
                ephemeral=True,
            )
            return

        _, channel_id, message_id = link_ids
        result = await self._edit_posted_message(interaction.guild, channel_id, message_id, new_data)
        await interaction.followup.send(f"updated preset `{preset}`. {result}", ephemeral=True)

    async def _edit_posted_message(
        self, guild: discord.Guild, channel_id: int, message_id: int, data: dict
    ) -> str:
        channel = guild.get_channel_or_thread(channel_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(channel_id)
            except discord.HTTPException:
                return "couldn't find that message's channel, so the posted message wasn't changed."
        try:
            message = await channel.fetch_message(message_id)
        except discord.HTTPException:
            return "couldn't find that message, so it wasn't changed."

        if message.author.id != self.bot.user.id:
            return "that message wasn't posted by me, so I can't edit it."

        # Make sure the link points at a message for THIS preset, not some
        # other bot post or a different preset's buttons.
        expected = f"reactionrole:{data['role_id']}:add"
        custom_ids = {
            getattr(child, "custom_id", None)
            for row in message.components
            for child in getattr(row, "children", [])
        }
        if expected not in custom_ids:
            return "that message isn't a post of this preset, so it wasn't changed."

        embed = discord.Embed(title=data.get("title"), description=data["description"], color=discord.Color.blurple())
        try:
            await message.edit(embed=embed, view=RoleButtonView(data))
        except discord.HTTPException:
            return "couldn't edit the posted message (missing permissions?)."
        return f"the posted message was fixed too: {message.jump_url}"
