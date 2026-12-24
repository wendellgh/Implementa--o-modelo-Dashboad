import unittest
from datetime import date

import pandas as pd
from Oracle.servicos_executados_pipeline import (
    transformar_destboad_em_servicos_executados,
)

HOJE = date(2026, 12, 23)


def linha_oracle(**valores: str) -> dict[str, str]:
    return {
        "COD_CLIETE": "000059",
        "NOME": "Cliente A",
        "PRODUTO": "EQ-1",
        "DESCRICAO": "Validador",
        "SERVICO_EXEC": "SE-01",
        "ABA_DESCSE": "Troca de equipamento",
        "ABA_QUANT": "1",
        "A1_PRACA": "BHZ",
        "ABERTURA_OS": "18/09/2026",
        "FECHAMENTO_OS": "07/10/2026",
        **valores,
    }


class TransformarDestboadTest(unittest.TestCase):
    def transformar(self, *linhas: dict[str, str]) -> pd.DataFrame:
        return transformar_destboad_em_servicos_executados(
            pd.DataFrame(linhas),
            hoje=HOJE,
        )

    def test_soma_a_quantidade_por_mes_de_fechamento(self) -> None:
        servicos = self.transformar(
            linha_oracle(ABA_QUANT="2"),
            linha_oracle(ABA_QUANT="3", FECHAMENTO_OS="30/10/2026"),
            linha_oracle(FECHAMENTO_OS="01/11/2026"),
        )

        self.assertEqual(
            servicos.set_index("DATA_COMPETENCIA")["QTD_SERVICO"].to_dict(),
            {"01/10/2026": "5", "01/11/2026": "1"},
        )

    def test_fechamento_no_futuro_ou_vazio_usa_a_abertura(self) -> None:
        for fechamento in ("07/10/2029", "", "data inválida"):
            with self.subTest(fechamento=fechamento):
                servicos = self.transformar(linha_oracle(FECHAMENTO_OS=fechamento))
                self.assertEqual(servicos["DATA_COMPETENCIA"].tolist(), ["01/09/2026"])

    def test_linha_sem_servico_nao_entra(self) -> None:
        servicos = self.transformar(
            linha_oracle(),
            linha_oracle(SERVICO_EXEC="", ABA_DESCSE=""),
        )

        self.assertEqual(len(servicos), 1)

    def test_coluna_obrigatoria_ausente_e_informada(self) -> None:
        with self.assertRaisesRegex(ValueError, "ABA_QUANT"):
            transformar_destboad_em_servicos_executados(
                pd.DataFrame([linha_oracle()]).drop(columns="ABA_QUANT")
            )


if __name__ == "__main__":
    unittest.main()
