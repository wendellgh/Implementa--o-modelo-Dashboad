"""Funções dos scripts que copiam dados entre o Postgres local e o Neon."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, Engine, make_url

PYTHON_DIR = Path(__file__).resolve().parents[1] / "Python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from dashboard.ambiente import carregar_ambiente  # noqa: E402
from dashboard.database import HOSTS_LOCAIS  # noqa: E402
from dashboard.servicos_executados_schema import GARANTIR_TABELA_SERVICOS_SQL  # noqa: E402
from dashboard.servicos_manutencao_filial import (  # noqa: E402
    CRIAR_INDICES_SQL,
    CRIAR_TABELA_SQL,
    TABELA_SERVICOS_MANUTENCAO_FILIAL,
)

carregar_ambiente()

URL_LOCAL_PADRAO = "postgresql+psycopg2://app_user:app123@localhost:5432/app_db"
TABELA_BASE_HISTORICA = "base_historica_manutencao"
TABELA_SERVICOS = "servicos_executados"
TABELAS = (TABELA_BASE_HISTORICA, TABELA_SERVICOS)
TABELA_OS_FILIAL = TABELA_SERVICOS_MANUTENCAO_FILIAL
CHAVE_TRAVA_COPIA = 20260101

CRIAR_BASE_HISTORICA_SQL = f"""
CREATE SEQUENCE IF NOT EXISTS public.{TABELA_BASE_HISTORICA}_id_seq;

CREATE TABLE IF NOT EXISTS public.{TABELA_BASE_HISTORICA} (
    id bigint NOT NULL DEFAULT nextval('public.{TABELA_BASE_HISTORICA}_id_seq'::regclass)
        CONSTRAINT {TABELA_BASE_HISTORICA}_pkey PRIMARY KEY,
    data_ref date,
    data_competencia date,
    id_contrato character varying(50),
    contrato character varying(150),
    id_operadora character varying(50),
    operadora character varying(150),
    cod_equipamento character varying(50),
    equipamento character varying(100),
    frota integer,
    qtd integer,
    percentual numeric(10,2)
);

ALTER SEQUENCE public.{TABELA_BASE_HISTORICA}_id_seq
    OWNED BY public.{TABELA_BASE_HISTORICA}.id;

ALTER TABLE public.{TABELA_BASE_HISTORICA}
    ADD COLUMN IF NOT EXISTS data_competencia date;

CREATE INDEX IF NOT EXISTS idx_{TABELA_BASE_HISTORICA}_data_competencia
    ON public.{TABELA_BASE_HISTORICA} (data_competencia);
"""

INDICE_SERVICOS_SQL = f"""
CREATE INDEX IF NOT EXISTS idx_{TABELA_SERVICOS}_data_competencia
    ON public.{TABELA_SERVICOS} ("DATA_COMPETENCIA");
