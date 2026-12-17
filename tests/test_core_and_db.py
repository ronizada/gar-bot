from __future__ import annotations

from datetime import datetime, timedelta
from typing import AsyncIterator

import discord
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from config import (
    DEFAULT_ACCENT_HEX,
    DEFAULT_ACCENT_INT,
    normalize_database_url,
    parse_hex_color,
)
from core.nickname import (
    DISCORD_MAX_NICK_LENGTH,
    ParsedNickname,
    format_nickname,
    parse_nickname,
)
from core.time_utils import (
    BRT,
    UTC,
    current_week_bounds,
    format_week_label,
    previous_week_bounds,
    to_brt,
)
from core.ui import build_notice_view
from database.engine import DatabaseManager
from database.models import HistoricoCargo
from database.repositories.apreensao_repo import ApreensaoRepository
from database.repositories.config_repo import MAX_SELECT_OPTIONS, ConfigRepository
from database.repositories.membro_repo import MembroRepository


@pytest_asyncio.fixture
async def db() -> AsyncIterator[DatabaseManager]:
    manager = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.init_db()
    try:
        yield manager
    finally:
        await manager.close()


# =============================================================================
# 1. Testes de config.py
# =============================================================================


class TestConfig:
    def test_normalize_database_url_sqlite_unchanged(self) -> None:
        url = "  sqlite+aiosqlite:///./gar_bot.db  "
        assert normalize_database_url(url) == "sqlite+aiosqlite:///./gar_bot.db"

    def test_normalize_database_url_postgres_scheme(self) -> None:
        raw = "postgres://user:secret@db.example.com:5432/gar"
        assert (
            normalize_database_url(raw)
            == "postgresql+asyncpg://user:secret@db.example.com:5432/gar"
        )

    def test_prepare_async_engine_args_strips_sslmode_for_asyncpg(self) -> None:
        import ssl
        from database.engine import _prepare_async_engine_args

        url_req, kwargs_req = _prepare_async_engine_args(
            "postgresql+asyncpg://u:p@host.neon.tech:5432/gar?sslmode=require&channel_binding=require"
        )
        assert "sslmode" not in url_req.query
        assert "channel_binding" not in url_req.query
        assert isinstance(kwargs_req["connect_args"]["ssl"], ssl.SSLContext)
        assert kwargs_req["pool_pre_ping"] is True

        url_dis, kwargs_dis = _prepare_async_engine_args(
            "postgresql+asyncpg://u:p@localhost:5432/gar?sslmode=disable"
        )
        assert "sslmode" not in url_dis.query
        assert kwargs_dis["connect_args"]["ssl"] is False

    def test_normalize_database_url_postgresql_scheme(self) -> None:
        raw = "postgresql://user:secret@db.example.com:5432/gar"
        assert (
            normalize_database_url(raw)
            == "postgresql+asyncpg://user:secret@db.example.com:5432/gar"
        )

    def test_normalize_database_url_preserves_existing_asyncpg(self) -> None:
        raw = "postgresql+asyncpg://user:secret@db.example.com:5432/gar"
        assert normalize_database_url(raw) == raw

    def test_parse_hex_color_valid_and_fallbacks(self) -> None:
        assert parse_hex_color("#FFFFFF") == DEFAULT_ACCENT_INT
        assert parse_hex_color("FFFFFF") == 0xFFFFFF
        assert parse_hex_color("  #d91e36 ") == 0xD91E36
        assert parse_hex_color(None) == DEFAULT_ACCENT_INT
        assert parse_hex_color("") == DEFAULT_ACCENT_INT
        assert parse_hex_color("#FFF") == DEFAULT_ACCENT_INT
        assert parse_hex_color("#ZZZZZZ") == DEFAULT_ACCENT_INT
        assert parse_hex_color("invalido", fallback=0x123456) == 0x123456


# =============================================================================
# 2. Testes de core/time_utils.py
# =============================================================================


class TestTimeUtils:
    def test_sunday_00_00_05_brt_current_and_previous_week_bounds(self) -> None:
        # 12/04/2026 é Domingo
        ref_domingo = datetime(2026, 4, 12, 0, 0, 5, tzinfo=BRT)
        assert ref_domingo.weekday() == 6

        curr_start_utc, curr_end_utc = current_week_bounds(ref_domingo)
        assert curr_start_utc.tzinfo == UTC
        assert curr_end_utc.tzinfo == UTC

        curr_start_brt = to_brt(curr_start_utc)
        curr_end_brt = to_brt(curr_end_utc)
        assert curr_start_brt == datetime(2026, 4, 12, 0, 0, 0, tzinfo=BRT)
        assert curr_end_brt == datetime(2026, 4, 19, 0, 0, 0, tzinfo=BRT)

        prev_start_utc, prev_end_utc = previous_week_bounds(ref_domingo)
        prev_start_brt = to_brt(prev_start_utc)
        prev_end_inclusive_brt = to_brt(prev_end_utc) - timedelta(seconds=1)

        assert prev_start_brt == datetime(2026, 4, 5, 0, 0, 0, tzinfo=BRT)
        assert prev_start_brt.weekday() == 6
        assert prev_end_utc == curr_start_utc
        assert prev_end_inclusive_brt == datetime(2026, 4, 11, 23, 59, 59, tzinfo=BRT)
        assert prev_end_inclusive_brt.weekday() == 5
        assert format_week_label(prev_start_utc, prev_end_utc) == "Dom 05/04/2026 a Sáb 11/04/2026"

    def test_wednesday_and_saturday_23_59_59_brt_same_week(self) -> None:
        quarta = datetime(2026, 4, 15, 14, 30, 0, tzinfo=BRT)
        sabado_fim = datetime(2026, 4, 18, 23, 59, 59, tzinfo=BRT)
        assert quarta.weekday() == 2
        assert sabado_fim.weekday() == 5

        bounds_quarta = current_week_bounds(quarta)
        bounds_sabado = current_week_bounds(sabado_fim)

        expected_start_brt = datetime(2026, 4, 12, 0, 0, 0, tzinfo=BRT)
        expected_end_brt = datetime(2026, 4, 19, 0, 0, 0, tzinfo=BRT)

        assert bounds_quarta == bounds_sabado
        assert to_brt(bounds_quarta[0]) == expected_start_brt
        assert to_brt(bounds_quarta[1]) == expected_end_brt


# =============================================================================
# 3. Testes de core/nickname.py
# =============================================================================


class TestNickname:
    def test_format_nickname_standard(self) -> None:
        assert (
            format_nickname("Sd.", "Lucas Silva", "336")
            == "Sd. Lucas Silva | 336"
        )

    def test_format_nickname_truncates_giant_name_preserving_prefix_and_id(self) -> None:
        giant_name = "Alexsandro Maximiliano Constantino de Albuquerque"
        formatted = format_nickname("Sgt3.", giant_name, "9999")

        assert len(formatted) <= DISCORD_MAX_NICK_LENGTH
        assert formatted.startswith("Sgt3. ")
        assert formatted.endswith(" | 9999")
        assert "  |" not in formatted

    def test_parse_nickname_valid_and_invalid(self) -> None:
        parsed = parse_nickname("Cb. Joao Silva | 102")
        assert parsed == ParsedNickname(
            sigla="Cb.",
            nome_rp="Joao Silva",
            passaporte_id="102",
        )
        assert parse_nickname(None) is None
        assert parse_nickname("") is None
        assert parse_nickname("Apenas Um Nome Sem Passaporte") is None


# =============================================================================
# 4. Testes de core/ui.py (Components V2)
# =============================================================================


