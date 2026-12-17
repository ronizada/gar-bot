from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from cogs.boas_vindas.repo import BoasVindasRepository
from cogs.boas_vindas.views import build_welcome_config_view, build_welcome_view
from core.permissions import admin_only
from core.ui import (
    ALLOWED_MENTIONS_USERS_ONLY,
    build_notice_view,
    resolve_visual_assets,
)

logger = logging.getLogger(__name__)


class BoasVindasCog(commands.Cog):
    """Módulo plug-and-play de boas-vindas em Components V2 para novos integrantes."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.repo = BoasVindasRepository(bot.db)  # type: ignore[attr-defined]

    async def cog_load(self) -> None:
        await self.bot.db.init_db()  # type: ignore[attr-defined]

    # ---------- Helpers internos ----------

    async def _send_welcome_card(
        self,
        *,
        member: discord.Member,
        target_channel: discord.TextChannel | discord.Thread,
        is_preview: bool = False,
    ) -> discord.Message:
        guild = member.guild
        cfg = await self.bot.config_repo.get_config(guild.id)  # type: ignore[attr-defined]
        wcfg = await self.repo.get_config(guild.id)

        avatar_url = member.display_avatar.url if member.display_avatar else None
        logo_ref, banner_ref, files = resolve_visual_assets(
            cfg.logo_url,
            cfg.banner_url,
            include_logo=avatar_url is None,
            include_banner=wcfg.mostrar_banner,
        )
        thumbnail_ref = avatar_url or logo_ref

        view = build_welcome_view(
            member_id=member.id,
            member_mention=member.mention,
            member_name=member.display_name,
            guild_id=guild.id,
            guild_name=guild.name,
            member_count=guild.member_count or len(guild.members),
            welcome_cfg=wcfg,
            accent_hex=cfg.cor_hex,
            thumbnail_url=thumbnail_ref,
            banner_url=banner_ref,
            joined_at=member.joined_at,
            is_preview=is_preview,
        )
        return await target_channel.send(
            view=view,
            files=files,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )

    # ---------- Listener de Entrada ----------

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return

        guild = member.guild
        try:
            wcfg = await self.repo.get_config(guild.id)
        except Exception:
            logger.exception("Erro ao ler configuração de boas-vindas na guild %s", guild.id)
            return

        if not wcfg.ativo:
            return

        # Entrega cargo automático de entrada, se configurado
        if wcfg.cargo_auto_id:
            role = guild.get_role(wcfg.cargo_auto_id)
            if role is not None:
                try:
                    await member.add_roles(
                        role,
                        reason="G.A.R: cargo automático de entrada",
                    )
                except (discord.Forbidden, discord.HTTPException) as exc:
                    logger.warning(
                        "Não foi possível entregar cargo automático %s para %s (%s): %s",
                        wcfg.cargo_auto_id,
                        member.id,
                        guild.id,
                        exc,
                    )

        if not wcfg.canal_entrada_id:
            return

        channel = guild.get_channel_or_thread(wcfg.canal_entrada_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(wcfg.canal_entrada_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                channel = None

        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            logger.warning(
                "Canal de boas-vindas %s indisponível na guild %s.",
                wcfg.canal_entrada_id,
                guild.id,
            )
            return

        try:
            await self._send_welcome_card(member=member, target_channel=channel)
        except (discord.Forbidden, discord.HTTPException) as exc:
            logger.warning(
                "Erro ao enviar boas-vindas no canal %s (guild %s): %s",
                channel.id,
                guild.id,
                exc,
            )

    # ---------- Comandos ADM /configurar-entrada e /testar-entrada ----------

    @app_commands.command(
        name="configurar-entrada",
        description="Configura ou consulta as boas-vindas automáticas do servidor (ADM)",
    )
    @app_commands.describe(
        canal_entrada="Canal onde a mensagem de boas-vindas será enviada (ex.: #entrada)",
        canal_registro="Canal de registro vinculado ao botão 'Ir para registro' (ex.: #registro)",
        limpar_canal_registro="Remove o vínculo e o botão para o canal de registro",
        cargo_auto="Cargo opcional entregue automaticamente ao entrar no servidor",
        limpar_cargo_auto="Remove o cargo automático de entrada",
        mensagem="Texto personalizado (aceita {membro}, {nome}, {servidor}, {registro}, {total})",
        resetar_mensagem="Restaura a mensagem padrão oficial do G.A.R.",
        mostrar_banner="Exibe ou oculta o banner na mensagem de boas-vindas",
        ativo="Ativa ou desativa o envio automático de boas-vindas",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @admin_only()
    async def configurar_entrada(
        self,
        interaction: discord.Interaction,
        canal_entrada: Optional[discord.TextChannel] = None,
        canal_registro: Optional[discord.TextChannel] = None,
        limpar_canal_registro: bool = False,
        cargo_auto: Optional[discord.Role] = None,
        limpar_cargo_auto: bool = False,
        mensagem: Optional[str] = None,
        resetar_mensagem: bool = False,
        mostrar_banner: Optional[bool] = None,
        ativo: Optional[bool] = None,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None

        has_changes = any(
            (
                canal_entrada is not None,
                canal_registro is not None,
                limpar_canal_registro,
                cargo_auto is not None,
                limpar_cargo_auto,
                mensagem is not None,
                resetar_mensagem,
                mostrar_banner is not None,
                ativo is not None,
            )
        )

        if has_changes:
            wcfg = await self.repo.update_config(
                gid,
                canal_entrada_id=canal_entrada.id if canal_entrada else None,
                canal_registro_id=canal_registro.id if canal_registro else None,
                limpar_canal_registro=limpar_canal_registro,
                cargo_auto_id=cargo_auto.id if cargo_auto else None,
                limpar_cargo_auto=limpar_cargo_auto,
                mensagem_custom=mensagem,
                resetar_mensagem=resetar_mensagem,
                mostrar_banner=mostrar_banner,
                ativo=ativo,
            )
        else:
            wcfg = await self.repo.get_config(gid)

        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        logo_ref, _, files = resolve_visual_assets(
            cfg.logo_url,
            include_logo=True,
            include_banner=False,
        )
        view = build_welcome_config_view(
            welcome_cfg=wcfg,
            accent_hex=cfg.cor_hex,
            logo_url=logo_ref,
        )
        await interaction.response.send_message(
            view=view,
            files=files,
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )

    @app_commands.command(
        name="testar-entrada",
        description="Envia uma prévia real da mensagem de boas-vindas usando seu perfil (ADM)",
    )
    @app_commands.describe(
        aqui="Se verdadeiro, envia a prévia no canal atual em vez do canal de entrada configurado"
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @admin_only()
    async def testar_entrada(
        self,
        interaction: discord.Interaction,
        aqui: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        assert guild is not None
        member = interaction.user
        if not isinstance(member, discord.Member):
            return

        cfg = await self.bot.config_repo.get_config(guild.id)  # type: ignore[attr-defined]
        wcfg = await self.repo.get_config(guild.id)

        target_channel: Optional[discord.abc.GuildChannel | discord.Thread]
        if aqui or not wcfg.canal_entrada_id:
            target_channel = interaction.channel  # type: ignore[assignment]
        else:
            target_channel = guild.get_channel_or_thread(wcfg.canal_entrada_id)
            if target_channel is None:
                try:
                    target_channel = await guild.fetch_channel(wcfg.canal_entrada_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    target_channel = None

        if not isinstance(target_channel, (discord.TextChannel, discord.Thread)):
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · BOAS-VINDAS",
                    title="Canal indisponível",
                    description=(
                        "Configure o canal de entrada com `/configurar-entrada` "
                        "ou execute em um canal de texto usando `aqui:True`."
                    ),
                    accent_hex=cfg.cor_hex,
                ),
                ephemeral=True,
            )
            return

        try:
            msg = await self._send_welcome_card(
                member=member,
                target_channel=target_channel,
                is_preview=True,
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · BOAS-VINDAS",
                    title="Erro ao enviar prévia",
                    description=f"Não foi possível publicar em {target_channel.mention} (`{exc}`).",
                    accent_hex=cfg.cor_hex,
                ),
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            view=build_notice_view(
                eyebrow="G.A.R · BOAS-VINDAS",
                title="Prévia enviada",
                description=f"Prévia publicada em {target_channel.mention} ([abrir mensagem]({msg.jump_url})).",
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )
