import contextlib
import io
import sys
from datetime import date
from unittest.mock import patch

import pandas as pd
from sqlalchemy import create_engine

from tests.apoio import (
    BancoTemporarioTest,
    append_missing_local_to_neon,
    comum,
    limpar_base_historica,
)

COLUNAS_BASE = ["data_competencia", "cod_equipamento", "frota", "qtd", "percentual"]


def base_historica(*linhas: tuple) -> pd.DataFrame:
    """Cada linha: mês, equipamento, frota, quantidade e percentual."""
    dados = pd.DataFrame(linhas, columns=COLUNAS_BASE)
    competencia = dados["data_competencia"].map(lambda mes: date(2026, mes, 1))
    return dados.assign(
        data_ref=competencia,
        data_competencia=competencia,
        id_contrato="COT1",
        contrato="Transfacil",
        id_operadora="OP1",
        operadora="Um",
        equipamento=dados["cod_equipamento"],
    )


def servico(quantidade: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "DATA": ["01/10/2026"],
            "DATA_COMPETENCIA": [date(2026, 10, 1)],
            "ID_CONTRATO": ["000059"],
            "ID_SERVICO_EXECUTADO": ["SE-01"],
            "QTD_SERVICO": [str(quantidade)],
        }
    )


class CopiaEntreBancosTest(BancoTemporarioTest):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.destino = cls.criar_banco()

    def setUp(self) -> None:
        super().setUp()
        self.esvaziar(self.destino)
        self.gravar("base_historica_manutencao", base_historica((1, "EQ1", 100, 5, 5)))
        self.gravar("servicos_executados", servico(3))

    def lancar_os(self, contrato: str, engine=None) -> None:
        self.executar(
            """
            INSERT INTO servicos_executados_manutencao_filial (
                data_ref, data_competencia, contrato, operadora, equipamento,
                servico_executado
            )
            VALUES ('2026-10-05', '2026-10-01', :contrato, 'Um', 'EQ1', 'Troca')
            """,
            engine,
            contrato=contrato,
        )

    def quantidades(self, engine) -> tuple[int, int]:
        return self.consultar(
            """
            SELECT (SELECT sum(qtd) FROM base_historica_manutencao),
                   (SELECT sum("QTD_SERVICO"::int) FROM servicos_executados)
            """,
            engine,
        )[0]

    def preencher_destino(self) -> None:
        self.gravar(
            "base_historica_manutencao",
            base_historica((1, "EQ1", 100, 50, 50)),
            self.destino,
        )
        self.gravar("servicos_executados", servico(30), self.destino)

    def test_copia_substitui_e_o_proximo_id_nao_colide(self) -> None:
        self.preencher_destino()
        self.lancar_os("Da origem")

        comum.substituir_tabelas(self.engine, self.destino)

        self.assertEqual(self.quantidades(self.destino), (5, 3))
        self.gravar(
            "base_historica_manutencao",
            base_historica((2, "EQ1", 100, 1, 1)),
            self.destino,
        )
        self.lancar_os("Novo", self.destino)
        self.assertEqual(
            self.consultar(
                "SELECT contrato FROM servicos_executados_manutencao_filial ORDER BY id",
                self.destino,
            ),
            [("Da origem",), ("Novo",)],
        )

    def test_os_da_filial_do_destino_nao_sao_apagadas(self) -> None:
        self.lancar_os("Da origem")
        self.lancar_os("Do destino", self.destino)

        resultado = comum.substituir_tabelas(self.engine, self.destino)

        self.assertIn("NÃO copiada", resultado[comum.TABELA_OS_FILIAL])
        self.assertEqual(
            self.consultar(
                "SELECT contrato FROM servicos_executados_manutencao_filial",
                self.destino,
            ),
            [("Do destino",)],
        )

    def test_falha_no_meio_devolve_os_dados_do_destino(self) -> None:
        self.preencher_destino()

        with (
            patch.object(comum, "copiar_os_filial", side_effect=OSError("caiu")),
            self.assertRaises(OSError),
        ):
            comum.substituir_tabelas(self.engine, self.destino)

        self.assertEqual(self.quantidades(self.destino), (50, 30))

    def test_mesmo_banco_por_outro_endereco_e_recusado(self) -> None:
        # Sem a protecao, a copia esperaria por si mesma para sempre.
        mesmo_banco = create_engine(
            self.engine.url,
            connect_args={"options": "-c lock_timeout=3000"},
        )
        self.addCleanup(mesmo_banco.dispose)

        with self.assertRaisesRegex(ValueError, "mesmo banco"):
            comum.substituir_tabelas(self.engine, mesmo_banco)

        self.assertEqual(self.quantidades(self.engine), (5, 3))

    def test_origem_vazia_nao_esvazia_o_destino(self) -> None:
        self.preencher_destino()
        self.esvaziar(self.engine)

        with self.assertRaisesRegex(ValueError, "sem dados"):
            comum.substituir_tabelas(self.engine, self.destino)

        self.assertEqual(self.quantidades(self.destino), (50, 30))

    def test_acrescentar_leva_so_o_que_falta(self) -> None:
        self.preencher_destino()
        self.gravar("base_historica_manutencao", base_historica((2, "EQ1", 100, 7, 7)))
        argumentos = [
            "append_missing_local_to_neon.py",
            "--local-url",
            self.engine.url.render_as_string(hide_password=False),
            "--neon-url",
            self.destino.url.render_as_string(hide_password=False),
            "--adicionar-dados",
        ]

        for _ in range(2):
            with (
                patch.object(sys, "argv", argumentos),
                # O destino do teste tambem fica neste computador.
                patch.object(comum, "validar_urls"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(append_missing_local_to_neon.main(), 0)
            self.assertEqual(self.quantidades(self.destino), (57, 30))


class LimpezaBaseHistoricaTest(BancoTemporarioTest):
    def limpar(self, csv: pd.DataFrame, executar: bool = True) -> str | None:
        with self.engine.begin() as conn, contextlib.redirect_stdout(io.StringIO()):
            return limpar_base_historica.limpar(conn, csv, executar)

    def no_banco(self) -> list[tuple]:
        return self.consultar(
            """
            SELECT id, data_competencia, cod_equipamento, qtd, percentual
            FROM base_historica_manutencao
            ORDER BY data_competencia, cod_equipamento, id
            """
        )

    def test_simular_limpar_repetir_e_desfazer(self) -> None:
        self.gravar(
            "base_historica_manutencao",
            base_historica(
                (1, "EQ1", 100, 5, 0.05),
                (1, "EQ1", 100, 5, 5),
                (2, "EQ1", 100, 4, 0.04),
                (1, "EQ9", 10, 1, 10),
                (2, "EQ1", 100, 4, 4),
            ),
        )
        original = self.no_banco()
        csv = base_historica((1, "EQ1", 100, 6, 6))

        self.assertIsNone(self.limpar(csv, executar=False))
        self.assertEqual(self.no_banco(), original)

        backup = self.limpar(csv)
        limpo = [linha[1:4] for linha in self.no_banco()]
        self.assertEqual(
            limpo,
            [
                (date(2026, 1, 1), "EQ1", 6),
                (date(2026, 1, 1), "EQ9", 1),
                (date(2026, 2, 1), "EQ1", 4),
            ],
        )

        with patch.object(limpar_base_historica, "PREFIXO_BACKUP", "segundo_backup_"):
            self.limpar(csv)
        self.assertEqual([linha[1:4] for linha in self.no_banco()], limpo)

        with self.engine.begin() as conn:
            limpar_base_historica.restaurar(conn, backup)
        self.assertEqual(self.no_banco(), original)

    def test_restaurar_recusa_outra_tabela(self) -> None:
        for nome in (
            "servicos_executados",
            "base_historica_manutencao_backup_1; DROP TABLE x",
            "base_historica_manutencao_backup_20260101_000000",
        ):
            with (
                self.subTest(nome),
                self.engine.begin() as conn,
                self.assertRaises(ValueError),
            ):
                limpar_base_historica.restaurar(conn, nome)
