from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass
from typing import Optional, Sequence

import discord
from discord import ui
from discord.ext import commands

from config import DEFAULT_ACCENT_HEX
from core.permissions import is_gar_member
from core.time_utils import format_discord_ts
from core.ui import (
    ALLOWED_MENTIONS_USERS_ONLY,
    DEFAULT_BANNER_FILENAME,
    DEFAULT_LOGO_FILENAME,
    add_banner,
    add_divider,
    add_footer,
    add_header,
    build_notice_view,
    create_container,
    resolve_visual_assets,
)
from database.models import Apreensao, GrupamentoApoio, GuildConfig, QruTipo, VeiculoCatalogo

logger = logging.getLogger(__name__)

APREENSAO_OPEN_MODAL_CUSTOM_ID = "gar:apreensao:abrir_modal"


def sanitize_filename(filename: str) -> str:
    """Sanitiza o nome do arquivo enviado para caracteres ASCII seguros."""
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "_", filename or "").strip(".")
    if not cleaned:
        return "comprovante.png"
    if len(cleaned) > 120:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and ext and len(ext) <= 10:
            cleaned = f"{stem[: 119 - len(ext)]}.{ext}"
        else:
            cleaned = cleaned[:120]
    return cleaned


def extract_uploaded_media_url(
    message: discord.Message,
    *,
    include_banner: bool = False,
) -> Optional[str]:
    """
    Obtém a URL da imagem anexada em uma mensagem Components V2.
    Ignora o brasão padrão (`logo_gar.png`) e, por padrão, também o banner padrão
    (`banner_gar.png`) para que o banner de fallback não seja salvo como foto de prova.
    """
    ignored = {DEFAULT_LOGO_FILENAME}
    if not include_banner:
        ignored.add(DEFAULT_BANNER_FILENAME)

    if message.attachments:
        for att in message.attachments:
            if att.filename not in ignored:
                return att.url

    def _walk(components: Sequence[discord.Component]) -> Optional[str]:
        fallback_url: Optional[str] = None
        for comp in components:
            if isinstance(comp, discord.components.MediaGalleryComponent):
                for item in comp.items:
                    url = getattr(item.media, "url", None)
                    if not url or any(name in url for name in ignored):
                        continue
                    if getattr(item.media, "attachment_id", None) is not None:
                        return url
                    if fallback_url is None:
                        fallback_url = url
            children = getattr(comp, "children", None)
            if children:
                found = _walk(children)
                if found:
                    return found
        return fallback_url

    return _walk(message.components)


def resolve_apreensao_qru_labels(apreensao: Apreensao) -> list[str]:
    """
    Resolve os nomes de QRU exibidos no cartão da apreensão.
    Quando o item selecionado for `Outro` e houver descrição livre em `qru_outro`,
    exibe o texto informado pelo piloto em vez do rótulo genérico.
    """
    custom = (getattr(apreensao, "qru_outro", None) or "").strip()
    labels: list[str] = []
    seen: set[str] = set()
    for q in apreensao.qrus:
        if q.qru_tipo is None:
            continue
        raw_name = q.qru_tipo.nome.strip()
        label = custom if raw_name.lower() == "outro" and custom else raw_name
        key = label.lower()
        if label and key not in seen:
            seen.add(key)
            labels.append(label)
    if not labels and custom:
        labels.append(custom)
    return labels


@dataclass
class PendingApreensaoDraft:
    guild_id: int
    canal: discord.TextChannel | discord.Thread
    cfg: GuildConfig
    registrado_por_id: int
    veiculo: str
    qru_ids: list[int]
    participante_ids: list[int]
    apoio_ids: list[int]
    photo_bytes: Optional[bytes] = None
    photo_filename: Optional[str] = None
    consumed: bool = False