class TestUI:
    def test_build_notice_view_components_v2_default_white(self) -> None:
        view = build_notice_view(
            title="Aviso GAR",
            description="Operação iniciada com sucesso.",
            footer="GAR • Padrão Visual",
        )

        assert isinstance(view, discord.ui.LayoutView)
        assert len(view.children) == 1

        container = view.children[0]
        assert isinstance(container, discord.ui.Container)
        assert container.accent_colour == 0xFFFFFF

        raw_components = view.to_components()
        assert len(raw_components) > 0
        assert raw_components[0]["type"] == 17  # Container Components V2
        assert raw_components[0]["accent_color"] == 0xFFFFFF

    def test_build_notice_view_with_logo_banner_and_custom_color(self) -> None:
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM",
            title="Painel GAR",
            description="Descrição",
            accent_hex="#112233",
            logo_url="https://example.com/logo.png",
            banner_url="https://example.com/banner.png",
        )

        container = view.children[0]
        assert isinstance(container, discord.ui.Container)
        assert container.accent_colour == 0x112233
        assert len(view.to_components()) > 0

    def test_build_dashboard_panel_view_links_and_banner(self) -> None:
        from core.ui import build_dashboard_panel_view

        view = build_dashboard_panel_view(
            dashboard_url="https://seu-painel.example.com/",
            accent_hex="#FFFFFF",
            logo_url="attachment://logo_gar.png",
            banner_url="attachment://og_painel_gar.png",
        )
        raw = view.to_components()
        assert raw[0]["type"] == 17  # Container Components V2

        buttons: list[dict] = []

        def walk(node: object) -> None:
            if isinstance(node, list):
                for item in node:
                    walk(item)
            elif isinstance(node, dict):
                if node.get("type") == 2:
                    buttons.append(node)
                for value in node.values():
                    walk(value)

        walk(raw)
        urls = {b["label"]: b["url"] for b in buttons}
        assert urls == {
            "Abrir painel": "https://seu-painel.example.com",
            "Pilotos": "https://seu-painel.example.com/pilotos",
            "Apreensões": "https://seu-painel.example.com/apreensoes",
            "Relatórios": "https://seu-painel.example.com/relatorios",
        }
        assert all(b["style"] == discord.ButtonStyle.link.value for b in buttons)

    def test_editorial_monochrome_buttons_and_regression_fixes(self) -> None:
        from datetime import timezone
        from types import SimpleNamespace

        from cogs.apreensoes.views import ApreensaoPanelView
        from cogs.membros.views import (
            MembrosPanelView,
            build_aprovacao_card_view,
            build_sync_alert_view,
            build_sync_resolved_view,
        )

        dummy_bot = SimpleNamespace()
        cfg = SimpleNamespace(
            cor_hex="#FFFFFF",
            logo_url=None,
            banner_url=None,
            cargo_membro_gar_id=999,
        )
        now = datetime(2026, 12, 9, 17, 21, 0, tzinfo=timezone.utc)
        pat_rec = SimpleNamespace(id=0, sigla="Rec.", nome="Recruta", role_id=1000, ordem=0)
        pat_sd = SimpleNamespace(id=1, sigla="Sd.", nome="Soldado", role_id=1001, ordem=1)
        pat_cb = SimpleNamespace(id=2, sigla="Cb.", nome="Cabo", role_id=1002, ordem=2)
        cargo_op = SimpleNamespace(id=10, nome="Operador", role_id=2001, ordem=1)
        cargo_pil = SimpleNamespace(id=11, nome="Piloto Probatório", role_id=2002, ordem=2)

        def collect_buttons(components: list[dict]) -> list[dict]:
            found: list[dict] = []

            def walk(node: object) -> None:
                if isinstance(node, list):
                    for item in node:
                        walk(item)
                elif isinstance(node, dict):
                    if node.get("type") == 2:
                        found.append(node)
                    if "accessory" in node:
                        walk(node["accessory"])
                    for key in ("components", "items"):
                        if key in node:
                            walk(node[key])

            walk(components)
            return found

        panel_membros = MembrosPanelView(dummy_bot, cfg, banner_url="attachment://banner_gar.png")
        panel_ap = ApreensaoPanelView(dummy_bot, accent_hex="#FFFFFF", banner_url="attachment://banner_gar.png")
        sol_upd = SimpleNamespace(
            id=4,
            discord_id=123456,
            tipo="atualizacao",
            nome_rp="Kami Beta",
            passaporte_id="334",
            patente_id=1,
            patente=pat_sd,
            cargo_interno_id=10,
            cargo_interno=cargo_op,
            status="pendente",
            criado_em=now,
            aprovado_por_id=None,
            decidido_em=None,
            motivo_recusa=None,
        )
        membro_ant = SimpleNamespace(
            discord_id=123456,
            nome_rp="Kami Alpha",
            passaporte_id="334",
            patente_id=1,
            patente=pat_sd,
            cargo_interno_id=10,
            cargo_interno=cargo_op,
        )
        sol_view = build_aprovacao_card_view(
            sol_upd,
            cfg,
            membro_anterior=membro_ant,
            status="pendente",
            logo_url="attachment://logo_gar.png",
        )
        sync_view = build_sync_alert_view(
            member_id=777,
            cfg=cfg,
            executor_id=888,
            motivo_deteccao="Apelido divergente",
            expected_nick="Sd. Kami Beta | 334",
            current_nick="Outro",
            expected_roles_desc="<@&1001>",
            current_roles_desc="*Nenhum*",
            logo_url="attachment://logo_gar.png",
        )

        # Todos os botões do bot devem ser ButtonStyle.secondary (2) e sem emoji
        all_buttons: list[dict] = []
        for view in (panel_membros, panel_ap, sol_view, sync_view):
            all_buttons.extend(collect_buttons(view.to_components()))

        assert [b["custom_id"] for b in all_buttons] == [
            "gar:membro:novo",
            "gar:membro:atualizar",
            "gar:apreensao:abrir_modal",
            "gar:sol:aprovar:4",
            "gar:sol:recusar:4",
            "gar:sync:reverter:777",
            "gar:sync:aceitar:777",
        ]
        for btn in all_buttons:
            assert btn["style"] == discord.ButtonStyle.secondary.value
            assert btn.get("emoji") is None

        # M-01: não deve mostrar seta de alteração quando patente/cargo interno não mudam
        def collect_text_blocks(view: discord.ui.LayoutView) -> list[str]:
            texts: list[str] = []

            def walk(node: object) -> None:
                if isinstance(node, list):
                    for item in node:
                        walk(item)
                elif isinstance(node, dict):
                    if node.get("type") == 10 and "content" in node:
                        texts.append(node["content"])
                    for key in ("components", "items"):
                        if key in node:
                            walk(node[key])

            walk(view.to_components())
            return texts

        sol_text = "\n".join(collect_text_blocks(sol_view))
        assert "Kami Alpha → **Kami Beta**" in sol_text
        assert "Soldado (`Sd.`) →" not in sol_text
        assert "Operador →" not in sol_text

        # Diff com mudança de patente e cargo: zero "**" aninhado ou desbalanceado por linha
        sol_pat_change = SimpleNamespace(
            id=5,
            discord_id=123456,
            tipo="atualizacao",
            nome_rp="Kami Beta",
            passaporte_id="334",
            patente_id=0,
            patente=pat_rec,
            cargo_interno_id=11,
            cargo_interno=cargo_pil,
            status="pendente",
            criado_em=now,
            aprovado_por_id=None,
            decidido_em=None,
            motivo_recusa=None,
        )
        membro_cb = SimpleNamespace(
            discord_id=123456,
            nome_rp="Kami Beta",
            passaporte_id="334",
            patente_id=2,
            patente=pat_cb,
            cargo_interno_id=10,
            cargo_interno=cargo_op,
        )
        sol_diff_view = build_aprovacao_card_view(
            sol_pat_change,
            cfg,
            membro_anterior=membro_cb,
            status="pendente",
            logo_url="attachment://logo_gar.png",
        )
        sol_diff_text = "\n".join(collect_text_blocks(sol_diff_view))
        assert "Cabo (`Cb.`) → **Recruta (`Rec.`)**" in sol_diff_text
        assert "Operador → **Piloto Probatório**" in sol_diff_text
        for line in sol_diff_text.splitlines():
            assert "****" not in line
            assert line.count("**") % 2 == 0, f"Markdown desbalanceado na linha: {line!r}"

        # Auditoria resolvida: sentence case, sem jargão de banco e observações separadas
        sync_resolved_view = build_sync_resolved_view(
            member_id=777,
            membro_db=membro_cb,
            cfg=cfg,
            status_line="Cadastro atualizado por <@888>",
            warnings=["Não foi possível aplicar o cargo <@&1002>."],
            logo_url="attachment://logo_gar.png",
        )
        resolved_blocks = collect_text_blocks(sync_resolved_view)
        resolved_text = "\n".join(resolved_blocks)
        assert "Sincronização concluída" in resolved_text
        assert "banco" not in resolved_text.lower()
        assert "Resolvido em:" not in resolved_text
        assert any(block.startswith("**Observações**") for block in resolved_blocks)
        for line in resolved_text.splitlines():
            assert "****" not in line
            assert line.count("**") % 2 == 0, f"Markdown desbalanceado na linha: {line!r}"

        sync_alert_text = "\n".join(collect_text_blocks(sync_view))
        assert "Alteração manual detectada" in sync_alert_text
        assert "banco" not in sync_alert_text.lower()


