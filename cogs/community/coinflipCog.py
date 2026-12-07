import io
import random
from functools import lru_cache
from pathlib import Path

import discord
from discord.ext import commands
from PIL import Image

from bot import Context, TerrierBot

COIN_DIR = Path(__file__).resolve().parents[2] / "assets" / "coinflip"
COIN_COLOR = discord.Color.gold()
# Source PNGs are 256x256; shrink so the coin doesn't dominate the chat.
COIN_SIZE = 128

TITLES = {
    "heads": "Heads!",
    "tails": "Tails!",
}


@lru_cache(maxsize=2)
def _coin_png(side: str) -> bytes:
    with Image.open(COIN_DIR / f"{side}.png") as img:
        small = img.convert("RGBA").resize((COIN_SIZE, COIN_SIZE), Image.LANCZOS)
    buf = io.BytesIO()
    small.save(buf, format="PNG")
    return buf.getvalue()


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

        try:
            png = _coin_png(side)
        except OSError:
            # Missing or unreadable image: still give them the result.
            await ctx.send(f"🪙 {title}")
            return

        embed = discord.Embed(title=title, color=COIN_COLOR)
        embed.set_image(url=f"attachment://{side}.png")
        await ctx.send(embed=embed, file=discord.File(io.BytesIO(png), filename=f"{side}.png"))