async def _finalize_apreensao_submission(
    bot: commands.Bot,
    interaction: discord.Interaction,
    draft: PendingApreensaoDraft,
    *,
    qru_outro: Optional[str] = None,
) -> bool:
    """Persiste a apreensão, publica o cartão oficial no canal e envia confirmação efêmera."""
    cfg = draft.cfg
    canal = draft.canal

    file: Optional[discord.File] = None
    if draft.photo_bytes is not None and draft.photo_filename:
        file = discord.File(io.BytesIO(draft.photo_bytes), filename=draft.photo_filename)

    apreensao: Apreensao = await bot.apreensao_repo.create_apreensao(  # type: ignore[attr-defined]
        guild_id=draft.guild_id,
        registrado_por_id=draft.registrado_por_id,
        veiculo=draft.veiculo,
        qru_ids=draft.qru_ids,
        participante_ids=draft.participante_ids,
        apoio_ids=draft.apoio_ids,
        anexo_filename=draft.photo_filename,
        qru_outro=qru_outro,
    )

    if file is not None:
        logo_ref, _, visual_files = resolve_visual_assets(
            cfg.logo_url,
            include_logo=True,
            include_banner=False,
        )
        send_files = [*visual_files, file]
        card_view = build_apreensao_card_view(
            apreensao,
            accent_hex=cfg.cor_hex,
            logo_url=logo_ref,
            attachment_name=draft.photo_filename,
        )
    else:
        logo_ref, banner_ref, visual_files = resolve_visual_assets(
            cfg.logo_url,
            cfg.banner_url,
            include_logo=True,
            include_banner=True,
        )
        send_files = list(visual_files)
        card_view = build_apreensao_card_view(
            apreensao,
            accent_hex=cfg.cor_hex,
            logo_url=logo_ref,
            image_url=banner_ref,
        )

    try:
        msg = await canal.send(
            view=card_view,
            files=send_files,
            allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
        )
    except discord.Forbidden:
        await interaction.followup.send(
            view=build_notice_view(
                eyebrow="G.A.R · APREENSÕES",
                title="Sem permissão no canal",
                description=(
                    f"O registro `#{apreensao.numero_registro:04d}` foi salvo no sistema, mas o bot "
                    f"não tem permissão para enviar mensagens ou arquivos em {canal.mention}."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            ),
            ephemeral=True,
        )
        return False
    except discord.HTTPException as exc:
        logger.exception(
            "Erro HTTP ao publicar cartão de apreensão #%s na guild %s",
            apreensao.numero_registro,
            draft.guild_id,
        )
        await interaction.followup.send(
            view=build_notice_view(
                eyebrow="G.A.R · APREENSÕES",
                title="Erro ao publicar cartão",
                description=(
                    f"O registro `#{apreensao.numero_registro:04d}` foi salvo no sistema, mas não pôde "
                    f"ser publicado em {canal.mention} (`{exc.text or exc}`)."
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            ),
            ephemeral=True,
        )
        return False

    anexo_url = extract_uploaded_media_url(msg) if file is not None else None
    await bot.apreensao_repo.attach_message_info(  # type: ignore[attr-defined]
        apreensao.id,
        canal_id=msg.channel.id,
        mensagem_id=msg.id,
        anexo_url=anexo_url,
    )

    participantes_fmt = ", ".join(f"<@{p.discord_id}>" for p in apreensao.participantes)
    qrus_labels = resolve_apreensao_qru_labels(apreensao)
    qrus_fmt = ", ".join(f"`{label}`" for label in qrus_labels) if qrus_labels else "*Não informado*"
    confirm_view = build_notice_view(
        eyebrow="G.A.R · APREENSÕES",
        title=f"Apreensão #{apreensao.numero_registro:04d} registrada",
        description=(
            f"Cartão oficial publicado em {canal.mention} ([abrir mensagem]({msg.jump_url})).\n\n"
            "**Resumo**\n"
            f"Veículo apreendido: **{apreensao.veiculo}**\n"
            f"Tipo de QRU: {qrus_fmt}\n"
            f"Participantes ({len(apreensao.participantes)}): {participantes_fmt}"
        ),
        footer=f"G.A.R · 1º BPM · Registro #{apreensao.numero_registro:04d}",
        accent_hex=cfg.cor_hex,
        logo_url=cfg.logo_url,
    )
    await interaction.followup.send(
        view=confirm_view,
        ephemeral=True,
        allowed_mentions=ALLOWED_MENTIONS_USERS_ONLY,
    )
    return True


def build_apreensao_card_view(
    apreensao: Apreensao,
    *,
    accent_hex: Optional[str] = DEFAULT_ACCENT_HEX,
    logo_url: Optional[str] = None,
    attachment_name: Optional[str] = None,
    image_url: Optional[str] = None,
) -> ui.LayoutView:
    """Monta o cartão oficial de Registro de Apreensão em Components V2."""
    view = ui.LayoutView(timeout=None)
    container = create_container(accent_hex)

    is_anulada = apreensao.status == "anulada"
    data_ts = format_discord_ts(apreensao.data_hora, "f")

    eyebrow = "GRUPAMENTO DE APOIO RÁPIDO · APREENSÃO"
    title = f"Registro de apreensão #{apreensao.numero_registro:04d}"

    if is_anulada:
        subtitle = f"`ANULADO` · {data_ts}"
    else:
        subtitle = f"Registrada por <@{apreensao.registrado_por_id}> · {data_ts}"

    add_header(
        container,
        eyebrow=eyebrow,
        title=title,
        subtitle=subtitle,
        logo_url=logo_url,
    )
    add_divider(container, large=True)

    qrus_nomes = resolve_apreensao_qru_labels(apreensao)
    qrus_txt = ", ".join(f"`{nome}`" for nome in qrus_nomes) if qrus_nomes else "*Não informado*"

    participantes_ids = [p.discord_id for p in apreensao.participantes]
    if not participantes_ids:
        participantes_ids = [apreensao.registrado_por_id]
    participantes_txt = ", ".join(f"<@{uid}>" for uid in participantes_ids)

    apoios_nomes = [a.grupamento.nome for a in apreensao.apoios if a.grupamento is not None]
    apoios_txt = ", ".join(f"`{nome}`" for nome in apoios_nomes) if apoios_nomes else "*Nenhum*"

    fields = [
        f"**Veículo apreendido**\n{apreensao.veiculo}",
        f"**Tipo de QRU**\n{qrus_txt}",
        f"**Participantes (G.A.R)**\n{participantes_txt}",
        f"**Apoio**\n{apoios_txt}",
    ]
    if is_anulada:
        fields.append(f"**Registrado por**\n<@{apreensao.registrado_por_id}>")

    container.add_item(ui.TextDisplay("\n\n".join(fields)))

    if is_anulada:
        anulacao_parts: list[str] = []
        if apreensao.anulada_por_id:
            anulacao_parts.append(f"Responsável: <@{apreensao.anulada_por_id}>")
        if apreensao.motivo_anulacao:
            anulacao_parts.append(f"Motivo: {apreensao.motivo_anulacao}")
        if anulacao_parts:
            add_divider(container)
            container.add_item(
                ui.TextDisplay("**Anulação**\n" + "\n".join(anulacao_parts))
            )

    media_ref: Optional[str] = None
    if attachment_name:
        media_ref = f"attachment://{attachment_name}"
    elif image_url:
        media_ref = image_url

    if media_ref:
        add_divider(container)
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(media_ref)))

    add_divider(container)
    footer_status = "Anulado" if is_anulada else "Ativo"
    add_footer(container, f"G.A.R · 1º BPM · Registro #{apreensao.numero_registro:04d} · {footer_status}")
    view.add_item(container)
    return view


