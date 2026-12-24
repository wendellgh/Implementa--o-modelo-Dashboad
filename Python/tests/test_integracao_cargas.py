import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from dashboard.carga import inserir_linhas
from dashboard.data_entry import salvar_lancamento_manutencao
from Oracle import servicos_executados_pipeline as pipeline

from tests.apoio import BancoTemporarioTest, importacao_historico_manutencao

HOJE = date(2026, 12, 23)


class CargaComBancoTest(BancoTemporarioTest):
    def setUp(self) -> None:
        super().setUp()
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.csv = Path(pasta.name) / "carga.csv"


class CargaServicosTest(CargaComBancoTest):
    def setUp(self) -> None:
        super().setUp()
        relogio = patch.object(pipeline, "_hoje", return_value=HOJE)
        relogio.start()
        self.addCleanup(relogio.stop)

    def carregar(self, *linhas: tuple[str, str, int], **modo: bool):
        """Cada linha: data, contrato e quantidade."""
        pd.DataFrame(
            [
                {
                    "DATA": data_servico,
                    "ID_CONTRATO": contrato,
                    "CONTRATO": f"Contrato {contrato}",
                    "ID_EQUIPAMENTO": "EQ1",
                    "EQUIPAMENTO": "Validador",
                    "ID_OPERADORA": contrato,
                    "OPERADORA": f"Contrato {contrato}",
                    "ID_SERVICO_EXECUTADO": "SE-01",
                    "SERVIC_EXECUTADO": "Troca",
                    "QTD_SERVICO": quantidade,
                }
                for data_servico, contrato, quantidade in linhas
            ]
        ).to_csv(self.csv, sep=";", index=False, encoding="utf-8-sig")
        return pipeline.carregar_servicos_executados_csv(self.csv, **modo)

    def no_banco(self) -> list[tuple]:
        return self.consultar(
            """
            SELECT to_char("DATA_COMPETENCIA", 'MM/YYYY'), "ID_CONTRATO", "QTD_SERVICO"
            FROM servicos_executados
            ORDER BY "DATA_COMPETENCIA", "ID_CONTRATO"
            """
        )

    def test_substituir_meses_preserva_a_outra_origem_e_os_outros_meses(self) -> None:
        self.carregar(
            ("01/09/2026", "000059", 3),
            ("01/10/2026", "000059", 5),
            ("01/10/2026", "COT1", 9),
        )

        for _ in range(2):
            self.carregar(("01/10/2026", "000059", 8), substituir_periodos_csv=True)
            self.assertEqual(
                self.no_banco(),
                [
                    ("09/2026", "000059", "3"),
                    ("10/2026", "000059", "8"),
                    ("10/2026", "COT1", "9"),
                ],
            )

    def test_acrescentar_nao_soma_quantidade_corrigida(self) -> None:
        self.carregar(("01/10/2026", "000059", 5))

        resultado = self.carregar(
            ("01/10/2026", "000059", 8),
            ("01/11/2026", "000059", 2),
        )

        self.assertEqual(
            self.no_banco(),
            [("10/2026", "000059", "5"), ("11/2026", "000059", "2")],
        )
        self.assertEqual(resultado.linhas_inseridas, 1)
        self.assertEqual(resultado.combinacoes_divergentes, 1)

    def test_carga_do_oracle_remove_o_mes_futuro_da_carga_antiga(self) -> None:
        self.carregar(("01/10/2029", "000059", 1), ("01/10/2029", "COT1", 1))

        self.carregar(("01/09/2026", "000059", 1), substituir_periodos_csv=True)

        self.assertEqual(
            self.no_banco(),
            [("09/2026", "000059", "1"), ("10/2029", "COT1", "1")],
        )
        self.assertEqual(pipeline.obter_ultima_competencia_servicos(), date(2026, 9, 1))

    def test_falha_no_meio_devolve_os_dados_anteriores(self) -> None:
        self.carregar(("01/10/2026", "000059", 5))
        anterior = self.no_banco()

        for modo in ("substituir_periodos_csv", "substituir_tabela"):
            with (
                self.subTest(modo),
                patch.object(pipeline, "inserir_linhas", side_effect=OSError("caiu")),
                self.assertRaises(OSError),
            ):
                self.carregar(("01/10/2026", "000059", 8), **{modo: True})
            self.assertEqual(self.no_banco(), anterior)

    def test_nulo_e_texto_vazio_continuam_diferentes(self) -> None:
        with self.engine.begin() as conn:
            inserir_linhas(
                conn,
                "servicos_executados",
                pd.DataFrame({"CONTRATO": ["", None, 'a;"b"\nç'], "PRACA": ["1", "2", "3"]}),
            )

        self.assertEqual(
            self.consultar('SELECT "CONTRATO" FROM servicos_executados ORDER BY "PRACA"'),
            [("",), (None,), ('a;"b"\nç',)],
        )


