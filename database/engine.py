from __future__ import annotations

import json
import ssl
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import AsyncIterator

from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from database.models import (
    Base,
    CargoInterno,
    GrupamentoApoio,
    GuildConfig,
    Patente,
    QruTipo,
    VeiculoCatalogo,
)

DATA_DIR = Path(__file__).resolve().parent / "data"


@lru_cache(maxsize=1)
def load_default_qrus() -> tuple[str, ...]:
    """Carrega catálogo oficial de crimes/QRUs da cidade (sem trava de 25, Outro por último)."""
    path = DATA_DIR / "crimes_cidade.json"
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
        cleaned = [" ".join(str(x).split()).strip()[:100] for x in raw if str(x).strip()]
        if cleaned:
            return tuple(cleaned)
    return tuple(DEFAULT_QRUS)


@lru_cache(maxsize=1)
def load_default_veiculos() -> tuple[dict[str, str | None], ...]:
    """Carrega catálogo inicial deduplicado: veículos da cidade (catálogo da cidade) + civis nativos do GTA V."""
    combined: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for filename in ("veiculos_cidade.json", "veiculos_gta_nativos.json"):
        path = DATA_DIR / filename
        if not path.is_file():
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        for entry in raw:
            nome = " ".join(str(entry.get("nome", "")).split()).strip()
            if not nome:
                continue
            key = nome.lower()
            if key in seen:
                continue
            seen.add(key)
            combined.append(
                {
                    "nome": nome[:120],
                    "spawn": (str(entry["spawn"]).strip().lower()[:60] if entry.get("spawn") else None),
                    "categoria": str(entry.get("categoria") or "Cidade").strip()[:60],
                    "origem": str(entry.get("origem") or "cidade").strip()[:20],
                }
            )
    return tuple(combined)

DEFAULT_QRUS = [
    "Assalto à Mão Armada",
    "Corrida Ilegal",
    "Fuga da Prisão",
    "Fuga de Abordagem",
    "Resgate",
    "Roubo a ATM",
    "Roubo a Barbearia",
    "Roubo a Caixa Registradora",
    "Roubo a Loja de Departamento",
    "Roubo à Joalheria",
    "Roubo ao Açougue",
    "Roubo ao Banco Central",
    "Roubo ao Banco Fleeca",
    "Roubo ao Banco Paleto",
    "Roubo ao Galinheiro",
    "Roubo ao Life Invader",
    "Roubo de Veículo",
    "Roubo de Viatura",
    "Sequestro",
    "Tráfico de Drogas",
    "Outro",
]

DEFAULT_PAINEL_QRUS_LOWER = frozenset(nome.lower() for nome in DEFAULT_QRUS)

DEFAULT_APOIOS = [
    "COTE",
    "GIC",
    "GRAER",
    "GTM",
    "RPM",
]

DEFAULT_PATENTES = [
    ("Recruta", "Rec.", 5),
    ("Soldado", "Sd.", 10),
    ("Cabo", "Cb.", 20),
    ("3º Sargento", "3ºSgt.", 30),
    ("2º Sargento", "2ºSgt.", 40),
    ("1º Sargento", "1ºSgt.", 50),
    ("Subtenente", "SubTen.", 60),
    ("Tenente", "Ten.", 70),
    ("Capitão", "Cap.", 80),
]

DEFAULT_CARGOS_INTERNOS = [
    ("Piloto Probatório", 10),
    ("Piloto", 20),
    ("Piloto Oficial", 30),
    ("Piloto Sênior", 40),
    ("Piloto Veterano", 50),
    ("Coordenador", 60),
    ("Sub Comandante", 70),
    ("Comandante", 80),
]


def _prepare_async_engine_args(database_url: str) -> tuple[object, dict]:
    """
    Normaliza parâmetros de URL PostgreSQL incompatíveis com asyncpg (como ?sslmode=require
    e ?channel_binding=require, comuns em Supabase, Neon, Railway e Discloud Postgres)
    convertendo-os para connect_args['ssl'].
    """
    is_sqlite = database_url.startswith("sqlite")
    if is_sqlite:
        return database_url, {"echo": False, "future": True}

    engine_kwargs: dict = {
        "echo": False,
        "future": True,
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "pool_size": 5,
        "max_overflow": 5,
    }
    url_obj = make_url(database_url)
    query = dict(url_obj.query)
    connect_args: dict = {}

    # Remove parâmetros libpq não aceitos diretamente pelo driver asyncpg
    query.pop("channel_binding", None)
    sslmode = query.pop("sslmode", None)
    if isinstance(sslmode, (list, tuple)):
        sslmode = sslmode[0] if sslmode else None

    if sslmode is not None:
        mode = str(sslmode).strip().lower()
        if mode == "disable":
            connect_args["ssl"] = False
        elif mode in {"verify-ca", "verify-full"}:
            connect_args["ssl"] = ssl.create_default_context()
        else:
            # require / prefer / allow: SSL ativo sem falhar em certificados self-signed de hosts cloud
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            connect_args["ssl"] = ctx

    cleaned_url = url_obj.set(query=query)
    if connect_args:
        engine_kwargs["connect_args"] = connect_args
    return cleaned_url, engine_kwargs


