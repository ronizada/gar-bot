from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Callable, Optional, Sequence

import discord
from discord import ui
from discord.ext import commands

from config import DEFAULT_ACCENT_HEX
from core.nickname import format_nickname, parse_nickname
from core.permissions import is_guild_admin
from core.time_utils import format_discord_ts, now_utc
from core.ui import (
    ALLOWED_MENTIONS_USERS_ONLY,
    DEFAULT_LOGO_FILENAME,
    add_banner,
    add_divider,
    add_footer,
    add_header,
    build_labeled_select,
    build_notice_view,
    create_container,
    resolve_edit_logo,
    resolve_visual_assets,
)
from database.models import CargoInterno, GuildConfig, Membro, Patente, SolicitacaoMembro
from cogs.membros.importer import ImportCandidate, ImportSkipped

logger = logging.getLogger(__name__)


# ---------- Helpers internos de sincronização ----------


def mark_internal_member_update(bot: commands.Bot, member_id: int) -> None:
    """Marca uma atualização interna do bot para não disparar alertas de dessincronia."""
    fn = getattr(bot, "mark_internal_member_update", None)
    if callable(fn):
        fn(member_id)


def is_internal_member_update(bot: commands.Bot, member_id: int) -> bool:
    """Verifica se a alteração recente no membro foi originada pelo próprio bot."""
    fn = getattr(bot, "is_internal_member_update", None)
    if callable(fn):
        return bool(fn(member_id))
    return False


async def get_managed_role_sets(
    config_repo, guild_id: int
) -> tuple[set[int], set[int]]:
    """Retorna (all_patente_role_ids, all_cargo_role_ids) cadastrados no servidor."""
    patentes = await config_repo.list_patentes(guild_id, apenas_ativos=False)
    cargos = await config_repo.list_cargos_internos(guild_id, apenas_ativos=False)
    patente_role_ids = {p.role_id for p in patentes if p.role_id is not None}
    cargo_role_ids = {c.role_id for c in cargos if c.role_id is not None}
    return patente_role_ids, cargo_role_ids


async def apply_member_discord_state(
    bot: commands.Bot,
    member: discord.Member,
    membro_db: Membro,
    cfg: GuildConfig,
    *,
    old_patente_role_id: int | None = None,
    old_cargo_role_id: int | None = None,
    all_patente_role_ids: set[int] | None = None,
    all_cargo_role_ids: set[int] | None = None,
) -> list[str]:
    """
    Aplica no Discord o apelido oficial (`<Sigla> <Nome> | <ID>`) e os cargos
    vinculados à patente, ao cargo interno e ao cargo geral da GAR.

    Nunca levanta exceção por falta de permissão/hierarquia; retorna uma lista
    de avisos legíveis caso alguma alteração não possa ser aplicada.
    """
    warnings: list[str] = []
    mark_internal_member_update(bot, member.id)

    # 1. Apelido oficial
    sigla = membro_db.patente.sigla if membro_db.patente else ""
    expected_nick = format_nickname(sigla, membro_db.nome_rp, membro_db.passaporte_id)
    if member.nick != expected_nick:
        mark_internal_member_update(bot, member.id)
        try:
            await member.edit(
                nick=expected_nick,
                reason="G.A.R: sincronização automática de apelido",
            )
        except discord.Forbidden:
            if member.id == member.guild.owner_id:
                warnings.append(
                    f"Não é possível alterar automaticamente o apelido do dono do servidor ({member.mention}) — "
                    f"ajuste manualmente para `{expected_nick}`."
                )
            else:
                warnings.append(
                    f"Não foi possível alterar o apelido de {member.mention} para `{expected_nick}` — "
                    "verifique se o cargo do bot está acima dele na hierarquia."
                )
        except discord.HTTPException as exc:
            warnings.append(
                f"Não foi possível alterar o apelido de {member.mention} ({exc.text or exc})."
            )

    # 2. Cálculo de cargos desejados e cargos a remover
    desired_patente_role_id = membro_db.patente.role_id if membro_db.patente else None
    desired_cargo_role_id = (
        membro_db.cargo_interno.role_id if membro_db.cargo_interno else None
    )
    desired_gar_role_id = cfg.cargo_membro_gar_id

    desired_role_ids: set[int] = {
        rid
        for rid in (desired_patente_role_id, desired_cargo_role_id, desired_gar_role_id)
        if rid is not None
    }

    current_role_ids = {role.id for role in member.roles}

    remove_candidate_ids: set[int] = set()
    if old_patente_role_id is not None and old_patente_role_id not in desired_role_ids:
        remove_candidate_ids.add(old_patente_role_id)
    if old_cargo_role_id is not None and old_cargo_role_id not in desired_role_ids:
        remove_candidate_ids.add(old_cargo_role_id)
    if all_patente_role_ids:
        remove_candidate_ids.update(all_patente_role_ids - desired_role_ids)
    if all_cargo_role_ids:
        remove_candidate_ids.update(all_cargo_role_ids - desired_role_ids)

    roles_to_remove: list[discord.Role] = []
    for rid in remove_candidate_ids:
        if rid in current_role_ids:
            role = member.guild.get_role(rid)
            if role is not None and not role.is_default():
                roles_to_remove.append(role)

    roles_to_add: list[discord.Role] = []
    for rid in desired_role_ids:
        if rid not in current_role_ids:
            role = member.guild.get_role(rid)
            if role is None:
                warnings.append(f"Um cargo vinculado ao cadastro (ID `{rid}`) não foi encontrado neste servidor.")
            elif not role.is_default():
                roles_to_add.append(role)

    # 3. Remoção de cargos antigos/divergentes
    if roles_to_remove:
        mark_internal_member_update(bot, member.id)
        try:
            await member.remove_roles(
                *roles_to_remove,
                reason="G.A.R: remoção de cargos anteriores",
            )
        except (discord.Forbidden, discord.HTTPException):
            for role in roles_to_remove:
                mark_internal_member_update(bot, member.id)
                try:
                    await member.remove_roles(
                        role,
                        reason="G.A.R: remoção de cargo anterior",
                    )
                except discord.Forbidden:
                    warnings.append(
                        f"Não foi possível remover o cargo {role.mention} — "
                        "verifique se o cargo do bot está acima dele na hierarquia."
                    )
                except discord.HTTPException as exc:
                    warnings.append(
                        f"Não foi possível remover o cargo {role.mention} ({exc.text or exc})."
                    )

    # 4. Adição de cargos oficiais
    if roles_to_add:
        mark_internal_member_update(bot, member.id)
        try:
            await member.add_roles(
                *roles_to_add,
                reason="G.A.R: sincronização automática de cargos",
            )
        except (discord.Forbidden, discord.HTTPException):
            for role in roles_to_add:
                mark_internal_member_update(bot, member.id)
                try:
                    await member.add_roles(
                        role,
                        reason="G.A.R: sincronização automática de cargo",
                    )
                except discord.Forbidden:
                    warnings.append(
                        f"Não foi possível aplicar o cargo {role.mention} — "
                        "verifique se o cargo do bot está acima dele na hierarquia."
                    )
                except discord.HTTPException as exc:
                    warnings.append(
                        f"Não foi possível aplicar o cargo {role.mention} ({exc.text or exc})."
                    )

    return warnings


async def clear_member_discord_state(
    bot: commands.Bot,
    member: discord.Member,
    cfg: GuildConfig,
    *,
    all_patente_role_ids: set[int],
    all_cargo_role_ids: set[int],
    remover_cargos: bool = True,
    limpar_apelido: bool = True,
) -> list[str]:
    """Remove cargos gerenciados da G.A.R e/ou limpa o apelido de um integrante no Discord."""
    warnings: list[str] = []

    if remover_cargos:
        managed_ids = set(all_patente_role_ids) | set(all_cargo_role_ids)
        if cfg.cargo_membro_gar_id is not None:
            managed_ids.add(cfg.cargo_membro_gar_id)

        roles_to_remove = [
            role
            for role in member.roles
            if role.id in managed_ids and not role.is_default()
        ]
        if roles_to_remove:
            mark_internal_member_update(bot, member.id)
            try:
                await member.remove_roles(
                    *roles_to_remove,
                    reason="G.A.R: remoção de cargos após desligamento",
                )
            except (discord.Forbidden, discord.HTTPException):
                for role in roles_to_remove:
                    mark_internal_member_update(bot, member.id)
                    try:
                        await member.remove_roles(
                            role,
                            reason="G.A.R: remoção de cargo após desligamento",
                        )
                    except discord.Forbidden:
                        warnings.append(
                            f"Não foi possível remover o cargo {role.mention} — "
                            "verifique se o cargo do bot está acima dele na hierarquia."
                        )
                    except discord.HTTPException as exc:
                        warnings.append(
                            f"Não foi possível remover o cargo {role.mention} ({exc.text or exc})."
                        )

    if limpar_apelido and member.nick is not None:
        mark_internal_member_update(bot, member.id)
        try:
            await member.edit(
                nick=None,
                reason="G.A.R: limpeza de apelido após desligamento",
            )
        except discord.Forbidden:
            if member.id == member.guild.owner_id:
                warnings.append(
                    f"Não é possível limpar automaticamente o apelido do dono do servidor ({member.mention})."
                )
            else:
                warnings.append(
                    f"Não foi possível limpar o apelido de {member.mention} — "
                    "verifique se o cargo do bot está acima dele na hierarquia."
                )
        except discord.HTTPException as exc:
            warnings.append(
                f"Não foi possível limpar o apelido de {member.mention} ({exc.text or exc})."
            )

    return warnings


# ---------- Helpers de formatação e Discord ----------


def _format_patente(patente: Optional[Patente], *, include_role: bool = True) -> str:
    if patente is None:
        return "*Não definida*"
    base = f"{patente.nome} (`{patente.sigla}`)"
    if include_role and patente.role_id:
        return f"{base} · <@&{patente.role_id}>"
    return base