class CargaBaseHistoricaTest(CargaComBancoTest):
    def carregar(self, *linhas: tuple[str, str, int], **modo: bool):
        """Cada linha: mês, equipamento e quantidade."""
        cabecalho = ";".join(importacao_historico_manutencao.COLUNAS_CSV_ESPERADAS)
        corpo = "\n".join(
            f"{mes};COT1;Transfacil;OP27;Transfácil;{equipamento};ATM;100;{qtd};{qtd},00%"
            for mes, equipamento, qtd in linhas
        )
        self.csv.write_text(f"{cabecalho}\n{corpo}\n", encoding="utf-8-sig")
        return importacao_historico_manutencao.carregar_csv(self.csv, **modo)

    def lancar(self, equipamento: str, qtd: int) -> bool:
        return salvar_lancamento_manutencao(
            {
                "data_ref": date(2026, 1, 15),
                "data_competencia": date(2026, 1, 1),
                "id_contrato": "COT1",
                "contrato": "Transfacil",
                "id_operadora": "OP27",
                "operadora": "Transfácil",
                "cod_equipamento": equipamento,
                "equipamento": equipamento,
                "frota": 100,
                "qtd": qtd,
                "percentual": qtd,
            }
        )

    def no_banco(self) -> list[tuple]:
        return self.consultar(
            """
            SELECT to_char(data_competencia, 'MM/YYYY'), cod_equipamento, qtd
            FROM base_historica_manutencao
            ORDER BY data_competencia, cod_equipamento
            """
        )

    def test_atualizar_corrige_e_mantem_o_lancamento_manual(self) -> None:
        self.carregar(("jan/26", "EQ1", 5), ("fev/26", "EQ1", 6))
        self.assertTrue(self.lancar("EQ9", 2))

        for _ in range(2):
            resultado = self.carregar(
                ("jan/26", "EQ1", 7),
                ("jan/26", "EQ2", 1),
                substituir_periodos_csv=True,
            )
            self.assertEqual(resultado.combinacoes_so_no_banco, 1)
            self.assertEqual(
                self.no_banco(),
                [
                    ("01/2026", "EQ1", 7),
                    ("01/2026", "EQ2", 1),
                    ("01/2026", "EQ9", 2),
                    ("02/2026", "EQ1", 6),
                ],
            )

    def test_acrescentar_duas_vezes_nao_duplica(self) -> None:
        for _ in range(2):
            self.carregar(("jan/26", "EQ1", 5), ("fev/26", "EQ1", 6))

        self.assertEqual(self.no_banco(), [("01/2026", "EQ1", 5), ("02/2026", "EQ1", 6)])

    def test_mes_invalido_nao_carrega_nada(self) -> None:
        with self.assertRaisesRegex(ValueError, "data válida"):
            self.carregar(("jan/26", "EQ1", 5), ("mês 13", "EQ1", 6))

        self.assertEqual(self.no_banco(), [])

    def test_lancamento_repetido_no_mes_e_recusado(self) -> None:
        self.assertTrue(self.lancar("EQ1", 5))
        self.assertFalse(self.lancar("eq1", 9))

        self.assertEqual(self.no_banco(), [("01/2026", "EQ1", 5)])


del CargaComBancoTest