class OutroCrimeModal(ui.Modal):
    """Etapa complementar para informar o crime quando `Outro` é selecionado."""

    def __init__(
        self,
        *,
        bot: commands.Bot,
        draft: PendingApreensaoDraft,
        parent_view: "SpecifyOutroCrimeView",
        prompt_message: Optional[discord.Message] = None,
    ) -> None:
        super().__init__(title="Especificar crime (Outro)")
        self.bot = bot
        self.draft = draft
        self.parent_view = parent_view
        self.prompt_message = prompt_message

        self.crime_input = ui.TextInput(
            placeholder="Ex.: Porte ilegal de arma, Sequestro, Desacato...",
            style=discord.TextStyle.short,
            min_length=2,
            max_length=100,
            required=True,
        )
        self.add_item(
            ui.Label(
                text="Qual foi o crime / ocorrência?",
                description="Será exibido no cartão oficial de apreensão e nos gráficos do painel.",
                component=self.crime_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = self.draft.cfg

        if self.draft.consumed:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Registro já concluído",
                    description="Esta apreensão já foi publicada anteriormente.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        crime_custom = " ".join((self.crime_input.value or "").split()).strip()
        if len(crime_custom) < 2:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Descrição inválida",
                    description="Informe o nome do crime com pelo menos 2 caracteres.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        self.draft.consumed = True
        self.parent_view.disable_action()
        if self.prompt_message is not None:
            try:
                await self.prompt_message.edit(view=self.parent_view)
            except discord.HTTPException:
                pass

        await _finalize_apreensao_submission(
            self.bot,
            interaction,
            self.draft,
            qru_outro=crime_custom,
        )

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        logger.exception("Erro ao processar modal de crime personalizado (Outro)", exc_info=error)
        err_view = build_notice_view(
            eyebrow="G.A.R · APREENSÕES",
            title="Erro ao concluir registro",
            description="Ocorreu um erro inesperado ao finalizar a apreensão. Tente novamente.",
            accent_hex=self.draft.cfg.cor_hex,
            logo_url=self.draft.cfg.logo_url,
        )
        if interaction.response.is_done():
            await interaction.followup.send(view=err_view, ephemeral=True)
        else:
            await interaction.response.send_message(view=err_view, ephemeral=True)


class SelectVehicleModelView(ui.LayoutView):
    """Cartão efêmero exibido quando o piloto digita uma marca ou família com múltiplos modelos."""

    def __init__(
        self,
        *,
        bot: commands.Bot,
        draft: PendingApreensaoDraft,
        raw_input: str,
        candidates: Sequence[VeiculoCatalogo],
        needs_outro: bool = False,
    ) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.draft = draft
        self.raw_input = raw_input
        self.needs_outro = needs_outro
        self.selected_model: Optional[str] = None

        container = create_container(draft.cfg.cor_hex)
        add_header(
            container,
            eyebrow="G.A.R · APREENSÕES · MODELO DO VEÍCULO",
            title=f'Qual modelo de "{raw_input}"?',
            subtitle=(
                f"Encontramos {len(candidates)} modelos compatíveis no catálogo oficial."
            ),
            logo_url=draft.cfg.logo_url,
        )
        add_divider(container, large=True)

        container.add_item(
            ui.TextDisplay(
                "Selecione o modelo exato abaixo para padronizar os gráficos e relatórios, "
                "ou mantenha o texto digitado caso seja um modelo novo."
            )
        )

        options = [
            discord.SelectOption(
                label=v.nome[:100],
                value=v.nome[:100],
                description=v.categoria[:100],
            )
            for v in list(candidates)[:25]
        ]
        self.model_select = ui.Select(
            placeholder="Escolha o modelo exato do veículo...",
            options=options,
            min_values=1,
            max_values=1,
        )
        self.model_select.callback = self._on_select
        container.add_item(ui.ActionRow(self.model_select))

        self.confirm_button = ui.Button(
            label="Confirmar modelo",
            style=discord.ButtonStyle.secondary,
        )
        self.confirm_button.callback = self._on_confirm

        keep_label = f'Manter "{raw_input[:28]}"'
        self.keep_button = ui.Button(
            label=keep_label,
            style=discord.ButtonStyle.secondary,
        )
        self.keep_button.callback = self._on_keep

        container.add_item(ui.ActionRow(self.confirm_button, self.keep_button))
        add_divider(container)
        add_footer(container, "G.A.R · 1º BPM · Expira em 5 minutos")
        self.add_item(container)

    def _disable_all(self, confirm_label: str = "Modelo selecionado") -> None:
        self.model_select.disabled = True
        self.confirm_button.disabled = True
        self.confirm_button.label = confirm_label
        self.keep_button.disabled = True

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.draft.registrado_por_id:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Ação restrita",
                    description="Apenas o integrante que iniciou o registro pode concluí-lo.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return
        if self.model_select.values:
            self.selected_model = self.model_select.values[0]
        await interaction.response.defer()

    async def _proceed(self, interaction: discord.Interaction, chosen_name: str) -> None:
        if self.draft.consumed:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Registro já concluído",
                    description="Esta apreensão já foi publicada no canal oficial.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        self.draft.veiculo = chosen_name

        if self.needs_outro:
            outro_view = SpecifyOutroCrimeView(bot=self.bot, draft=self.draft)
            modal = OutroCrimeModal(
                bot=self.bot,
                draft=self.draft,
                parent_view=outro_view,
                prompt_message=interaction.message,
            )
            await interaction.response.send_modal(modal)
            return

        await interaction.response.defer(ephemeral=True)
        self.draft.consumed = True
        self._disable_all()
        if interaction.message is not None:
            try:
                await interaction.message.edit(view=self)
            except discord.HTTPException:
                pass
        await _finalize_apreensao_submission(self.bot, interaction, self.draft)

    async def _on_confirm(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.draft.registrado_por_id:
            await interaction.response.defer()
            return
        if not self.selected_model:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Selecione um modelo",
                    description="Escolha um modelo no menu acima antes de confirmar.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return
        if hasattr(self.bot, "veiculo_repo"):
            try:
                await self.bot.veiculo_repo.record_learned_alias(  # type: ignore[attr-defined]
                    self.draft.guild_id,
                    self.raw_input,
                    self.selected_model,
                )
            except Exception:
                logger.debug("Falha ao registrar apelido aprendido de veículo", exc_info=True)
        await self._proceed(interaction, self.selected_model)

    async def _on_keep(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.draft.registrado_por_id:
            await interaction.response.defer()
            return
        await self._proceed(interaction, self.raw_input)


class SpecifyOutroCrimeView(ui.LayoutView):
    """Cartão efêmero exibido quando o piloto escolhe `Outro` no formulário de apreensão."""

    def __init__(self, *, bot: commands.Bot, draft: PendingApreensaoDraft) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.draft = draft

        container = create_container(draft.cfg.cor_hex)
        add_header(
            container,
            eyebrow="G.A.R · APREENSÕES · ETAPA FINAL",
            title="Especifique o crime (Outro)",
            subtitle="Você selecionou a opção Outro no registro da ocorrência.",
            logo_url=draft.cfg.logo_url,
        )
        add_divider(container, large=True)

        self.action_button = ui.Button(
            label="Informar crime",
            style=discord.ButtonStyle.secondary,
        )
        self.action_button.callback = self._open_outro_modal
        container.add_item(
            ui.Section(
                ui.TextDisplay(
                    f"**Veículo apreendido:** {draft.veiculo}\n"
                    "-# Clique ao lado para digitar o crime e concluir a publicação do boletim."
                ),
                accessory=self.action_button,
            )
        )
        add_divider(container)
        add_footer(container, "G.A.R · 1º BPM · Expira em 5 minutos")
        self.add_item(container)

    def disable_action(self) -> None:
        self.action_button.disabled = True
        self.action_button.label = "Crime informado"

    async def _open_outro_modal(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.draft.registrado_por_id:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Ação restrita",
                    description="Apenas o integrante que iniciou o registro pode concluí-lo.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        if self.draft.consumed:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Registro já concluído",
                    description="Esta apreensão já foi enviada ao canal oficial.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        modal = OutroCrimeModal(
            bot=self.bot,
            draft=self.draft,
            parent_view=self,
            prompt_message=interaction.message,
        )
        await interaction.response.send_modal(modal)


class RefineQruSearchModal(ui.Modal):
    """Permite refazer a pesquisa de crime sem perder veículo, equipe ou foto do rascunho."""

    def __init__(
        self,
        *,
        bot: commands.Bot,
        draft: PendingApreensaoDraft,
        parent_view: "SelectQruFromSearchView",
        prompt_message: Optional[discord.Message] = None,
    ) -> None:
        super().__init__(title="Pesquisar crime / QRU")
        self.bot = bot
        self.draft = draft
        self.parent_view = parent_view
        self.prompt_message = prompt_message

        self.query_input = ui.TextInput(
            placeholder="Ex.: fuga, fleeca, pistola, corrida, outro...",
            style=discord.TextStyle.short,
            max_length=120,
            required=True,
        )
        self.add_item(
            ui.Label(
                text="Termo de busca",
                description="Digite parte do nome do crime para filtrar a lista oficial.",
                component=self.query_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        query = (self.query_input.value or "").strip()
        matches = await self.bot.config_repo.search_qrus(  # type: ignore[attr-defined]
            self.draft.guild_id, query, limit=24
        )
        outro_list = await self.bot.config_repo.search_qrus(  # type: ignore[attr-defined]
            self.draft.guild_id, "outro", limit=5
        )
        outro_item = next(
            (q for q in outro_list if q.nome.strip().lower() == "outro"), None
        )
        new_view = SelectQruFromSearchView(
            bot=self.bot,
            draft=self.draft,
            query=query,
            matches=matches,
            outro_item=outro_item,
        )
        if self.prompt_message is not None:
            try:
                await self.prompt_message.edit(view=new_view)
                return
            except discord.HTTPException:
                pass
        await interaction.followup.send(view=new_view, ephemeral=True)


class SelectQruFromSearchView(ui.LayoutView):
    """Cartão efêmero com resultados filtrados da pesquisa de crime (suporta >25 QRUs)."""

    def __init__(
        self,
        *,
        bot: commands.Bot,
        draft: PendingApreensaoDraft,
        query: str,
        matches: Sequence[QruTipo],
        outro_item: Optional[QruTipo] = None,
    ) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.draft = draft
        self.query = query
        self.outro_item = outro_item
        self.selected_ids: list[int] = []

        # Garante "Outro" sempre disponível no final dos resultados filtrados (máx. 25 opções)
        ordered: list[QruTipo] = []
        seen_ids: set[int] = set()
        for q in matches:
            if q.id not in seen_ids and len(ordered) < 24:
                ordered.append(q)
                seen_ids.add(q.id)
        if outro_item is not None and outro_item.id not in seen_ids and len(ordered) < 25:
            ordered.append(outro_item)
            seen_ids.add(outro_item.id)

        self._qru_names_by_id: dict[int, str] = {q.id: q.nome for q in ordered}

        container = create_container(draft.cfg.cor_hex)
        if matches:
            subtitle = (
                f"Busca: `{query}` · {len(matches)} "
                f"{'crime encontrado' if len(matches) == 1 else 'crimes encontrados'}"
            )
            title = "Selecione o crime / QRU"
        else:
            subtitle = f"Busca: `{query}` · nenhum crime exato encontrado na tabela oficial."
            title = "Crime não encontrado"

        add_header(
            container,
            eyebrow="G.A.R · APREENSÕES · SELEÇÃO DE CRIME",
            title=title,
            subtitle=subtitle,
            logo_url=draft.cfg.logo_url,
        )
        add_divider(container, large=True)

        container.add_item(
            ui.TextDisplay(
                f"**Veículo apreendido:** {draft.veiculo}\n"
                "-# Selecione 1 ou mais crimes abaixo e clique em Confirmar, ou refaça a busca."
            )
        )

        self.qru_select: Optional[ui.Select] = None
        if ordered:
            options = [
                discord.SelectOption(label=q.nome[:100], value=str(q.id))
                for q in ordered
            ]
            self.qru_select = ui.Select(
                placeholder="Escolha 1 ou mais crimes desta busca...",
                options=options,
                min_values=1,
                max_values=min(len(options), 25),
            )
            self.qru_select.callback = self._on_select
            container.add_item(ui.ActionRow(self.qru_select))

        buttons: list[ui.Button] = []
        self.confirm_button: Optional[ui.Button] = None
        if ordered:
            self.confirm_button = ui.Button(
                label="Confirmar registro",
                style=discord.ButtonStyle.secondary,
            )
            self.confirm_button.callback = self._on_confirm
            buttons.append(self.confirm_button)

        if not matches and outro_item is not None and len(query.strip()) >= 2:
            use_custom_btn = ui.Button(
                label="Usar texto digitado (Outro)",
                style=discord.ButtonStyle.secondary,
            )
            use_custom_btn.callback = self._on_use_custom
            buttons.append(use_custom_btn)

        self.search_again_button = ui.Button(
            label="Nova busca",
            style=discord.ButtonStyle.secondary,
        )
        self.search_again_button.callback = self._on_search_again
        buttons.append(self.search_again_button)

        container.add_item(ui.ActionRow(*buttons))
        add_divider(container)
        add_footer(container, "G.A.R · 1º BPM · Expira em 5 minutos")
        self.add_item(container)

    def _disable_all(self, label: str = "Registro concluído") -> None:
        if self.qru_select is not None:
            self.qru_select.disabled = True
        if self.confirm_button is not None:
            self.confirm_button.disabled = True
            self.confirm_button.label = label
        self.search_again_button.disabled = True

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.draft.registrado_por_id:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Ação restrita",
                    description="Apenas o integrante que iniciou o registro pode concluí-lo.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return
        if self.qru_select is not None:
            self.selected_ids = [int(v) for v in self.qru_select.values]
        await interaction.response.defer()

    async def _on_confirm(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.draft.registrado_por_id:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Ação restrita",
                    description="Apenas o integrante que iniciou o registro pode concluí-lo.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        if self.draft.consumed:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Registro já concluído",
                    description="Esta apreensão já foi publicada no canal oficial.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        if not self.selected_ids:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Selecione ao menos 1 crime",
                    description="Escolha um ou mais crimes no menu acima antes de confirmar.",
                    accent_hex=self.draft.cfg.cor_hex,
                    logo_url=self.draft.cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        self.draft.qru_ids = list(self.selected_ids)
        selected_outro = any(
            self._qru_names_by_id.get(qid, "").strip().lower() == "outro"
            for qid in self.selected_ids
        )
        if selected_outro:
            outro_view = SpecifyOutroCrimeView(bot=self.bot, draft=self.draft)
            modal = OutroCrimeModal(
                bot=self.bot,
                draft=self.draft,
                parent_view=outro_view,
                prompt_message=interaction.message,
            )
            await interaction.response.send_modal(modal)
            return

        await interaction.response.defer(ephemeral=True)
        self.draft.consumed = True
        self._disable_all()
        if interaction.message is not None:
            try:
                await interaction.message.edit(view=self)
            except discord.HTTPException:
                pass
        await _finalize_apreensao_submission(self.bot, interaction, self.draft)

    async def _on_use_custom(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.draft.registrado_por_id or self.outro_item is None:
            await interaction.response.defer()
            return
        if self.draft.consumed:
            await interaction.response.defer()
            return
        await interaction.response.defer(ephemeral=True)
        self.draft.qru_ids = [self.outro_item.id]
        self.draft.consumed = True
        self._disable_all()
        if interaction.message is not None:
            try:
                await interaction.message.edit(view=self)
            except discord.HTTPException:
                pass
        await _finalize_apreensao_submission(
            self.bot, interaction, self.draft, qru_outro=self.query.strip()[:100]
        )

    async def _on_search_again(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.draft.registrado_por_id or self.draft.consumed:
            await interaction.response.defer()
            return
        await interaction.response.send_modal(
            RefineQruSearchModal(
                bot=self.bot,
                draft=self.draft,
                parent_view=self,
                prompt_message=interaction.message,
            )
        )


class RegistrarApreensaoModal(ui.Modal):
    """Modal moderno (Components V2 Labels + Selects + FileUpload) de apreensão."""

    def __init__(
        self,
        *,
        bot: commands.Bot,
        cfg: GuildConfig,
        qrus: Sequence[QruTipo],
        apoios: Sequence[GrupamentoApoio],
        autor: discord.abc.User,
    ) -> None:
        super().__init__(title="Registrar apreensão")
        self.bot = bot
        self.cfg = cfg
        self._qru_names_by_id: dict[int, str] = {q.id: q.nome for q in qrus}
        self._use_qru_search: bool = len(qrus) > 25
        self.qru_select: Optional[ui.Select] = None
        self.qru_search_input: Optional[ui.TextInput] = None

        if not self._use_qru_search:
            qru_options = [
                discord.SelectOption(label=q.nome[:100], value=str(q.id))
                for q in list(qrus)[:25]
            ]
            self.qru_select = ui.Select(
                placeholder="Selecione um ou mais tipos de QRU...",
                options=qru_options,
                min_values=1,
                max_values=min(len(qru_options), 25),
                required=True,
            )
            self.add_item(
                ui.Label(
                    text="Tipo de QRU",
                    description="Selecione a natureza da ocorrência (escolha Outro para digitar).",
                    component=self.qru_select,
                )
            )
        else:
            self.qru_search_input = ui.TextInput(
                placeholder="Ex.: fuga, fleeca, pistola, corrida, outro...",
                style=discord.TextStyle.short,
                max_length=120,
                required=True,
            )
            self.add_item(
                ui.Label(
                    text="Crime / QRU (pesquisa)",
                    description="Digite parte do crime (ou vários separados por vírgula) para filtrar os 88 artigos.",
                    component=self.qru_search_input,
                )
            )

        self.veiculo_input = ui.TextInput(
            placeholder="Ex.: T20, Kuruma, Elegy RH8...",
            style=discord.TextStyle.short,
            max_length=120,
            required=True,
        )
        self.add_item(
            ui.Label(
                text="Veículo apreendido",
                description="Informe o modelo ou a identificação do veículo.",
                component=self.veiculo_input,
            )
        )

        self.participantes_select = ui.UserSelect(
            placeholder="Selecione os integrantes da G.A.R envolvidos",
            min_values=0,
            max_values=25,
            required=False,
            default_values=[autor],
        )
        self.add_item(
            ui.Label(
                text="Participantes",
                description="Você já vem selecionado; adicione os colegas que participaram.",
                component=self.participantes_select,
            )
        )

        self.apoio_select: Optional[ui.Select] = None
        if apoios:
            apoio_options = [
                discord.SelectOption(label=a.nome[:100], value=str(a.id))
                for a in list(apoios)[:25]
            ]
            self.apoio_select = ui.Select(
                placeholder="Opcional: RPM, GRAER, COTE...",
                options=apoio_options,
                min_values=0,
                max_values=min(len(apoio_options), 25),
                required=False,
            )
            self.add_item(
                ui.Label(
                    text="Apoio",
                    description="Opcional. Selecione outros grupamentos que prestaram apoio.",
                    component=self.apoio_select,
                )
            )

        self.foto_upload = ui.FileUpload(
            required=False,
            min_values=0,
            max_values=1,
        )
        self.add_item(
            ui.Label(
                text="Comprovante fotográfico",
                description="Opcional. Anexe uma imagem ou print da apreensão.",
                component=self.foto_upload,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        if guild is None:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Ação indisponível",
                    description="Este formulário só pode ser enviado dentro de um servidor.",
                ),
                ephemeral=True,
            )
            return

        cfg: GuildConfig = await self.bot.config_repo.get_config(guild.id)  # type: ignore[attr-defined]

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

        raw_veiculo = (self.veiculo_input.value or "").strip()
        if not raw_veiculo:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Dados incompletos",
                    description="Informe o veículo apreendido.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        veiculo = raw_veiculo
        vehicle_candidates: tuple[VeiculoCatalogo, ...] = ()
        needs_vehicle_choice = False
        if hasattr(self.bot, "veiculo_repo"):
            resolution = await self.bot.veiculo_repo.resolve_vehicle_input(guild.id, raw_veiculo)  # type: ignore[attr-defined]
            veiculo = resolution.resolved_name
            needs_vehicle_choice = resolution.needs_choice
            vehicle_candidates = resolution.candidates

        participante_ids: list[int] = []
        for selected in self.participantes_select.values:
            uid = selected.id if hasattr(selected, "id") else int(selected)
            participante_ids.append(uid)

        apoio_ids = (
            [int(val) for val in self.apoio_select.values]
            if self.apoio_select is not None
            else []
        )

        photo_bytes: Optional[bytes] = None
        safe_name: Optional[str] = None
        if self.foto_upload.values:
            att = self.foto_upload.values[0]
            photo_bytes = await att.read()
            safe_name = sanitize_filename(att.filename)

        if not self._use_qru_search and self.qru_select is not None:
            qru_ids = [int(val) for val in self.qru_select.values]
            if not qru_ids:
                await interaction.followup.send(
                    view=build_notice_view(
                        eyebrow="G.A.R · APREENSÕES",
                        title="Dados incompletos",
                        description="Informe pelo menos um tipo de QRU.",
                        accent_hex=cfg.cor_hex,
                        logo_url=cfg.logo_url,
                    ),
                    ephemeral=True,
                )
                return

            draft = PendingApreensaoDraft(
                guild_id=guild.id,
                canal=canal,
                cfg=cfg,
                registrado_por_id=interaction.user.id,
                veiculo=veiculo,
                qru_ids=qru_ids,
                participante_ids=participante_ids,
                apoio_ids=apoio_ids,
                photo_bytes=photo_bytes,
                photo_filename=safe_name,
            )
            selected_outro = any(
                self._qru_names_by_id.get(qid, "").strip().lower() == "outro"
                for qid in qru_ids
            )
            if needs_vehicle_choice and vehicle_candidates:
                veh_view = SelectVehicleModelView(
                    bot=self.bot,
                    draft=draft,
                    raw_input=raw_veiculo,
                    candidates=vehicle_candidates,
                    needs_outro=selected_outro,
                )
                await interaction.followup.send(view=veh_view, ephemeral=True)
                return

            if selected_outro:
                prompt_view = SpecifyOutroCrimeView(bot=self.bot, draft=draft)
                await interaction.followup.send(view=prompt_view, ephemeral=True)
                return

            await _finalize_apreensao_submission(self.bot, interaction, draft)
            return

        # Modo busca (>25 crimes cadastrados): pesquisa inteligente nos ~88 artigos
        raw_query = (self.qru_search_input.value or "").strip() if self.qru_search_input else ""
        if not raw_query:
            await interaction.followup.send(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Dados incompletos",
                    description="Informe pelo menos um termo de crime / QRU.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        from database.repositories.config_repo import _norm_qru

        terms = [t.strip() for t in re.split(r"[,;]+", raw_query) if t.strip()]
        exact_ids: list[int] = []
        all_exact = True
        combined_matches: list[QruTipo] = []
        seen_match_ids: set[int] = set()

        for term in terms:
            found = await self.bot.config_repo.search_qrus(guild.id, term, limit=24)  # type: ignore[attr-defined]
            for item in found:
                if item.id not in seen_match_ids:
                    combined_matches.append(item)
                    seen_match_ids.add(item.id)
            if len(found) == 1:
                if found[0].id not in exact_ids:
                    exact_ids.append(found[0].id)
            elif found and _norm_qru(found[0].nome) == _norm_qru(term):
                if found[0].id not in exact_ids:
                    exact_ids.append(found[0].id)
            else:
                all_exact = False

        draft = PendingApreensaoDraft(
            guild_id=guild.id,
            canal=canal,
            cfg=cfg,
            registrado_por_id=interaction.user.id,
            veiculo=veiculo,
            qru_ids=exact_ids if all_exact else [],
            participante_ids=participante_ids,
            apoio_ids=apoio_ids,
            photo_bytes=photo_bytes,
            photo_filename=safe_name,
        )

        if all_exact and exact_ids:
            selected_outro = any(
                self._qru_names_by_id.get(qid, "").strip().lower() == "outro"
                for qid in exact_ids
            )
            if selected_outro:
                prompt_view = SpecifyOutroCrimeView(bot=self.bot, draft=draft)
                await interaction.followup.send(view=prompt_view, ephemeral=True)
                return
            await _finalize_apreensao_submission(self.bot, interaction, draft)
            return

        outro_candidates = await self.bot.config_repo.search_qrus(guild.id, "outro", limit=5)  # type: ignore[attr-defined]
        outro_item = next(
            (q for q in outro_candidates if q.nome.strip().lower() == "outro"), None
        )
        select_view = SelectQruFromSearchView(
            bot=self.bot,
            draft=draft,
            query=raw_query,
            matches=combined_matches[:24],
            outro_item=outro_item,
        )
        await interaction.followup.send(view=select_view, ephemeral=True)

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        logger.exception("Erro ao processar modal de registro de apreensão", exc_info=error)
        err_view = build_notice_view(
            eyebrow="G.A.R · APREENSÕES",
            title="Erro ao registrar apreensão",
            description="Ocorreu um erro inesperado ao processar o formulário. Tente novamente.",
            accent_hex=self.cfg.cor_hex,
            logo_url=self.cfg.logo_url,
        )
        if interaction.response.is_done():
            await interaction.followup.send(view=err_view, ephemeral=True)
        else:
            await interaction.response.send_message(view=err_view, ephemeral=True)


class ApreensaoPanelView(ui.LayoutView):
    """Painel fixo persistente com botão para abrir o modal de Registro de Apreensão."""

    def __init__(
        self,
        bot: commands.Bot,
        *,
        accent_hex: Optional[str] = DEFAULT_ACCENT_HEX,
        logo_url: Optional[str] = None,
        banner_url: Optional[str] = None,
    ) -> None:
        super().__init__(timeout=None)
        self.bot = bot

        container = create_container(accent_hex)
        add_header(
            container,
            eyebrow="GRUPAMENTO DE APOIO RÁPIDO · 1º BPM",
            title="Central de apreensões",
            subtitle="Registre ocorrências com QRU, veículo, equipe envolvida e comprovante fotográfico.",
            logo_url=logo_url,
        )
        add_divider(container, large=True)

        abrir_btn = ui.Button(
            label="Registrar apreensão",
            style=discord.ButtonStyle.secondary,
            custom_id=APREENSAO_OPEN_MODAL_CUSTOM_ID,
        )
        abrir_btn.callback = self._abrir_modal_callback
        container.add_item(
            ui.Section(
                ui.TextDisplay(
                    "**Nova ocorrência**\n"
                    "-# Publicação automática no canal oficial e contabilização semanal."
                ),
                accessory=abrir_btn,
            )
        )

        if banner_url:
            add_divider(container, large=True)
            add_banner(container, banner_url)
            add_divider(container, visible=False, large=False)
        else:
            add_divider(container, large=True)

        add_footer(container, "G.A.R · 1º BPM")
        self.add_item(container)

    async def _abrir_modal_callback(self, interaction: discord.Interaction) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Ação indisponível",
                    description="Este painel só pode ser utilizado dentro de um servidor.",
                ),
                ephemeral=True,
            )
            return

        cfg = await self.bot.config_repo.get_config(guild_id)  # type: ignore[attr-defined]
        if not await is_gar_member(interaction):
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Acesso restrito ao efetivo",
                    description=(
                        "Apenas integrantes ativos da G.A.R (com o cargo base ou cadastro oficial) "
                        "podem registrar apreensões."
                    ),
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        qrus = await self.bot.config_repo.list_qrus(  # type: ignore[attr-defined]
            guild_id, apenas_ativos=True, apenas_painel=True
        )
        if not qrus:
            qrus = await self.bot.config_repo.list_qrus(guild_id, apenas_ativos=True)  # type: ignore[attr-defined]
        apoios = await self.bot.config_repo.list_apoios(guild_id, apenas_ativos=True)  # type: ignore[attr-defined]

        if not cfg.canal_apreensoes_id:
            await interaction.response.send_message(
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

        if not qrus:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · APREENSÕES",
                    title="Nenhuma QRU cadastrada",
                    description=(
                        "É necessário cadastrar ao menos 1 tipo de QRU ativo antes de registrar apreensões.\n"
                        "Peça ao Comando para adicionar em `/config-qru adicionar`."
                    ),
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        modal = RegistrarApreensaoModal(
            bot=self.bot,
            cfg=cfg,
            qrus=qrus,
            apoios=apoios,
            autor=interaction.user,
        )
        await interaction.response.send_modal(modal)