def _format_patente_highlight(
    patente: Optional[Patente], *, include_role: bool = True
) -> str:
    if patente is None:
        return "*Não definida*"
    base = f"**{patente.nome}** (`{patente.sigla}`)"
    if include_role and patente.role_id:
        return f"{base} · <@&{patente.role_id}>"
    return base


def _format_cargo(cargo: Optional[CargoInterno], *, include_role: bool = True) -> str:
    if cargo is None:
        return "*Nenhum*"
    if include_role and cargo.role_id:
        return f"{cargo.nome} · <@&{cargo.role_id}>"
    return cargo.nome


def _format_cargo_highlight(
    cargo: Optional[CargoInterno], *, include_role: bool = True
) -> str:
    if cargo is None:
        return "*Nenhum*"
    base = f"**{cargo.nome}**"
    if include_role and cargo.role_id:
        return f"{base} · <@&{cargo.role_id}>"
    return base


def _build_warnings_text(warnings: Optional[Sequence[str]]) -> Optional[str]:
    if not warnings:
        return None
    lines = "\n".join(f"• {w}" for w in warnings)
    return f"**Observações**\n{lines}"


def _add_warnings_section(
    container: ui.Container, warnings: Optional[Sequence[str]]
) -> None:
    text = _build_warnings_text(warnings)
    if text:
        add_divider(container)
        container.add_item(ui.TextDisplay(text))


def _format_warnings_block(warnings: Optional[Sequence[str]]) -> str:
    text = _build_warnings_text(warnings)
    return f"\n\n{text}" if text else ""


