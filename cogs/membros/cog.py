from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional, Sequence

import discord
from discord import app_commands
from discord.ext import commands

from core.nickname import format_nickname
from core.permissions import admin_only, is_member_admin
from core.time_utils import ensure_utc, now_utc
from core.ui import (
    ALLOWED_MENTIONS_USERS_ONLY,
    build_notice_view,
    resolve_visual_assets,
)
from cogs.boas_vindas.repo import BoasVindasRepository
from cogs.membros.importer import (
    HistoricalRegistration,
    ImportCandidate,
    ImportSkipped,
    analyze_member_for_import,
    parse_registration_message,
)
from cogs.membros.views import (
    ImportMembersView,
    MembrosPanelView,
    _build_warnings_text,
    _format_cargo_highlight,
    _format_patente_highlight,
    _resolve_member,
    _resolve_sendable_channel,
    apply_member_discord_state,
    build_membro_ficha_view,
    build_membro_removed_view,
    build_sync_alert_view,
    clear_member_discord_state,
    get_managed_role_sets,
    is_internal_member_update,
    mark_internal_member_update,
)

logger = logging.getLogger(__name__)

SYNC_ALERT_COOLDOWN_SECONDS = 5.0
AUDIT_LOG_LOOKBACK_SECONDS = 10.0


def _format_role_ids(role_ids: set[int]) -> str:
    if not role_ids:
        return "*Nenhum*"
    return ", ".join(f"<@&{rid}>" for rid in sorted(role_ids))


