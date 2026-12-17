from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class UTCDateTime(TypeDecorator):
    """Armazena sempre em UTC e retorna datetime timezone-aware em SQLite e PostgreSQL."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: Optional[datetime], dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class GuildConfig(Base):
    __tablename__ = "guild_config"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    canal_apreensoes_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    canal_aprovacoes_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    canal_relatorios_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    canal_logs_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    cargo_adm_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    cargo_membro_gar_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    cor_hex: Mapped[str] = mapped_column(String(7), default="#FFFFFF", nullable=False)
    logo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    banner_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        UTCDateTime, default=_utcnow, onupdate=_utcnow, nullable=False
    )


class Patente(Base):
    __tablename__ = "patentes"
    __table_args__ = (UniqueConstraint("guild_id", "nome", name="uq_patente_guild_nome"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    nome: Mapped[str] = mapped_column(String(80), nullable=False)
    sigla: Mapped[str] = mapped_column(String(20), nullable=False)
    role_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    ordem: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CargoInterno(Base):
    __tablename__ = "cargos_internos"
    __table_args__ = (UniqueConstraint("guild_id", "nome", name="uq_cargo_guild_nome"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    nome: Mapped[str] = mapped_column(String(80), nullable=False)
    role_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    ordem: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class QruTipo(Base):
    __tablename__ = "qru_tipos"
    __table_args__ = (UniqueConstraint("guild_id", "nome", name="uq_qru_guild_nome"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    nome: Mapped[str] = mapped_column(String(100), nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    no_painel: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class GrupamentoApoio(Base):
    __tablename__ = "grupamentos_apoio"
    __table_args__ = (UniqueConstraint("guild_id", "nome", name="uq_apoio_guild_nome"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    nome: Mapped[str] = mapped_column(String(80), nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class VeiculoCatalogo(Base):
    __tablename__ = "veiculos_catalogo"
    __table_args__ = (UniqueConstraint("guild_id", "nome", name="uq_veiculo_guild_nome"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    nome: Mapped[str] = mapped_column(String(120), nullable=False)
    spawn: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    categoria: Mapped[str] = mapped_column(String(60), default="Cidade", nullable=False)
    origem: Mapped[str] = mapped_column(String(20), default="cidade", nullable=False)  # cidade | gta_nativo
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)


class VeiculoApelido(Base):
    """Apelidos aprendidos automaticamente com as confirmações da própria equipe no Discord."""

    __tablename__ = "veiculos_apelidos"
    __table_args__ = (
        UniqueConstraint("guild_id", "apelido_compacto", name="uq_veiculo_apelido_guild_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    apelido_compacto: Mapped[str] = mapped_column(String(80), nullable=False)
    apelido_original: Mapped[str] = mapped_column(String(120), nullable=False)
    veiculo_nome: Mapped[str] = mapped_column(String(120), nullable=False)
    usos: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        UTCDateTime, default=_utcnow, onupdate=_utcnow, nullable=False
    )


class Membro(Base):
    __tablename__ = "membros"
    __table_args__ = (UniqueConstraint("guild_id", "discord_id", name="uq_membro_guild_discord"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    discord_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    nome_rp: Mapped[str] = mapped_column(String(100), nullable=False)
    passaporte_id: Mapped[str] = mapped_column(String(32), nullable=False)
    patente_id: Mapped[int] = mapped_column(ForeignKey("patentes.id"), nullable=False)
    cargo_interno_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("cargos_internos.id"), nullable=True
    )
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        UTCDateTime, default=_utcnow, onupdate=_utcnow, nullable=False
    )

    patente: Mapped[Patente] = relationship("Patente", lazy="joined")
    cargo_interno: Mapped[Optional[CargoInterno]] = relationship("CargoInterno", lazy="joined")


class SolicitacaoMembro(Base):
    __tablename__ = "solicitacoes_membro"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    discord_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)  # novo | atualizacao
    nome_rp: Mapped[str] = mapped_column(String(100), nullable=False)
    passaporte_id: Mapped[str] = mapped_column(String(32), nullable=False)
    patente_id: Mapped[int] = mapped_column(ForeignKey("patentes.id"), nullable=False)
    cargo_interno_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("cargos_internos.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), default="pendente", index=True, nullable=False
    )  # pendente | aprovado | recusado
    aprovado_por_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    motivo_recusa: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    canal_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    mensagem_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)
    decidido_em: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)

    patente: Mapped[Patente] = relationship("Patente", lazy="joined")
    cargo_interno: Mapped[Optional[CargoInterno]] = relationship("CargoInterno", lazy="joined")


class HistoricoCargo(Base):
    __tablename__ = "historico_cargos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    membro_id: Mapped[int] = mapped_column(ForeignKey("membros.id"), index=True, nullable=False)
    patente_anterior_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("patentes.id"), nullable=True
    )
    patente_nova_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("patentes.id"), nullable=True
    )
    cargo_anterior_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("cargos_internos.id"), nullable=True
    )
    cargo_novo_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("cargos_internos.id"), nullable=True
    )
    nome_anterior: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    nome_novo: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    passaporte_anterior: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    passaporte_novo: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    alterado_por_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    origem: Mapped[str] = mapped_column(
        String(30), default="aprovacao", nullable=False
    )  # aprovacao | edicao_adm | sync_manual
    criado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)


class Apreensao(Base):
    __tablename__ = "apreensoes"
    __table_args__ = (
        UniqueConstraint("guild_id", "numero_registro", name="uq_apreensao_guild_numero"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    numero_registro: Mapped[int] = mapped_column(Integer, nullable=False)
    registrado_por_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    veiculo: Mapped[str] = mapped_column(String(120), nullable=False)
    qru_outro: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    data_hora: Mapped[datetime] = mapped_column(
        UTCDateTime, default=_utcnow, index=True, nullable=False
    )
    anexo_filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    anexo_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    canal_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    mensagem_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="ativa", index=True, nullable=False
    )  # ativa | anulada
    anulada_por_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    motivo_anulacao: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)

    qrus: Mapped[list[ApreensaoQru]] = relationship(
        "ApreensaoQru", back_populates="apreensao", cascade="all, delete-orphan", lazy="selectin"
    )
    participantes: Mapped[list[ApreensaoParticipante]] = relationship(
        "ApreensaoParticipante",
        back_populates="apreensao",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    apoios: Mapped[list[ApreensaoApoio]] = relationship(
        "ApreensaoApoio",
        back_populates="apreensao",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class ApreensaoQru(Base):
    __tablename__ = "apreensao_qrus"

    apreensao_id: Mapped[int] = mapped_column(
        ForeignKey("apreensoes.id", ondelete="CASCADE"), primary_key=True
    )
    qru_tipo_id: Mapped[int] = mapped_column(ForeignKey("qru_tipos.id"), primary_key=True)

    apreensao: Mapped[Apreensao] = relationship("Apreensao", back_populates="qrus")
    qru_tipo: Mapped[QruTipo] = relationship("QruTipo", lazy="joined")


class ApreensaoParticipante(Base):
    __tablename__ = "apreensao_participantes"

    apreensao_id: Mapped[int] = mapped_column(
        ForeignKey("apreensoes.id", ondelete="CASCADE"), primary_key=True
    )
    discord_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)

    apreensao: Mapped[Apreensao] = relationship("Apreensao", back_populates="participantes")


class ApreensaoApoio(Base):
    __tablename__ = "apreensao_apoios"

    apreensao_id: Mapped[int] = mapped_column(
        ForeignKey("apreensoes.id", ondelete="CASCADE"), primary_key=True
    )
    grupamento_id: Mapped[int] = mapped_column(
        ForeignKey("grupamentos_apoio.id"), primary_key=True
    )

    apreensao: Mapped[Apreensao] = relationship("Apreensao", back_populates="apoios")
    grupamento: Mapped[GrupamentoApoio] = relationship("GrupamentoApoio", lazy="joined")


class RelatorioSemanal(Base):
    __tablename__ = "relatorios_semanais"
    __table_args__ = (
        UniqueConstraint("guild_id", "semana_inicio", name="uq_relatorio_guild_semana"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    semana_inicio: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    semana_fim: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    total_apreensoes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    canal_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    mensagem_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    enviado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)


class RelatorioSalvo(Base):
    __tablename__ = "relatorios_salvos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    titulo: Mapped[str] = mapped_column(String(160), nullable=False)
    categoria: Mapped[str] = mapped_column(String(40), nullable=False)  # geral | piloto | cargo | qru | apoio
    filtro_label: Mapped[str] = mapped_column(String(160), nullable=False)
    periodo_label: Mapped[str] = mapped_column(String(120), nullable=False)
    inicio_iso: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    fim_iso: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    total_apreensoes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_pilotos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)


class BoasVindasConfig(Base):
    __tablename__ = "boas_vindas_config"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    canal_entrada_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    canal_registro_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    cargo_auto_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    mensagem_custom: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    mostrar_banner: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        UTCDateTime, default=_utcnow, onupdate=_utcnow, nullable=False
    )
