import random
from pathlib import Path

import discord
from discord.ext import commands

from bot import Context, TerrierBot

COIN_DIR = Path(__file__).resolve().parents[2] / "assets" / "coinflip"
COIN_COLOR = discord.Color(0xCC0000)

TITLES = {
    "heads": "Heads!",
    "tails": "Tails!",
}


async def setup(bot: TerrierBot):
    await bot.add_cog(CoinflipCog(bot))


class CoinflipCog(commands.Cog, name="Coinflip", description="Flip a coin."):
    def __init__(self, bot: TerrierBot):
        self.bot: TerrierBot = bot

        print("Coinflip Cog Ready")

    @commands.hybrid_command(name="coinflip", aliases=["flip"], description="Flip a coin, heads or tails")
    async def coinflip(self, ctx: Context):
        side = random.choice(("heads", "tails"))
        title = TITLES[side]
        image_path = COIN_DIR / f"{side}.png"

        if not image_path.is_file():
            await ctx.send(f"🪙 {title}")
            return

        embed = discord.Embed(title=title, color=COIN_COLOR)
        embed.set_image(url=f"attachment://{side}.png")
        await ctx.send(embed=embed, file=discord.File(image_path, filename=f"{side}.png"))