# =============================================================================
# 5. Testes de DatabaseManager + ConfigRepository
# =============================================================================


class TestDatabaseAndConfigRepo:
    @pytest.mark.asyncio
    async def test_initial_seed_creates_defaults_idempotently(
        self, db: DatabaseManager
    ) -> None:
        guild_id = 1001
        config_repo = ConfigRepository(db)

        cfg = await db.ensure_guild_seeded(guild_id)
        assert cfg.guild_id == guild_id
        assert cfg.cor_hex == DEFAULT_ACCENT_HEX == "#FFFFFF"

        # Segunda chamada não duplica registros
        cfg_again = await db.ensure_guild_seeded(guild_id)
        assert cfg_again.cor_hex == "#FFFFFF"

        qrus = await config_repo.list_qrus(guild_id)
        apoios = await config_repo.list_apoios(guild_id)
        patentes = await config_repo.list_patentes(guild_id)
        cargos = await config_repo.list_cargos_internos(guild_id)

        assert len(qrus) == 89
        assert qrus[-1].nome == "Outro"
        qru_names = {q.nome for q in qrus}
        assert {
            "Corrida Ilegal",
            "Fuga de Abordagem",
            "Posse Ilegal de Arma Leve (Pistola)",
            "Posse Ilegal de Arma Média (SUB)",
            "Roubo a ATM",
            "Roubo a Caixa Registradora",
            "Roubo ao Banco Fleeca",
            "Roubo ao Banco Central",
            "Roubo ao Banco Paleto",
            "Tráfico de Drogas",
            "Outro",
        }.issubset(qru_names)
        assert len(apoios) == 5
        assert len(patentes) == 9
        assert len(cargos) == 8
        assert [c.nome for c in cargos] == [
            "Piloto Probatório",
            "Piloto",
            "Piloto Oficial",
            "Piloto Sênior",
            "Piloto Veterano",
            "Coordenador",
            "Sub Comandante",
            "Comandante",
        ]

    @pytest.mark.asyncio
    async def test_config_crud_soft_delete_and_reactivate(
        self, db: DatabaseManager
    ) -> None:
        guild_id = 1002
        repo = ConfigRepository(db)

        # Canais, cargos base e visual
        cfg = await repo.update_channels_and_roles(
            guild_id,
            canal_apreensoes_id=10,
            canal_aprovacoes_id=20,
            canal_relatorios_id=30,
            canal_logs_id=40,
            cargo_adm_id=50,
            cargo_membro_gar_id=60,
        )
        assert cfg.canal_apreensoes_id == 10
        assert cfg.cargo_adm_id == 50

        cfg = await repo.update_visual(
            guild_id,
            cor_hex="#abcdef",
            logo_url="https://example.com/brasao.png",
            banner_url="https://example.com/banner.png",
        )
        assert cfg.cor_hex == "#ABCDEF"
        assert cfg.logo_url == "https://example.com/brasao.png"

        cfg = await repo.update_visual(guild_id, limpar_logo=True, limpar_banner=True)
        assert cfg.logo_url is None
        assert cfg.banner_url is None

        # CRUD completo de QRU (adicionar, duplicado, editar, desativar soft-delete, reativar)
        qru, status = await repo.add_qru(guild_id, "Fuga em Alta Velocidade")
        assert status == "criada"
        assert qru.ativo is True

        with pytest.raises(ValueError, match="já está cadastrada"):
            await repo.add_qru(guild_id, "fuga em alta velocidade")

        edited = await repo.edit_qru(guild_id, qru.id, "Fuga Policial")
        assert edited.nome == "Fuga Policial"

        deactivated = await repo.deactivate_qru(guild_id, qru.id)
        assert deactivated.ativo is False

        active_ids = {item.id for item in await repo.list_qrus(guild_id, apenas_ativos=True)}
        all_ids = {item.id for item in await repo.list_qrus(guild_id, apenas_ativos=False)}
        assert qru.id not in active_ids
        assert qru.id in all_ids

        reactivated, status_re = await repo.add_qru(guild_id, "Fuga Policial")
        assert status_re == "reativada"
        assert reactivated.id == qru.id
        assert reactivated.ativo is True

        # CRUD de Apoio
        apoio, status_ap = await repo.add_apoio(guild_id, "BOPE")
        assert status_ap == "criado"
        apoio = await repo.edit_apoio(guild_id, apoio.id, "BOPE-RJ")
        assert apoio.nome == "BOPE-RJ"
        await repo.deactivate_apoio(guild_id, apoio.id)
        apoio_re, status_ap_re = await repo.add_apoio(guild_id, "BOPE-RJ")
        assert status_ap_re == "reativado"
        assert apoio_re.id == apoio.id

        # CRUD de Patente + busca por sigla
        pat, status_pat = await repo.add_patente(
            guild_id, "Major", "Maj.", role_id=777, ordem=90
        )
        assert status_pat == "criada"
        assert pat.role_id == 777
        found = await repo.find_patente_by_sigla(guild_id, "maj")
        assert found is not None and found.id == pat.id

        pat = await repo.edit_patente(
            guild_id, pat.id, nome="Tenente-Coronel", sigla="TenCel.", role_id=888, ordem=95
        )
        assert pat.sigla == "TenCel."
        assert pat.role_id == 888
        await repo.deactivate_patente(guild_id, pat.id)
        pat_re, status_pat_re = await repo.add_patente(
            guild_id, "Tenente-Coronel", "TenCel.", role_id=889, ordem=96
        )
        assert status_pat_re == "reativada"
        assert pat_re.id == pat.id
        assert pat_re.role_id == 889

        # CRUD de Cargo Interno
        cargo, status_cg = await repo.add_cargo_interno(
            guild_id, "Armeiro", role_id=555, ordem=35
        )
        assert status_cg == "criado"
        cargo = await repo.edit_cargo_interno(
            guild_id, cargo.id, nome="Armeiro Chefe", limpar_role=True
        )
        assert cargo.nome == "Armeiro Chefe"
        assert cargo.role_id is None
        await repo.deactivate_cargo_interno(guild_id, cargo.id)
        cargo_re, status_cg_re = await repo.add_cargo_interno(
            guild_id, "Armeiro Chefe", role_id=556, ordem=36
        )
        assert status_cg_re == "reativado"
        assert cargo_re.id == cargo.id
        assert cargo_re.role_id == 556

    @pytest.mark.asyncio
    async def test_select_option_limit_25_enforced(self, db: DatabaseManager) -> None:
        guild_id = 1003
        repo = ConfigRepository(db)

        # Apoios continuam sujeitos à trava de 25 opções do Select (seed tem 5 -> +20 = 25)
        initial_apoios = await repo.list_apoios(guild_id)
        assert len(initial_apoios) == 5

        added_items = []
        for idx in range(MAX_SELECT_OPTIONS - len(initial_apoios)):
            item, status = await repo.add_apoio(guild_id, f"Apoio Extra {idx + 1}")
            assert status == "criado"
            added_items.append(item)

        assert len(await repo.list_apoios(guild_id)) == MAX_SELECT_OPTIONS

        # A 26ª opção ativa deve falhar
        with pytest.raises(ValueError, match="Limite de 25"):
            await repo.add_apoio(guild_id, "Apoio Estourando Limite")

        # Desativar 1 libera vaga para criar outro; tentar reativar o desativado falha por limite
        desativado = await repo.deactivate_apoio(guild_id, added_items[0].id)
        assert desativado.ativo is False

        novo, status_novo = await repo.add_apoio(guild_id, "Apoio Substituto")
        assert status_novo == "criado"
        assert novo.ativo is True

        with pytest.raises(ValueError, match="Limite de 25"):
            await repo.add_apoio(guild_id, desativado.nome)

        # Também garante a trava de 25 para Patentes (seed tem 9 -> +16 = 25)
        initial_patentes = await repo.list_patentes(guild_id)
        for idx in range(MAX_SELECT_OPTIONS - len(initial_patentes)):
            await repo.add_patente(guild_id, f"Patente Extra {idx + 1}", f"Px{idx + 1}.")

        with pytest.raises(ValueError, match="Limite de 25"):
            await repo.add_patente(guild_id, "Patente 26", "Px26.")

    @pytest.mark.asyncio
    async def test_qru_batch_and_outro_custom_crime(self, db: DatabaseManager) -> None:
        from cogs.apreensoes.views import build_apreensao_card_view, resolve_apreensao_qru_labels

        guild_id = 1004
        config_repo = ConfigRepository(db)
        ap_repo = ApreensaoRepository(db)
        await db.ensure_guild_seeded(guild_id)

        # Desativa "Tráfico de Drogas" para testar reativação em lote junto com adição e duplicata
        qrus_init = {q.nome: q for q in await config_repo.list_qrus(guild_id)}
        initial_count = len(qrus_init)
        await config_repo.deactivate_qru(guild_id, qrus_init["Tráfico de Drogas"].id)

        batch = await config_repo.add_qrus_batch(
            guild_id,
            ["Crime Custom A", "Crime Custom B", "crime custom a", "Tráfico de Drogas", "Corrida Ilegal"],
        )
        assert batch["adicionados"] == ["Crime Custom A", "Crime Custom B"]
        assert batch["reativados"] == ["Tráfico de Drogas"]
        assert batch["ja_ativos"] == ["Corrida Ilegal"]
        assert batch["total_ativos"] == initial_count + 2
        assert batch["limite"] is None

        # Busca tolerante a acentos nas QRUs
        found_fleeca = await config_repo.search_qrus(guild_id, "fleeca")
        assert any(q.nome == "Roubo ao Banco Fleeca" for q in found_fleeca)
        found_trafico = await config_repo.search_qrus(guild_id, "trafico")
        assert any(q.nome == "Tráfico de Drogas" for q in found_trafico)

        # Lista ativa mantém "Outro" por último
        ordered_names = [q.nome for q in await config_repo.list_qrus(guild_id)]
        assert ordered_names[-1] == "Outro"

        # Apreensão com "Outro" + texto livre
        outro_id = qrus_init["Outro"].id
        week_ref = datetime(2026, 4, 15, 12, 0, 0, tzinfo=BRT)
        start_utc, end_utc = current_week_bounds(week_ref)
        ap = await ap_repo.create_apreensao(
            guild_id=guild_id,
            registrado_por_id=555,
            veiculo="Sultan RS",
            qru_ids=[outro_id],
            participante_ids=[555],
            apoio_ids=[],
            data_hora=week_ref,
            qru_outro="Porte ilegal de fuzil",
        )
        assert ap.qru_outro == "Porte ilegal de fuzil"
        assert resolve_apreensao_qru_labels(ap) == ["Porte ilegal de fuzil"]

        card = build_apreensao_card_view(ap)
        card_json = str(card.to_components())
        assert "Porte ilegal de fuzil" in card_json
        assert "`Outro`" not in card_json

        stats = await ap_repo.get_weekly_stats(guild_id, start_utc, end_utc)
        assert stats.qru_counts == [("Porte ilegal de fuzil", 1)]

    @pytest.mark.asyncio
    async def test_veiculo_catalog_seed_search_canonical_and_batch(
        self, db: DatabaseManager
    ) -> None:
        from database.repositories.veiculo_repo import VeiculoRepository

        guild_id = 1005
        repo = VeiculoRepository(db)
        seeded = await repo.ensure_seeded(guild_id)
        assert seeded >= 590

        counts = await repo.count_veiculos(guild_id)
        assert counts["cidade"] >= 100
        assert counts["gta_nativo"] >= 490
        assert counts["total"] == counts["cidade"] + counts["gta_nativo"]

        # Busca prioriza cidade e tolera acentos/minúsculas
        skyline = await repo.search_veiculos(guild_id, "skyline")
        assert any(v.nome == "Nissan Skyline R34" for v in skyline)

        # Padronização inteligente (compactação, apelidos RP, sem marca e erros de digitação)
        assert await repo.resolve_canonical_name(guild_id, "kuruma") == "Kuruma"
        assert await repo.resolve_canonical_name(guild_id, "kurma") == "Kuruma"
        assert await repo.resolve_canonical_name(guild_id, "t 20") == "T20"
        assert await repo.resolve_canonical_name(guild_id, "t-20") == "T20"
        assert await repo.resolve_canonical_name(guild_id, "rx7") == "Mazda RX-7"
        assert await repo.resolve_canonical_name(guild_id, "mazda rx7") == "Mazda RX-7"
        assert await repo.resolve_canonical_name(guild_id, "r34") == "Nissan Skyline R34"
        assert await repo.resolve_canonical_name(guild_id, "r33") == "Nissan Skyline R33"
        assert await repo.resolve_canonical_name(guild_id, "r35") == "Nissan GT-R35 Nismo"
        assert await repo.resolve_canonical_name(guild_id, "r35 lbwk") == "Nissan GT-R35 LibertyWalk"
        assert await repo.resolve_canonical_name(guild_id, "m2") == "BMW M2R"
        assert await repo.resolve_canonical_name(guild_id, "c6") == "Corvette C6"
        assert await repo.resolve_canonical_name(guild_id, "i30") == "Hyundai I30N"
        assert await repo.resolve_canonical_name(guild_id, "redeye") == "Dodge Charger RedEye"
        assert await repo.resolve_canonical_name(guild_id, "m5") == "m5"  # não existe na loja -> não chuta errado

        # Desambiguação interativa para marcas e famílias GTA V com vários modelos
        bmw_res = await repo.resolve_vehicle_input(guild_id, "BMW")
        assert bmw_res.needs_choice is True
        assert len(bmw_res.candidates) >= 8
        assert any(c.nome == "BMW M3 G80" for c in bmw_res.candidates)

        sultan_res = await repo.resolve_vehicle_input(guild_id, "sultan")
        assert sultan_res.needs_choice is True
        assert {c.nome for c in sultan_res.candidates} >= {"Sultan", "Sultan RS", "Sultan Classic"}

        elegy_res = await repo.resolve_vehicle_input(guild_id, "elegy")
        assert elegy_res.needs_choice is True
        assert {c.nome for c in elegy_res.candidates} >= {"Elegy RH8", "Elegy Retro Custom", "Elegy RH-5"}

        # Modelo já específico fecha direto sem segunda janela
        sultan_rs_res = await repo.resolve_vehicle_input(guild_id, "Sultan RS")
        assert sultan_rs_res.needs_choice is False
        assert sultan_rs_res.resolved_name == "Sultan RS"

        rx7_res = await repo.resolve_vehicle_input(guild_id, "rx7")
        assert rx7_res.needs_choice is False
        assert rx7_res.resolved_name == "Mazda RX-7"
        assert await repo.resolve_canonical_name(guild_id, "puro sangue") == "Ferrari Purosangue"
        assert await repo.resolve_canonical_name(guild_id, "porshe panamera") == "Porsche Panamera"
        assert await repo.resolve_canonical_name(guild_id, "panamera porshe") == "Porsche Panamera"
        assert await repo.resolve_canonical_name(guild_id, "g80 m3") == "BMW M3 G80"
        assert await repo.resolve_canonical_name(guild_id, "2500 ram") == "Dodge Ram 2500"
        assert await repo.resolve_canonical_name(guild_id, "Kuruma preto blindado") == "Kuruma"
        assert await repo.resolve_canonical_name(guild_id, "R34 azul fosco") == "Nissan Skyline R34"
        assert await repo.resolve_canonical_name(guild_id, "S1000RR preta") == "BMW S1000R"
        assert await repo.resolve_canonical_name(guild_id, "zentrono") == "Zentorno"
        assert await repo.resolve_canonical_name(guild_id, "ferari 458") == "Ferrari 458 Italia"
        assert await repo.resolve_canonical_name(guild_id, "bugati chiron") == "Bugatti Chiron 2019"
        assert await repo.resolve_canonical_name(guild_id, "s1000rr") == "BMW S1000R"
        assert await repo.resolve_canonical_name(guild_id, "s1000") == "BMW S1000R"
        assert await repo.resolve_canonical_name(guild_id, "evo 10") == "Mitsubishi Lancer Evo X"
        assert await repo.resolve_canonical_name(guild_id, "evo x") == "Mitsubishi Lancer Evo X"
        assert await repo.resolve_canonical_name(guild_id, "super leggera") == "Aston Martin DBS Superleggera"
        assert await repo.resolve_canonical_name(guild_id, "corola") == "Toyota Corolla"
        assert await repo.resolve_canonical_name(guild_id, "coruma") == "Kuruma"
        assert await repo.resolve_canonical_name(guild_id, "elegy2") == "Elegy RH8"
        assert await repo.resolve_canonical_name(guild_id, "nissan skyline r34") == "Nissan Skyline R34"
        assert await repo.resolve_canonical_name(guild_id, "Neon") == "Neon"
        # Guarda numérica e modelos fora do catálogo nunca chutam errado
        assert await repo.resolve_canonical_name(guild_id, "BMW M5") == "BMW M5"
        assert await repo.resolve_canonical_name(guild_id, "R32") == "R32"
        assert await repo.resolve_canonical_name(guild_id, "Audi RS7") == "Audi RS7"
        assert await repo.resolve_canonical_name(guild_id, "Fiat Uno") == "Fiat Uno"
        assert await repo.resolve_canonical_name(guild_id, "Modelo Custom Novo") == "Modelo Custom Novo"

        # Sinônimos e erros em marca/família abrem desambiguação
        lambo_res = await repo.resolve_vehicle_input(guild_id, "lambo")
        assert lambo_res.needs_choice is True
        assert any(c.nome == "Lamborghini Huracan" for c in lambo_res.candidates)

        porshe_res = await repo.resolve_vehicle_input(guild_id, "porshe")
        assert porshe_res.needs_choice is True
        assert any(c.nome == "Porsche GT3 RS" for c in porshe_res.candidates)

        sultn_res = await repo.resolve_vehicle_input(guild_id, "sultn")
        assert sultn_res.needs_choice is True
        assert any(c.nome == "Sultan RS" for c in sultn_res.candidates)

        # Teclado QWERTY (teclas vizinhas) + apelidos da conce (GTA V nativos)
        assert await repo.resolve_canonical_name(guild_id, "kuruna") == "Kuruma"
        assert await repo.resolve_canonical_name(guild_id, "zentirno") == "Zentorno"
        sultam_res = await repo.resolve_vehicle_input(guild_id, "sultam")
        assert sultam_res.needs_choice is True
        assert any(c.nome == "Sultan RS" for c in sultam_res.candidates)
        elrgy_res = await repo.resolve_vehicle_input(guild_id, "elrgy")
        assert elrgy_res.needs_choice is True
        assert any(c.nome == "Elegy RH8" for c in elrgy_res.candidates)

        haku_res = await repo.resolve_vehicle_input(guild_id, "haku")
        assert haku_res.needs_choice is True
        assert {c.nome for c in haku_res.candidates} >= {"Hakuchou", "Hakuchou Drag"}
        assert await repo.resolve_canonical_name(guild_id, "hakudrag") == "Hakuchou Drag"
        assert await repo.resolve_canonical_name(guild_id, "sanxes") == "Sanchez"
        assert await repo.resolve_canonical_name(guild_id, "zento") == "Zentorno"
        assert await repo.resolve_canonical_name(guild_id, "krieguer") == "Krieger"
        assert await repo.resolve_canonical_name(guild_id, "paria") == "Pariah"
        assert await repo.resolve_canonical_name(guild_id, "italigto") == "Itali GTO"
        assert await repo.resolve_canonical_name(guild_id, "deveste") == "Deveste Eight"
        assert await repo.resolve_canonical_name(guild_id, "v12") == "Schafter V12"

        # Aprendizado com escolhas da própria equipe (nunca sequestra marca/família)
        assert await repo.record_learned_alias(guild_id, "BMW", "BMW M3 G80") is False
        assert await repo.record_learned_alias(guild_id, "Sultan", "Sultan RS") is False
        assert await repo.record_learned_alias(guild_id, "lambo", "Lamborghini Huracan") is False

        # 1ª confirmação -> promove para sugestão; 2ª confirmação -> resolve automático
        assert await repo.record_learned_alias(guild_id, "s1k", "BMW S1000R") is True
        first_try = await repo.resolve_vehicle_input(guild_id, "s1k")
        assert first_try.needs_choice is True
        assert first_try.candidates[0].nome == "BMW S1000R"
        s1k_search = await repo.search_veiculos(guild_id, "s1k")
        assert s1k_search[0].nome == "BMW S1000R"

        assert await repo.record_learned_alias(guild_id, "s1k", "BMW S1000R") is True
        second_try = await repo.resolve_vehicle_input(guild_id, "s1k")
        assert second_try.needs_choice is False
        assert second_try.resolved_name == "BMW S1000R"

        # Garantia de latência (< 50 ms por consulta no índice pré-carregado)
        import time

        t0 = time.perf_counter()
        for sample in ("kurma", "kuruna", "panamera porshe", "zentrono", "ferari 458", "Audi RS7"):
            await repo.resolve_vehicle_input(guild_id, sample)
        avg_ms = ((time.perf_counter() - t0) * 1000) / 6
        assert avg_ms < 50.0

        # Cadastro em lote, renomeação e remoção
        batch = await repo.add_veiculos_batch(
            guild_id, ["Bugatti Bolide", "Pagani Zonda", "Kuruma"]
        )
        assert batch["adicionados"] == ["Bugatti Bolide", "Pagani Zonda"]
        assert batch["ja_ativos"] == ["Kuruma"]

        bolide = (await repo.search_veiculos(guild_id, "Bolide"))[0]
        edited = await repo.edit_veiculo(guild_id, bolide.id, "Bugatti Bolide Track")
        assert edited.nome == "Bugatti Bolide Track"
        removed = await repo.deactivate_veiculo(guild_id, edited.id)
        assert removed.ativo is False


