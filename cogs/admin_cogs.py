from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from core.permissions import admin_only
from core.ui import build_notice_view


class AdminCogsCog(commands.Cog):
    """Gerenciamento dinâmico (hot-reload) de módulos/cogs para Administradores."""

    modulos_group = app_commands.Group(
        name="cog",
        description="Gerenciar módulos (cogs) do bot em tempo real (ADM)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _cog_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        discovered = self.bot.discover_cogs()  # type: ignore[attr-defined]
        lowered = current.lower()
        return [
            app_commands.Choice(name=ext.removeprefix("cogs."), value=ext.removeprefix("cogs."))
            for ext in discovered
            if lowered in ext.lower()
        ][:25]

    @modulos_group.command(name="listar", description="Lista todos os cogs disponíveis e seus status")
    @admin_only()
    async def listar(self, interaction: discord.Interaction) -> None:
        cfg = await self.bot.config_repo.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        discovered = self.bot.discover_cogs()  # type: ignore[attr-defined]
        loaded = set(self.bot.extensions.keys())

        lines: list[str] = []
        for ext in discovered:
            short = ext.removeprefix("cogs.")
            status = "● `Ativo`" if ext in loaded else "○ `Inativo`"
            lines.append(f"{status} · `{short}`")

        body = "\n".join(lines) if lines else "*Nenhum módulo encontrado na pasta `cogs/`.*"
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
            title="Módulos do bot",
            description=body,
            footer="Adicione novos módulos em cogs/ e carregue com /cog carregar.",
            accent_hex=cfg.cor_hex,
        )
        await interaction.response.send_message(view=view, ephemeral=True)

    @modulos_group.command(name="carregar", description="Carrega um módulo novo da pasta cogs/")
    @app_commands.describe(nome="Nome do módulo (ex.: apreensoes, boas_vindas, membros)")
    @app_commands.autocomplete(nome=_cog_autocomplete)
    @admin_only()
    async def carregar(self, interaction: discord.Interaction, nome: str) -> None:
        ext = f"cogs.{nome.removeprefix('cogs.')}"
        cfg = await self.bot.config_repo.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        try:
            await self.bot.load_extension(ext)
            await self.bot.sync_commands(interaction.guild)  # type: ignore[attr-defined]
            view = build_notice_view(
                eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
                title="Módulo carregado",
                description=f"O módulo `{nome}` foi carregado e os comandos foram sincronizados.",
                accent_hex=cfg.cor_hex,
            )
        except Exception as exc:
            view = build_notice_view(
                eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
                title="Erro ao carregar módulo",
                description=f"Não foi possível carregar `{nome}`:\n```py\n{exc}\n```",
                accent_hex=cfg.cor_hex,
            )
        await interaction.response.send_message(view=view, ephemeral=True)

    @modulos_group.command(name="recarregar", description="Recarrega um módulo sem reiniciar o bot")
    @app_commands.describe(nome="Nome do módulo a recarregar")
    @app_commands.autocomplete(nome=_cog_autocomplete)
    @admin_only()
    async def recarregar(self, interaction: discord.Interaction, nome: str) -> None:
        ext = f"cogs.{nome.removeprefix('cogs.')}"
        cfg = await self.bot.config_repo.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        try:
            await self.bot.reload_extension(ext)
            await self.bot.sync_commands(interaction.guild)  # type: ignore[attr-defined]
            view = build_notice_view(
                eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
                title="Módulo recarregado",
                description=f"O módulo `{nome}` foi recarregado com sucesso.",
                accent_hex=cfg.cor_hex,
            )
        except Exception as exc:
            view = build_notice_view(
                eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
                title="Erro ao recarregar módulo",
                description=f"Não foi possível recarregar `{nome}`:\n```py\n{exc}\n```",
                accent_hex=cfg.cor_hex,
            )
        await interaction.response.send_message(view=view, ephemeral=True)

    @modulos_group.command(name="descarregar", description="Descarrega um módulo ativo")
    @app_commands.describe(nome="Nome do módulo a descarregar")
    @app_commands.autocomplete(nome=_cog_autocomplete)
    @admin_only()
    async def descarregar(self, interaction: discord.Interaction, nome: str) -> None:
        short = nome.removeprefix("cogs.")
        cfg = await self.bot.config_repo.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        if short == "admin_cogs":
            view = build_notice_view(
                eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
                title="Ação bloqueada",
                description="O módulo `admin_cogs` não pode ser descarregado para manter o controle dos módulos.",
                accent_hex=cfg.cor_hex,
            )
            await interaction.response.send_message(view=view, ephemeral=True)
            return

        ext = f"cogs.{short}"
        try:
            await self.bot.unload_extension(ext)
            await self.bot.sync_commands(interaction.guild)  # type: ignore[attr-defined]
            view = build_notice_view(
                eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
                title="Módulo descarregado",
                description=f"O módulo `{short}` foi descarregado.",
                accent_hex=cfg.cor_hex,
            )
        except Exception as exc:
            view = build_notice_view(
                eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
                title="Erro ao descarregar módulo",
                description=f"Não foi possível descarregar `{short}`:\n```py\n{exc}\n```",
                accent_hex=cfg.cor_hex,
            )
        await interaction.response.send_message(view=view, ephemeral=True)

    @modulos_group.command(name="sincronizar", description="Ressincroniza todos os comandos no servidor")
    @admin_only()
    async def sincronizar(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = await self.bot.config_repo.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        count = await self.bot.sync_commands(interaction.guild)  # type: ignore[attr-defined]
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · ADMINISTRAÇÃO",
            title="Comandos sincronizados",
            description=f"`{count}` comando(s) sincronizado(s) no servidor.",
            accent_hex=cfg.cor_hex,
        )
        await interaction.followup.send(view=view, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AdminCogsCog(bot))
