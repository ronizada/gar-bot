from __future__ import annotations

from discord.ext import commands

from cogs.apreensoes.cog import ApreensoesCog
from cogs.apreensoes.views import ApreensaoPanelView


async def setup(bot: commands.Bot) -> None:
    bot.add_view(ApreensaoPanelView(bot))
    await bot.add_cog(ApreensoesCog(bot))