# =============================================================================
# 6. Testes de ApreensaoRepository
# =============================================================================


class TestApreensaoRepository:
    @pytest.mark.asyncio
    async def test_sequential_numbers_dedup_weekly_stats_annul_and_report_idempotency(
        self, db: DatabaseManager
    ) -> None:
        guild_a = 2001
        guild_b = 2002
        config_repo = ConfigRepository(db)
        membro_repo = MembroRepository(db)
        apreensao_repo = ApreensaoRepository(db)

        await db.ensure_guild_seeded(guild_a)
        await db.ensure_guild_seeded(guild_b)

        qrus_a = await config_repo.list_qrus(guild_a)
        apoios_a = await config_repo.list_apoios(guild_a)
        patentes_a = await config_repo.list_patentes(guild_a)
        qrus_b = await config_repo.list_qrus(guild_b)

        qru_1, qru_2 = qrus_a[0], qrus_a[1]
        apoio_1 = apoios_a[0]

        # Cadastra 3 membros ativos na guild A: 101 e 102 terão apreensões; 103 ficará zerado
        await membro_repo.upsert_membro_direto(
            guild_id=guild_a,
            discord_id=101,
            nome_rp="Lucas Silva",
            passaporte_id="336",
            patente_id=patentes_a[0].id,
            cargo_interno_id=None,
            alterado_por_id=999,
        )
        await membro_repo.upsert_membro_direto(
            guild_id=guild_a,
            discord_id=102,
            nome_rp="Joao Silva",
            passaporte_id="102",
            patente_id=patentes_a[1].id,
            cargo_interno_id=None,
            alterado_por_id=999,
        )
        await membro_repo.upsert_membro_direto(
            guild_id=guild_a,
            discord_id=103,
            nome_rp="Marcos Zerado",
            passaporte_id="500",
            patente_id=patentes_a[0].id,
            cargo_interno_id=None,
            alterado_por_id=999,
        )

        # Janela semanal: Dom 12/04/2026 00:00 BRT até Dom 19/04/2026 00:00 BRT
        week_ref = datetime(2026, 4, 15, 12, 0, 0, tzinfo=BRT)
        start_utc, end_utc = current_week_bounds(week_ref)

        # #1 na guild A: autor 101 também listado em participante_ids (não deve duplicar) + 102 repetido
        ap1 = await apreensao_repo.create_apreensao(
            guild_id=guild_a,
            registrado_por_id=101,
            veiculo="Kuruma Blindado",
            qru_ids=[qru_1.id, qru_2.id, qru_1.id],
            participante_ids=[101, 102, 102],
            apoio_ids=[apoio_1.id],
            data_hora=datetime(2026, 4, 13, 21, 0, 0, tzinfo=BRT),
        )
        assert ap1.numero_registro == 1
        assert sorted(p.discord_id for p in ap1.participantes) == [101, 102]
        assert len(ap1.qrus) == 2

        # #2 na guild A: autor 101 sem se colocar em participante_ids (inclusão automática do autor)
        ap2 = await apreensao_repo.create_apreensao(
            guild_id=guild_a,
            registrado_por_id=101,
            veiculo="Sultan RS",
            qru_ids=[qru_1.id],
            participante_ids=[],
            apoio_ids=[],
            data_hora=datetime(2026, 4, 14, 18, 0, 0, tzinfo=BRT),
        )
        assert ap2.numero_registro == 2
        assert [p.discord_id for p in ap2.participantes] == [101]

        # #3 na guild A: será anulada depois
        ap3 = await apreensao_repo.create_apreensao(
            guild_id=guild_a,
            registrado_por_id=103,
            veiculo="Elegy RH8",
            qru_ids=[qru_2.id],
            participante_ids=[102, 103],
            apoio_ids=[],
            data_hora=datetime(2026, 4, 16, 20, 0, 0, tzinfo=BRT),
        )
        assert ap3.numero_registro == 3

        # #4 na guild A: semana anterior (fora da janela atual)
        ap4_old = await apreensao_repo.create_apreensao(
            guild_id=guild_a,
            registrado_por_id=103,
            veiculo="Bati 801",
            qru_ids=[qru_1.id],
            participante_ids=[103],
            apoio_ids=[],
            data_hora=datetime(2026, 4, 10, 15, 0, 0, tzinfo=BRT),
        )
        assert ap4_old.numero_registro == 4

        # #1 na guild B: numeração independente por guild
        ap_other_guild = await apreensao_repo.create_apreensao(
            guild_id=guild_b,
            registrado_por_id=501,
            veiculo="Jester",
            qru_ids=[qrus_b[0].id],
            participante_ids=[],
            apoio_ids=[],
            data_hora=datetime(2026, 4, 14, 12, 0, 0, tzinfo=BRT),
        )
        assert ap_other_guild.numero_registro == 1

        # Anula #3 antes de consultar as estatísticas semanais
        anulada = await apreensao_repo.anular(
            guild_a,
            3,
            anulada_por_id=999,
            motivo="Registro duplicado",
        )
        assert anulada.status == "anulada"
        assert anulada.anulada_por_id == 999
        assert anulada.motivo_anulacao == "Registro duplicado"

        with pytest.raises(ValueError, match="já foi anulado"):
            await apreensao_repo.anular(guild_a, 3, anulada_por_id=999, motivo="Repetido")

        # Estatísticas semanais da guild A (apenas #1 e #2 ativas dentro da semana)
        stats = await apreensao_repo.get_weekly_stats(guild_a, start_utc, end_utc)
        assert stats.total_apreensoes == 2

        # Ranking: 101 participou de #1 e #2 (total 2); 102 participou de #1 (total 1); 103 só estava na anulada #3 e na antiga #4
        assert [(r.discord_id, r.total) for r in stats.ranking] == [
            (101, 2),
            (102, 1),
        ]
        assert stats.ranking[0].membro is not None
        assert stats.ranking[0].membro.nome_rp == "Lucas Silva"

        # Membros cadastrados zerados na semana: apenas 103
        assert [m.discord_id for m in stats.zerados] == [103]

        # Contagem por tipo de QRU: qru_1 em #1 e #2 (2), qru_2 apenas em #1 (1; #3 foi anulada)
        assert stats.qru_counts == [
            (qru_1.nome, 2),
            (qru_2.nome, 1),
        ]

        # Idempotência de was_weekly_report_sent / mark_weekly_report_sent
        assert await apreensao_repo.was_weekly_report_sent(guild_a, start_utc) is False
        assert await apreensao_repo.was_weekly_report_sent(guild_b, start_utc) is False

        rel = await apreensao_repo.mark_weekly_report_sent(
            guild_id=guild_a,
            semana_inicio=start_utc,
            semana_fim=end_utc,
            total_apreensoes=stats.total_apreensoes,
            canal_id=700,
            mensagem_id=800,
        )
        assert rel.total_apreensoes == 2
        assert await apreensao_repo.was_weekly_report_sent(guild_a, start_utc) is True
        assert await apreensao_repo.was_weekly_report_sent(guild_b, start_utc) is False

        prev_start_utc, _ = previous_week_bounds(week_ref)
        assert await apreensao_repo.was_weekly_report_sent(guild_a, prev_start_utc) is False

        # Marcar a mesma semana pela segunda vez viola a constraint única
        with pytest.raises(IntegrityError):
            await apreensao_repo.mark_weekly_report_sent(
                guild_id=guild_a,
                semana_inicio=start_utc,
                semana_fim=end_utc,
                total_apreensoes=stats.total_apreensoes,
                canal_id=700,
                mensagem_id=801,
            )


