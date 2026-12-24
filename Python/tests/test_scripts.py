import os
import unittest
from datetime import date
from unittest.mock import patch

import pandas as pd

from tests.apoio import comum, limpar_base_historica

LOCAL = "postgresql://app:x@localhost:5432/app_db"
NEON = "postgresql://app:x@ep-exemplo.sa-east-1.aws.neon.tech/neondb"


class EnderecosDaCopiaTest(unittest.TestCase):
    def test_recusa_origem_e_destino_no_mesmo_computador(self) -> None:
        for local, neon in (
            (LOCAL, "postgresql://app:x@localhost:5432/neondb"),
            (LOCAL, "postgresql://app:x@127.0.0.1/neondb"),
            (NEON, NEON),
            (LOCAL, "postgresql://app:x@ep-...neon.tech/neondb"),
        ):
            with self.subTest(local=local, neon=neon), self.assertRaises(ValueError):
                comum.validar_urls(local, neon)

        comum.validar_urls(LOCAL, NEON)

    def test_neon_padrao_ignora_endereco_deste_computador(self) -> None:
        with patch.dict(
            os.environ,
            {"NEON_DATABASE_URL": LOCAL, "DATABASE_URL": NEON},
        ):
            self.assertEqual(comum.url_neon_padrao(), NEON)
        with patch.dict(os.environ, {"NEON_DATABASE_URL": LOCAL, "DATABASE_URL": ""}):
            self.assertIsNone(comum.url_neon_padrao())


class PlanejarLimpezaTest(unittest.TestCase):
    def linhas(self, *valores: tuple) -> pd.DataFrame:
        """Cada valor: id, mês, equipamento, frota, qtd e percentual."""
        dados = pd.DataFrame(
            valores,
            columns=["id", "mes", "cod_equipamento", "frota", "qtd", "percentual"],
        )
        competencia = dados.pop("mes").map(lambda mes: date(2026, mes, 1))
        return dados.assign(
            data_ref=competencia,
            data_competencia=competencia,
            id_contrato="COT1",
            contrato="Transfacil",
            id_operadora="OP1",
            operadora="Um",
            equipamento=dados["cod_equipamento"],
        )

    def planejar(self, banco: pd.DataFrame, csv: pd.DataFrame) -> list[tuple]:
        limpa, _ = limpar_base_historica.planejar(banco, csv)
        return sorted(
            zip(
                limpa["data_competencia"].map(lambda dia: dia.month),
                limpa["cod_equipamento"],
                limpa["qtd"],
                strict=True,
            )
        )

    def test_combinacao_do_csv_fica_igual_ao_csv(self) -> None:
        banco = self.linhas((1, 1, "EQ1", 100, 5, 5.0), (2, 1, "EQ1", 100, 5, 0.05))
        csv = self.linhas((0, 1, "EQ1", 100, 7, 7.0))

        self.assertEqual(self.planejar(banco, csv), [(1, "EQ1", 7)])

    def test_fora_do_csv_fica_a_carga_mais_recente(self) -> None:
        banco = self.linhas(
            (1, 2, "EQ1", 100, 5, 5.0),
            (2, 2, "EQ2", 100, 1, 1.0),
            # O mes foi carregado de novo, com uma quantidade corrigida.
            (11, 2, "EQ1", 100, 6, 6.0),
            (12, 2, "EQ2", 100, 1, 1.0),
        )

        self.assertEqual(
            self.planejar(banco, banco.iloc[:0]),
            [(2, "EQ1", 6), (2, "EQ2", 1)],
        )

    def test_equipamento_que_mudou_de_codigo_nao_conta_duas_vezes(self) -> None:
        banco = self.linhas(
            (1, 2, "ANTIGO", 100, 5, 0.05),
            (2, 2, "EQ2", 100, 3, 0.03),
            (11, 2, "NOVO", 100, 5, 5.0),
            (12, 2, "EQ2", 100, 3, 3.0),
        )

        self.assertEqual(
            self.planejar(banco, banco.iloc[:0]),
            [(2, "EQ2", 3), (2, "NOVO", 5)],
        )

    def test_repeticao_dentro_da_mesma_carga_e_mantida(self) -> None:
        banco = self.linhas((1, 3, "EQ1", 100, 5, 5.0), (2, 3, "EQ1", 100, 5, 5.0))

        self.assertEqual(
            self.planejar(banco, banco.iloc[:0]),
            [(3, "EQ1", 5), (3, "EQ1", 5)],
        )

    def test_lancamento_manual_que_falta_no_csv_e_mantido(self) -> None:
        banco = self.linhas((1, 1, "EQ1", 100, 5, 5.0), (50, 1, "EQ9", 10, 2, 20.0))
        csv = self.linhas((0, 1, "EQ1", 100, 5, 5.0))

        limpa, so_no_banco = limpar_base_historica.planejar(banco, csv)

        self.assertEqual(sorted(limpa["cod_equipamento"]), ["EQ1", "EQ9"])
        self.assertEqual(so_no_banco["cod_equipamento"].tolist(), ["EQ9"])


if __name__ == "__main__":
    unittest.main()
