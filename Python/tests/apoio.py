"""Banco descartável e módulos que ficam fora da pasta Python."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pandas as pd
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.engine import Engine

RAIZ = Path(__file__).resolve().parents[2]
for pasta in (RAIZ / "Importacoes", RAIZ / "scripts"):
    if str(pasta) not in sys.path:
        sys.path.insert(0, str(pasta))

import append_missing_local_to_neon  # noqa: E402
import comum  # noqa: E402
import importacao_historico_manutencao  # noqa: E402
import limpar_base_historica  # noqa: E402
from dashboard.database import get_db_target_label, get_engine  # noqa: E402

__all__ = [
    "RAIZ",
    "BancoTemporarioTest",
    "append_missing_local_to_neon",
    "comum",
    "importacao_historico_manutencao",
    "limpar_base_historica",
]


class BancoTemporarioTest(unittest.TestCase):
    """Cria um banco só para a classe de testes e o apaga no fim.

    TEST_DATABASE_URL indica apenas em qual servidor criar. Nenhum banco que já
    existe nele é lido ou alterado.
    """

    @classmethod
    def setUpClass(cls) -> None:
        servidor = os.getenv("TEST_DATABASE_URL")
        if not servidor:
            raise unittest.SkipTest("Defina TEST_DATABASE_URL para testar com o Postgres.")

        cls._servidor = create_engine(servidor, isolation_level="AUTOCOMMIT")
        cls.engine = cls.criar_banco()
        ambiente = patch.dict(
            os.environ,
            {
                "DB_TARGET": "local",
                "DATABASE_URL": cls.engine.url.render_as_string(hide_password=False),
            },
        )
        ambiente.start()
        cls.addClassCleanup(ambiente.stop)

        # Um secrets.toml tem prioridade sobre o ambiente e levaria as gravacoes
        # para outro banco.
        if cls.engine.url.database not in get_db_target_label():
            raise unittest.SkipTest("O app não está apontando para o banco de teste.")
        cls.addClassCleanup(get_engine().dispose)

    @classmethod
    def criar_banco(cls) -> Engine:
        nome = f"dashboard_teste_{uuid4().hex[:12]}"
        with cls._servidor.connect() as conn:
            conn.execute(text(f"CREATE DATABASE {nome} TEMPLATE template0 ENCODING 'UTF8'"))
        cls.addClassCleanup(cls._apagar_banco, nome)

        engine = create_engine(make_url(os.environ["TEST_DATABASE_URL"]).set(database=nome))
        cls.addClassCleanup(engine.dispose)
        comum.garantir_schema(engine)
        return engine

    @classmethod
    def _apagar_banco(cls, nome: str) -> None:
        with cls._servidor.connect() as conn:
            conn.execute(text(f"DROP DATABASE {nome} WITH (FORCE)"))
        cls._servidor.dispose()

    def setUp(self) -> None:
        self.esvaziar(self.engine)

    def esvaziar(self, engine: Engine) -> None:
        self.executar(
            "TRUNCATE base_historica_manutencao, servicos_executados, "
            "servicos_executados_manutencao_filial",
            engine,
        )

    def executar(self, sql: str, engine: Engine | None = None, **parametros: object) -> None:
        with (engine or self.engine).begin() as conn:
            conn.execute(text(sql), parametros)

    def consultar(self, sql: str, engine: Engine | None = None) -> list[tuple]:
        with (engine or self.engine).connect() as conn:
            return [tuple(linha) for linha in conn.execute(text(sql))]

    def gravar(self, tabela: str, dados: pd.DataFrame, engine: Engine | None = None) -> None:
        dados.to_sql(tabela, engine or self.engine, if_exists="append", index=False)