# =============================================================================
# 7. Testes de MembroRepository
# =============================================================================


class TestMembroRepository:
    @pytest.mark.asyncio
    async def test_solicitacao_workflow_approval_update_rejection_and_direct_upsert(
        self, db: DatabaseManager
    ) -> None:
        guild_id = 3001
        admin_id = 9001
        user_id = 4001
        rejected_user_id = 4002
        direct_user_id = 4003

        config_repo = ConfigRepository(db)
        membro_repo = MembroRepository(db)

        await db.ensure_guild_seeded(guild_id)
        patentes = await config_repo.list_patentes(guild_id)
        cargos = await config_repo.list_cargos_internos(guild_id)

        # Vincula roles reais às patentes e cargos para validar old_patente_role_id / old_cargo_role_id
        pat_sd = await config_repo.edit_patente(guild_id, patentes[0].id, role_id=11001)
        pat_cb = await config_repo.edit_patente(guild_id, patentes[1].id, role_id=11002)
        pat_sgt = await config_repo.edit_patente(guild_id, patentes[2].id, role_id=11003)

        cargo_recruta = await config_repo.edit_cargo_interno(guild_id, cargos[0].id, role_id=22001)
        cargo_operador = await config_repo.edit_cargo_interno(guild_id, cargos[1].id, role_id=22002)

        # 1) Cria solicitação de cadastro novo
        sol1 = await membro_repo.create_solicitacao(
            guild_id=guild_id,
            discord_id=user_id,
            tipo="novo",
            nome_rp="Lucas Silva",
            passaporte_id="336",
            patente_id=pat_sd.id,
            cargo_interno_id=cargo_recruta.id,
        )
        assert sol1.status == "pendente"

        # 2) Bloqueia segunda solicitação pendente simultânea para o mesmo usuário
        with pytest.raises(ValueError, match="solicitação pendente"):
            await membro_repo.create_solicitacao(
                guild_id=guild_id,
                discord_id=user_id,
                tipo="novo",
                nome_rp="Lucas Outro",
                passaporte_id="336",
                patente_id=pat_sd.id,
                cargo_interno_id=cargo_recruta.id,
            )

        # 3) Aprovação cria Membro + HistoricoCargo
        res1 = await membro_repo.approve_solicitacao(sol1.id, aprovado_por_id=admin_id)
        assert res1.solicitacao.status == "aprovado"
        assert res1.solicitacao.aprovado_por_id == admin_id
        assert res1.solicitacao.decidido_em is not None
        assert res1.membro.discord_id == user_id
        assert res1.membro.nome_rp == "Lucas Silva"
        assert res1.membro.patente_id == pat_sd.id
        assert res1.membro.cargo_interno_id == cargo_recruta.id
        assert res1.old_patente_role_id is None
        assert res1.old_cargo_role_id is None

        # Aprovar novamente deve falhar
        with pytest.raises(ValueError, match="já foi finalizada"):
            await membro_repo.approve_solicitacao(sol1.id, aprovado_por_id=admin_id)

        # 4) Solicitação de atualização muda patente/cargo/nome e retorna old_patente_role_id + histórico
        sol2 = await membro_repo.create_solicitacao(
            guild_id=guild_id,
            discord_id=user_id,
            tipo="atualizacao",
            nome_rp="Lucas Silva Junior",
            passaporte_id="336",
            patente_id=pat_cb.id,
            cargo_interno_id=cargo_operador.id,
        )
        res2 = await membro_repo.approve_solicitacao(sol2.id, aprovado_por_id=admin_id)

        assert res2.membro.id == res1.membro.id
        assert res2.membro.nome_rp == "Lucas Silva Junior"
        assert res2.membro.patente_id == pat_cb.id
        assert res2.membro.cargo_interno_id == cargo_operador.id
        assert res2.old_patente_role_id == 11001
        assert res2.old_cargo_role_id == 22001

        async with db.session() as session:
            historico = list(
                (
                    await session.scalars(
                        select(HistoricoCargo)
                        .where(HistoricoCargo.membro_id == res1.membro.id)
                        .order_by(HistoricoCargo.id.asc())
                    )
                ).all()
            )
        assert len(historico) == 2
        assert historico[0].patente_anterior_id is None
        assert historico[0].patente_nova_id == pat_sd.id
        assert historico[0].origem == "aprovacao"

        assert historico[1].patente_anterior_id == pat_sd.id
        assert historico[1].patente_nova_id == pat_cb.id
        assert historico[1].cargo_anterior_id == cargo_recruta.id
        assert historico[1].cargo_novo_id == cargo_operador.id
        assert historico[1].nome_anterior == "Lucas Silva"
        assert historico[1].nome_novo == "Lucas Silva Junior"
        assert historico[1].origem == "aprovacao"

        # 5) Recusa com motivo não cria membro e libera nova solicitação posterior
        sol_rec = await membro_repo.create_solicitacao(
            guild_id=guild_id,
            discord_id=rejected_user_id,
            tipo="novo",
            nome_rp="Candidato Teste",
            passaporte_id="999",
            patente_id=pat_sd.id,
            cargo_interno_id=None,
        )
        recusada = await membro_repo.reject_solicitacao(
            sol_rec.id,
            recusado_por_id=admin_id,
            motivo="Passaporte diverge do cadastro da cidade.",
        )
        assert recusada.status == "recusado"
        assert recusada.aprovado_por_id == admin_id
        assert recusada.motivo_recusa == "Passaporte diverge do cadastro da cidade."
        assert recusada.decidido_em is not None
        assert await membro_repo.get_membro(guild_id, rejected_user_id) is None

        # Após recusa, o usuário pode enviar uma nova solicitação normalmente
        sol_retry = await membro_repo.create_solicitacao(
            guild_id=guild_id,
            discord_id=rejected_user_id,
            tipo="novo",
            nome_rp="Candidato Corrigido",
            passaporte_id="998",
            patente_id=pat_sd.id,
            cargo_interno_id=None,
        )
        assert sol_retry.status == "pendente"

        # 6) upsert_membro_direto (criação direta + edição direta com histórico e roles antigos)
        m_dir, old_pat_role, old_cg_role = await membro_repo.upsert_membro_direto(
            guild_id=guild_id,
            discord_id=direct_user_id,
            nome_rp="Operador Direto",
            passaporte_id="700",
            patente_id=pat_cb.id,
            cargo_interno_id=cargo_recruta.id,
            alterado_por_id=admin_id,
            origem="edicao_adm",
        )
        assert m_dir.nome_rp == "Operador Direto"
        assert old_pat_role is None
        assert old_cg_role is None

        m_dir_upd, old_pat_role_2, old_cg_role_2 = await membro_repo.upsert_membro_direto(
            guild_id=guild_id,
            discord_id=direct_user_id,
            nome_rp="Operador Promovido",
            passaporte_id="700",
            patente_id=pat_sgt.id,
            cargo_interno_id=cargo_operador.id,
            alterado_por_id=admin_id,
            origem="sync_manual",
        )
        assert m_dir_upd.id == m_dir.id
        assert m_dir_upd.nome_rp == "Operador Promovido"
        assert m_dir_upd.patente_id == pat_sgt.id
        assert old_pat_role_2 == 11002
        assert old_cg_role_2 == 22001

        async with db.session() as session:
            hist_dir = list(
                (
                    await session.scalars(
                        select(HistoricoCargo)
                        .where(HistoricoCargo.membro_id == m_dir.id)
                        .order_by(HistoricoCargo.id.asc())
                    )
                ).all()
            )
        assert len(hist_dir) == 2
        assert hist_dir[0].origem == "edicao_adm"
        assert hist_dir[1].origem == "sync_manual"
        assert hist_dir[1].patente_anterior_id == pat_cb.id
        assert hist_dir[1].patente_nova_id == pat_sgt.id

        # 7) deactivate_membro: desativa, cancela pendências, grava auditoria e permite reingresso
        from cogs.membros.views import build_membro_removed_view

        await membro_repo.create_solicitacao(
            guild_id=guild_id,
            discord_id=direct_user_id,
            tipo="atualizacao",
            nome_rp="Operador Promovido",
            passaporte_id="700",
            patente_id=pat_sgt.id,
            cargo_interno_id=cargo_operador.id,
        )
        deact = await membro_repo.deactivate_membro(
            guild_id,
            direct_user_id,
            alterado_por_id=admin_id,
            origem="remocao_adm",
            motivo="Exoneração a pedido",
        )
        assert deact is not None
        assert deact.membro.ativo is False
        assert deact.canceled_solicitacoes == 1

        # Segunda desativação retorna None e membro sai dos ativos
        assert (
            await membro_repo.deactivate_membro(
                guild_id, direct_user_id, alterado_por_id=admin_id
            )
            is None
        )
        ativos_ids = {m.discord_id for m in await membro_repo.list_membros_ativos(guild_id)}
        assert direct_user_id not in ativos_ids

        # Cartão de log de remoção renderiza corretamente com micro-rótulos
        cfg_guild = await config_repo.get_config(guild_id)
        rem_view = build_membro_removed_view(
            member_id=direct_user_id,
            membro_db=deact.membro,
            cfg=cfg_guild,
            removido_por_id=admin_id,
            motivo="Exoneração a pedido",
            logo_url="attachment://logo_gar.png",
        )
        raw_rem = str(rem_view.to_components())
        assert "Cadastro removido" in raw_rem
        assert "Exoneração a pedido" in raw_rem

        # Pode reingressar normalmente sem erro de unicidade
        sol_rejoin = await membro_repo.create_solicitacao(
            guild_id=guild_id,
            discord_id=direct_user_id,
            tipo="novo",
            nome_rp="Operador Retorno",
            passaporte_id="701",
            patente_id=pat_sd.id,
            cargo_interno_id=cargo_recruta.id,
        )
        res_rejoin = await membro_repo.approve_solicitacao(
            sol_rejoin.id, aprovado_por_id=admin_id
        )
        assert res_rejoin.membro.ativo is True
        assert res_rejoin.membro.nome_rp == "Operador Retorno"


