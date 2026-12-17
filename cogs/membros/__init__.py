from __future__ import annotations

from discord.ext import commands

from cogs.membros.cog import MembrosCog
from cogs.membros.views import (
    AcceptMemberSyncButton,
    ApproveSolicitacaoButton,
    MembrosPanelView,
    RejectSolicitacaoButton,
    RevertMemberSyncButton,
    apply_member_discord_state,
)

__all__ = [
    "MembrosCog",
    "MembrosPanelView",
    "ApproveSolicitacaoButton",
    "RejectSolicitacaoButton",
    "RevertMemberSyncButton",
    "AcceptMemberSyncButton",
    "apply_member_discord_state",
    "setup",
]


async def setup(bot: commands.Bot) -> None:
    bot.add_view(MembrosPanelView(bot))
    bot.add_dynamic_items(
        ApproveSolicitacaoButton,
        RejectSolicitacaoButton,
        RevertMemberSyncButton,
        AcceptMemberSyncButton,
    )
    await bot.add_cog(MembrosCog(bot))