class MembrosCog(commands.Cog):
    """Módulo de Membros: Painel, Aprovação do Comando, Edição ADM e Proteção Híbrida."""

    membro_group = app_commands.Group(
        name="membro",
        description="Gerenciar cadastro, ficha e sincronização de integrantes da G.A.R (ADM)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._sync_alert_cooldowns: dict[tuple[int, int], float] = {}

    # ---------- Autocompletes ----------

    async def _patente_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.list_patentes(  # type: ignore[attr-defined]
            interaction.guild_id, apenas_ativos=True
        )
        q = current.lower()
        return [
            app_commands.Choice(name=f"{item.sigla} — {item.nome}"[:100], value=item.id)
            for item in items
            if q in item.nome.lower() or q in item.sigla.lower()
        ][:25]

    async def _cargo_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.list_cargos_internos(  # type: ignore[attr-defined]
            interaction.guild_id, apenas_ativos=True
        )
        q = current.lower()
        choices: list[app_commands.Choice[int]] = []
        if not q or q in "nenhum (remover cargo interno)":
            choices.append(
                app_commands.Choice(name="Nenhum (remover cargo interno)", value=0)
            )
        for item in items:
            if q in item.nome.lower():
                choices.append(app_commands.Choice(name=item.nome[:100], value=item.id))
        return choices[:25]

    # ---------- /painel-registro ----------

    @app_commands.command(
        name="painel-registro",
        description="Publica o painel de cadastro e atualização de integrantes da G.A.R neste canal",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @admin_only()
    async def painel_membros(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        channel = interaction.channel
        if guild is None or not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Canal inválido",
                    description="Execute este comando em um canal de texto do servidor.",
                ),
                ephemeral=True,
            )
            return

        cfg = await self.bot.config_repo.get_config(guild.id)  # type: ignore[attr-defined]
        logo_ref, banner_ref, files = resolve_visual_assets(
            cfg.logo_url,
            cfg.banner_url,
            include_logo=True,
            include_banner=True,
        )
        panel_view = MembrosPanelView(
            self.bot,
            cfg,
            logo_url=logo_ref,
            banner_url=banner_ref,
        )

        try:
            await channel.send(view=panel_view, files=files)
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Erro ao publicar painel",
                    description=f"Não foi possível enviar o painel neste canal (`{exc}`).",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        try:
            boas_vindas_repo = BoasVindasRepository(self.bot.db)  # type: ignore[attr-defined]
            await boas_vindas_repo.update_config(
                guild.id,
                canal_registro_id=channel.id,
            )
        except Exception as exc:
            logger.warning(
                "Não foi possível vincular canal de registro %s nas boas-vindas (guild %s): %s",
                channel.id,
                guild.id,
                exc,
            )

        extra_sections: list[str] = []
        if not cfg.canal_aprovacoes_id:
            extra_sections.append(
                "**Pendência**\n"
                "O canal de aprovações ainda não foi definido. "
                "Configure em `/config canais` antes de os integrantes enviarem solicitações."
            )

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · MEMBROS",
                title="Painel de registro publicado",
                description=(
                    f"O painel interativo foi publicado em {channel.mention} "
                    "e vinculado automaticamente às boas-vindas."
                ),
                extra_sections=extra_sections or None,
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            ),
            ephemeral=True,
        )

    # ---------- /membro editar ----------

    @membro_group.command(
        name="editar",
        description="Cadastra ou edita diretamente um integrante e sincroniza apelido e cargos",
    )
    @app_commands.describe(
        usuario="Integrante do servidor a cadastrar ou editar",
        nome_rp="Nome (QRA) sem a sigla da patente",
        passaporte_id="ID / Passaporte na cidade",
        patente="Patente oficial na G.A.R",
        cargo_interno="Cargo interno na G.A.R (selecione 'Nenhum' para remover)",
    )
    @app_commands.autocomplete(
        patente=_patente_autocomplete,
        cargo_interno=_cargo_autocomplete,
    )
    @admin_only()
    async def membro_editar(
        self,
        interaction: discord.Interaction,
        usuario: discord.Member,
        nome_rp: Optional[str] = None,
        passaporte_id: Optional[str] = None,
        patente: Optional[int] = None,
        cargo_interno: Optional[int] = None,
    ) -> None:
        guild = interaction.guild
        assert guild is not None
        await interaction.response.defer(ephemeral=True)

        config_repo = self.bot.config_repo  # type: ignore[attr-defined]
        membro_repo = self.bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)

        if usuario.bot:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Usuário inválido",
                    description="Não é possível cadastrar contas de bot no efetivo da G.A.R.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        membro_atual = await membro_repo.get_membro(guild.id, usuario.id)

        if membro_atual is None:
            missing: list[str] = []
            if not nome_rp or not nome_rp.strip():
                missing.append("`nome_rp`")
            if not passaporte_id or not passaporte_id.strip():
                missing.append("`passaporte_id`")
            if patente is None:
                missing.append("`patente`")
            if missing:
                await interaction.followup.send(
                    view=build_notice_view(
                        eyebrow="G.A.R · MEMBROS",
                        title="Campos obrigatórios",
                        description=(
                            f"{usuario.mention} ainda não possui ficha cadastrada.\n\n"
                            f"Para criar o cadastro diretamente, informe: {', '.join(missing)}."
                        ),
                        accent_hex=cfg.cor_hex,
                        logo_url=cfg.logo_url,
                    ),
                    ephemeral=True,
                )
                return
            assert nome_rp is not None and passaporte_id is not None and patente is not None
            final_nome = " ".join(nome_rp.strip().split())
            final_passaporte = passaporte_id.strip()
            final_patente_id = patente
            final_cargo_id = None if (cargo_interno is None or cargo_interno == 0) else cargo_interno
        else:
            if (
                nome_rp is None
                and passaporte_id is None
                and patente is None
                and cargo_interno is None
            ):
                await interaction.followup.send(
                    view=build_notice_view(
                        eyebrow="G.A.R · MEMBROS",
                        title="Nenhuma alteração informada",
                        description=(
                            "Informe pelo menos um campo para editar (`nome_rp`, `passaporte_id`, "
                            "`patente` ou `cargo_interno`), ou use `/membro sincronizar` para reaplicar o cadastro oficial."
                        ),
                        accent_hex=cfg.cor_hex,
                        logo_url=cfg.logo_url,
                    ),
                    ephemeral=True,
                )
                return

            final_nome = (
                " ".join(nome_rp.strip().split())
                if nome_rp is not None
                else membro_atual.nome_rp
            )
            final_passaporte = (
                passaporte_id.strip()
                if passaporte_id is not None
                else membro_atual.passaporte_id
            )
            final_patente_id = (
                patente if patente is not None else membro_atual.patente_id
            )
            if cargo_interno is None:
                final_cargo_id = membro_atual.cargo_interno_id
            elif cargo_interno == 0:
                final_cargo_id = None
            else:
                final_cargo_id = cargo_interno

        if not final_nome or not final_passaporte:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Dados inválidos",
                    description="`nome_rp` e `passaporte_id` não podem ficar vazios.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        patente_obj = await config_repo.get_patente(guild.id, final_patente_id)
        if patente_obj is None:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Patente não encontrada",
                    description="A patente informada não existe neste servidor.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        if final_cargo_id is not None:
            cargo_obj = await config_repo.get_cargo_interno(guild.id, final_cargo_id)
            if cargo_obj is None:
                await interaction.followup.send(
                    view=build_notice_view(
                        eyebrow="G.A.R · MEMBROS",
                        title="Cargo interno não encontrado",
                        description="O cargo interno informado não existe neste servidor.",
                        accent_hex=cfg.cor_hex,
                        logo_url=cfg.logo_url,
                    ),
                    ephemeral=True,
                )
                return

        membro, old_patente_role_id, old_cargo_role_id = (
            await membro_repo.upsert_membro_direto(
                guild_id=guild.id,
                discord_id=usuario.id,
                nome_rp=final_nome,
                passaporte_id=final_passaporte,
                patente_id=final_patente_id,
                cargo_interno_id=final_cargo_id,
                alterado_por_id=interaction.user.id,
                origem="edicao_adm",
            )
        )

        all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
            config_repo, guild.id
        )
        warnings = await apply_member_discord_state(
            self.bot,
            usuario,
            membro,
            cfg,
            old_patente_role_id=old_patente_role_id,
            old_cargo_role_id=old_cargo_role_id,
            all_patente_role_ids=all_patente_role_ids,
            all_cargo_role_ids=all_cargo_role_ids,
        )

        nick_final = format_nickname(
            membro.patente.sigla, membro.nome_rp, membro.passaporte_id
        )
        acao = "Cadastro criado" if membro_atual is None else "Cadastro atualizado"
        warnings_section = _build_warnings_text(warnings)
        view = build_notice_view(
            eyebrow="G.A.R · MEMBROS",
            title=acao,
            description=(
                f"Cadastro oficial de {usuario.mention} salvo e sincronizado.\n\n"
                "**Dados aplicados**\n"
                f"Apelido oficial: `{nick_final}`\n"
                f"QRA: **{membro.nome_rp}** · Passaporte: `{membro.passaporte_id}`\n"
                f"Patente: {_format_patente_highlight(membro.patente, include_role=True)}\n"
                f"Cargo interno: {_format_cargo_highlight(membro.cargo_interno, include_role=True)}"
            ),
            extra_sections=[warnings_section] if warnings_section else None,
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
            footer="G.A.R · 1º BPM · Comando",
        )
        await interaction.followup.send(
            view=view,
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )

    # ---------- /membro sincronizar ----------

    @membro_group.command(
        name="sincronizar",
        description="Reaplica apelido e cargos oficiais em um integrante ou em todo o efetivo",
    )
    @app_commands.describe(
        usuario="Integrante específico para sincronizar (vazio sincroniza todo o efetivo)"
    )
    @admin_only()
    async def membro_sincronizar(
        self,
        interaction: discord.Interaction,
        usuario: Optional[discord.Member] = None,
    ) -> None:
        guild = interaction.guild
        assert guild is not None
        await interaction.response.defer(ephemeral=True)

        config_repo = self.bot.config_repo  # type: ignore[attr-defined]
        membro_repo = self.bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)
        all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
            config_repo, guild.id
        )

        if usuario is not None:
            membro_db = await membro_repo.get_membro(guild.id, usuario.id)
            if membro_db is None or not membro_db.ativo:
                await interaction.followup.send(
                    view=build_notice_view(
                        eyebrow="G.A.R · MEMBROS",
                        title="Integrante não cadastrado",
                        description=f"{usuario.mention} não possui cadastro ativo na G.A.R.",
                        accent_hex=cfg.cor_hex,
                        logo_url=cfg.logo_url,
                    ),
                    ephemeral=True,
                )
                return

            warnings = await apply_member_discord_state(
                self.bot,
                usuario,
                membro_db,
                cfg,
                all_patente_role_ids=all_patente_role_ids,
                all_cargo_role_ids=all_cargo_role_ids,
            )
            nick_final = format_nickname(
                membro_db.patente.sigla, membro_db.nome_rp, membro_db.passaporte_id
            )
            warnings_section = _build_warnings_text(warnings)
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Integrante sincronizado",
                    description=(
                        f"Cadastro oficial reaplicado em {usuario.mention}.\n\n"
                        "**Dados aplicados**\n"
                        f"Apelido oficial: `{nick_final}`\n"
                        f"Patente: {_format_patente_highlight(membro_db.patente, include_role=True)}\n"
                        f"Cargo interno: {_format_cargo_highlight(membro_db.cargo_interno, include_role=True)}"
                    ),
                    extra_sections=[warnings_section] if warnings_section else None,
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                    footer="G.A.R · 1º BPM · Comando",
                ),
                ephemeral=True,
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
            return

        # Sincronização em lote de todos os integrantes ativos
        membros = await membro_repo.list_membros_ativos(guild.id)
        if not membros:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Nenhum integrante ativo",
                    description="Não há integrantes ativos cadastrados para sincronizar.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        sincronizados = 0
        fora_do_servidor = 0
        com_avisos = 0
        all_warnings: list[str] = []

        for membro_db in membros:
            member = await _resolve_member(guild, membro_db.discord_id)
            if member is None:
                fora_do_servidor += 1
                continue

            warnings = await apply_member_discord_state(
                self.bot,
                member,
                membro_db,
                cfg,
                all_patente_role_ids=all_patente_role_ids,
                all_cargo_role_ids=all_cargo_role_ids,
            )
            sincronizados += 1
            if warnings:
                com_avisos += 1
                all_warnings.extend(warnings)

        extra_sections: list[str] = []
        if all_warnings:
            shown = all_warnings[:10]
            extra = len(all_warnings) - len(shown)
            obs_text = _build_warnings_text(shown) or ""
            if extra > 0:
                obs_text += f"\n• *... e mais {extra} observação(ões).*"
            extra_sections.append(obs_text)

        await interaction.followup.send(
            view=build_notice_view(
                eyebrow="G.A.R · MEMBROS",
                title="Sincronização geral concluída",
                description=(
                    "**Resumo**\n"
                    f"Efetivo ativo: `{len(membros)}`\n"
                    f"Sincronizados: `{sincronizados}`\n"
                    f"Fora do servidor: `{fora_do_servidor}`\n"
                    f"Com observações: `{com_avisos}`"
                ),
                extra_sections=extra_sections or None,
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
                footer="G.A.R · 1º BPM · Comando",
            ),
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )

    # ---------- /membro ficha ----------

    @membro_group.command(
        name="ficha",
        description="Exibe a ficha completa de um integrante cadastrado na G.A.R",
    )
    @app_commands.describe(usuario="Integrante da G.A.R para consultar a ficha")
    @admin_only()
    async def membro_ficha(
        self,
        interaction: discord.Interaction,
        usuario: discord.Member,
    ) -> None:
        guild = interaction.guild
        assert guild is not None
        config_repo = self.bot.config_repo  # type: ignore[attr-defined]
        membro_repo = self.bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)

        membro_db = await membro_repo.get_membro(guild.id, usuario.id)
        if membro_db is None:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Ficha não encontrada",
                    description=f"{usuario.mention} ainda não possui registro na G.A.R.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
            config_repo, guild.id
        )
        managed_role_ids = set(all_patente_role_ids) | set(all_cargo_role_ids)
        if cfg.cargo_membro_gar_id is not None:
            managed_role_ids.add(cfg.cargo_membro_gar_id)

        view = build_membro_ficha_view(
            member=usuario,
            membro_db=membro_db,
            cfg=cfg,
            managed_role_ids=managed_role_ids,
        )
        await interaction.response.send_message(
            view=view,
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )

    # ---------- /membro remover ----------

    @membro_group.command(
        name="remover",
        description="Desativa o cadastro de um integrante, remove cargos da G.A.R e limpa o apelido",
    )
    @app_commands.describe(
        usuario="Integrante a remover do cadastro oficial (pode ser por menção ou ID)",
        motivo="Motivo opcional da remoção/exoneração",
        remover_cargos="Remove automaticamente os cargos de patente, cargo interno e cargo geral G.A.R (padrão: sim)",
        limpar_apelido="Limpa o apelido do integrante no Discord (padrão: sim)",
    )
    @admin_only()
    async def membro_remover(
        self,
        interaction: discord.Interaction,
        usuario: discord.User,
        motivo: Optional[str] = None,
        remover_cargos: bool = True,
        limpar_apelido: bool = True,
    ) -> None:
        guild = interaction.guild
        assert guild is not None
        await interaction.response.defer(ephemeral=True)

        config_repo = self.bot.config_repo  # type: ignore[attr-defined]
        membro_repo = self.bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)

        motivo_limpo = motivo.strip() if motivo and motivo.strip() else None
        result = await membro_repo.deactivate_membro(
            guild.id,
            usuario.id,
            alterado_por_id=interaction.user.id,
            origem="remocao_adm",
            motivo=motivo_limpo,
        )
        if result is None:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Cadastro não encontrado",
                    description=f"{usuario.mention} não possui cadastro ativo na G.A.R.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
            return

        warnings: list[str] = []
        member = await _resolve_member(guild, usuario.id)
        if member is not None and (remover_cargos or limpar_apelido):
            all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
                config_repo, guild.id
            )
            warnings = await clear_member_discord_state(
                self.bot,
                member,
                cfg,
                all_patente_role_ids=all_patente_role_ids,
                all_cargo_role_ids=all_cargo_role_ids,
                remover_cargos=remover_cargos,
                limpar_apelido=limpar_apelido,
            )

        # Publica registro de auditoria no canal de logs (se configurado)
        if cfg.canal_logs_id:
            log_channel = await _resolve_sendable_channel(guild, cfg.canal_logs_id)
            if log_channel is not None:
                logo_ref, _, visual_files = resolve_visual_assets(
                    cfg.logo_url,
                    include_logo=True,
                    include_banner=False,
                )
                log_view = build_membro_removed_view(
                    member_id=usuario.id,
                    membro_db=result.membro,
                    cfg=cfg,
                    removido_por_id=interaction.user.id,
                    automatico_saida=False,
                    motivo=motivo_limpo,
                    warnings=warnings,
                    logo_url=logo_ref,
                )
                try:
                    await log_channel.send(
                        view=log_view,
                        files=visual_files,
                        allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                    )
                except (discord.Forbidden, discord.HTTPException) as exc:
                    logger.warning("Não foi possível registrar remoção no canal de logs: %s", exc)

        extra_sections: list[str] = []
        obs_text = _build_warnings_text(warnings)
        if obs_text:
            extra_sections.append(obs_text)

        acoes_discord: list[str] = []
        if member is None:
            acoes_discord.append("Integrante não está mais no servidor.")
        else:
            if remover_cargos:
                acoes_discord.append("Cargos gerenciados da G.A.R removidos.")
            if limpar_apelido:
                acoes_discord.append("Apelido limpo no Discord.")
            if not acoes_discord:
                acoes_discord.append("Cargos e apelido mantidos conforme solicitado.")

        resumo_lines = [
            f"O cadastro de {usuario.mention} foi desativado e não entra mais nas listagens ativas nem nos relatórios.",
            "",
            f"**Último enquadramento**\n{_format_patente_highlight(result.membro.patente, include_role=False)} · {_format_cargo_highlight(result.membro.cargo_interno, include_role=False)}",
            "",
            f"**Ações no Discord**\n" + " ".join(acoes_discord),
        ]
        if result.canceled_solicitacoes:
            resumo_lines.extend(
                [
                    "",
                    f"**Pendências canceladas**\n`{result.canceled_solicitacoes}` solicitação(ões) pendente(s) encerrada(s).",
                ]
            )
        if motivo_limpo:
            resumo_lines.extend(["", f"**Motivo**\n{motivo_limpo}"])

        await interaction.followup.send(
            view=build_notice_view(
                eyebrow="G.A.R · MEMBROS",
                title="Cadastro removido",
                description="\n".join(resumo_lines),
                extra_sections=extra_sections or None,
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
                footer="G.A.R · 1º BPM · Comando",
            ),
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )

    # ---------- /membro importar ----------

    async def _cargo_padrao_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.list_cargos_internos(  # type: ignore[attr-defined]
            interaction.guild_id, apenas_ativos=True
        )
        q = current.lower()
        return [
            app_commands.Choice(name=item.nome[:100], value=item.id)
            for item in items
            if q in item.nome.lower()
        ][:25]

    @membro_group.command(
        name="importar",
        description="Varre integrantes com o cargo base da G.A.R e abre prévia para importar em lote",
    )
    @app_commands.describe(
        cargo="Cargo do Discord para varrer (padrão: cargo base da G.A.R + cargos internos vinculados)",
        canal_registros="Canal opcional de registros antigos (cruza Nome, Patente e ID completo de apelidos cortados)",
        cargo_padrao="Cargo interno padrão para quem só possui o cargo base (padrão: Piloto Probatório)",
        padronizar_discord="Se ativado, também padroniza apelidos e cargos no Discord ao importar (padrão: não)",
    )
    @app_commands.autocomplete(cargo_padrao=_cargo_padrao_autocomplete)
    @admin_only()
    async def membro_importar(
        self,
        interaction: discord.Interaction,
        cargo: Optional[discord.Role] = None,
        canal_registros: Optional[discord.TextChannel] = None,
        cargo_padrao: Optional[int] = None,
        padronizar_discord: bool = False,
    ) -> None:
        guild = interaction.guild
        assert guild is not None
        await interaction.response.defer(ephemeral=True)

        config_repo = self.bot.config_repo  # type: ignore[attr-defined]
        membro_repo = self.bot.membro_repo  # type: ignore[attr-defined]

        cfg = await config_repo.get_config(guild.id)
        patentes = await config_repo.list_patentes(guild.id, apenas_ativos=True)
        cargos_internos = await config_repo.list_cargos_internos(guild.id, apenas_ativos=True)

        if not patentes or not cargos_internos:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS · IMPORTAÇÃO",
                    title="Configuração incompleta",
                    description="Verifique se há patentes e cargos internos ativos antes de importar.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        # Define quais cargos do Discord entram na varredura
        target_role_ids: set[int] = set()
        if cargo is not None:
            target_role_ids.add(cargo.id)
            scope_label = f"@{cargo.name}"
        else:
            if cfg.cargo_membro_gar_id is not None:
                target_role_ids.add(cfg.cargo_membro_gar_id)
            for c in cargos_internos:
                if c.role_id is not None:
                    target_role_ids.add(c.role_id)

            if not target_role_ids:
                await interaction.followup.send(
                    view=build_notice_view(
                        eyebrow="G.A.R · MEMBROS · IMPORTAÇÃO",
                        title="Nenhum cargo vinculado",
                        description=(
                            "Defina o **cargo base da G.A.R** em `/config canais cargo_membro_gar:@Cargo` "
                            "ou informe um cargo específico no parâmetro `cargo` deste comando."
                        ),
                        accent_hex=cfg.cor_hex,
                        logo_url=cfg.logo_url,
                    ),
                    ephemeral=True,
                )
                return
            scope_label = "Cargo base / cargos internos da G.A.R"

        # Cargo interno fallback (padrão: Piloto Probatório ou o de menor ordem)
        default_cargo = cargos_internos[0]
        for c in cargos_internos:
            if c.nome.lower() == "piloto probatório":
                default_cargo = c
                break
        if cargo_padrao is not None:
            matched_default = next((c for c in cargos_internos if c.id == cargo_padrao), None)
            if matched_default is not None:
                default_cargo = matched_default

        # Garante cache completo de membros do servidor
        if not guild.chunked:
            try:
                await guild.chunk(cache=True)
            except Exception as exc:
                logger.warning("Não foi possível carregar chunk completo da guild %s: %s", guild.id, exc)

        # Se canal_registros foi informado, lê o histórico recente (mais novo prevalece)
        hist_by_user: dict[int, HistoricalRegistration] = {}
        used_history_label: Optional[str] = None
        if canal_registros is not None:
            try:
                async for msg in canal_registros.history(limit=500, oldest_first=False):
                    if msg.author.bot or msg.author.id in hist_by_user:
                        continue
                    parsed_hist = parse_registration_message(msg.author.id, msg.content)
                    if parsed_hist is not None:
                        hist_by_user[msg.author.id] = parsed_hist
                used_history_label = canal_registros.mention
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.warning(
                    "Sem acesso ao histórico do canal %s para importação: %s",
                    canal_registros.id,
                    exc,
                )

        existing_ativos = await membro_repo.list_membros_ativos(guild.id)
        existing_ids = {m.discord_id for m in existing_ativos}

        candidates: list[ImportCandidate] = []
        skipped: list[ImportSkipped] = []
        already_active_count = 0

        for member in guild.members:
            if member.bot:
                continue
            member_role_ids = {r.id for r in member.roles}
            if not (member_role_ids & target_role_ids):
                continue

            if member.id in existing_ids:
                already_active_count += 1
                continue

            result = analyze_member_for_import(
                member,
                patentes=patentes,
                cargos_internos=cargos_internos,
                default_cargo=default_cargo,
                hist_reg=hist_by_user.get(member.id),
            )
            if isinstance(result, ImportCandidate):
                candidates.append(result)
            else:
                skipped.append(result)

        candidates.sort(
            key=lambda c: (-c.cargo_interno.ordem, -c.patente.ordem, c.nome_rp.lower())
        )
        skipped.sort(key=lambda s: s.display_name.lower())

        if not candidates:
            extra: list[str] = []
            if skipped:
                lines = [
                    f"• <@{s.discord_id}> (`{s.display_name[:32]}`) — {s.motivo}"
                    for s in skipped[:12]
                ]
                extra.append(
                    f"**Fora do padrão ({len(skipped)})**\n"
                    + "\n".join(lines)
                    + "\n\n-# Use `/membro editar` para cadastrá-los manualmente ou informe `canal_registros`."
                )
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS · IMPORTAÇÃO",
                    title="Nenhum novo integrante pronto para importar",
                    description=(
                        f"Escopo verificado: **{scope_label}**\n"
                        f"Já cadastrados e ativos: `{already_active_count}`\n"
                        f"Fora do padrão: `{len(skipped)}`"
                    ),
                    extra_sections=extra or None,
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                    footer="G.A.R · 1º BPM · Comando",
                ),
                ephemeral=True,
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
            return

        view = ImportMembersView(
            bot=self.bot,
            guild=guild,
            cfg=cfg,
            executor_id=interaction.user.id,
            scope_label=scope_label,
            candidates=candidates,
            skipped=skipped,
            already_active_count=already_active_count,
            padronizar_discord=padronizar_discord,
            used_history_channel=used_history_label,
        )
        await interaction.followup.send(
            view=view,
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )

    # ---------- Desativação automática na saída do servidor ----------

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if member.bot:
            return

        guild = member.guild
        membro_repo = getattr(self.bot, "membro_repo", None)
        config_repo = getattr(self.bot, "config_repo", None)
        if membro_repo is None or config_repo is None:
            return

        try:
            result = await membro_repo.deactivate_membro(
                guild.id,
                member.id,
                alterado_por_id=member.id,
                origem="saida_servidor",
                motivo="Saiu do servidor",
            )
        except Exception:
            logger.exception(
                "Erro ao desativar cadastro de %s na saída da guild %s.",
                member.id,
                guild.id,
            )
            return

        if result is None:
            return

        cfg = await config_repo.get_config(guild.id)
        if not cfg.canal_logs_id:
            return

        log_channel = await _resolve_sendable_channel(guild, cfg.canal_logs_id)
        if log_channel is None:
            return

        logo_ref, _, visual_files = resolve_visual_assets(
            cfg.logo_url,
            include_logo=True,
            include_banner=False,
        )
        log_view = build_membro_removed_view(
            member_id=member.id,
            membro_db=result.membro,
            cfg=cfg,
            removido_por_id=None,
            automatico_saida=True,
            logo_url=logo_ref,
        )
        try:
            await log_channel.send(
                view=log_view,
                files=visual_files,
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            logger.warning(
                "Não foi possível enviar log de saída de %s no canal %s: %s",
                member.id,
                log_channel.id,
                exc,
            )

    # ---------- Proteção / Sincronização Híbrida (Opção B) ----------

    async def _find_audit_executor(
        self,
        guild: discord.Guild,
        member_id: int,
        actions: Sequence[discord.AuditLogAction],
    ) -> Optional[discord.User | discord.Member]:
        now = now_utc()
        for action in actions:
            try:
                async for entry in guild.audit_logs(limit=5, action=action):
                    if entry.target is None or entry.target.id != member_id:
                        continue
                    age = abs((now - ensure_utc(entry.created_at)).total_seconds())
                    if age > AUDIT_LOG_LOOKBACK_SECONDS:
                        continue
                    if action == discord.AuditLogAction.member_update:
                        if not (
                            hasattr(entry.after, "nick")
                            or hasattr(entry.before, "nick")
                        ):
                            continue
                    return entry.user
            except discord.Forbidden:
                return None
            except discord.HTTPException as exc:
                logger.debug("Falha ao consultar audit_logs (%s): %s", action, exc)
                return None
        return None

    def _check_and_set_alert_cooldown(self, guild_id: int, member_id: int) -> bool:
        """Retorna True se o alerta puder ser enviado; False se estiver em cooldown."""
        now = time.monotonic()
        key = (guild_id, member_id)
        last = self._sync_alert_cooldowns.get(key)
        if last is not None and (now - last) < SYNC_ALERT_COOLDOWN_SECONDS:
            return False
        self._sync_alert_cooldowns[key] = now
        if len(self._sync_alert_cooldowns) > 256:
            cutoff = now - 60.0
            self._sync_alert_cooldowns = {
                k: v for k, v in self._sync_alert_cooldowns.items() if v >= cutoff
            }
        return True

    @commands.Cog.listener()
    async def on_member_update(
        self, before: discord.Member, after: discord.Member
    ) -> None:
        if after.bot:
            return
        if is_internal_member_update(self.bot, after.id):
            return

        nick_changed = before.nick != after.nick
        before_role_ids = {r.id for r in before.roles}
        after_role_ids = {r.id for r in after.roles}
        roles_changed = before_role_ids != after_role_ids
        if not nick_changed and not roles_changed:
            return

        guild = after.guild
        membro_repo = getattr(self.bot, "membro_repo", None)
        config_repo = getattr(self.bot, "config_repo", None)
        if membro_repo is None or config_repo is None:
            return

        membro_db = await membro_repo.get_membro(guild.id, after.id)
        if membro_db is None or not membro_db.ativo:
            return

        cfg = await config_repo.get_config(guild.id)
        all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
            config_repo, guild.id
        )
        managed_role_ids: set[int] = set(all_patente_role_ids) | set(all_cargo_role_ids)
        if cfg.cargo_membro_gar_id is not None:
            managed_role_ids.add(cfg.cargo_membro_gar_id)

        changed_role_ids = before_role_ids ^ after_role_ids
        managed_roles_changed = bool(changed_role_ids & managed_role_ids)

        if not nick_changed and not managed_roles_changed:
            return

        expected_nick = format_nickname(
            membro_db.patente.sigla, membro_db.nome_rp, membro_db.passaporte_id
        )
        expected_managed_roles: set[int] = {
            rid
            for rid in (
                membro_db.patente.role_id if membro_db.patente else None,
                membro_db.cargo_interno.role_id if membro_db.cargo_interno else None,
                cfg.cargo_membro_gar_id,
            )
            if rid is not None
        }

        current_managed_roles = after_role_ids & managed_role_ids
        nick_diverged = after.nick != expected_nick
        roles_diverged = current_managed_roles != expected_managed_roles

        relevant_nick_div = nick_changed and nick_diverged
        relevant_roles_div = managed_roles_changed and roles_diverged
        if not relevant_nick_div and not relevant_roles_div:
            return

        # Breve pausa para garantir disponibilidade do registro no Audit Log
        await asyncio.sleep(0.4)
        if is_internal_member_update(self.bot, after.id):
            return

        actions_to_check: list[discord.AuditLogAction] = []
        if relevant_nick_div:
            actions_to_check.append(discord.AuditLogAction.member_update)
        if relevant_roles_div:
            actions_to_check.append(discord.AuditLogAction.member_role_update)

        executor = await self._find_audit_executor(guild, after.id, actions_to_check)

        if (
            executor is not None
            and self.bot.user is not None
            and executor.id == self.bot.user.id
        ):
            return

        executor_member: Optional[discord.Member] = None
        if isinstance(executor, discord.Member):
            executor_member = executor
        elif executor is not None:
            executor_member = await _resolve_member(guild, executor.id)

        executor_is_admin = (
            await is_member_admin(executor_member, cfg.cargo_adm_id)
            if executor_member is not None
            else False
        )

        # Opção B (Parte 1): Não-ADM alterou apelido -> reverte automaticamente
        if relevant_nick_div and executor_member is not None and not executor_is_admin:
            mark_internal_member_update(self.bot, after.id)
            reverted = False
            try:
                await after.edit(
                    nick=expected_nick,
                    reason="G.A.R: apelido restaurado para o padrão oficial",
                )
                reverted = True
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.warning(
                    "Não foi possível reverter apelido de %s (%s): %s",
                    after.id,
                    guild.id,
                    exc,
                )

            if reverted and not relevant_roles_div:
                return

        # Opção B (Parte 2): ADM alterou manualmente ou houve mudança de cargos -> envia alerta
        if not self._check_and_set_alert_cooldown(guild.id, after.id):
            return

        target_channel_id = cfg.canal_logs_id or cfg.canal_aprovacoes_id
        target_channel = await _resolve_sendable_channel(guild, target_channel_id)
        if target_channel is None:
            return

        # Lê estado mais recente do cache para o cartão de alerta
        latest_member = guild.get_member(after.id) or after
        latest_managed_roles = {r.id for r in latest_member.roles} & managed_role_ids

        nick_div = latest_member.nick != expected_nick
        roles_div = latest_managed_roles != expected_managed_roles
        if not nick_div and not roles_div:
            return
        if nick_div and roles_div:
            motivo_deteccao = "Apelido e cargos divergentes"
        elif nick_div:
            motivo_deteccao = "Apelido divergente"
        else:
            motivo_deteccao = "Cargos divergentes"

        logo_ref, _, visual_files = resolve_visual_assets(
            cfg.logo_url,
            include_logo=True,
            include_banner=False,
        )
        alert_view = build_sync_alert_view(
            member_id=after.id,
            cfg=cfg,
            executor_id=executor.id if executor is not None else None,
            motivo_deteccao=motivo_deteccao,
            expected_nick=expected_nick,
            current_nick=latest_member.nick,
            expected_roles_desc=_format_role_ids(expected_managed_roles),
            current_roles_desc=_format_role_ids(latest_managed_roles),
            logo_url=logo_ref,
        )
        try:
            await target_channel.send(
                view=alert_view,
                files=visual_files,
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            logger.warning(
                "Não foi possível enviar alerta de dessincronia no canal %s: %s",
                target_channel.id,
                exc,
            )