class TestBoasVindas:
    @pytest.mark.asyncio
    async def test_boas_vindas_repo_and_view_components_v2(self, db: DatabaseManager) -> None:
        from cogs.boas_vindas.repo import BoasVindasRepository
        from cogs.boas_vindas.views import build_welcome_view, render_welcome_message

        await db.init_db()
        repo = BoasVindasRepository(db)
        guild_id = 777001

        initial = await repo.get_config(guild_id)
        assert initial.ativo is False
        assert initial.mostrar_banner is True

        # Atualizar apenas canal_registro_id (ex.: ao publicar /painel-registro) NÃO deve ativar ativo
        only_reg = await repo.update_config(guild_id, canal_registro_id=1002)
        assert only_reg.canal_registro_id == 1002
        assert only_reg.ativo is False

        # Mensagem padrão com e sem canal_registro_id preserva gramática correta
        default_with_reg = render_welcome_message(
            None,
            member_mention="<@999>",
            member_name="Lucas",
            guild_name="G.A.R 1º BPM",
            registro_channel_id=1002,
            member_count=42,
        )
        assert "em <#1002>" in default_with_reg

        default_without_reg = render_welcome_message(
            None,
            member_mention="<@999>",
            member_name="Lucas",
            guild_name="G.A.R 1º BPM",
            registro_channel_id=None,
            member_count=42,
        )
        assert "no canal de registro" in default_without_reg
        assert "em canal de registro" not in default_without_reg

        updated = await repo.update_config(
            guild_id,
            canal_entrada_id=1001,
            canal_registro_id=1002,
            cargo_auto_id=2001,
            mensagem_custom="Bem-vindo {membro} ao {servidor}! Registre-se em {registro} (#{total}).",
            mostrar_banner=True,
        )
        assert updated.ativo is True
        assert updated.canal_entrada_id == 1001
        assert updated.canal_registro_id == 1002
        assert updated.cargo_auto_id == 2001

        rendered = render_welcome_message(
            updated.mensagem_custom,
            member_mention="<@999>",
            member_name="Lucas",
            guild_name="G.A.R 1º BPM",
            registro_channel_id=updated.canal_registro_id,
            member_count=42,
        )
        assert "<@999>" in rendered
        assert "<#1002>" in rendered
        assert "#42" in rendered

        view = build_welcome_view(
            member_id=999,
            member_mention="<@999>",
            member_name="Lucas",
            guild_id=guild_id,
            guild_name="G.A.R 1º BPM",
            member_count=42,
            welcome_cfg=updated,
            accent_hex="#FFFFFF",
            thumbnail_url="https://example.com/avatar.png",
            banner_url="attachment://banner_gar.png",
        )
        payload = view.to_components()
        assert len(payload) == 1
        raw_str = str(payload)
        assert "Bem-vindo ao G.A.R!" in raw_str
        assert "Ir para registro" in raw_str
        assert f"https://discord.com/channels/{guild_id}/1002" in raw_str
        assert "attachment://banner_gar.png" in raw_str
        assert "ID 999" not in raw_str

        disabled = await repo.set_ativo(guild_id, False)
        assert disabled.ativo is False

        # Garante que guild virgem recebendo apenas canal_registro_id também nasce inativa
        virgin_only_reg = await repo.update_config(777002, canal_registro_id=2002)
        assert virgin_only_reg.canal_registro_id == 2002
        assert virgin_only_reg.ativo is False


