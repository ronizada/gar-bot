from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from cogs.apreensoes.views import (
    ApreensaoPanelView,
    PendingApreensaoDraft,
    SpecifyOutroCrimeView,
    _finalize_apreensao_submission,
    build_apreensao_card_view,
    extract_uploaded_media_url,
    sanitize_filename,
)
from core.permissions import admin_only, gar_member_only
from core.ui import (
    ALLOWED_MENTIONS_USERS_ONLY,
    DEFAULT_LOGO_FILENAME,
    build_notice_view,
    resolve_edit_logo,
    resolve_visual_assets,
)

logger = logging.getLogger(__name__)


class ApreensoesCog(commands.Cog):
    """Módulo de painel e gestão de registros de apreensões da GAR."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _veiculo_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild_id or not hasattr(self.bot, "veiculo_repo"):
            return []
        matches = await self.bot.veiculo_repo.search_veiculos(  # type: ignore[attr-defined]
            interaction.guild_id, current, limit=25
        )
        choices: list[app_commands.Choice[str]] = []
        for item in matches:
            label = f"{item.nome} · {item.categoria}"
            choices.append(app_commands.Choice(name=label[:100], value=item.nome[:100]))
        return choices

    async def _qru_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.search_qrus(  # type: ignore[attr-defined]
            interaction.guild_id, current, limit=25
        )
        return [
            app_commands.Choice(name=item.nome[:100], value=item.id)
            for item in items
        ]

    async def _apoio_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.list_apoios(interaction.guild_id, apenas_ativos=True)  # type: ignore[attr-defined]
        q = current.lower().strip()
        return [
            app_commands.Choice(name=item.nome[:100], value=item.id)
            for item in items
            if q in item.nome.lower()
        ][:25]

    @app_commands.command(
        name="apreensao-registrar",
        description="Registra uma apreensão com busca automática de veículos da cidade e GTA V",
    )
    @app_commands.describe(
        veiculo="Digite para buscar no catálogo da cidade/GTA V (ou informe o modelo)",
        qru="Tipo principal de QRU / crime",
        foto="Opcional: foto ou print da apreensão",
        participante_2="Opcional: 2º integrante da G.A.R envolvido",
        participante_3="Opcional: 3º integrante da G.A.R envolvido",
        participante_4="Opcional: 4º integrante da G.A.R envolvido",
        apoio="Opcional: grupamento que prestou apoio",
        qru_extra="Opcional: 2º tipo de QRU / crime",
        outro_crime="Obrigatório apenas se selecionar Outro como QRU",
    )
    @app_commands.autocomplete(
        veiculo=_veiculo_autocomplete,
        qru=_qru_autocomplete,
        qru_extra=_qru_autocomplete,
        apoio=_apoio_autocomplete,
    )
    @app_commands.guild_only()
    @gar_member_only()
    async def apreensao_registrar(
        self,
        interaction: discord.Interaction,
        veiculo: str,
        qru: int,
        foto: Optional[discord.Attachment] = None,
        participante_2: Optional[discord.Member] = None,
        participante_3: Optional[discord.Member] = None,
        participante_4: Optional[discord.Member] = None,
        apoio: Optional[int] = None,
        qru_extra: Optional[int] = None,
        outro_crime: Optional[str] = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        assert guild is not None
        cfg = await self.bot.config_repo.get_config(guild.id)  # type: ignore[attr-defined]

        if not cfg.canal_apreensoes_id:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Canal não configurado",
                    description=(
                        "O canal de registros de apreensões ainda não foi configurado.\n"
                        "Peça ao Comando para definir em `/config canais`."
                    ),
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        canal = guild.get_channel_or_thread(cfg.canal_apreensoes_id)
        if canal is None:
            try:
                canal = await guild.fetch_channel(cfg.canal_apreensoes_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                canal = None

        if not isinstance(canal, (discord.TextChannel, discord.Thread)):
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Canal de registros indisponível",
                    description=(
                        f"Não foi possível acessar o canal configurado (`{cfg.canal_apreensoes_id}`).\n"
                        "Peça ao Comando para verificar em `/config canais`."
                    ),
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        qrus_ativos = await self.bot.config_repo.list_qrus(guild.id, apenas_ativos=True)  # type: ignore[attr-defined]
        qru_by_id = {item.id: item for item in qrus_ativos}
        qru_ids = [qid for qid in (qru, qru_extra) if qid is not None and qid in qru_by_id]
        if not qru_ids:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="QRU inválida",
                    description="Selecione um tipo de QRU válido na lista de sugestões.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        veiculo_clean = veiculo.strip()
        if not veiculo_clean:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Veículo obrigatório",
                    description="Informe o veículo apreendido.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        if hasattr(self.bot, "veiculo_repo"):
            veiculo_clean = await self.bot.veiculo_repo.resolve_canonical_name(guild.id, veiculo_clean)  # type: ignore[attr-defined]

        participante_ids = [interaction.user.id]
        for member in (participante_2, participante_3, participante_4):
            if member is not None and not member.bot and member.id not in participante_ids:
                participante_ids.append(member.id)

        apoio_ids = [apoio] if apoio is not None else []

        photo_bytes: Optional[bytes] = None
        safe_name: Optional[str] = None
        if foto is not None:
            photo_bytes = await foto.read()
            safe_name = sanitize_filename(foto.filename)

        draft = PendingApreensaoDraft(
            guild_id=guild.id,
            canal=canal,
            cfg=cfg,
            registrado_por_id=interaction.user.id,
            veiculo=veiculo_clean,
            qru_ids=qru_ids,
            participante_ids=participante_ids,
            apoio_ids=apoio_ids,
            photo_bytes=photo_bytes,
            photo_filename=safe_name,
        )

        selected_outro = any(
            qru_by_id[qid].nome.strip().lower() == "outro" for qid in qru_ids
        )
        custom_outro = " ".join((outro_crime or "").split()).strip() or None
        if selected_outro and not custom_outro:
            prompt_view = SpecifyOutroCrimeView(bot=self.bot, draft=draft)
            await interaction.followup.send(view=prompt_view, ephemeral=True)
            return

        await _finalize_apreensao_submission(
            self.bot, interaction, draft, qru_outro=custom_outro if selected_outro else None
        )

    @app_commands.command(
        name="painel-apreensao",
        description="Publica o painel fixo de registro de apreensões no canal atual (ADM)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @admin_only()
    async def apreensao(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        assert gid is not None

        channel = interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Canal inválido",
                    description="Execute este comando em um canal de texto ou tópico do servidor.",
                ),
                ephemeral=True,
            )
            return

        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        logo_ref, banner_ref, files = resolve_visual_assets(
            cfg.logo_url,
            cfg.banner_url,
            include_logo=True,
            include_banner=True,
        )
        panel_view = ApreensaoPanelView(
            self.bot,
            accent_hex=cfg.cor_hex,
            logo_url=logo_ref,
            banner_url=banner_ref,
        )

        try:
            panel_msg = await channel.send(view=panel_view, files=files)
        except discord.Forbidden:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Sem permissão",
                    description=f"Não tenho permissão para enviar mensagens em {channel.mention}.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            logger.exception("Erro ao enviar painel de apreensões na guild %s", gid)
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Erro ao publicar painel",
                    description=f"Não foi possível publicar o painel neste canal (`{exc.text or exc}`).",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        extra_sections: list[str] = []
        if cfg.canal_apreensoes_id:
            desc = (
                f"Painel publicado em {channel.mention} ([abrir painel]({panel_msg.jump_url})).\n\n"
                f"Canal de registros: <#{cfg.canal_apreensoes_id}>"
            )
        else:
            desc = f"Painel publicado em {channel.mention} ([abrir painel]({panel_msg.jump_url}))."
            extra_sections.append(
                "**Pendência**\n"
                "O canal de registros de apreensões ainda não foi configurado. "
                "Defina-o em `/config canais` antes de os integrantes registrarem ocorrências."
            )

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · APREENSÕES",
                title="Painel publicado",
                description=desc,
                extra_sections=extra_sections or None,
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            ),
            ephemeral=True,
        )

    @app_commands.command(
        name="apreensao-anular",
        description="Anula um registro de apreensão pelo número (remove das estatísticas) (ADM)",
    )
    @app_commands.describe(
        numero="Número do registro de apreensão (ex: 12 para #0012)",
        motivo="Motivo da anulação do registro",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @admin_only()
    async def apreensao_anular(
        self,
        interaction: discord.Interaction,
        numero: int,
        motivo: str,
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        assert guild is not None
        cfg = await self.bot.config_repo.get_config(guild.id)  # type: ignore[attr-defined]

        motivo_limpo = motivo.strip()
        if numero <= 0:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Número inválido",
                    description="Informe um número de registro válido (maior que zero).",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        if not motivo_limpo:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Motivo obrigatório",
                    description="Informe um motivo válido para a anulação do registro.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        try:
            apreensao = await self.bot.apreensao_repo.anular(  # type: ignore[attr-defined]
                guild.id,
                numero,
                anulada_por_id=interaction.user.id,
                motivo=motivo_limpo,
            )
        except ValueError as exc:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Não foi possível anular",
                    description=str(exc),
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        card_status = "Este registro não possui mensagem vinculada no canal."
        if apreensao.canal_id and apreensao.mensagem_id:
            canal = guild.get_channel_or_thread(apreensao.canal_id)
            if canal is None:
                try:
                    canal = await guild.fetch_channel(apreensao.canal_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    canal = None

            if isinstance(canal, (discord.TextChannel, discord.Thread)):
                try:
                    original_msg = await canal.fetch_message(apreensao.mensagem_id)
                    media_url: Optional[str] = (
                        extract_uploaded_media_url(original_msg, include_banner=True)
                        or apreensao.anexo_url
                    )
                    logo_ref, logo_files = resolve_edit_logo(cfg.logo_url, original_msg)
                    kept_attachments = [
                        att
                        for att in original_msg.attachments
                        if att.filename != DEFAULT_LOGO_FILENAME
                    ]
                    anulada_view = build_apreensao_card_view(
                        apreensao,
                        accent_hex=cfg.cor_hex,
                        logo_url=logo_ref,
                        image_url=media_url,
                    )
                    try:
                        if logo_files:
                            await original_msg.edit(
                                view=anulada_view,
                                attachments=[*kept_attachments, *logo_files],
                                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                            )
                        else:
                            await original_msg.edit(
                                view=anulada_view,
                                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                            )
                    except discord.HTTPException:
                        # Fallback 1: reanexa o brasão local (caso a URL anterior tenha expirado) mantendo a foto
                        fresh_logo, _, fresh_files = resolve_visual_assets(
                            cfg.logo_url,
                            include_logo=True,
                            include_banner=False,
                        )
                        retry_view = build_apreensao_card_view(
                            apreensao,
                            accent_hex=cfg.cor_hex,
                            logo_url=fresh_logo,
                            image_url=media_url,
                        )
                        try:
                            if fresh_files:
                                await original_msg.edit(
                                    view=retry_view,
                                    attachments=[*kept_attachments, *fresh_files],
                                    allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                                )
                            else:
                                await original_msg.edit(
                                    view=retry_view,
                                    allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                                )
                        except discord.HTTPException:
                            if media_url:
                                # Fallback 2: sem mídia externa inválida, preservando o brasão local
                                fresh_logo_2, _, fresh_files_2 = resolve_visual_assets(
                                    cfg.logo_url,
                                    include_logo=True,
                                    include_banner=False,
                                )
                                fallback_view = build_apreensao_card_view(
                                    apreensao,
                                    accent_hex=cfg.cor_hex,
                                    logo_url=fresh_logo_2,
                                )
                                if fresh_files_2:
                                    await original_msg.edit(
                                        view=fallback_view,
                                        attachments=[*kept_attachments, *fresh_files_2],
                                        allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                                    )
                                else:
                                    await original_msg.edit(
                                        view=fallback_view,
                                        allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                                    )
                            else:
                                raise
                    card_status = (
                        f"Cartão original atualizado como `ANULADO` "
                        f"([ver mensagem]({original_msg.jump_url}))."
                    )
                except discord.NotFound:
                    card_status = (
                        "A mensagem original não existe mais no canal "
                        "(anulação registrada no sistema)."
                    )
                except discord.Forbidden:
                    card_status = (
                        "Sem permissão para editar a mensagem original no canal "
                        "(anulação registrada no sistema)."
                    )
                except discord.HTTPException as exc:
                    logger.warning(
                        "Não foi possível editar o cartão da apreensão #%s: %s",
                        apreensao.numero_registro,
                        exc,
                    )
                    card_status = (
                        "Não foi possível editar a mensagem original "
                        "(anulação registrada no sistema)."
                    )
            else:
                card_status = (
                    "O canal original não foi encontrado ou está inacessível "
                    "(anulação registrada no sistema)."
                )

        await interaction.followup.send(
            view=build_notice_view(
                eyebrow="G.A.R · APREENSÕES",
                title=f"Apreensão #{apreensao.numero_registro:04d} anulada",
                description=(
                    "**Detalhes da anulação**\n"
                    f"Responsável: {interaction.user.mention}\n"
                    f"Motivo: {apreensao.motivo_anulacao}\n"
                    f"Cartão no canal: {card_status}\n\n"
                    "-# Este registro foi removido dos relatórios e rankings semanais."
                ),
                footer=f"G.A.R · 1º BPM · Registro #{apreensao.numero_registro:04d}",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            ),
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )
