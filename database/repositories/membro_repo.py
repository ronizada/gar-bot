from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select

from core.time_utils import now_utc
from database.engine import DatabaseManager
from database.models import HistoricoCargo, Membro, SolicitacaoMembro


@dataclass(frozen=True)
class ApprovalResult:
    solicitacao: SolicitacaoMembro
    membro: Membro
    old_patente_role_id: Optional[int]
    old_cargo_role_id: Optional[int]


@dataclass(frozen=True)
class DeactivationResult:
    membro: Membro
    canceled_solicitacoes: int


class MembroRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get_membro(self, guild_id: int, discord_id: int) -> Optional[Membro]:
        async with self.db.session() as session:
            return await session.scalar(
                select(Membro).where(
                    Membro.guild_id == guild_id,
                    Membro.discord_id == discord_id,
                )
            )

    async def list_membros_ativos(self, guild_id: int) -> list[Membro]:
        async with self.db.session() as session:
            return list(
                (
                    await session.scalars(
                        select(Membro).where(
                            Membro.guild_id == guild_id,
                            Membro.ativo.is_(True),
                        )
                    )
                ).all()
            )

    async def create_solicitacao(
        self,
        *,
        guild_id: int,
        discord_id: int,
        tipo: str,
        nome_rp: str,
        passaporte_id: str,
        patente_id: int,
        cargo_interno_id: Optional[int],
    ) -> SolicitacaoMembro:
        async with self.db.session() as session:
            pendente = await session.scalar(
                select(SolicitacaoMembro).where(
                    SolicitacaoMembro.guild_id == guild_id,
                    SolicitacaoMembro.discord_id == discord_id,
                    SolicitacaoMembro.status == "pendente",
                )
            )
            if pendente is not None:
                raise ValueError(
                    "Você já possui uma solicitação pendente aguardando análise do Comando."
                )

            sol = SolicitacaoMembro(
                guild_id=guild_id,
                discord_id=discord_id,
                tipo=tipo,
                nome_rp=" ".join(nome_rp.strip().split()),
                passaporte_id=passaporte_id.strip(),
                patente_id=patente_id,
                cargo_interno_id=cargo_interno_id,
                status="pendente",
            )
            session.add(sol)
            await session.flush()
            await session.refresh(sol, ["patente", "cargo_interno"])
            return sol

    async def attach_solicitacao_message(
        self, solicitacao_id: int, *, canal_id: int, mensagem_id: int
    ) -> None:
        async with self.db.session() as session:
            sol = await session.get(SolicitacaoMembro, solicitacao_id)
            if sol:
                sol.canal_id = canal_id
                sol.mensagem_id = mensagem_id

    async def get_solicitacao(self, solicitacao_id: int) -> Optional[SolicitacaoMembro]:
        async with self.db.session() as session:
            return await session.get(SolicitacaoMembro, solicitacao_id)

    async def approve_solicitacao(
        self, solicitacao_id: int, *, aprovado_por_id: int
    ) -> ApprovalResult:
        async with self.db.session() as session:
            sol = await session.get(SolicitacaoMembro, solicitacao_id)
            if not sol:
                raise ValueError("Solicitação não encontrada.")
            if sol.status != "pendente":
                raise ValueError(f"Esta solicitação já foi finalizada ({sol.status}).")

            membro = await session.scalar(
                select(Membro).where(
                    Membro.guild_id == sol.guild_id,
                    Membro.discord_id == sol.discord_id,
                )
            )

            old_patente_id = membro.patente_id if membro else None
            old_cargo_id = membro.cargo_interno_id if membro else None
            old_patente_role_id = (
                membro.patente.role_id if (membro and membro.patente) else None
            )
            old_cargo_role_id = (
                membro.cargo_interno.role_id if (membro and membro.cargo_interno) else None
            )
            old_nome = membro.nome_rp if membro else None
            old_passaporte = membro.passaporte_id if membro else None

            if membro is None:
                membro = Membro(
                    guild_id=sol.guild_id,
                    discord_id=sol.discord_id,
                    nome_rp=sol.nome_rp,
                    passaporte_id=sol.passaporte_id,
                    patente_id=sol.patente_id,
                    cargo_interno_id=sol.cargo_interno_id,
                    ativo=True,
                )
                session.add(membro)
                await session.flush()
            else:
                membro.nome_rp = sol.nome_rp
                membro.passaporte_id = sol.passaporte_id
                membro.patente_id = sol.patente_id
                membro.cargo_interno_id = sol.cargo_interno_id
                membro.ativo = True
                await session.flush()

            session.add(
                HistoricoCargo(
                    guild_id=sol.guild_id,
                    membro_id=membro.id,
                    patente_anterior_id=old_patente_id,
                    patente_nova_id=sol.patente_id,
                    cargo_anterior_id=old_cargo_id,
                    cargo_novo_id=sol.cargo_interno_id,
                    nome_anterior=old_nome,
                    nome_novo=sol.nome_rp,
                    passaporte_anterior=old_passaporte,
                    passaporte_novo=sol.passaporte_id,
                    alterado_por_id=aprovado_por_id,
                    origem="aprovacao",
                )
            )

            sol.status = "aprovado"
            sol.aprovado_por_id = aprovado_por_id
            sol.decidido_em = now_utc()

            await session.flush()
            await session.refresh(membro, ["patente", "cargo_interno"])
            await session.refresh(sol, ["patente", "cargo_interno"])

            return ApprovalResult(
                solicitacao=sol,
                membro=membro,
                old_patente_role_id=old_patente_role_id,
                old_cargo_role_id=old_cargo_role_id,
            )

    async def reject_solicitacao(
        self,
        solicitacao_id: int,
        *,
        recusado_por_id: int,
        motivo: Optional[str] = None,
    ) -> SolicitacaoMembro:
        async with self.db.session() as session:
            sol = await session.get(SolicitacaoMembro, solicitacao_id)
            if not sol:
                raise ValueError("Solicitação não encontrada.")
            if sol.status != "pendente":
                raise ValueError(f"Esta solicitação já foi finalizada ({sol.status}).")

            sol.status = "recusado"
            sol.aprovado_por_id = recusado_por_id
            sol.motivo_recusa = motivo.strip() if motivo and motivo.strip() else None
            sol.decidido_em = now_utc()
            await session.flush()
            await session.refresh(sol, ["patente", "cargo_interno"])
            return sol

    async def upsert_membro_direto(
        self,
        *,
        guild_id: int,
        discord_id: int,
        nome_rp: str,
        passaporte_id: str,
        patente_id: int,
        cargo_interno_id: Optional[int],
        alterado_por_id: int,
        origem: str = "edicao_adm",
    ) -> tuple[Membro, Optional[int], Optional[int]]:
        """Cria ou atualiza um membro diretamente (sem fila), registrando histórico."""
        async with self.db.session() as session:
            membro = await session.scalar(
                select(Membro).where(
                    Membro.guild_id == guild_id,
                    Membro.discord_id == discord_id,
                )
            )

            old_patente_id = membro.patente_id if membro else None
            old_cargo_id = membro.cargo_interno_id if membro else None
            old_patente_role_id = (
                membro.patente.role_id if (membro and membro.patente) else None
            )
            old_cargo_role_id = (
                membro.cargo_interno.role_id if (membro and membro.cargo_interno) else None
            )
            old_nome = membro.nome_rp if membro else None
            old_passaporte = membro.passaporte_id if membro else None

            clean_nome = " ".join(nome_rp.strip().split())
            clean_pass = passaporte_id.strip()

            if membro is None:
                membro = Membro(
                    guild_id=guild_id,
                    discord_id=discord_id,
                    nome_rp=clean_nome,
                    passaporte_id=clean_pass,
                    patente_id=patente_id,
                    cargo_interno_id=cargo_interno_id,
                    ativo=True,
                )
                session.add(membro)
                await session.flush()
            else:
                membro.nome_rp = clean_nome
                membro.passaporte_id = clean_pass
                membro.patente_id = patente_id
                membro.cargo_interno_id = cargo_interno_id
                membro.ativo = True
                await session.flush()

            session.add(
                HistoricoCargo(
                    guild_id=guild_id,
                    membro_id=membro.id,
                    patente_anterior_id=old_patente_id,
                    patente_nova_id=patente_id,
                    cargo_anterior_id=old_cargo_id,
                    cargo_novo_id=cargo_interno_id,
                    nome_anterior=old_nome,
                    nome_novo=clean_nome,
                    passaporte_anterior=old_passaporte,
                    passaporte_novo=clean_pass,
                    alterado_por_id=alterado_por_id,
                    origem=origem,
                )
            )

            await session.flush()
            await session.refresh(membro, ["patente", "cargo_interno"])
            return membro, old_patente_role_id, old_cargo_role_id

    async def deactivate_membro(
        self,
        guild_id: int,
        discord_id: int,
        *,
        alterado_por_id: int,
        origem: str = "remocao_adm",
        motivo: Optional[str] = None,
    ) -> Optional[DeactivationResult]:
        """Desativa um integrante (soft-delete), cancela pendências e registra auditoria."""
        async with self.db.session() as session:
            membro = await session.scalar(
                select(Membro).where(
                    Membro.guild_id == guild_id,
                    Membro.discord_id == discord_id,
                )
            )
            if membro is None or not membro.ativo:
                return None

            membro.ativo = False

            pendentes = list(
                (
                    await session.scalars(
                        select(SolicitacaoMembro).where(
                            SolicitacaoMembro.guild_id == guild_id,
                            SolicitacaoMembro.discord_id == discord_id,
                            SolicitacaoMembro.status == "pendente",
                        )
                    )
                ).all()
            )
            cancel_reason = (motivo or "").strip() or (
                "Saída do servidor" if origem == "saida_servidor" else "Cadastro removido pelo Comando"
            )
            now = now_utc()
            for sol in pendentes:
                sol.status = "recusado"
                sol.aprovado_por_id = alterado_por_id
                sol.motivo_recusa = cancel_reason
                sol.decidido_em = now

            session.add(
                HistoricoCargo(
                    guild_id=guild_id,
                    membro_id=membro.id,
                    patente_anterior_id=membro.patente_id,
                    patente_nova_id=None,
                    cargo_anterior_id=membro.cargo_interno_id,
                    cargo_novo_id=None,
                    nome_anterior=membro.nome_rp,
                    nome_novo=None,
                    passaporte_anterior=membro.passaporte_id,
                    passaporte_novo=None,
                    alterado_por_id=alterado_por_id,
                    origem=origem,
                )
            )

            await session.flush()
            await session.refresh(membro, ["patente", "cargo_interno"])
            return DeactivationResult(
                membro=membro,
                canceled_solicitacoes=len(pendentes),
            )