class TestMemberImport:
    @pytest.mark.asyncio
    async def test_member_import_parser_history_merge_and_view_buttons(
        self, db: DatabaseManager
    ) -> None:
        from types import SimpleNamespace
        from cogs.membros.importer import (
            ImportCandidate,
            ImportSkipped,
            analyze_member_for_import,
            match_patente,
            parse_registration_message,
        )
        from cogs.membros.views import ImportMembersView

        guild_id = 888001
        config_repo = ConfigRepository(db)
        cfg = await db.ensure_guild_seeded(guild_id)
        patentes = await config_repo.list_patentes(guild_id, apenas_ativos=True)
        cargos = await config_repo.list_cargos_internos(guild_id, apenas_ativos=True)

        # Vincula role_id fictício ao Piloto Oficial e Comandante para testar detecção por maior hierarquia
        cargo_prob = next(c for c in cargos if c.nome == "Piloto Probatório")
        cargo_ofc = next(c for c in cargos if c.nome == "Piloto Oficial")
        cargo_cmd = next(c for c in cargos if c.nome == "Comandante")
        cargo_prob.role_id = 5001
        cargo_ofc.role_id = 5002
        cargo_cmd.role_id = 5003

        # Case-insensitive & siglas compostas
        assert match_patente("SD.", patentes).nome == "Soldado"
        assert match_patente("sd", patentes).nome == "Soldado"
        assert match_patente("3º SGT.", patentes).nome == "3º Sargento"
        assert match_patente("SUBTEN.", patentes).nome == "Subtenente"
        assert match_patente("Soldado", patentes).nome == "Soldado"

        def make_member(uid: int, nick: str, role_ids: list[int]) -> SimpleNamespace:
            return SimpleNamespace(
                id=uid,
                bot=False,
                nick=nick,
                display_name=nick,
                name=f"user_{uid}",
                roles=[SimpleNamespace(id=rid) for rid in role_ids],
            )

        # 1) Apelido padrão em maiúscula ("SD. Marcos Oliveira | 362") sem cargo de patente
        m1 = make_member(101, "SD. Marcos Oliveira | 362", [9000, 5001])
        r1 = analyze_member_for_import(
            m1, patentes=patentes, cargos_internos=cargos, default_cargo=cargo_prob
        )
        assert isinstance(r1, ImportCandidate)
        assert r1.nome_rp == "Marcos Oliveira"
        assert r1.passaporte_id == "362"
        assert r1.patente.nome == "Soldado"
        assert r1.cargo_interno.nome == "Piloto Probatório"
        assert r1.fonte == "apelido"

        # 2) Apelido truncado em 32 chars ("SD. Lucas Ferreira Silva | 36") + histórico recupera ID 336
        hist_lucas = parse_registration_message(
            102,
            "Nome: Lucas Ferreira Silva\nPatente: Soldado\nID: 336\nAutorizado por: @Comando",
        )
        assert hist_lucas is not None
        assert hist_lucas.passaporte_id == "336"

        m2 = make_member(102, "SD. Lucas Ferreira Silva | 36", [9000, 5001, 5002])
        r2 = analyze_member_for_import(
            m2,
            patentes=patentes,
            cargos_internos=cargos,
            default_cargo=cargo_prob,
            hist_reg=hist_lucas,
        )
        assert isinstance(r2, ImportCandidate)
        assert r2.nome_rp == "Lucas Ferreira Silva"
        assert r2.passaporte_id == "336"
        assert r2.cargo_interno.nome == "Piloto Oficial"  # maior ordem vence
        assert r2.fonte == "apelido+historico"

        # 3) Apelido com ID já completo (366) prevalece sobre histórico antigo diferente de mesmo tamanho (432)
        hist_ramos = parse_registration_message(
            103, "Nome: Rafael Mendes\nPatente: Soldado\nID: 432"
        )
        m3 = make_member(103, "SD. Rafael Mendes | 366", [9000])
        r3 = analyze_member_for_import(
            m3,
            patentes=patentes,
            cargos_internos=cargos,
            default_cargo=cargo_prob,
            hist_reg=hist_ramos,
        )
        assert isinstance(r3, ImportCandidate)
        assert r3.passaporte_id == "366"
        assert r3.cargo_interno.nome == "Piloto Probatório"  # fallback quando só tem cargo base

        # 4) Apelido fora do padrão cai em revisão manual (ImportSkipped)
        m4 = make_member(104, "visitante_exemplo", [9000])
        r4 = analyze_member_for_import(
            m4, patentes=patentes, cargos_internos=cargos, default_cargo=cargo_prob
        )
        assert isinstance(r4, ImportSkipped)

        # 5) ImportMembersView renderiza com 100% botões ButtonStyle.secondary e paginação (> 25)
        many_candidates = [
            ImportCandidate(
                discord_id=2000 + i,
                display_name=f"SD. Piloto {i} | {100 + i}",
                nome_rp=f"Piloto {i}",
                passaporte_id=str(100 + i),
                patente=r1.patente,
                cargo_interno=cargo_prob,
                fonte="apelido",
            )
            for i in range(28)
        ]
        view = ImportMembersView(
            bot=SimpleNamespace(),
            guild=SimpleNamespace(id=guild_id),
            cfg=cfg,
            executor_id=999,
            scope_label="@G.A.R",
            candidates=many_candidates,
            skipped=[r4],
            already_active_count=2,
            padronizar_discord=False,
        )
        assert view.total_pages == 2
        payload = view.to_components()
        assert len(payload) == 1

        # Verifica todos os botões são ButtonStyle.secondary (2) e sem emojis
        def collect_buttons(node: object) -> list[dict]:
            found: list[dict] = []
            if isinstance(node, list):
                for item in node:
                    found.extend(collect_buttons(item))
            elif isinstance(node, dict):
                if node.get("type") == 2:
                    found.append(node)
                for key in ("components", "accessory"):
                    if key in node:
                        found.extend(collect_buttons(node[key]))
            return found

        btns = collect_buttons(payload)
        assert any("Importar todos (28)" in b["label"] for b in btns)
        assert any("Próxima" in b["label"] for b in btns)
        for b in btns:
            assert b["style"] == discord.ButtonStyle.secondary.value
            assert b.get("emoji") is None

        # 6) Execução real da importação em lote contra MembroRepository.upsert_membro_direto
        membro_repo = MembroRepository(db)
        fake_bot = SimpleNamespace(membro_repo=membro_repo, config_repo=config_repo)
        exec_view = ImportMembersView(
            bot=fake_bot,
            guild=SimpleNamespace(id=guild_id),
            cfg=cfg,
            executor_id=999,
            scope_label="@G.A.R",
            candidates=[r1, r2],
            skipped=[r4],
            already_active_count=0,
            padronizar_discord=False,
        )
        edited_payloads: list[object] = []

        class _FakeResp:
            async def defer(self) -> None:
                return None

        class _FakeInteraction:
            user = SimpleNamespace(id=999, display_name="Comando")
            response = _FakeResp()

            async def edit_original_response(self, *, view: object) -> None:
                edited_payloads.append(view)

        await exec_view._execute_import(_FakeInteraction(), [r1, r2])
        ativos = await membro_repo.list_membros_ativos(guild_id)
        assert {m.discord_id for m in ativos} == {101, 102}
        assert len(edited_payloads) == 1
        assert "Falhas na importação" not in str(edited_payloads[0].to_components())
