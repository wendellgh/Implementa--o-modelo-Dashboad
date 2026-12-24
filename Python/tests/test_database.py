import os
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

from dashboard import database
from dashboard.database import (
    ConfiguracaoBancoError,
    get_db_target_info,
    get_engine,
)
from sqlalchemy.engine import make_url

LOCAL = "postgresql://app:x@localhost:5432/app_db"
NEON = "postgresql://app:x@ep-exemplo.sa-east-1.aws.neon.tech/neondb"
ROTULO_LOCAL = "localhost:5432/app_db"
ROTULO_NEON = "ep-exemplo.sa-east-1.aws.neon.tech/neondb"


class DestinoDoBancoTest(unittest.TestCase):
    @contextmanager
    def ambiente(self, variaveis: dict[str, str]) -> Iterator[None]:
        with (
            patch.dict(os.environ, variaveis, clear=True),
            patch.object(database, "get_secret_value", return_value=None),
        ):
            yield

    def test_banco_escolhido(self) -> None:
        casos = {
            "local ignora o Neon em DATABASE_URL": (
                {"DB_TARGET": "local", "DATABASE_URL": NEON, "LOCAL_DATABASE_URL": LOCAL},
                ("local", ROTULO_LOCAL),
            ),
            "local ignora o Neon em DB_HOST": (
                {
                    "DB_TARGET": "local",
                    "DB_HOST": "ep-exemplo.sa-east-1.aws.neon.tech",
                    "LOCAL_DATABASE_URL": LOCAL,
                },
                ("local", ROTULO_LOCAL),
            ),
            "no Docker vale o DB_HOST do compose": (
                {
                    "DB_TARGET": "local",
                    "DB_HOST": "postgres",
                    "DB_PORT": "5432",
                    "DB_NAME": "app_db",
                    "LOCAL_DATABASE_URL": LOCAL,
                },
                ("local", "postgres:5432/app_db"),
            ),
            "neon ignora um NEON_DATABASE_URL que aponta para este computador": (
                {"DB_TARGET": "neon", "NEON_DATABASE_URL": LOCAL, "DATABASE_URL": NEON},
                ("neon", ROTULO_NEON),
            ),
            "sem DB_TARGET vale a primeira URL": (
                {"DATABASE_URL": NEON, "DB_HOST": "localhost"},
                ("neon", ROTULO_NEON),
            ),
            "sem nada configurado": ({}, ("local", ROTULO_LOCAL)),
        }
        for nome, (variaveis, esperado) in casos.items():
            with self.subTest(nome), self.ambiente(variaveis):
                info = get_db_target_info()
                self.assertEqual((info["kind"], info["label"]), esperado)

    def test_local_usa_a_senha_de_local_database_url(self) -> None:
        variaveis = {
            "DB_TARGET": "local",
            "DATABASE_URL": NEON,
            "LOCAL_DATABASE_URL": LOCAL,
            "DB_HOST": "localhost",
            "DB_NAME": "app_db",
            "DB_USER": "app",
            "DB_PASSWORD": "senha-antiga",
        }
        with self.ambiente(variaveis):
            self.assertEqual(get_engine().url.password, make_url(LOCAL).password)

    def test_configuracao_ambigua_nao_conecta_em_outro_banco(self) -> None:
        casos = {
            "neon sem endereço": {"DB_TARGET": "neon", "DATABASE_URL": LOCAL},
            "destino desconhecido": {"DB_TARGET": "producao", "DATABASE_URL": LOCAL},
        }
        for nome, variaveis in casos.items():
            with self.subTest(nome), self.ambiente(variaveis):
                self.assertEqual(get_db_target_info()["kind"], "unknown")
                with self.assertRaises(ConfiguracaoBancoError):
                    get_engine()


if __name__ == "__main__":
    unittest.main()
