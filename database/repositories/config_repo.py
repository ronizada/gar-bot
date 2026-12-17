from __future__ import annotations

import unicodedata
from typing import Optional, Sequence

from sqlalchemy import func, select


def _norm_qru(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return " ".join(stripped.lower().split())

from database.engine import DatabaseManager
from database.models import (
    CargoInterno,
    GrupamentoApoio,
    GuildConfig,
    Patente,
    QruTipo,
)

MAX_SELECT_OPTIONS = 25


class ConfigRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get_config(self, guild_id: int) -> GuildConfig:
        return await self.db.ensure_guild_seeded(guild_id)

    async def list_all_configs(self) -> list[GuildConfig]:
        async with self.db.session() as session:
            result = await session.scalars(select(GuildConfig))
            return list(result.all())

    async def update_channels_and_roles(
        self,
        guild_id: int,
        *,
        canal_apreensoes_id: Optional[int] = None,
        canal_aprovacoes_id: Optional[int] = None,
        canal_relatorios_id: Optional[int] = None,
        canal_logs_id: Optional[int] = None,
        cargo_adm_id: Optional[int] = None,
        cargo_membro_gar_id: Optional[int] = None,
    ) -> GuildConfig:
        await self.db.ensure_guild_seeded(guild_id)
        async with self.db.session() as session:
            cfg = await session.get(GuildConfig, guild_id)
            assert cfg is not None
            if canal_apreensoes_id is not None:
                cfg.canal_apreensoes_id = canal_apreensoes_id
            if canal_aprovacoes_id is not None:
                cfg.canal_aprovacoes_id = canal_aprovacoes_id
            if canal_relatorios_id is not None:
                cfg.canal_relatorios_id = canal_relatorios_id
            if canal_logs_id is not None:
                cfg.canal_logs_id = canal_logs_id
            if cargo_adm_id is not None:
                cfg.cargo_adm_id = cargo_adm_id
            if cargo_membro_gar_id is not None:
                cfg.cargo_membro_gar_id = cargo_membro_gar_id
            await session.flush()
            return cfg

    async def update_visual(
        self,
        guild_id: int,
        *,
        cor_hex: Optional[str] = None,
        logo_url: Optional[str] = None,
        banner_url: Optional[str] = None,
        limpar_logo: bool = False,
        limpar_banner: bool = False,
    ) -> GuildConfig:
        await self.db.ensure_guild_seeded(guild_id)
        async with self.db.session() as session:
            cfg = await session.get(GuildConfig, guild_id)
            assert cfg is not None
            if cor_hex is not None:
                cfg.cor_hex = cor_hex.upper()
            if limpar_logo:
                cfg.logo_url = None
            elif logo_url is not None:
                cfg.logo_url = logo_url
            if limpar_banner:
                cfg.banner_url = None
            elif banner_url is not None:
                cfg.banner_url = banner_url
            await session.flush()
            return cfg

    # ---------- QRUs ----------

    async def list_qrus(
        self,
        guild_id: int,
        *,
        apenas_ativos: bool = True,
        apenas_painel: bool = False,
    ) -> list[QruTipo]:
        await self.db.ensure_guild_seeded(guild_id)
        async with self.db.session() as session:
            stmt = select(QruTipo).where(QruTipo.guild_id == guild_id)
            if apenas_ativos:
                stmt = stmt.where(QruTipo.ativo.is_(True))
            if apenas_painel:
                stmt = stmt.where(QruTipo.no_painel.is_(True))
            items = list((await session.scalars(stmt)).all())
            items.sort(key=lambda q: (q.nome.strip().lower() == "outro", _norm_qru(q.nome)))
            return items

    async def search_qrus(
        self,
        guild_id: int,
        query: str = "",
        *,
        limit: int = 25,
        apenas_ativos: bool = True,
    ) -> list[QruTipo]:
        """Busca tolerante a acentos nas QRUs/crimes para autocomplete e pesquisa no modal."""
        items = await self.list_qrus(guild_id, apenas_ativos=apenas_ativos)
        q = _norm_qru(query)
        if not q:
            return items[:limit]

        tokens = q.split()
        scored: list[tuple[int, int, str, QruTipo]] = []
        for item in items:
            nome_n = _norm_qru(item.nome)
            if not all(tok in nome_n for tok in tokens):
                continue
            if nome_n == q:
                rank = 0
            elif nome_n.startswith(q):
                rank = 1
            elif any(w.startswith(q) for w in nome_n.split()):
                rank = 2
            else:
                rank = 3
            is_outro = 1 if nome_n == "outro" else 0
            scored.append((rank, is_outro, nome_n, item))

        scored.sort(key=lambda t: (t[0], t[1], t[2]))
        return [entry[3] for entry in scored[:limit]]

    async def add_qru(self, guild_id: int, nome: str) -> tuple[QruTipo, str]:
        await self.db.ensure_guild_seeded(guild_id)
        clean = " ".join(nome.strip().split())
        if not clean:
            raise ValueError("Informe um nome válido para o crime/QRU.")
        if len(clean) > 100:
            raise ValueError("O nome do crime/QRU deve ter no máximo 100 caracteres.")
        async with self.db.session() as session:
            existing = await session.scalar(
                select(QruTipo).where(
                    QruTipo.guild_id == guild_id,
                    func.lower(QruTipo.nome) == clean.lower(),
                )
            )
            painel_count = await session.scalar(
                select(func.count(QruTipo.id)).where(
                    QruTipo.guild_id == guild_id,
                    QruTipo.ativo.is_(True),
                    QruTipo.no_painel.is_(True),
                )
            ) or 0
            can_add_panel = painel_count < MAX_SELECT_OPTIONS

            if existing:
                if existing.ativo:
                    raise ValueError(f"A QRU `{existing.nome}` já está cadastrada e ativa.")
                existing.ativo = True
                existing.nome = clean
                if can_add_panel:
                    existing.no_painel = True
                await session.flush()
                return existing, "reativada"

            item = QruTipo(
                guild_id=guild_id,
                nome=clean,
                ativo=True,
                no_painel=can_add_panel,
            )
            session.add(item)
            await session.flush()
            return item, "criada"

    async def add_qrus_batch(self, guild_id: int, nomes: Sequence[str]) -> dict:
        """Cadastra ou reativa 1 ou mais crimes/QRUs de uma vez (sem limite rígido de 25)."""
        await self.db.ensure_guild_seeded(guild_id)
        cleaned_unique: list[str] = []
        seen_lower: set[str] = set()
        ignorados: list[str] = []

        for raw in nomes:
            clean = " ".join((raw or "").strip().split())
            if not clean:
                continue
            if len(clean) > 100:
                ignorados.append(clean[:100])
                continue
            low = clean.lower()
            if low in seen_lower:
                continue
            seen_lower.add(low)
            cleaned_unique.append(clean)

        if not cleaned_unique:
            raise ValueError("Informe pelo menos um crime/QRU válido.")

        async with self.db.session() as session:
            all_existing = list(
                (await session.scalars(select(QruTipo).where(QruTipo.guild_id == guild_id))).all()
            )
            existing_by_lower = {item.nome.strip().lower(): item for item in all_existing}
            active_count = sum(1 for item in all_existing if item.ativo)

            to_create: list[str] = []
            to_reactivate: list[tuple[QruTipo, str]] = []
            ja_ativos: list[str] = []

            for clean in cleaned_unique:
                existing = existing_by_lower.get(clean.lower())
                if existing is not None:
                    if existing.ativo:
                        ja_ativos.append(existing.nome)
                    else:
                        to_reactivate.append((existing, clean))
                else:
                    to_create.append(clean)

            painel_count = sum(1 for item in all_existing if item.ativo and item.no_painel)
            reativados: list[str] = []
            for item, clean in to_reactivate:
                item.ativo = True
                item.nome = clean
                if not item.no_painel and painel_count < MAX_SELECT_OPTIONS:
                    item.no_painel = True
                    painel_count += 1
                reativados.append(clean)

            adicionados: list[str] = []
            for clean in to_create:
                put_panel = painel_count < MAX_SELECT_OPTIONS
                if put_panel:
                    painel_count += 1
                session.add(
                    QruTipo(guild_id=guild_id, nome=clean, ativo=True, no_painel=put_panel)
                )
                adicionados.append(clean)

            await session.flush()
            return {
                "adicionados": adicionados,
                "reativados": reativados,
                "ja_ativos": ja_ativos,
                "ignorados": ignorados,
                "total_ativos": active_count + len(to_create) + len(to_reactivate),
                "limite": None,
            }

    async def edit_qru(
        self,
        guild_id: int,
        qru_id: int,
        novo_nome: Optional[str] = None,
        *,
        no_painel: Optional[bool] = None,
    ) -> QruTipo:
        clean: Optional[str] = None
        if novo_nome is not None:
            clean = " ".join(novo_nome.strip().split())
            if not clean:
                raise ValueError("Informe um nome válido para o crime/QRU.")
            if len(clean) > 100:
                raise ValueError("O nome do crime/QRU deve ter no máximo 100 caracteres.")
        if clean is None and no_painel is None:
            raise ValueError("Informe um novo nome ou se o crime deve aparecer no painel.")
        async with self.db.session() as session:
            item = await session.scalar(
                select(QruTipo).where(QruTipo.guild_id == guild_id, QruTipo.id == qru_id)
            )
            if not item:
                raise ValueError("QRU não encontrada.")
            if clean is not None:
                dup = await session.scalar(
                    select(QruTipo).where(
                        QruTipo.guild_id == guild_id,
                        func.lower(QruTipo.nome) == clean.lower(),
                        QruTipo.id != qru_id,
                    )
                )
                if dup:
                    raise ValueError(f"Já existe outra QRU chamada `{dup.nome}`.")
                item.nome = clean
            if no_painel is not None:
                if no_painel and not item.no_painel:
                    painel_count = await session.scalar(
                        select(func.count(QruTipo.id)).where(
                            QruTipo.guild_id == guild_id,
                            QruTipo.ativo.is_(True),
                            QruTipo.no_painel.is_(True),
                        )
                    ) or 0
                    if painel_count >= MAX_SELECT_OPTIONS:
                        raise ValueError(
                            f"O dropdown do painel já atingiu o limite de {MAX_SELECT_OPTIONS} opções. "
                            "Retire outra QRU do painel antes de fixar esta."
                        )
                item.no_painel = no_painel
            await session.flush()
            return item

    async def deactivate_qru(self, guild_id: int, qru_id: int) -> QruTipo:
        async with self.db.session() as session:
            item = await session.scalar(
                select(QruTipo).where(QruTipo.guild_id == guild_id, QruTipo.id == qru_id)
            )
            if not item:
                raise ValueError("QRU não encontrada.")
            item.ativo = False
            await session.flush()
            return item

    async def set_qru_ativo(self, guild_id: int, qru_id: int, ativo: bool) -> QruTipo:
        async with self.db.session() as session:
            item = await session.scalar(
                select(QruTipo).where(QruTipo.guild_id == guild_id, QruTipo.id == qru_id)
            )
            if not item:
                raise ValueError("QRU não encontrada.")
            item.ativo = ativo
            await session.flush()
            return item

    # ---------- Grupamentos de Apoio ----------

    async def list_apoios(
        self, guild_id: int, *, apenas_ativos: bool = True
    ) -> list[GrupamentoApoio]:
        await self.db.ensure_guild_seeded(guild_id)
        async with self.db.session() as session:
            stmt = select(GrupamentoApoio).where(GrupamentoApoio.guild_id == guild_id)
            if apenas_ativos:
                stmt = stmt.where(GrupamentoApoio.ativo.is_(True))
            stmt = stmt.order_by(GrupamentoApoio.nome.asc())
            return list((await session.scalars(stmt)).all())

    async def add_apoio(self, guild_id: int, nome: str) -> tuple[GrupamentoApoio, str]:
        await self.db.ensure_guild_seeded(guild_id)
        clean = " ".join(nome.strip().split())
        async with self.db.session() as session:
            existing = await session.scalar(
                select(GrupamentoApoio).where(
                    GrupamentoApoio.guild_id == guild_id,
                    func.lower(GrupamentoApoio.nome) == clean.lower(),
                )
            )
            active_count = await session.scalar(
                select(func.count(GrupamentoApoio.id)).where(
                    GrupamentoApoio.guild_id == guild_id, GrupamentoApoio.ativo.is_(True)
                )
            ) or 0

            if existing:
                if existing.ativo:
                    raise ValueError(f"O grupamento `{existing.nome}` já está ativo.")
                if active_count >= MAX_SELECT_OPTIONS:
                    raise ValueError(
                        f"Limite de {MAX_SELECT_OPTIONS} opções ativas atingido no menu de Apoio."
                    )
                existing.ativo = True
                existing.nome = clean
                await session.flush()
                return existing, "reativado"

            if active_count >= MAX_SELECT_OPTIONS:
                raise ValueError(
                    f"Limite de {MAX_SELECT_OPTIONS} opções ativas atingido no menu de Apoio."
                )

            item = GrupamentoApoio(guild_id=guild_id, nome=clean, ativo=True)
            session.add(item)
            await session.flush()
            return item, "criado"

    async def edit_apoio(self, guild_id: int, apoio_id: int, novo_nome: str) -> GrupamentoApoio:
        clean = " ".join(novo_nome.strip().split())
        async with self.db.session() as session:
            item = await session.scalar(
                select(GrupamentoApoio).where(
                    GrupamentoApoio.guild_id == guild_id, GrupamentoApoio.id == apoio_id
                )
            )
            if not item:
                raise ValueError("Grupamento de apoio não encontrado.")
            dup = await session.scalar(
                select(GrupamentoApoio).where(
                    GrupamentoApoio.guild_id == guild_id,
                    func.lower(GrupamentoApoio.nome) == clean.lower(),
                    GrupamentoApoio.id != apoio_id,
                )
            )
            if dup:
                raise ValueError(f"Já existe outro grupamento chamado `{dup.nome}`.")
            item.nome = clean
            await session.flush()
            return item

    async def deactivate_apoio(self, guild_id: int, apoio_id: int) -> GrupamentoApoio:
        async with self.db.session() as session:
            item = await session.scalar(
                select(GrupamentoApoio).where(
                    GrupamentoApoio.guild_id == guild_id, GrupamentoApoio.id == apoio_id
                )
            )
            if not item:
                raise ValueError("Grupamento de apoio não encontrado.")
            item.ativo = False
            await session.flush()
            return item

    # ---------- Patentes ----------

    async def list_patentes(self, guild_id: int, *, apenas_ativos: bool = True) -> list[Patente]:
        await self.db.ensure_guild_seeded(guild_id)
        async with self.db.session() as session:
            stmt = select(Patente).where(Patente.guild_id == guild_id)
            if apenas_ativos:
                stmt = stmt.where(Patente.ativo.is_(True))
            stmt = stmt.order_by(Patente.ordem.asc(), Patente.nome.asc())
            return list((await session.scalars(stmt)).all())

    async def get_patente(self, guild_id: int, patente_id: int) -> Optional[Patente]:
        async with self.db.session() as session:
            return await session.scalar(
                select(Patente).where(Patente.guild_id == guild_id, Patente.id == patente_id)
            )

    async def find_patente_by_sigla(self, guild_id: int, sigla: str) -> Optional[Patente]:
        clean = sigla.strip().rstrip(".").lower()
        patentes = await self.list_patentes(guild_id, apenas_ativos=True)
        for p in patentes:
            if p.sigla.strip().rstrip(".").lower() == clean:
                return p
        return None

    async def add_patente(
        self,
        guild_id: int,
        nome: str,
        sigla: str,
        *,
        role_id: Optional[int] = None,
        ordem: int = 0,
    ) -> tuple[Patente, str]:
        await self.db.ensure_guild_seeded(guild_id)
        clean_nome = " ".join(nome.strip().split())
        clean_sigla = sigla.strip()
        async with self.db.session() as session:
            existing = await session.scalar(
                select(Patente).where(
                    Patente.guild_id == guild_id,
                    func.lower(Patente.nome) == clean_nome.lower(),
                )
            )
            active_count = await session.scalar(
                select(func.count(Patente.id)).where(
                    Patente.guild_id == guild_id, Patente.ativo.is_(True)
                )
            ) or 0

            if existing:
                if existing.ativo:
                    raise ValueError(f"A patente `{existing.nome}` já está cadastrada e ativa.")
                if active_count >= MAX_SELECT_OPTIONS:
                    raise ValueError(
                        f"Limite de {MAX_SELECT_OPTIONS} patentes ativas atingido no select."
                    )
                existing.ativo = True
                existing.nome = clean_nome
                existing.sigla = clean_sigla
                existing.role_id = role_id
                existing.ordem = ordem
                await session.flush()
                return existing, "reativada"

            if active_count >= MAX_SELECT_OPTIONS:
                raise ValueError(
                    f"Limite de {MAX_SELECT_OPTIONS} patentes ativas atingido no select."
                )

            item = Patente(
                guild_id=guild_id,
                nome=clean_nome,
                sigla=clean_sigla,
                role_id=role_id,
                ordem=ordem,
                ativo=True,
            )
            session.add(item)
            await session.flush()
            return item, "criada"

    async def edit_patente(
        self,
        guild_id: int,
        patente_id: int,
        *,
        nome: Optional[str] = None,
        sigla: Optional[str] = None,
        role_id: Optional[int] = None,
        limpar_role: bool = False,
        ordem: Optional[int] = None,
    ) -> Patente:
        async with self.db.session() as session:
            item = await session.scalar(
                select(Patente).where(Patente.guild_id == guild_id, Patente.id == patente_id)
            )
            if not item:
                raise ValueError("Patente não encontrada.")
            if nome is not None:
                clean = " ".join(nome.strip().split())
                dup = await session.scalar(
                    select(Patente).where(
                        Patente.guild_id == guild_id,
                        func.lower(Patente.nome) == clean.lower(),
                        Patente.id != patente_id,
                    )
                )
                if dup:
                    raise ValueError(f"Já existe outra patente chamada `{dup.nome}`.")
                item.nome = clean
            if sigla is not None:
                item.sigla = sigla.strip()
            if limpar_role:
                item.role_id = None
            elif role_id is not None:
                item.role_id = role_id
            if ordem is not None:
                item.ordem = ordem
            await session.flush()
            return item

    async def deactivate_patente(self, guild_id: int, patente_id: int) -> Patente:
        async with self.db.session() as session:
            item = await session.scalar(
                select(Patente).where(Patente.guild_id == guild_id, Patente.id == patente_id)
            )
            if not item:
                raise ValueError("Patente não encontrada.")
            item.ativo = False
            await session.flush()
            return item

    # ---------- Cargos Internos ----------

    async def list_cargos_internos(
        self, guild_id: int, *, apenas_ativos: bool = True
    ) -> list[CargoInterno]:
        await self.db.ensure_guild_seeded(guild_id)
        async with self.db.session() as session:
            stmt = select(CargoInterno).where(CargoInterno.guild_id == guild_id)
            if apenas_ativos:
                stmt = stmt.where(CargoInterno.ativo.is_(True))
            stmt = stmt.order_by(CargoInterno.ordem.asc(), CargoInterno.nome.asc())
            return list((await session.scalars(stmt)).all())

    async def get_cargo_interno(self, guild_id: int, cargo_id: int) -> Optional[CargoInterno]:
        async with self.db.session() as session:
            return await session.scalar(
                select(CargoInterno).where(
                    CargoInterno.guild_id == guild_id, CargoInterno.id == cargo_id
                )
            )

    async def add_cargo_interno(
        self,
        guild_id: int,
        nome: str,
        *,
        role_id: Optional[int] = None,
        ordem: int = 0,
    ) -> tuple[CargoInterno, str]:
        await self.db.ensure_guild_seeded(guild_id)
        clean_nome = " ".join(nome.strip().split())
        async with self.db.session() as session:
            existing = await session.scalar(
                select(CargoInterno).where(
                    CargoInterno.guild_id == guild_id,
                    func.lower(CargoInterno.nome) == clean_nome.lower(),
                )
            )
            active_count = await session.scalar(
                select(func.count(CargoInterno.id)).where(
                    CargoInterno.guild_id == guild_id, CargoInterno.ativo.is_(True)
                )
            ) or 0

            if existing:
                if existing.ativo:
                    raise ValueError(f"O cargo interno `{existing.nome}` já está ativo.")
                if active_count >= MAX_SELECT_OPTIONS:
                    raise ValueError(
                        f"Limite de {MAX_SELECT_OPTIONS} cargos internos ativos atingido."
                    )
                existing.ativo = True
                existing.nome = clean_nome
                existing.role_id = role_id
                existing.ordem = ordem
                await session.flush()
                return existing, "reativado"

            if active_count >= MAX_SELECT_OPTIONS:
                raise ValueError(
                    f"Limite de {MAX_SELECT_OPTIONS} cargos internos ativos atingido."
                )

            item = CargoInterno(
                guild_id=guild_id,
                nome=clean_nome,
                role_id=role_id,
                ordem=ordem,
                ativo=True,
            )
            session.add(item)
            await session.flush()
            return item, "criado"

    async def edit_cargo_interno(
        self,
        guild_id: int,
        cargo_id: int,
        *,
        nome: Optional[str] = None,
        role_id: Optional[int] = None,
        limpar_role: bool = False,
        ordem: Optional[int] = None,
    ) -> CargoInterno:
        async with self.db.session() as session:
            item = await session.scalar(
                select(CargoInterno).where(
                    CargoInterno.guild_id == guild_id, CargoInterno.id == cargo_id
                )
            )
            if not item:
                raise ValueError("Cargo interno não encontrado.")
            if nome is not None:
                clean = " ".join(nome.strip().split())
                dup = await session.scalar(
                    select(CargoInterno).where(
                        CargoInterno.guild_id == guild_id,
                        func.lower(CargoInterno.nome) == clean.lower(),
                        CargoInterno.id != cargo_id,
                    )
                )
                if dup:
                    raise ValueError(f"Já existe outro cargo interno chamado `{dup.nome}`.")
                item.nome = clean
            if limpar_role:
                item.role_id = None
            elif role_id is not None:
                item.role_id = role_id
            if ordem is not None:
                item.ordem = ordem
            await session.flush()
            return item

    async def deactivate_cargo_interno(self, guild_id: int, cargo_id: int) -> CargoInterno:
        async with self.db.session() as session:
            item = await session.scalar(
                select(CargoInterno).where(
                    CargoInterno.guild_id == guild_id, CargoInterno.id == cargo_id
                )
            )
            if not item:
                raise ValueError("Cargo interno não encontrado.")
            item.ativo = False
            await session.flush()
            return item