"""


def normalizar_url(url: str) -> str:
    url = url.strip()
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def rotulo(url: str) -> str:
    dados = make_url(url)
    porta = f":{dados.port}" if dados.port else ""
    return f"{dados.host}{porta}/{dados.database}"


def _eh_local(url: str) -> bool:
    return str(make_url(url).host or "").lower() in HOSTS_LOCAIS


def url_local_padrao() -> str:
    return os.getenv("LOCAL_DATABASE_URL") or URL_LOCAL_PADRAO


def url_neon_padrao() -> str | None:
    """Primeira URL configurada que não seja deste computador."""
    for nome in ("NEON_DATABASE_URL", "DATABASE_URL"):
        url = os.getenv(nome, "").strip()
        if url and not _eh_local(normalizar_url(url)):
            return url
    return None


def validar_urls(local_url: str, neon_url: str) -> None:
    """Impede que origem e destino sejam o mesmo banco.

    A cópia começa esvaziando o destino. Se ele for também a origem, os dados são
    apagados e não há mais de onde copiar.
    """
    if "..." in str(make_url(neon_url).host or ""):
        raise ValueError(
            "A URL do Neon parece um exemplo com reticências. Copie a connection "
            "string real no Neon Console."
        )
    if not _eh_local(local_url):
        raise ValueError(f"O banco local informado não é local: {rotulo(local_url)}.")
    if _eh_local(neon_url):
        raise ValueError(
            f"O endereço do Neon aponta para este computador ({rotulo(neon_url)}). "
            "Informe --neon-url ou defina NEON_DATABASE_URL no .env."
        )


def criar_engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def contar_linhas(engine: Engine, tabela: str) -> int | None:
    if not inspect(engine).has_table(tabela, schema="public"):
        return None
    with engine.connect() as conn:
        return _contar(conn, tabela)


def _contar(conn: Connection, tabela: str) -> int:
    return int(conn.execute(text(f"SELECT count(*) FROM public.{tabela}")).scalar_one())


def imprimir_contagens(titulo: str, bancos: dict[str, Engine]) -> None:
    print(titulo)
    for tabela in (*TABELAS, TABELA_OS_FILIAL):
        contagens = []
        for nome, engine in bancos.items():
            total = contar_linhas(engine, tabela)
            contagens.append(f"{nome}={'tabela ausente' if total is None else total}")
        print(f"- {tabela}: {' '.join(contagens)}")


def garantir_schema(engine: Engine) -> None:
    """Cria no destino o que faltar. A origem nunca é alterada."""
    with engine.begin() as conn:
        for comando in (
            CRIAR_BASE_HISTORICA_SQL,
            GARANTIR_TABELA_SERVICOS_SQL,
            INDICE_SERVICOS_SQL,
            CRIAR_TABELA_SQL,
            *CRIAR_INDICES_SQL,
        ):
            conn.execute(text(comando))


def _colunas(conn: Connection, tabela: str) -> list[str]:
    return [coluna["name"] for coluna in inspect(conn).get_columns(tabela, schema="public")]


def _copiar_tabela(origem: Connection, destino: Connection, tabela: str) -> int:
    """Copia com COPY, que preserva os valores sem passar por conversões."""
    colunas = _colunas(origem, tabela)
    faltantes = set(colunas) - set(_colunas(destino, tabela))
    if faltantes:
        raise ValueError(
            f"A tabela {tabela} do destino não tem as colunas: {', '.join(sorted(faltantes))}."
        )

    colunas_sql = ", ".join(f'"{coluna}"' for coluna in colunas)
    with tempfile.TemporaryFile() as arquivo:
        with origem.connection.cursor() as cursor:
            cursor.copy_expert(
                f"COPY (SELECT {colunas_sql} FROM public.{tabela}) TO STDOUT", arquivo
            )
        arquivo.seek(0)
        with destino.connection.cursor() as cursor:
            cursor.copy_expert(
                f"COPY public.{tabela} ({colunas_sql}) FROM STDIN", arquivo
            )

    esperado, copiado = _contar(origem, tabela), _contar(destino, tabela)
    if copiado != esperado:
        raise RuntimeError(
            f"{tabela}: {esperado} linhas na origem e {copiado} no destino. "
            "A cópia foi desfeita."
        )
    return copiado


def copiar_os_filial(origem: Connection, destino: Connection) -> str:
    """Copia as OS digitadas na filial, mas só para um destino sem nenhuma.

    O número da OS vem do id. Juntar duas numerações independentes trocaria o
    número de OS já emitidas.
    """
    if TABELA_OS_FILIAL not in inspect(origem).get_table_names(schema="public"):
        return "a origem não tem esta tabela"

    na_origem, no_destino = _contar(origem, TABELA_OS_FILIAL), _contar(destino, TABELA_OS_FILIAL)
    if not na_origem:
        return "nenhuma OS na origem"
    if no_destino:
        return (
            f"NÃO copiada: a origem tem {na_origem} OS e o destino já tem {no_destino}. "
            "As do destino foram preservadas; confira se falta alguma"
        )
    return f"{_copiar_tabela(origem, destino, TABELA_OS_FILIAL)} linhas copiadas"


def sincronizar_ids(conn: Connection) -> None:
    for tabela in (TABELA_BASE_HISTORICA, TABELA_OS_FILIAL):
        conn.execute(
            text(
                f"""
                SELECT setval(
                    pg_get_serial_sequence('public.{tabela}', 'id'),
                    COALESCE(max(id), 1),
                    max(id) IS NOT NULL
                )
                FROM public.{tabela}
                """
            )
        )


def _garantir_bancos_diferentes(origem: Connection, destino: Connection) -> None:
    """Percebe o mesmo banco por trás de dois endereços, como localhost e o IP da rede.

    A trava vale por banco: se a origem a tem e o destino não consegue obtê-la, os
    dois são o mesmo, ou já há outra cópia em andamento no destino.
    """
    chave = {"chave": CHAVE_TRAVA_COPIA}
    origem.execute(text("SELECT pg_advisory_xact_lock(:chave)"), chave)
    if not destino.execute(
        text("SELECT pg_try_advisory_xact_lock(:chave)"), chave
    ).scalar_one():
        raise ValueError(
            "A origem e o destino são o mesmo banco, ou há outra cópia em andamento "
            "no destino. Nada foi alterado."
        )


def substituir_tabelas(origem: Engine, destino: Engine) -> dict[str, str]:
    """Troca os dados do destino pelos da origem em uma única transação.

    Se algo falhar no meio, o destino continua com os dados que tinha.
    """
    garantir_schema(destino)
    resultado: dict[str, str] = {}
    with (
        origem.connect().execution_options(
            isolation_level="REPEATABLE READ"
        ) as conn_origem,
        destino.begin() as conn_destino,
    ):
        _garantir_bancos_diferentes(conn_origem, conn_destino)
        vazias = [tabela for tabela in TABELAS if not _contar(conn_origem, tabela)]
        if vazias:
            raise ValueError(
                f"A origem está sem dados em: {', '.join(vazias)}. Nada foi alterado."
            )

        for tabela in TABELAS:
            conn_destino.execute(text(f"TRUNCATE TABLE public.{tabela}"))
            total = _copiar_tabela(conn_origem, conn_destino, tabela)
            resultado[tabela] = f"{total} linhas copiadas"
        resultado[TABELA_OS_FILIAL] = copiar_os_filial(conn_origem, conn_destino)
        sincronizar_ids(conn_destino)

    return resultado
