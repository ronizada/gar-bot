from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import desc, func, select

from core.time_utils import ensure_utc, now_utc
from database.engine import DatabaseManager
from database.models import (
    Apreensao,
    ApreensaoApoio,
    ApreensaoParticipante,
    ApreensaoQru,
    Membro,
    QruTipo,
    RelatorioSemanal,
)


@dataclass(frozen=True)
class RankingEntry:
    discord_id: int
    total: int
    membro: Optional[Membro]


@dataclass(frozen=True)
class WeeklyStats:
    inicio_utc: datetime
    fim_utc: datetime
    total_apreensoes: int
    ranking: list[RankingEntry]
    zerados: list[Membro]
    qru_counts: list[tuple[str, int]]


class ApreensaoRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def create_apreensao(
        self,
        *,
        guild_id: int,
        registrado_por_id: int,
        veiculo: str,
        qru_ids: list[int],
        participante_ids: list[int],
        apoio_ids: list[int],
        qru_outro: Optional[str] = None,
        anexo_filename: Optional[str] = None,
        anexo_url: Optional[str] = None,
        data_hora: Optional[datetime] = None,
    ) -> Apreensao:
        # Garante que quem registrou esteja incluído e sem duplicatas
        unique_participantes = list(dict.fromkeys([registrado_por_id, *participante_ids]))
        unique_qrus = list(dict.fromkeys(qru_ids))
        unique_apoios = list(dict.fromkeys(apoio_ids))
        clean_outro = " ".join(qru_outro.strip().split())[:120] if qru_outro and qru_outro.strip() else None

        async with self.db.session() as session:
            last_num = (
                await session.scalar(
                    select(func.max(Apreensao.numero_registro)).where(
                        Apreensao.guild_id == guild_id
                    )
                )
                or 0
            )
            apreensao = Apreensao(
                guild_id=guild_id,
                numero_registro=last_num + 1,
                registrado_por_id=registrado_por_id,
                veiculo=" ".join(veiculo.strip().split()),
                qru_outro=clean_outro,
                data_hora=ensure_utc(data_hora) if data_hora else now_utc(),
                anexo_filename=anexo_filename,
                anexo_url=anexo_url,
                status="ativa",
            )
            session.add(apreensao)
            await session.flush()

            for qid in unique_qrus:
                session.add(ApreensaoQru(apreensao_id=apreensao.id, qru_tipo_id=qid))
            for uid in unique_participantes:
                session.add(ApreensaoParticipante(apreensao_id=apreensao.id, discord_id=uid))
            for aid in unique_apoios:
                session.add(ApreensaoApoio(apreensao_id=apreensao.id, grupamento_id=aid))

            await session.flush()
            await session.refresh(apreensao, ["qrus", "participantes", "apoios"])
            return apreensao

    async def attach_message_info(
        self,
        apreensao_id: int,
        *,
        canal_id: int,
        mensagem_id: int,
        anexo_url: Optional[str] = None,
    ) -> None:
        async with self.db.session() as session:
            item = await session.get(Apreensao, apreensao_id)
            if item:
                item.canal_id = canal_id
                item.mensagem_id = mensagem_id
                if anexo_url:
                    item.anexo_url = anexo_url

    async def get_by_numero(self, guild_id: int, numero_registro: int) -> Optional[Apreensao]:
        async with self.db.session() as session:
            return await session.scalar(
                select(Apreensao).where(
                    Apreensao.guild_id == guild_id,
                    Apreensao.numero_registro == numero_registro,
                )
            )

    async def anular(
        self,
        guild_id: int,
        numero_registro: int,
        *,
        anulada_por_id: int,
        motivo: str,
    ) -> Apreensao:
        async with self.db.session() as session:
            item = await session.scalar(
                select(Apreensao).where(
                    Apreensao.guild_id == guild_id,
                    Apreensao.numero_registro == numero_registro,
                )
            )
            if not item:
                raise ValueError(f"Registro `#{numero_registro:04d}` não encontrado.")
            if item.status == "anulada":
                raise ValueError(f"O registro `#{numero_registro:04d}` já foi anulado.")
            item.status = "anulada"
            item.anulada_por_id = anulada_por_id
            item.motivo_anulacao = motivo.strip()
            await session.flush()
            return item

    async def get_weekly_stats(
        self,
        guild_id: int,
        inicio_utc: datetime,
        fim_exclusivo_utc: datetime,
    ) -> WeeklyStats:
        start = ensure_utc(inicio_utc)
        end = ensure_utc(fim_exclusivo_utc)

        async with self.db.session() as session:
            total_apreensoes = (
                await session.scalar(
                    select(func.count(Apreensao.id)).where(
                        Apreensao.guild_id == guild_id,
                        Apreensao.status == "ativa",
                        Apreensao.data_hora >= start,
                        Apreensao.data_hora < end,
                    )
                )
                or 0
            )

            part_rows = (
                await session.execute(
                    select(
                        ApreensaoParticipante.discord_id,
                        func.count(ApreensaoParticipante.apreensao_id).label("total"),
                    )
                    .join(Apreensao, Apreensao.id == ApreensaoParticipante.apreensao_id)
                    .where(
                        Apreensao.guild_id == guild_id,
                        Apreensao.status == "ativa",
                        Apreensao.data_hora >= start,
                        Apreensao.data_hora < end,
                    )
                    .group_by(ApreensaoParticipante.discord_id)
                    .order_by(desc("total"), ApreensaoParticipante.discord_id.asc())
                )
            ).all()

            qru_raw_rows = (
                await session.execute(
                    select(QruTipo.nome, Apreensao.qru_outro)
                    .join(ApreensaoQru, ApreensaoQru.qru_tipo_id == QruTipo.id)
                    .join(Apreensao, Apreensao.id == ApreensaoQru.apreensao_id)
                    .where(
                        Apreensao.guild_id == guild_id,
                        Apreensao.status == "ativa",
                        Apreensao.data_hora >= start,
                        Apreensao.data_hora < end,
                    )
                )
            ).all()
            qru_counter: dict[str, int] = {}
            for nome, qru_outro in qru_raw_rows:
                label = (
                    qru_outro.strip()
                    if str(nome).strip().lower() == "outro" and qru_outro and qru_outro.strip()
                    else str(nome)
                )
                qru_counter[label] = qru_counter.get(label, 0) + 1
            qru_rows = sorted(qru_counter.items(), key=lambda kv: (-kv[1], kv[0].lower()))

            membros_ativos = list(
                (
                    await session.scalars(
                        select(Membro).where(
                            Membro.guild_id == guild_id,
                            Membro.ativo.is_(True),
                        )
                    )
                ).all()
            )
            membros_by_discord = {m.discord_id: m for m in membros_ativos}

            ranking: list[RankingEntry] = []
            participantes_set: set[int] = set()
            for discord_id, total in part_rows:
                participantes_set.add(discord_id)
                ranking.append(
                    RankingEntry(
                        discord_id=discord_id,
                        total=int(total),
                        membro=membros_by_discord.get(discord_id),
                    )
                )

            zerados = sorted(
                [m for m in membros_ativos if m.discord_id not in participantes_set],
                key=lambda m: (m.patente.ordem if m.patente else 999, m.nome_rp.lower()),
            )

            return WeeklyStats(
                inicio_utc=start,
                fim_utc=end,
                total_apreensoes=int(total_apreensoes),
                ranking=ranking,
                zerados=zerados,
                qru_counts=[(str(nome), int(total)) for nome, total in qru_rows],
            )

    async def was_weekly_report_sent(self, guild_id: int, semana_inicio: datetime) -> bool:
        start = ensure_utc(semana_inicio)
        async with self.db.session() as session:
            found = await session.scalar(
                select(RelatorioSemanal.id).where(
                    RelatorioSemanal.guild_id == guild_id,
                    RelatorioSemanal.semana_inicio == start,
                )
            )
            return found is not None

    async def mark_weekly_report_sent(
        self,
        *,
        guild_id: int,
        semana_inicio: datetime,
        semana_fim: datetime,
        total_apreensoes: int,
        canal_id: int,
        mensagem_id: int,
    ) -> RelatorioSemanal:
        async with self.db.session() as session:
            item = RelatorioSemanal(
                guild_id=guild_id,
                semana_inicio=ensure_utc(semana_inicio),
                semana_fim=ensure_utc(semana_fim),
                total_apreensoes=total_apreensoes,
                canal_id=canal_id,
                mensagem_id=mensagem_id,
            )
            session.add(item)
            await session.flush()
            return item