async def _edit_card_with_logo(
    message: discord.Message,
    view_builder: Callable[[Optional[str]], ui.LayoutView],
    *,
    cfg_logo_url: Optional[str],
) -> None:
    """Edita um cartão Components V2 preservando o brasão local ou configurado."""
    logo_ref, logo_files = resolve_edit_logo(cfg_logo_url, message)
    kept_attachments = [
        att for att in message.attachments if att.filename != DEFAULT_LOGO_FILENAME
    ]
    view = view_builder(logo_ref)

    try:
        if logo_files:
            await message.edit(
                view=view,
                attachments=[*kept_attachments, *logo_files],
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
        else:
            await message.edit(
                view=view,
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
    except discord.HTTPException:
        if not logo_files and not cfg_logo_url:
            fresh_logo, _, fresh_files = resolve_visual_assets(
                None,
                include_logo=True,
                include_banner=False,
            )
            retry_view = view_builder(fresh_logo)
            if fresh_files:
                await message.edit(
                    view=retry_view,
                    attachments=[*kept_attachments, *fresh_files],
                    allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                )
            else:
                await message.edit(
                    view=retry_view,
                    allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
                )
        else:
            raise


async def _resolve_sendable_channel(
    guild: discord.Guild, channel_id: Optional[int]
) -> Optional[discord.TextChannel | discord.Thread]:
    if not channel_id:
        return None
    channel = guild.get_channel(channel_id) or guild.get_thread(channel_id)
    if channel is None:
        try:
            channel = await guild.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None
    if isinstance(channel, (discord.TextChannel, discord.Thread)):
        return channel
    return None


async def _resolve_member(
    guild: discord.Guild, member_id: int
) -> Optional[discord.Member]:
    member = guild.get_member(member_id)
    if member is not None:
        return member
    try:
        return await guild.fetch_member(member_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return None


async def _try_send_dm(
    bot: commands.Bot,
    member: Optional[discord.Member],
    user_id: int,
    view: ui.LayoutView,
    *,
    files: Sequence[discord.File] = (),
) -> bool:
    target: Optional[discord.abc.User] = member
    if target is None:
        target = bot.get_user(user_id)
        if target is None:
            try:
                target = await bot.fetch_user(user_id)
            except (discord.NotFound, discord.HTTPException):
                return False
    try:
        if files:
            await target.send(
                view=view,
                files=list(files),
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
        else:
            await target.send(
                view=view,
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
        return True
    except (discord.Forbidden, discord.HTTPException):
        return False


async def _send_ephemeral_notice(
    interaction: discord.Interaction,
    *,
    title: str,
    description: str,
    eyebrow: Optional[str] = "G.A.R · MEMBROS",
    accent_hex: Optional[str] = DEFAULT_ACCENT_HEX,
    logo_url: Optional[str] = None,
    footer: Optional[str] = None,
    extra_sections: Optional[Sequence[str]] = None,
) -> None:
    view = build_notice_view(
        eyebrow=eyebrow,
        title=title,
        description=description,
        accent_hex=accent_hex,
        logo_url=logo_url,
        footer=footer,
        extra_sections=extra_sections,
    )
    if interaction.response.is_done():
        await interaction.followup.send(
            view=view,
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )
    else:
        await interaction.response.send_message(
            view=view,
            ephemeral=True,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )


# ---------- Construtores de Cartões Components V2 ----------


def build_aprovacao_card_view(
    sol: SolicitacaoMembro,
    cfg: GuildConfig,
    *,
    membro_anterior: Optional[Membro] = None,
    status: Optional[str] = None,
    decidido_por_id: Optional[int] = None,
    decidido_em: Optional[datetime] = None,
    motivo_recusa: Optional[str] = None,
    warnings: Optional[Sequence[str]] = None,
    logo_url: Optional[str] = None,
) -> ui.LayoutView:
    """Monta o cartão Components V2 de solicitação (pendente, aprovada ou recusada)."""
    effective_status = (status or sol.status or "pendente").lower()
    is_update = sol.tipo == "atualizacao"
    tipo_label = "Atualização de cadastro" if is_update else "Novo registro"

    if effective_status == "aprovado":
        status_badge = "`APROVADA`"
    elif effective_status == "recusado":
        status_badge = "`RECUSADA`"
    else:
        status_badge = "`PENDENTE`"

    resolved_logo = logo_url if logo_url is not None else cfg.logo_url

    view = ui.LayoutView(timeout=None)
    container = create_container(cfg.cor_hex)
    add_header(
        container,
        eyebrow=f"COMANDO G.A.R · SOLICITAÇÃO #{sol.id:04d}",
        title=tipo_label,
        subtitle=f"<@{sol.discord_id}> · {status_badge}",
        logo_url=resolved_logo,
    )
    add_divider(container, large=True)

    nick_novo = format_nickname(sol.patente.sigla, sol.nome_rp, sol.passaporte_id)

    if is_update and membro_anterior is not None:
        nick_antigo = format_nickname(
            membro_anterior.patente.sigla,
            membro_anterior.nome_rp,
            membro_anterior.passaporte_id,
        )

        def _diff_plain(before: str, after: str) -> str:
            return f"{before} → **{after}**" if before != after else after

        def _diff_code(before: str, after: str) -> str:
            return f"`{before}` → **`{after}`**" if before != after else f"`{after}`"

        if membro_anterior.patente_id != sol.patente_id:
            before_pat = _format_patente(membro_anterior.patente, include_role=False)
            if sol.patente is not None:
                after_pat = f"**{sol.patente.nome} (`{sol.patente.sigla}`)**"
                if sol.patente.role_id:
                    after_pat = f"{after_pat} · <@&{sol.patente.role_id}>"
            else:
                after_pat = "*Não definida*"
            patente_txt = f"{before_pat} → {after_pat}"
        else:
            patente_txt = _format_patente(sol.patente, include_role=True)

        if membro_anterior.cargo_interno_id != sol.cargo_interno_id:
            cargo_txt = (
                f"{_format_cargo(membro_anterior.cargo_interno, include_role=False)} → "
                f"{_format_cargo_highlight(sol.cargo_interno, include_role=True)}"
            )
        else:
            cargo_txt = _format_cargo(sol.cargo_interno, include_role=True)

        fields: list[str] = [
            f"**Apelido oficial**\n{_diff_code(nick_antigo, nick_novo)}",
            (
                f"**QRA · Passaporte**\n"
                f"{_diff_plain(membro_anterior.nome_rp, sol.nome_rp)} · "
                f"{_diff_code(membro_anterior.passaporte_id, sol.passaporte_id)}"
            ),
            f"**Patente**\n{patente_txt}",
            f"**Cargo interno**\n{cargo_txt}",
        ]
    else:
        fields = [
            f"**Apelido oficial**\n`{nick_novo}`",
            f"**QRA · Passaporte**\n{sol.nome_rp} · `{sol.passaporte_id}`",
            f"**Patente**\n{_format_patente(sol.patente, include_role=True)}",
            f"**Cargo interno**\n{_format_cargo(sol.cargo_interno, include_role=True)}",
        ]

    if cfg.cargo_membro_gar_id:
        fields.append(f"**Cargo geral**\n<@&{cfg.cargo_membro_gar_id}>")

    container.add_item(ui.TextDisplay("\n\n".join(fields)))
    add_divider(container)

    if effective_status == "pendente":
        container.add_item(
            ui.TextDisplay(
                f"-# Aguardando análise do Comando · Enviada em {format_discord_ts(sol.criado_em, 'f')}"
            )
        )
        container.add_item(
            ui.ActionRow(
                ApproveSolicitacaoButton(sol.id),
                RejectSolicitacaoButton(sol.id),
            )
        )
    elif effective_status == "aprovado":
        actor_id = decidido_por_id or sol.aprovado_por_id
        decided = decidido_em or sol.decidido_em or now_utc()
        actor_txt = f"<@{actor_id}>" if actor_id else "*Comando*"
        container.add_item(
            ui.TextDisplay(
                f"**Decisão**\nAprovada por {actor_txt} em {format_discord_ts(decided, 'f')}"
            )
        )
        _add_warnings_section(container, warnings)
    else:
        actor_id = decidido_por_id or sol.aprovado_por_id
        decided = decidido_em or sol.decidido_em or now_utc()
        reason = motivo_recusa if motivo_recusa is not None else sol.motivo_recusa
        actor_txt = f"<@{actor_id}>" if actor_id else "*Comando*"
        reason_txt = reason if reason else "*Não informado*"
        container.add_item(
            ui.TextDisplay(
                f"**Decisão**\n"
                f"Recusada por {actor_txt} em {format_discord_ts(decided, 'f')}\n\n"
                f"**Motivo**\n{reason_txt}"
            )
        )

    add_divider(container)
    add_footer(container, f"G.A.R · 1º BPM · Solicitação #{sol.id:04d} · ID {sol.discord_id}")
    view.add_item(container)
    return view


def build_sync_alert_view(
    *,
    member_id: int,
    cfg: GuildConfig,
    executor_id: Optional[int],
    motivo_deteccao: str,
    expected_nick: str,
    current_nick: Optional[str],
    expected_roles_desc: str,
    current_roles_desc: str,
    logo_url: Optional[str] = None,
) -> ui.LayoutView:
    """Cartão Components V2 de alerta de divergência manual (Proteção Híbrida Opção B)."""
    view = ui.LayoutView(timeout=None)
    container = create_container(cfg.cor_hex)

    resolved_logo = logo_url if logo_url is not None else cfg.logo_url
    executor_txt = f"<@{executor_id}>" if executor_id else "*Não identificado*"
    current_nick_txt = f"`{current_nick}`" if current_nick else "*Sem apelido definido*"

    add_header(
        container,
        eyebrow="COMANDO G.A.R · AUDITORIA",
        title="Alteração manual detectada",
        subtitle=f"<@{member_id}> · {motivo_deteccao}",
        logo_url=resolved_logo,
    )
    add_divider(container, large=True)
    container.add_item(
        ui.TextDisplay(
            f"**Responsável · Data**\n{executor_txt} · {format_discord_ts(now_utc(), 'f')}"
        )
    )
    add_divider(container)
    container.add_item(
        ui.TextDisplay(
            f"**Apelido (oficial → atual)**\n`{expected_nick}` → {current_nick_txt}\n\n"
            f"**Cargos (oficiais → atuais)**\n{expected_roles_desc} → {current_roles_desc}"
        )
    )
    add_divider(container)
    container.add_item(
        ui.TextDisplay(
            "-# Reverte o perfil para o cadastro oficial ou confirma a alteração feita manualmente."
        )
    )
    container.add_item(
        ui.ActionRow(
            RevertMemberSyncButton(member_id),
            AcceptMemberSyncButton(member_id),
        )
    )
    add_divider(container)
    add_footer(container, f"G.A.R · 1º BPM · Auditoria · ID {member_id}")
    view.add_item(container)
    return view


def build_sync_resolved_view(
    *,
    member_id: int,
    membro_db: Membro,
    cfg: GuildConfig,
    status_line: str,
    warnings: Optional[Sequence[str]] = None,
    logo_url: Optional[str] = None,
) -> ui.LayoutView:
    """Cartão Components V2 após resolução do alerta de divergência (sem botões)."""
    view = ui.LayoutView(timeout=None)
    container = create_container(cfg.cor_hex)
    resolved_logo = logo_url if logo_url is not None else cfg.logo_url
    expected_nick = format_nickname(
        membro_db.patente.sigla, membro_db.nome_rp, membro_db.passaporte_id
    )
    add_header(
        container,
        eyebrow="COMANDO G.A.R · AUDITORIA",
        title="Sincronização concluída",
        subtitle=status_line,
        logo_url=resolved_logo,
    )
    add_divider(container, large=True)
    container.add_item(
        ui.TextDisplay(
            f"**Integrante · Apelido oficial**\n<@{member_id}> · `{expected_nick}`\n\n"
            f"**QRA · Passaporte**\n{membro_db.nome_rp} · `{membro_db.passaporte_id}`\n\n"
            f"**Patente**\n{_format_patente(membro_db.patente, include_role=True)}\n\n"
            f"**Cargo interno**\n{_format_cargo(membro_db.cargo_interno, include_role=True)}"
        )
    )
    _add_warnings_section(container, warnings)
    add_divider(container)
    add_footer(
        container,
        f"G.A.R · 1º BPM · {format_discord_ts(now_utc(), 'f')} · ID {member_id}",
    )
    view.add_item(container)
    return view


def build_membro_ficha_view(
    *,
    member: discord.Member,
    membro_db: Membro,
    cfg: GuildConfig,
    managed_role_ids: set[int],
) -> ui.LayoutView:
    """Ficha completa de um integrante cadastrado em Components V2."""
    expected_nick = format_nickname(
        membro_db.patente.sigla, membro_db.nome_rp, membro_db.passaporte_id
    )
    expected_role_ids = {
        rid
        for rid in (
            membro_db.patente.role_id if membro_db.patente else None,
            membro_db.cargo_interno.role_id if membro_db.cargo_interno else None,
            cfg.cargo_membro_gar_id,
        )
        if rid is not None
    }
    current_managed_ids = {r.id for r in member.roles} & managed_role_ids

    nick_ok = member.nick == expected_nick
    roles_ok = current_managed_ids == expected_role_ids
    sync_status = "`SINCRONIZADO`" if (nick_ok and roles_ok) else "`DESSINCRONIZADO`"
    nick_badge = "`OK`" if nick_ok else "`DIVERGENTE`"
    status_cadastro = "`ATIVO`" if membro_db.ativo else "`INATIVO`"

    avatar_url = member.display_avatar.url if member.display_avatar else cfg.logo_url
    title_name = (
        f"{membro_db.patente.sigla} {membro_db.nome_rp}"
        if membro_db.patente
        else membro_db.nome_rp
    )

    view = ui.LayoutView(timeout=None)
    container = create_container(cfg.cor_hex)
    add_header(
        container,
        eyebrow="G.A.R · FICHA DO INTEGRANTE",
        title=title_name,
        subtitle=f"{member.mention} · {status_cadastro}",
        logo_url=avatar_url,
    )
    add_divider(container, large=True)
    container.add_item(
        ui.TextDisplay(
            f"**Apelido oficial**\n`{expected_nick}`\n\n"
            f"**QRA · Passaporte**\n{membro_db.nome_rp} · `{membro_db.passaporte_id}`\n\n"
            f"**Patente**\n{_format_patente(membro_db.patente, include_role=True)}\n\n"
            f"**Cargo interno**\n{_format_cargo(membro_db.cargo_interno, include_role=True)}"
        )
    )
    add_divider(container)
    container.add_item(
        ui.TextDisplay(
            f"**Apelido no Discord · Sincronia**\n`{member.nick or member.display_name}` · {nick_badge} · {sync_status}\n\n"
            f"**Cadastro · Última atualização**\n"
            f"{format_discord_ts(membro_db.criado_em, 'f')} · {format_discord_ts(membro_db.atualizado_em, 'f')}"
        )
    )
    add_divider(container)
    add_footer(container, f"G.A.R · 1º BPM · Ficha individual · ID {member.id}")
    view.add_item(container)
    return view


def build_membro_removed_view(
    *,
    member_id: int,
    membro_db: Membro,
    cfg: GuildConfig,
    removido_por_id: Optional[int],
    automatico_saida: bool = False,
    motivo: Optional[str] = None,
    warnings: Optional[Sequence[str]] = None,
    logo_url: Optional[str] = None,
) -> ui.LayoutView:
    """Cartão Components V2 de log para desligamento/remoção ou saída do servidor."""
    view = ui.LayoutView(timeout=None)
    container = create_container(cfg.cor_hex)
    resolved_logo = logo_url if logo_url is not None else cfg.logo_url
    last_nick = format_nickname(
        membro_db.patente.sigla, membro_db.nome_rp, membro_db.passaporte_id
    )

    if automatico_saida:
        title = "Integrante saiu do servidor"
        subtitle = f"<@{member_id}> · `INATIVO`"
        situacao = "Cadastro desativado automaticamente na saída do servidor."
    else:
        title = "Cadastro removido"
        actor_txt = f"<@{removido_por_id}>" if removido_por_id else "*Comando*"
        subtitle = f"Removido por {actor_txt} · `INATIVO`"
        situacao = "Cadastro desativado pelo Comando."

    add_header(
        container,
        eyebrow="COMANDO G.A.R · AUDITORIA",
        title=title,
        subtitle=subtitle,
        logo_url=resolved_logo,
    )
    add_divider(container, large=True)

    fields = [
        f"**Integrante · Último apelido**\n<@{member_id}> · `{last_nick}`",
        f"**QRA · Passaporte**\n{membro_db.nome_rp} · `{membro_db.passaporte_id}`",
        f"**Patente**\n{_format_patente(membro_db.patente, include_role=True)}",
        f"**Cargo interno**\n{_format_cargo(membro_db.cargo_interno, include_role=True)}",
        f"**Situação**\n{situacao}",
    ]
    if motivo and motivo.strip():
        fields.append(f"**Motivo**\n{motivo.strip()}")

    container.add_item(ui.TextDisplay("\n\n".join(fields)))
    _add_warnings_section(container, warnings)
    add_divider(container)
    add_footer(
        container,
        f"G.A.R · 1º BPM · {format_discord_ts(now_utc(), 'f')} · ID {member_id}",
    )
    view.add_item(container)
    return view


# ---------- Modais modernos (ui.Label + ui.TextInput + ui.Select) ----------


class SolicitacaoMembroModal(ui.Modal):
    def __init__(
        self,
        *,
        bot: commands.Bot,
        tipo: str,
        patentes: Sequence[Patente],
        cargos_internos: Sequence[CargoInterno],
        membro_atual: Optional[Membro] = None,
    ) -> None:
        title = (
            "Atualizar cadastro — G.A.R"
            if tipo == "atualizacao"
            else "Novo registro — G.A.R"
        )
        super().__init__(title=title, timeout=300)
        self.bot = bot
        self.tipo = tipo
        self.membro_atual = membro_atual

        # 1. Nome (QRA)
        self.nome_input = ui.TextInput(
            style=discord.TextStyle.short,
            placeholder="Ex.: Lucas Silva",
            default=membro_atual.nome_rp if membro_atual else None,
            required=True,
            min_length=2,
            max_length=100,
        )
        self.add_item(
            ui.Label(
                text="Nome (QRA)",
                description="Informe apenas seu nome, sem a sigla da patente.",
                component=self.nome_input,
            )
        )

        # 2. ID / Passaporte
        self.passaporte_input = ui.TextInput(
            style=discord.TextStyle.short,
            placeholder="Ex.: 336",
            default=membro_atual.passaporte_id if membro_atual else None,
            required=True,
            min_length=1,
            max_length=32,
        )
        self.add_item(
            ui.Label(
                text="ID / Passaporte",
                description="Número do seu passaporte na cidade.",
                component=self.passaporte_input,
            )
        )

        # 3. Patente (Select obrigatório — exibe apenas o nome da patente)
        patente_options = [
            discord.SelectOption(
                label=p.nome[:100],
                value=str(p.id),
                default=bool(membro_atual and membro_atual.patente_id == p.id),
            )
            for p in patentes[:25]
        ]
        patente_label, self.patente_select = build_labeled_select(
            text="Patente",
            description="Selecione sua patente no batalhão.",
            placeholder="Selecione a patente...",
            options=patente_options,
            min_values=1,
            max_values=1,
            required=True,
        )
        self.add_item(patente_label)

        # 4. Cargo interno (Select obrigatório)
        cargo_options = [
            discord.SelectOption(
                label=c.nome[:100],
                value=str(c.id),
                default=bool(membro_atual and membro_atual.cargo_interno_id == c.id),
            )
            for c in cargos_internos[:25]
        ]
        cargo_label, self.cargo_select = build_labeled_select(
            text="Cargo interno",
            description="Selecione seu cargo interno na G.A.R.",
            placeholder="Selecione o cargo interno...",
            options=cargo_options,
            min_values=1,
            max_values=1,
            required=True,
        )
        self.add_item(cargo_label)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await _send_ephemeral_notice(
                interaction,
                title="Ação inválida",
                description="Esta solicitação só pode ser enviada dentro de um servidor.",
            )
            return

        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        config_repo = self.bot.config_repo  # type: ignore[attr-defined]
        membro_repo = self.bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)

        nome_rp = " ".join(self.nome_input.value.strip().split())
        passaporte_id = self.passaporte_input.value.strip()
        if not nome_rp or not passaporte_id:
            await _send_ephemeral_notice(
                interaction,
                title="Dados inválidos",
                description="Preencha corretamente o **Nome (QRA)** e o **ID / Passaporte**.",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        if not self.patente_select.values:
            await _send_ephemeral_notice(
                interaction,
                title="Patente obrigatória",
                description="Selecione uma **patente** antes de enviar a solicitação.",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        if not self.cargo_select.values:
            await _send_ephemeral_notice(
                interaction,
                title="Cargo interno obrigatório",
                description="Selecione seu **cargo interno** na G.A.R antes de enviar a solicitação.",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        patente_id = int(self.patente_select.values[0])
        cargo_interno_id = int(self.cargo_select.values[0])

        canal_aprovacoes = await _resolve_sendable_channel(guild, cfg.canal_aprovacoes_id)
        if canal_aprovacoes is None:
            await _send_ephemeral_notice(
                interaction,
                title="Canal de aprovações indisponível",
                description=(
                    "O canal de aprovações não está configurado ou não está acessível.\n"
                    "Avise o Comando para configurar com `/config canais`."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        membro_anterior = await membro_repo.get_membro(guild.id, interaction.user.id)

        try:
            sol = await membro_repo.create_solicitacao(
                guild_id=guild.id,
                discord_id=interaction.user.id,
                tipo=self.tipo,
                nome_rp=nome_rp,
                passaporte_id=passaporte_id,
                patente_id=patente_id,
                cargo_interno_id=cargo_interno_id,
            )
        except ValueError as exc:
            await _send_ephemeral_notice(
                interaction,
                title="Solicitação pendente",
                description=str(exc),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        logo_ref, _, visual_files = resolve_visual_assets(
            cfg.logo_url,
            include_logo=True,
            include_banner=False,
        )
        card_view = build_aprovacao_card_view(
            sol,
            cfg,
            membro_anterior=membro_anterior if self.tipo == "atualizacao" else None,
            status="pendente",
            logo_url=logo_ref,
        )

        try:
            sent_msg = await canal_aprovacoes.send(
                view=card_view,
                files=visual_files,
                allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            logger.exception("Falha ao enviar cartão de solicitação #%s no canal %s", sol.id, canal_aprovacoes.id)
            # Evita deixar solicitação pendente órfã bloqueando o membro
            bot_id = self.bot.user.id if self.bot.user else 0
            try:
                await membro_repo.reject_solicitacao(
                    sol.id,
                    recusado_por_id=bot_id,
                    motivo="Falha automática ao publicar no canal de aprovações.",
                )
            except Exception:
                pass
            await _send_ephemeral_notice(
                interaction,
                title="Erro ao enviar solicitação",
                description=(
                    f"Não foi possível enviar o cartão no canal {canal_aprovacoes.mention}.\n"
                    f"Verifique as permissões do bot (`{exc}`)."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        await membro_repo.attach_solicitacao_message(
            sol.id,
            canal_id=canal_aprovacoes.id,
            mensagem_id=sent_msg.id,
        )

        nick_preview = format_nickname(sol.patente.sigla, sol.nome_rp, sol.passaporte_id)
        await _send_ephemeral_notice(
            interaction,
            title="Solicitação enviada ao Comando",
            description=(
                f"Sua solicitação `#{sol.id:04d}` foi encaminhada para análise.\n\n"
                "**Resumo enviado**\n"
                f"Apelido oficial: `{nick_preview}`\n"
                f"Patente: {_format_patente_highlight(sol.patente, include_role=False)}\n"
                f"Cargo interno: {_format_cargo_highlight(sol.cargo_interno, include_role=False)}\n\n"
                "-# Após a aprovação, seu apelido e seus cargos serão aplicados automaticamente."
            ),
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
            footer=f"G.A.R · 1º BPM · Solicitação #{sol.id:04d}",
        )

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        logger.exception("Erro no SolicitacaoMembroModal: %s", error)
        await _send_ephemeral_notice(
            interaction,
            title="Erro inesperado",
            description="Ocorreu um erro ao processar sua solicitação. Tente novamente ou informe o Comando.",
        )


class MotivoRecusaModal(ui.Modal):
    def __init__(
        self,
        *,
        bot: commands.Bot,
        sol_id: int,
        original_message: Optional[discord.Message] = None,
    ) -> None:
        super().__init__(title=f"Recusar solicitação #{sol_id:04d}", timeout=300)
        self.bot = bot
        self.sol_id = sol_id
        self.original_message = original_message

        self.motivo_input = ui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder="Descreva o motivo da recusa (opcional)...",
            required=False,
            max_length=500,
        )
        self.add_item(
            ui.Label(
                text="Motivo da recusa",
                description="Opcional. Será exibido no cartão e enviado ao solicitante por mensagem direta.",
                component=self.motivo_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return

        if not await is_guild_admin(interaction):
            await _send_ephemeral_notice(
                interaction,
                title="Acesso negado",
                description="Apenas administradores ou o Comando da G.A.R podem recusar solicitações.",
            )
            return

        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        config_repo = self.bot.config_repo  # type: ignore[attr-defined]
        membro_repo = self.bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)

        motivo = self.motivo_input.value.strip() or None
        try:
            sol = await membro_repo.reject_solicitacao(
                self.sol_id,
                recusado_por_id=interaction.user.id,
                motivo=motivo,
            )
        except ValueError as exc:
            await _send_ephemeral_notice(
                interaction,
                title="Solicitação já processada",
                description=str(exc),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        membro_anterior = (
            await membro_repo.get_membro(guild.id, sol.discord_id)
            if sol.tipo == "atualizacao"
            else None
        )

        # Edita cartão original preservando o brasão
        target_msg = self.original_message
        if target_msg is None and sol.canal_id and sol.mensagem_id:
            ch = await _resolve_sendable_channel(guild, sol.canal_id)
            if ch is not None:
                try:
                    target_msg = await ch.fetch_message(sol.mensagem_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    target_msg = None

        if target_msg is not None:
            try:
                await _edit_card_with_logo(
                    target_msg,
                    lambda logo_ref: build_aprovacao_card_view(
                        sol,
                        cfg,
                        membro_anterior=membro_anterior,
                        status="recusado",
                        decidido_por_id=interaction.user.id,
                        decidido_em=sol.decidido_em,
                        motivo_recusa=sol.motivo_recusa,
                        logo_url=logo_ref,
                    ),
                    cfg_logo_url=cfg.logo_url,
                )
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.warning("Não foi possível editar mensagem da solicitação #%s: %s", sol.id, exc)

        # Avisa solicitante na DM
        member = await _resolve_member(guild, sol.discord_id)
        motivo_txt = sol.motivo_recusa or "Não informado."
        dm_logo, _, dm_files = resolve_visual_assets(
            cfg.logo_url,
            include_logo=True,
            include_banner=False,
        )
        dm_view = build_notice_view(
            eyebrow=f"G.A.R · {guild.name.upper()}",
            title="Solicitação recusada",
            description=(
                f"Sua solicitação `#{sol.id:04d}` foi recusada por {interaction.user.mention}.\n\n"
                "**Motivo**\n"
                f"{motivo_txt}\n\n"
                "-# Revise seus dados e envie uma nova solicitação pelo painel de registro."
            ),
            accent_hex=cfg.cor_hex,
            logo_url=dm_logo,
            footer=f"G.A.R · 1º BPM · Solicitação #{sol.id:04d}",
        )
        dm_ok = await _try_send_dm(self.bot, member, sol.discord_id, dm_view, files=dm_files)
        dm_note = (
            ""
            if dm_ok
            else "\n\n-# Não foi possível notificar o integrante por mensagem direta (privacidade ativa)."
        )

        await _send_ephemeral_notice(
            interaction,
            title=f"Solicitação #{sol.id:04d} recusada",
            description=(
                f"Solicitação de <@{sol.discord_id}> recusada.\n\n"
                f"Motivo: {motivo_txt}{dm_note}"
            ),
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
        )

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        logger.exception("Erro no MotivoRecusaModal: %s", error)
        await _send_ephemeral_notice(
            interaction,
            title="Erro inesperado",
            description="Ocorreu um erro ao registrar a recusa.",
        )


# ---------- DynamicItems Persistentes (Aprovação / Recusa) ----------


class ApproveSolicitacaoButton(
    ui.DynamicItem[ui.Button],
    template=r"gar:sol:aprovar:(?P<sol_id>[0-9]+)",
):
    def __init__(self, sol_id: int) -> None:
        super().__init__(
            ui.Button(
                label="Aprovar",
                style=discord.ButtonStyle.secondary,
                custom_id=f"gar:sol:aprovar:{sol_id}",
            )
        )
        self.sol_id = sol_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: ui.Button,
        match: re.Match[str],
    ) -> ApproveSolicitacaoButton:
        return cls(int(match["sol_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return

        if not await is_guild_admin(interaction):
            await _send_ephemeral_notice(
                interaction,
                title="Acesso negado",
                description="Apenas administradores ou o Comando da G.A.R podem aprovar solicitações.",
            )
            return

        await interaction.response.defer(ephemeral=True)

        bot: commands.Bot = interaction.client  # type: ignore[assignment]
        guild = interaction.guild
        config_repo = bot.config_repo  # type: ignore[attr-defined]
        membro_repo = bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)

        sol_before = await membro_repo.get_solicitacao(self.sol_id)
        if sol_before is None:
            await _send_ephemeral_notice(
                interaction,
                title="Solicitação não encontrada",
                description=f"A solicitação `#{self.sol_id:04d}` não foi encontrada no sistema.",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        membro_anterior = (
            await membro_repo.get_membro(guild.id, sol_before.discord_id)
            if sol_before.tipo == "atualizacao"
            else None
        )

        try:
            result = await membro_repo.approve_solicitacao(
                self.sol_id,
                aprovado_por_id=interaction.user.id,
            )
        except ValueError as exc:
            await _send_ephemeral_notice(
                interaction,
                title="Solicitação já processada",
                description=str(exc),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        member = await _resolve_member(guild, result.membro.discord_id)
        all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
            config_repo, guild.id
        )

        if member is not None:
            warnings = await apply_member_discord_state(
                bot,
                member,
                result.membro,
                cfg,
                old_patente_role_id=result.old_patente_role_id,
                old_cargo_role_id=result.old_cargo_role_id,
                all_patente_role_ids=all_patente_role_ids,
                all_cargo_role_ids=all_cargo_role_ids,
            )
        else:
            warnings = [
                f"O integrante <@{result.membro.discord_id}> não está mais no servidor — "
                "o cadastro foi registrado, mas apelido e cargos não puderam ser aplicados."
            ]

        if interaction.message is not None:
            try:
                await _edit_card_with_logo(
                    interaction.message,
                    lambda logo_ref: build_aprovacao_card_view(
                        result.solicitacao,
                        cfg,
                        membro_anterior=membro_anterior,
                        status="aprovado",
                        decidido_por_id=interaction.user.id,
                        decidido_em=result.solicitacao.decidido_em,
                        warnings=warnings,
                        logo_url=logo_ref,
                    ),
                    cfg_logo_url=cfg.logo_url,
                )
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.warning(
                    "Não foi possível editar mensagem da solicitação #%s: %s",
                    self.sol_id,
                    exc,
                )

        nick_final = format_nickname(
            result.membro.patente.sigla,
            result.membro.nome_rp,
            result.membro.passaporte_id,
        )
        warnings_section = _build_warnings_text(warnings)
        extra_sections = [warnings_section] if warnings_section else None

        dm_logo, _, dm_files = resolve_visual_assets(
            cfg.logo_url,
            include_logo=True,
            include_banner=False,
        )
        dm_view = build_notice_view(
            eyebrow=f"G.A.R · {guild.name.upper()}",
            title="Cadastro aprovado",
            description=(
                f"Sua solicitação `#{result.solicitacao.id:04d}` foi aprovada por {interaction.user.mention}.\n\n"
                "**Dados oficiais**\n"
                f"Apelido oficial: `{nick_final}`\n"
                f"Patente: {_format_patente_highlight(result.membro.patente, include_role=False)}\n"
                f"Cargo interno: {_format_cargo_highlight(result.membro.cargo_interno, include_role=False)}"
            ),
            extra_sections=extra_sections,
            accent_hex=cfg.cor_hex,
            logo_url=dm_logo,
            footer=f"G.A.R · 1º BPM · Solicitação #{result.solicitacao.id:04d}",
        )
        dm_ok = await _try_send_dm(
            bot, member, result.membro.discord_id, dm_view, files=dm_files
        )
        dm_note = (
            ""
            if dm_ok
            else "\n\n-# Não foi possível notificar o integrante por mensagem direta (privacidade ativa)."
        )

        await _send_ephemeral_notice(
            interaction,
            title=f"Solicitação #{result.solicitacao.id:04d} aprovada",
            description=(
                f"Cadastro de <@{result.membro.discord_id}> aprovado e aplicado.\n\n"
                "**Dados aplicados**\n"
                f"Apelido oficial: `{nick_final}`\n"
                f"Patente: {_format_patente_highlight(result.membro.patente, include_role=True)}\n"
                f"Cargo interno: {_format_cargo_highlight(result.membro.cargo_interno, include_role=True)}"
                f"{dm_note}"
            ),
            extra_sections=extra_sections,
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
        )


class RejectSolicitacaoButton(
    ui.DynamicItem[ui.Button],
    template=r"gar:sol:recusar:(?P<sol_id>[0-9]+)",
):
    def __init__(self, sol_id: int) -> None:
        super().__init__(
            ui.Button(
                label="Recusar",
                style=discord.ButtonStyle.secondary,
                custom_id=f"gar:sol:recusar:{sol_id}",
            )
        )
        self.sol_id = sol_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: ui.Button,
        match: re.Match[str],
    ) -> RejectSolicitacaoButton:
        return cls(int(match["sol_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return

        if not await is_guild_admin(interaction):
            await _send_ephemeral_notice(
                interaction,
                title="Acesso negado",
                description="Apenas administradores ou o Comando da G.A.R podem recusar solicitações.",
            )
            return

        bot: commands.Bot = interaction.client  # type: ignore[assignment]
        membro_repo = bot.membro_repo  # type: ignore[attr-defined]
        sol = await membro_repo.get_solicitacao(self.sol_id)
        if sol is None:
            await _send_ephemeral_notice(
                interaction,
                title="Solicitação não encontrada",
                description=f"A solicitação `#{self.sol_id:04d}` não foi encontrada.",
            )
            return
        if sol.status != "pendente":
            await _send_ephemeral_notice(
                interaction,
                title="Solicitação já processada",
                description=f"Esta solicitação já foi finalizada (`{sol.status}`).",
            )
            return

        modal = MotivoRecusaModal(
            bot=bot,
            sol_id=self.sol_id,
            original_message=interaction.message,
        )
        await interaction.response.send_modal(modal)


# ---------- DynamicItems Persistentes (Sincronização Híbrida Opção B) ----------


class RevertMemberSyncButton(
    ui.DynamicItem[ui.Button],
    template=r"gar:sync:reverter:(?P<member_id>[0-9]+)",
):
    def __init__(self, member_id: int) -> None:
        super().__init__(
            ui.Button(
                label="Reverter alteração",
                style=discord.ButtonStyle.secondary,
                custom_id=f"gar:sync:reverter:{member_id}",
            )
        )
        self.member_id = member_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: ui.Button,
        match: re.Match[str],
    ) -> RevertMemberSyncButton:
        return cls(int(match["member_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return

        if not await is_guild_admin(interaction):
            await _send_ephemeral_notice(
                interaction,
                title="Acesso negado",
                description="Apenas administradores ou o Comando da G.A.R podem resolver alertas de auditoria.",
            )
            return

        await interaction.response.defer(ephemeral=True)

        bot: commands.Bot = interaction.client  # type: ignore[assignment]
        guild = interaction.guild
        config_repo = bot.config_repo  # type: ignore[attr-defined]
        membro_repo = bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)

        membro_db = await membro_repo.get_membro(guild.id, self.member_id)
        if membro_db is None or not membro_db.ativo:
            await _send_ephemeral_notice(
                interaction,
                title="Integrante não cadastrado",
                description=f"<@{self.member_id}> não possui cadastro ativo no sistema.",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        member = await _resolve_member(guild, self.member_id)
        if member is None:
            await _send_ephemeral_notice(
                interaction,
                title="Integrante fora do servidor",
                description=f"<@{self.member_id}> não foi encontrado neste servidor.",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
            config_repo, guild.id
        )
        warnings = await apply_member_discord_state(
            bot,
            member,
            membro_db,
            cfg,
            all_patente_role_ids=all_patente_role_ids,
            all_cargo_role_ids=all_cargo_role_ids,
        )

        status_line = f"Cadastro restaurado por {interaction.user.mention}"
        if interaction.message is not None:
            try:
                await _edit_card_with_logo(
                    interaction.message,
                    lambda logo_ref: build_sync_resolved_view(
                        member_id=self.member_id,
                        membro_db=membro_db,
                        cfg=cfg,
                        status_line=status_line,
                        warnings=warnings,
                        logo_url=logo_ref,
                    ),
                    cfg_logo_url=cfg.logo_url,
                )
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.warning("Falha ao editar alerta de sincronização: %s", exc)

        warnings_section = _build_warnings_text(warnings)
        await _send_ephemeral_notice(
            interaction,
            title="Reversão concluída",
            description=f"Apelido e cargos de {member.mention} foram restaurados conforme o cadastro oficial.",
            extra_sections=[warnings_section] if warnings_section else None,
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
        )


class AcceptMemberSyncButton(
    ui.DynamicItem[ui.Button],
    template=r"gar:sync:aceitar:(?P<member_id>[0-9]+)",
):
    def __init__(self, member_id: int) -> None:
        super().__init__(
            ui.Button(
                label="Confirmar alteração",
                style=discord.ButtonStyle.secondary,
                custom_id=f"gar:sync:aceitar:{member_id}",
            )
        )
        self.member_id = member_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: ui.Button,
        match: re.Match[str],
    ) -> AcceptMemberSyncButton:
        return cls(int(match["member_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return

        if not await is_guild_admin(interaction):
            await _send_ephemeral_notice(
                interaction,
                title="Acesso negado",
                description="Apenas administradores ou o Comando da G.A.R podem resolver alertas de auditoria.",
            )
            return

        await interaction.response.defer(ephemeral=True)

        bot: commands.Bot = interaction.client  # type: ignore[assignment]
        guild = interaction.guild
        config_repo = bot.config_repo  # type: ignore[attr-defined]
        membro_repo = bot.membro_repo  # type: ignore[attr-defined]
        cfg = await config_repo.get_config(guild.id)

        membro_db = await membro_repo.get_membro(guild.id, self.member_id)
        if membro_db is None or not membro_db.ativo:
            await _send_ephemeral_notice(
                interaction,
                title="Integrante não cadastrado",
                description=f"<@{self.member_id}> não possui cadastro ativo no sistema.",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        member = await _resolve_member(guild, self.member_id)
        if member is None:
            await _send_ephemeral_notice(
                interaction,
                title="Integrante fora do servidor",
                description=f"<@{self.member_id}> não foi encontrado neste servidor.",
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        patentes = await config_repo.list_patentes(guild.id, apenas_ativos=True)
        cargos = await config_repo.list_cargos_internos(guild.id, apenas_ativos=True)

        member_role_ids = {r.id for r in member.roles}
        expected_nick_db = format_nickname(
            membro_db.patente.sigla, membro_db.nome_rp, membro_db.passaporte_id
        )
        nick_changed = member.nick != expected_nick_db
        parsed = parse_nickname(member.nick)

        # 1. Detecta patente pela sigla do apelido
        patente_by_sigla: Optional[Patente] = None
        if parsed is not None:
            patente_by_sigla = await config_repo.find_patente_by_sigla(
                guild.id, parsed.sigla
            )

        # 2. Detecta patente pelos cargos atualmente no Discord
        matched_patentes_by_role = [
            p for p in patentes if p.role_id is not None and p.role_id in member_role_ids
        ]
        patente_by_role: Optional[Patente] = None
        if len(matched_patentes_by_role) == 1:
            patente_by_role = matched_patentes_by_role[0]
        elif len(matched_patentes_by_role) > 1:
            # Caso comum: ADM adicionou a nova patente antes de remover a antiga
            if patente_by_sigla and any(
                p.id == patente_by_sigla.id for p in matched_patentes_by_role
            ):
                patente_by_role = patente_by_sigla
            else:
                new_candidates = [
                    p for p in matched_patentes_by_role if p.id != membro_db.patente_id
                ]
                if len(new_candidates) == 1:
                    patente_by_role = new_candidates[0]
                else:
                    roles_txt = ", ".join(
                        f"**{p.nome}** (`{p.sigla}`)" for p in matched_patentes_by_role
                    )
                    await _send_ephemeral_notice(
                        interaction,
                        title="Ambiguidade de patentes",
                        description=(
                            f"{member.mention} possui múltiplos cargos de patente ativos ({roles_txt}), "
                            "impedindo identificar automaticamente qual deve permanecer.\n\n"
                            f"Use `/membro editar usuario:{member.mention}` para definir os dados oficiais."
                        ),
                        accent_hex=cfg.cor_hex,
                        logo_url=cfg.logo_url,
                    )
                    return

        # 3. Valida apelido alterado manualmente fora do padrão oficial
        if nick_changed and parsed is None:
            current_txt = f"`{member.nick}`" if member.nick else "*sem apelido*"
            await _send_ephemeral_notice(
                interaction,
                title="Apelido fora do padrão",
                description=(
                    f"O apelido atual de {member.mention} ({current_txt}) não segue o padrão "
                    "oficial `<Sigla> <Nome> | <ID>` (ex.: `Sd. Lucas Silva | 336`).\n\n"
                    f"Use `/membro editar usuario:{member.mention}` para atualizar a ficha corretamente."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        if nick_changed and parsed is not None and patente_by_sigla is None:
            await _send_ephemeral_notice(
                interaction,
                title="Sigla de patente não reconhecida",
                description=(
                    f"A sigla `{parsed.sigla}` no apelido `{member.nick}` não corresponde "
                    "a nenhuma patente ativa cadastrada.\n\n"
                    f"Use `/membro editar usuario:{member.mention}` ou cadastre a patente em `/config-patente adicionar`."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        # 4. Resolve a patente final combinando apelido e cargo
        sigla_changed = (
            patente_by_sigla is not None and patente_by_sigla.id != membro_db.patente_id
        )
        role_changed = (
            patente_by_role is not None and patente_by_role.id != membro_db.patente_id
        )

        nova_patente: Optional[Patente] = None
        if sigla_changed and role_changed:
            assert patente_by_sigla is not None and patente_by_role is not None
            if patente_by_sigla.id == patente_by_role.id:
                nova_patente = patente_by_sigla
            else:
                await _send_ephemeral_notice(
                    interaction,
                    title="Conflito entre apelido e cargo",
                    description=(
                        f"O apelido indica **{patente_by_sigla.nome}** (`{patente_by_sigla.sigla}`), "
                        f"mas o cargo no Discord indica **{patente_by_role.nome}** (`{patente_by_role.sigla}`).\n\n"
                        f"Use `/membro editar usuario:{member.mention}` para confirmar a patente correta."
                    ),
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                )
                return
        elif role_changed:
            nova_patente = patente_by_role
        elif sigla_changed:
            nova_patente = patente_by_sigla
        else:
            nova_patente = patente_by_sigla or patente_by_role

        if nova_patente is None:
            await _send_ephemeral_notice(
                interaction,
                title="Patente não identificada",
                description=(
                    f"Não foi detectado nenhum cargo de patente nem sigla válida no apelido de {member.mention}.\n\n"
                    f"Use `/membro editar usuario:{member.mention}` para atualizar o cadastro com segurança."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        # 5. Resolve Nome RP e Passaporte (preserva valores completos se nick não mudou)
        if nick_changed and parsed is not None:
            novo_nome_rp = parsed.nome_rp
            novo_passaporte = parsed.passaporte_id
        else:
            novo_nome_rp = membro_db.nome_rp
            novo_passaporte = membro_db.passaporte_id

        # 6. Detecta Cargo Interno atual pelos cargos do Discord
        matched_cargos_by_role = [
            c for c in cargos if c.role_id is not None and c.role_id in member_role_ids
        ]
        novo_cargo_interno_id: Optional[int]
        if len(matched_cargos_by_role) == 1:
            novo_cargo_interno_id = matched_cargos_by_role[0].id
        elif len(matched_cargos_by_role) > 1:
            new_cargo_candidates = [
                c for c in matched_cargos_by_role if c.id != membro_db.cargo_interno_id
            ]
            if len(new_cargo_candidates) == 1:
                novo_cargo_interno_id = new_cargo_candidates[0].id
            else:
                cargos_txt = ", ".join(f"**{c.nome}**" for c in matched_cargos_by_role)
                await _send_ephemeral_notice(
                    interaction,
                    title="Ambiguidade de cargos internos",
                    description=(
                        f"{member.mention} possui múltiplos cargos internos ativos ({cargos_txt}).\n\n"
                        f"Use `/membro editar usuario:{member.mention}` para definir o cargo interno oficial."
                    ),
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                )
                return
        else:
            # Se o cargo interno atual não tinha role_id no Discord, preserva-o;
            # caso contrário, o cargo foi removido manualmente.
            if (
                membro_db.cargo_interno is not None
                and membro_db.cargo_interno.role_id is None
            ):
                novo_cargo_interno_id = membro_db.cargo_interno_id
            else:
                novo_cargo_interno_id = None

        # 7. Atualiza o cadastro oficial e normaliza apelido/cargos no Discord
        membro_atualizado, old_patente_role_id, old_cargo_role_id = (
            await membro_repo.upsert_membro_direto(
                guild_id=guild.id,
                discord_id=member.id,
                nome_rp=novo_nome_rp,
                passaporte_id=novo_passaporte,
                patente_id=nova_patente.id,
                cargo_interno_id=novo_cargo_interno_id,
                alterado_por_id=interaction.user.id,
                origem="sync_manual",
            )
        )

        all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
            config_repo, guild.id
        )
        warnings = await apply_member_discord_state(
            bot,
            member,
            membro_atualizado,
            cfg,
            old_patente_role_id=old_patente_role_id,
            old_cargo_role_id=old_cargo_role_id,
            all_patente_role_ids=all_patente_role_ids,
            all_cargo_role_ids=all_cargo_role_ids,
        )

        status_line = f"Cadastro atualizado por {interaction.user.mention}"
        if interaction.message is not None:
            try:
                await _edit_card_with_logo(
                    interaction.message,
                    lambda logo_ref: build_sync_resolved_view(
                        member_id=self.member_id,
                        membro_db=membro_atualizado,
                        cfg=cfg,
                        status_line=status_line,
                        warnings=warnings,
                        logo_url=logo_ref,
                    ),
                    cfg_logo_url=cfg.logo_url,
                )
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.warning("Falha ao editar alerta de sincronização: %s", exc)

        nick_final = format_nickname(
            membro_atualizado.patente.sigla,
            membro_atualizado.nome_rp,
            membro_atualizado.passaporte_id,
        )
        warnings_section = _build_warnings_text(warnings)
        await _send_ephemeral_notice(
            interaction,
            title="Alteração confirmada",
            description=(
                f"Cadastro oficial de {member.mention} atualizado e perfil sincronizado.\n\n"
                "**Dados atualizados**\n"
                f"Apelido oficial: `{nick_final}`\n"
                f"Patente: {_format_patente_highlight(membro_atualizado.patente, include_role=True)}\n"
                f"Cargo interno: {_format_cargo_highlight(membro_atualizado.cargo_interno, include_role=True)}"
            ),
            extra_sections=[warnings_section] if warnings_section else None,
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
        )


# ---------- Painel Persistente de Membros ----------


class MembrosPanelView(ui.LayoutView):
    """Painel Components V2 persistente para Novo Registro e Atualização de Cadastro."""

    def __init__(
        self,
        bot: commands.Bot,
        cfg: Optional[GuildConfig] = None,
        *,
        logo_url: Optional[str] = None,
        banner_url: Optional[str] = None,
    ) -> None:
        super().__init__(timeout=None)
        self.bot = bot

        accent_hex = cfg.cor_hex if cfg else DEFAULT_ACCENT_HEX
        resolved_logo = logo_url if logo_url is not None else (cfg.logo_url if cfg else None)
        resolved_banner = banner_url if banner_url is not None else (cfg.banner_url if cfg else None)

        container = create_container(accent_hex)
        add_header(
            container,
            eyebrow="GRUPAMENTO DE APOIO RÁPIDO · 1º BPM",
            title="Central de registro",
            subtitle="Solicite ingresso no grupamento ou atualize patente, cargo e identificação.",
            logo_url=resolved_logo,
        )
        add_divider(container, large=True)

        btn_novo = ui.Button(
            label="Novo registro",
            style=discord.ButtonStyle.secondary,
            custom_id="gar:membro:novo",
        )
        btn_novo.callback = self._on_novo_registro
        container.add_item(
            ui.Section(
                ui.TextDisplay(
                    "**Novo registro**\n"
                    "-# Ingresso oficial com padronização de apelido e cargos."
                ),
                accessory=btn_novo,
            )
        )
        add_divider(container, visible=False, large=False)

        btn_atualizar = ui.Button(
            label="Atualizar",
            style=discord.ButtonStyle.secondary,
            custom_id="gar:membro:atualizar",
        )
        btn_atualizar.callback = self._on_atualizar_cadastro
        container.add_item(
            ui.Section(
                ui.TextDisplay(
                    "**Atualizar cadastro**\n"
                    "-# Promoção, alteração de cargo interno ou ajuste de QRA e passaporte."
                ),
                accessory=btn_atualizar,
            )
        )

        if resolved_banner:
            add_divider(container, large=True)
            add_banner(container, resolved_banner)
            add_divider(container, visible=False, large=False)
        else:
            add_divider(container, large=True)

        add_footer(container, "G.A.R · 1º BPM")
        self.add_item(container)

    async def _on_novo_registro(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return

        bot: commands.Bot = interaction.client  # type: ignore[assignment]
        guild_id = interaction.guild.id
        config_repo = bot.config_repo  # type: ignore[attr-defined]
        membro_repo = bot.membro_repo  # type: ignore[attr-defined]

        cfg = await config_repo.get_config(guild_id)
        if not cfg.canal_aprovacoes_id:
            await _send_ephemeral_notice(
                interaction,
                title="Sistema não configurado",
                description=(
                    "O canal de aprovações ainda não foi configurado.\n"
                    "Peça ao Comando para definir em `/config canais`."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        patentes = await config_repo.list_patentes(guild_id, apenas_ativos=True)
        if not patentes:
            await _send_ephemeral_notice(
                interaction,
                title="Nenhuma patente cadastrada",
                description=(
                    "Não existem patentes ativas configuradas neste servidor.\n"
                    "Peça ao Comando para cadastrar usando `/config-patente adicionar`."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        membro = await membro_repo.get_membro(guild_id, interaction.user.id)
        if membro is not None and membro.ativo:
            await _send_ephemeral_notice(
                interaction,
                title="Cadastro já ativo",
                description=(
                    "Você já possui cadastro ativo na G.A.R.\n"
                    "Para alterar patente, cargo interno, QRA ou passaporte, clique em **Atualizar** no painel."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        cargos = await config_repo.list_cargos_internos(guild_id, apenas_ativos=True)
        if not cargos:
            await _send_ephemeral_notice(
                interaction,
                title="Nenhum cargo interno cadastrado",
                description=(
                    "Não existem cargos internos ativos configurados neste servidor.\n"
                    "Peça ao Comando para cadastrar usando `/config-cargo adicionar`."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        modal = SolicitacaoMembroModal(
            bot=bot,
            tipo="novo",
            patentes=patentes,
            cargos_internos=cargos,
            membro_atual=None,
        )
        await interaction.response.send_modal(modal)

    async def _on_atualizar_cadastro(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return

        bot: commands.Bot = interaction.client  # type: ignore[assignment]
        guild_id = interaction.guild.id
        config_repo = bot.config_repo  # type: ignore[attr-defined]
        membro_repo = bot.membro_repo  # type: ignore[attr-defined]

        cfg = await config_repo.get_config(guild_id)
        if not cfg.canal_aprovacoes_id:
            await _send_ephemeral_notice(
                interaction,
                title="Sistema não configurado",
                description=(
                    "O canal de aprovações ainda não foi configurado.\n"
                    "Peça ao Comando para definir em `/config canais`."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        patentes = await config_repo.list_patentes(guild_id, apenas_ativos=True)
        if not patentes:
            await _send_ephemeral_notice(
                interaction,
                title="Nenhuma patente cadastrada",
                description=(
                    "Não existem patentes ativas configuradas neste servidor.\n"
                    "Peça ao Comando para cadastrar usando `/config-patente adicionar`."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        membro = await membro_repo.get_membro(guild_id, interaction.user.id)
        if membro is None or not membro.ativo:
            await _send_ephemeral_notice(
                interaction,
                title="Cadastro não encontrado",
                description=(
                    "Você ainda não possui cadastro ativo na G.A.R.\n"
                    "Clique em **Novo registro** no painel para solicitar seu ingresso primeiro."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        cargos = await config_repo.list_cargos_internos(guild_id, apenas_ativos=True)
        if not cargos:
            await _send_ephemeral_notice(
                interaction,
                title="Nenhum cargo interno cadastrado",
                description=(
                    "Não existem cargos internos ativos configurados neste servidor.\n"
                    "Peça ao Comando para cadastrar usando `/config-cargo adicionar`."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            )
            return

        modal = SolicitacaoMembroModal(
            bot=bot,
            tipo="atualizacao",
            patentes=patentes,
            cargos_internos=cargos,
            membro_atual=membro,
        )
        await interaction.response.send_modal(modal)


# ---------- Importação interativa de efetivo existente (/membro importar) ----------


class ImportMembersView(ui.LayoutView):
    """Cartão efêmero paginado para selecionar e importar integrantes existentes do servidor."""

    PAGE_SIZE = 25

    def __init__(
        self,
        *,
        bot: commands.Bot,
        guild: discord.Guild,
        cfg: GuildConfig,
        executor_id: int,
        scope_label: str,
        candidates: Sequence[ImportCandidate],
        skipped: Sequence[ImportSkipped],
        already_active_count: int,
        padronizar_discord: bool,
        used_history_channel: Optional[str] = None,
    ) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.guild = guild
        self.cfg = cfg
        self.executor_id = executor_id
        self.scope_label = scope_label
        self.candidates = list(candidates)
        self.skipped = list(skipped)
        self.already_active_count = already_active_count
        self.padronizar_discord = padronizar_discord
        self.used_history_channel = used_history_channel

        self.page: int = 0
        self.selected_ids: set[int] = set()
        self.finished: bool = False

        self._render()

    @property
    def total_pages(self) -> int:
        if not self.candidates:
            return 1
        return (len(self.candidates) + self.PAGE_SIZE - 1) // self.PAGE_SIZE

    def _current_page_items(self) -> list[ImportCandidate]:
        start = self.page * self.PAGE_SIZE
        return self.candidates[start : start + self.PAGE_SIZE]

    def _render(self) -> None:
        self.clear_items()
        container = create_container(self.cfg.cor_hex)

        page_items = self._current_page_items()
        subtitle_parts = [
            f"Escopo: {self.scope_label}",
            f"Prontos: {len(self.candidates)}",
        ]
        if self.already_active_count > 0:
            subtitle_parts.append(f"Já cadastrados: {self.already_active_count}")
        if self.skipped:
            subtitle_parts.append(f"Revisão manual: {len(self.skipped)}")

        add_header(
            container,
            eyebrow="G.A.R · MEMBROS · IMPORTAÇÃO",
            title="Importar efetivo existente",
            subtitle=" · ".join(subtitle_parts),
            logo_url=self.cfg.logo_url,
        )
        add_divider(container, large=True)

        # Prévia compacta dos candidatos da página atual (máx. 15 linhas para manter leitura limpa)
        preview_lines: list[str] = []
        max_preview = 15
        for cand in page_items[:max_preview]:
            mark = "`[x]`" if cand.discord_id in self.selected_ids else "`[ ]`"
            nick_fmt = format_nickname(cand.patente.sigla, cand.nome_rp, cand.passaporte_id)
            hist_tag = " · `histórico`" if "historico" in cand.fonte else ""
            preview_lines.append(
                f"{mark} <@{cand.discord_id}> — **{nick_fmt}** · {cand.cargo_interno.nome}{hist_tag}"
            )
        if len(page_items) > max_preview:
            preview_lines.append(
                f"-# ... e mais `{len(page_items) - max_preview}` integrante(s) no menu de seleção abaixo."
            )

        page_header = (
            f"**Prontos para importar** *(página {self.page + 1}/{self.total_pages})*"
            if self.total_pages > 1
            else "**Prontos para importar**"
        )
        mode_hint = (
            "Ao confirmar, o bot salvará no cadastro oficial **e** padronizará apelidos e cargos no Discord."
            if self.padronizar_discord
            else "Ao confirmar, o bot salvará apenas no cadastro oficial e no Dashboard, sem alterar apelidos atuais no Discord."
        )
        if self.used_history_channel:
            mode_hint += f"\nCruzamento ativo com {self.used_history_channel} para completar nomes/IDs cortados."

        container.add_item(
            ui.TextDisplay(f"{page_header}\n" + "\n".join(preview_lines) + f"\n\n-# {mode_hint}")
        )

        # Multi-select da página atual
        options: list[discord.SelectOption] = []
        for cand in page_items:
            label = format_nickname(cand.patente.sigla, cand.nome_rp, cand.passaporte_id)[:100]
            desc = f"{cand.cargo_interno.nome} · {cand.patente.nome}"[:100]
            options.append(
                discord.SelectOption(
                    label=label,
                    value=str(cand.discord_id),
                    description=desc,
                    default=(cand.discord_id in self.selected_ids),
                )
            )

        self.member_select = ui.Select(
            placeholder="Opcional: selecione integrantes específicos desta página...",
            options=options,
            min_values=0,
            max_values=len(options),
            disabled=self.finished,
        )
        self.member_select.callback = self._on_select_change
        container.add_item(ui.ActionRow(self.member_select))

        # Botões principais (100% ButtonStyle.secondary)
        btn_all = ui.Button(
            label=f"Importar todos ({len(self.candidates)})",
            style=discord.ButtonStyle.secondary,
            disabled=self.finished or not self.candidates,
        )
        btn_all.callback = self._on_import_all

        btn_selected = ui.Button(
            label=f"Importar selecionados ({len(self.selected_ids)})",
            style=discord.ButtonStyle.secondary,
            disabled=self.finished or len(self.selected_ids) == 0,
        )
        btn_selected.callback = self._on_import_selected

        btn_cancel = ui.Button(
            label="Cancelar",
            style=discord.ButtonStyle.secondary,
            disabled=self.finished,
        )
        btn_cancel.callback = self._on_cancel

        action_buttons: list[ui.Button] = [btn_all, btn_selected]
        if self.total_pages > 1:
            btn_prev = ui.Button(
                label="Anterior",
                style=discord.ButtonStyle.secondary,
                disabled=self.finished or self.page == 0,
            )
            btn_prev.callback = self._on_prev_page

            btn_next = ui.Button(
                label="Próxima",
                style=discord.ButtonStyle.secondary,
                disabled=self.finished or self.page >= self.total_pages - 1,
            )
            btn_next.callback = self._on_next_page
            action_buttons.extend([btn_prev, btn_next])

        action_buttons.append(btn_cancel)
        # Discord permite até 5 botões por ActionRow
        if len(action_buttons) <= 5:
            container.add_item(ui.ActionRow(*action_buttons))
        else:
            container.add_item(ui.ActionRow(*action_buttons[:3]))
            container.add_item(ui.ActionRow(*action_buttons[3:]))

        if self.skipped:
            add_divider(container)
            skip_lines = [
                f"• <@{s.discord_id}> (`{s.display_name[:32]}`) — {s.motivo}"
                for s in self.skipped[:8]
            ]
            if len(self.skipped) > 8:
                skip_lines.append(
                    f"-# ... e mais `{len(self.skipped) - 8}` fora do padrão (use `/membro editar`)."
                )
            container.add_item(
                ui.TextDisplay(
                    f"**Fora do padrão · revisão manual ({len(self.skipped)})**\n"
                    + "\n".join(skip_lines)
                )
            )

        add_divider(container)
        add_footer(container, "G.A.R · 1º BPM · Expira em 5 minutos")
        self.add_item(container)

    async def _guard_executor(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.executor_id:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Ação restrita",
                    description="Apenas o integrante do Comando que iniciou a importação pode confirmá-la.",
                    accent_hex=self.cfg.cor_hex,
                    logo_url=self.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return False
        if self.finished:
            await interaction.response.defer()
            return False
        return True

    async def _on_select_change(self, interaction: discord.Interaction) -> None:
        if not await self._guard_executor(interaction):
            return
        page_ids = {c.discord_id for c in self._current_page_items()}
        chosen_page_ids = {int(v) for v in self.member_select.values}
        self.selected_ids = (self.selected_ids - page_ids) | chosen_page_ids
        self._render()
        await interaction.response.edit_message(view=self)

    async def _on_prev_page(self, interaction: discord.Interaction) -> None:
        if not await self._guard_executor(interaction):
            return
        self.page = max(0, self.page - 1)
        self._render()
        await interaction.response.edit_message(view=self)

    async def _on_next_page(self, interaction: discord.Interaction) -> None:
        if not await self._guard_executor(interaction):
            return
        self.page = min(self.total_pages - 1, self.page + 1)
        self._render()
        await interaction.response.edit_message(view=self)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        if not await self._guard_executor(interaction):
            return
        self.finished = True
        self.stop()
        await interaction.response.edit_message(
            view=build_notice_view(
                eyebrow="G.A.R · MEMBROS · IMPORTAÇÃO",
                title="Importação cancelada",
                description="Nenhum integrante foi alterado no cadastro oficial.",
                accent_hex=self.cfg.cor_hex,
                logo_url=self.cfg.logo_url,
                footer="G.A.R · 1º BPM · Comando",
            )
        )

    async def _execute_import(
        self, interaction: discord.Interaction, targets: list[ImportCandidate]
    ) -> None:
        self.finished = True
        self.stop()
        await interaction.response.defer()

        membro_repo = self.bot.membro_repo  # type: ignore[attr-defined]
        config_repo = self.bot.config_repo  # type: ignore[attr-defined]

        all_patente_role_ids: set[int] = set()
        all_cargo_role_ids: set[int] = set()
        if self.padronizar_discord:
            all_patente_role_ids, all_cargo_role_ids = await get_managed_role_sets(
                config_repo, self.guild.id
            )

        imported_ok: list[ImportCandidate] = []
        failed_lines: list[str] = []
        discord_warnings: list[str] = []

        for cand in targets:
            try:
                membro_db, old_pat_rid, old_cargo_rid = await membro_repo.upsert_membro_direto(
                    guild_id=self.guild.id,
                    discord_id=cand.discord_id,
                    nome_rp=cand.nome_rp,
                    passaporte_id=cand.passaporte_id,
                    patente_id=cand.patente.id,
                    cargo_interno_id=cand.cargo_interno.id,
                    alterado_por_id=self.executor_id,
                    origem="importacao_servidor",
                )
                imported_ok.append(cand)
                if self.padronizar_discord:
                    member = await _resolve_member(self.guild, cand.discord_id)
                    if member is not None:
                        w = await apply_member_discord_state(
                            self.bot,
                            member,
                            membro_db,
                            self.cfg,
                            old_patente_role_id=old_pat_rid,
                            old_cargo_role_id=old_cargo_rid,
                            all_patente_role_ids=all_patente_role_ids,
                            all_cargo_role_ids=all_cargo_role_ids,
                        )
                        discord_warnings.extend(w)
            except Exception as exc:
                failed_lines.append(f"• <@{cand.discord_id}> — `{exc}`")

        logger.info(
            "Importação em lote concluída por %s: %d integrante(s) cadastrado(s) (padronizar_discord=%s).",
            interaction.user.display_name,
            len(imported_ok),
            self.padronizar_discord,
        )

        resumo_lines = [
            f"Importados para o cadastro oficial: **`{len(imported_ok)}`**",
            f"Já cadastrados anteriormente: `{self.already_active_count}`",
            f"Fora do padrão (revisão manual): `{len(self.skipped)}`",
        ]
        if self.padronizar_discord:
            resumo_lines.append("Sincronização de apelido e cargos no Discord: `Aplicada`")
        else:
            resumo_lines.append(
                "Apelidos atuais mantidos (use `/membro sincronizar` depois se quiser padronizar no Discord)."
            )

        extra_sections: list[str] = []
        if imported_ok:
            sample = [
                f"• <@{c.discord_id}> — **{format_nickname(c.patente.sigla, c.nome_rp, c.passaporte_id)}** · {c.cargo_interno.nome}"
                for c in imported_ok[:12]
            ]
            if len(imported_ok) > 12:
                sample.append(f"-# ... e mais `{len(imported_ok) - 12}` integrante(s).")
            extra_sections.append("**Integrantes importados**\n" + "\n".join(sample))

        if failed_lines:
            extra_sections.append("**Falhas na importação**\n" + "\n".join(failed_lines[:8]))

        if discord_warnings:
            shown = discord_warnings[:8]
            obs = _build_warnings_text(shown) or ""
            if len(discord_warnings) > 8:
                obs += f"\n• *... e mais {len(discord_warnings) - 8} observação(ões).*"
            extra_sections.append(obs)

        if self.skipped:
            skip_sample = [
                f"• <@{s.discord_id}> (`{s.display_name[:32]}`) — {s.motivo}"
                for s in self.skipped[:8]
            ]
            if len(self.skipped) > 8:
                skip_sample.append(f"-# ... e mais `{len(self.skipped) - 8}` para revisão.")
            extra_sections.append(
                "**Pendentes de ajuste manual (`/membro editar`)**\n" + "\n".join(skip_sample)
            )

        done_view = build_notice_view(
            eyebrow="G.A.R · MEMBROS · IMPORTAÇÃO",
            title="Importação concluída",
            description="\n".join(resumo_lines),
            extra_sections=extra_sections or None,
            large_divider=True,
            accent_hex=self.cfg.cor_hex,
            logo_url=self.cfg.logo_url,
            footer="G.A.R · 1º BPM · Sincronizado com o Dashboard",
        )
        await interaction.edit_original_response(view=done_view)

    async def _on_import_all(self, interaction: discord.Interaction) -> None:
        if not await self._guard_executor(interaction):
            return
        await self._execute_import(interaction, list(self.candidates))

    async def _on_import_selected(self, interaction: discord.Interaction) -> None:
        if not await self._guard_executor(interaction):
            return
        targets = [c for c in self.candidates if c.discord_id in self.selected_ids]
        if not targets:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · MEMBROS",
                    title="Nenhum integrante selecionado",
                    description="Marque ao menos um integrante no menu ou clique em **Importar todos**.",
                    accent_hex=self.cfg.cor_hex,
                    logo_url=self.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return
        await self._execute_import(interaction, targets)
