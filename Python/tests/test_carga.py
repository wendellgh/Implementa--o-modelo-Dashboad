import tempfile
import unittest
from pathlib import Path

import pandas as pd
from dashboard.carga import (
    REGRA_BASE_HISTORICA,
    ResultadoCarga,
    ler_csv_importacao,
    separar_ausentes,
)


def linha_base(**valores: object) -> dict[str, object]:
    return {
        "data_competencia": "2026-01-01",
        "id_contrato": "COT1",
        "contrato": "Transfacil",
        "id_operadora": "OP1",
        "operadora": "Viação Um",
        "cod_equipamento": "EQ6",
        "equipamento": "CCIT",
        "frota": 100,
        "qtd": 5,
        **valores,
    }


class SepararAusentesTest(unittest.TestCase):
    def separar(self, arquivo: list[dict], banco: list[dict]):
        return separar_ausentes(
            pd.DataFrame(arquivo),
            pd.DataFrame(banco),
            REGRA_BASE_HISTORICA,
        )

    def test_mesmo_codigo_com_outro_nome_nao_vira_linha_nova(self) -> None:
        resultado = self.separar(
            [linha_base(contrato="Consórcio TRANSFÁCIL")],
            [linha_base(contrato="Transfacil")],
        )

        self.assertTrue(resultado.dados.empty)
        self.assertEqual(resultado.ja_existentes, 1)
        self.assertEqual(resultado.combinacoes_divergentes, 0)

    def test_quantidade_corrigida_nao_e_somada_e_gera_aviso(self) -> None:
        resultado = self.separar([linha_base(qtd=7)], [linha_base(qtd=5)])

        self.assertTrue(resultado.dados.empty)
        self.assertEqual(resultado.combinacoes_divergentes, 1)

    def test_mes_ou_equipamento_diferente_entra(self) -> None:
        resultado = self.separar(
            [
                linha_base(data_competencia="2026-02-01"),
                linha_base(cod_equipamento="EQ7"),
                linha_base(),
            ],
            [linha_base()],
        )

        self.assertEqual(len(resultado.dados), 2)

    def test_sem_codigo_compara_pelo_nome(self) -> None:
        resultado = self.separar(
            [
                linha_base(id_operadora="", operadora="VIACAO UM"),
                linha_base(id_operadora="", operadora="Outra"),
            ],
            [linha_base(id_operadora="")],
        )

        self.assertEqual(resultado.dados["operadora"].tolist(), ["Outra"])

    def test_banco_vazio_recebe_tudo(self) -> None:
        colunas = list(linha_base())
        resultado = separar_ausentes(
            pd.DataFrame([linha_base()]),
            pd.DataFrame(columns=colunas),
            REGRA_BASE_HISTORICA,
        )

        self.assertEqual(len(resultado.dados), 1)


class LerCsvImportacaoTest(unittest.TestCase):
    def ler(self, conteudo: bytes) -> tuple[pd.DataFrame, int]:
        with tempfile.TemporaryDirectory() as pasta:
            caminho = Path(pasta) / "arquivo.csv"
            caminho.write_bytes(conteudo)
            return ler_csv_importacao(caminho)

    def test_descarta_linhas_so_com_separadores(self) -> None:
        dados, vazias = self.ler(b"A;B\n1;2\n;\n ; \n3;4\n")

        self.assertEqual(dados["A"].tolist(), ["1", "3"])
        self.assertEqual(vazias, 2)

    def test_acento_so_no_fim_do_arquivo(self) -> None:
        texto = "A;B\n" + "x;y\n" * 5000 + "TRANSFÁCIL;não\n"
        for encoding in ("utf-8-sig", "cp1252"):
            with self.subTest(encoding=encoding):
                dados, _ = self.ler(texto.encode(encoding))
                self.assertEqual(dados["A"].iloc[-1], "TRANSFÁCIL")

    def test_recusa_arquivo_com_trecho_zerado(self) -> None:
        with self.assertRaisesRegex(ValueError, "danificado"):
            self.ler(b"A;B\n1;2\n" + b"\0" * 64 + b"\n3;4\n")

    def test_texto_na_nao_vira_vazio(self) -> None:
        dados, _ = self.ler(b"A;B\nNA;NULL\n")

        self.assertEqual(dados.iloc[0].tolist(), ["NA", "NULL"])


class ResultadoCargaTest(unittest.TestCase):
    def test_resumo_e_alerta(self) -> None:
        resultado = ResultadoCarga(
            linhas_inseridas=1234,
            linhas_removidas=10,
            combinacoes_so_no_banco=32,
            total_antes=5000,
            total_depois=6000,
        )

        self.assertIn("1.234 linhas gravadas, 10 antigas substituídas", resultado.resumo())
        self.assertIn("5.000 antes, 6.000 depois", resultado.resumo())
        self.assertIn("32 combinações", resultado.alerta())
        self.assertIsNone(ResultadoCarga(linhas_inseridas=1).alerta())


if __name__ == "__main__":
    unittest.main()