class DatabaseManager:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        is_sqlite = database_url.startswith("sqlite")
        engine_url, engine_kwargs = _prepare_async_engine_args(database_url)

        self.engine: AsyncEngine = create_async_engine(engine_url, **engine_kwargs)

        if is_sqlite:
            @event.listens_for(self.engine.sync_engine, "connect")
            def _enable_sqlite_fks(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    async def init_db(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # Migrações idempotentes em bancos existentes
            if self.database_url.startswith("sqlite"):
                res = await conn.execute(text("PRAGMA table_info(apreensoes)"))
                cols = {row[1] for row in res.fetchall()}
                if "qru_outro" not in cols:
                    await conn.execute(
                        text("ALTER TABLE apreensoes ADD COLUMN qru_outro VARCHAR(120)")
                    )
                res_qru = await conn.execute(text("PRAGMA table_info(qru_tipos)"))
                cols_qru = {row[1] for row in res_qru.fetchall()}
                if "no_painel" not in cols_qru:
                    await conn.execute(
                        text("ALTER TABLE qru_tipos ADD COLUMN no_painel BOOLEAN NOT NULL DEFAULT 0")
                    )
            else:
                await conn.execute(
                    text("ALTER TABLE apreensoes ADD COLUMN IF NOT EXISTS qru_outro VARCHAR(120)")
                )
                await conn.execute(
                    text("ALTER TABLE qru_tipos ADD COLUMN IF NOT EXISTS no_painel BOOLEAN NOT NULL DEFAULT FALSE")
                )

    async def close(self) -> None:
        await self.engine.dispose()

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def ensure_guild_seeded(self, guild_id: int) -> GuildConfig:
        """Garante configuração inicial e opções padrão de exemplo para o servidor."""
        async with self.session() as session:
            existing = await session.get(GuildConfig, guild_id)
            if existing is not None:
                return existing

            cfg = GuildConfig(guild_id=guild_id, cor_hex="#FFFFFF")
            session.add(cfg)

            has_qru = await session.scalar(
                select(QruTipo.id).where(QruTipo.guild_id == guild_id).limit(1)
            )
            if has_qru is None:
                for nome in load_default_qrus():
                    session.add(
                        QruTipo(
                            guild_id=guild_id,
                            nome=nome,
                            ativo=True,
                            no_painel=nome.strip().lower() in DEFAULT_PAINEL_QRUS_LOWER,
                        )
                    )

            has_apoio = await session.scalar(
                select(GrupamentoApoio.id).where(GrupamentoApoio.guild_id == guild_id).limit(1)
            )
            if has_apoio is None:
                for nome in DEFAULT_APOIOS:
                    session.add(GrupamentoApoio(guild_id=guild_id, nome=nome, ativo=True))

            has_patente = await session.scalar(
                select(Patente.id).where(Patente.guild_id == guild_id).limit(1)
            )
            if has_patente is None:
                for nome, sigla, ordem in DEFAULT_PATENTES:
                    session.add(
                        Patente(
                            guild_id=guild_id,
                            nome=nome,
                            sigla=sigla,
                            ordem=ordem,
                            ativo=True,
                        )
                    )

            has_cargo = await session.scalar(
                select(CargoInterno.id).where(CargoInterno.guild_id == guild_id).limit(1)
            )
            if has_cargo is None:
                for nome, ordem in DEFAULT_CARGOS_INTERNOS:
                    session.add(
                        CargoInterno(
                            guild_id=guild_id,
                            nome=nome,
                            ordem=ordem,
                            ativo=True,
                        )
                    )

            has_veiculo = await session.scalar(
                select(VeiculoCatalogo.id).where(VeiculoCatalogo.guild_id == guild_id).limit(1)
            )
            if has_veiculo is None:
                for item in load_default_veiculos():
                    session.add(
                        VeiculoCatalogo(
                            guild_id=guild_id,
                            nome=str(item["nome"]),
                            spawn=item["spawn"],
                            categoria=str(item["categoria"]),
                            origem=str(item["origem"]),
                            ativo=True,
                        )
                    )

            await session.flush()
            return cfg
