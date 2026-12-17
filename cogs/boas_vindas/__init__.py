from __future__ import annotations

from discord.ext import commands

from cogs.boas_vindas.cog import BoasVindasCog


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BoasVindasCog(bot))
