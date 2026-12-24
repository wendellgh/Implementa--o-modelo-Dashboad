import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from Oracle import repositorio_oracle
from Oracle.arquivo_destboad import (
    ArquivoDestboadError,
    gravar_csv_atomico,
    ler_csv_destboad,
)


class ArquivoDestboadTest(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.caminho = self.pasta / "destboad.csv"

    def test_gravacao_interrompida_mantem_o_arquivo_anterior(self) -> None:
        gravar_csv_atomico(pd.DataFrame({"OS": ["1"]}), self.caminho)
        anterior = self.caminho.read_bytes()

        with (
            patch.object(pd.DataFrame, "to_csv", side_effect=OSError("disco cheio")),
            self.assertRaises(OSError),
        ):
            gravar_csv_atomico(pd.DataFrame({"OS": ["2"]}), self.caminho)

        self.assertEqual(self.caminho.read_bytes(), anterior)
        self.assertEqual([item.name for item in self.pasta.iterdir()], ["destboad.csv"])

    def test_recusa_arquivo_com_trecho_zerado(self) -> None:
        self.caminho.write_bytes(b"OS,NOME\n1,A\n" + b"\0" * 512 + b"\n3,C\n")

        with self.assertRaisesRegex(ArquivoDestboadError, "danificado"):
            ler_csv_destboad(self.caminho)

    def test_aceita_virgula_e_ponto_e_virgula(self) -> None:
        for separador in (",", ";"):
            with self.subTest(separador=separador):
                self.caminho.write_text(
                    f"OS{separador}NOME\n001{separador}NA\n",
                    encoding="utf-8",
                )
                self.assertEqual(
                    ler_csv_destboad(self.caminho).iloc[0].tolist(),
                    ["001", "NA"],
                )


class AtualizarDestboadTest(ArquivoDestboadTest):
    def atualizar(self, novos: pd.DataFrame, data_inicio: date | None = None):
        with patch.object(
            repositorio_oracle,
            "consultar_destboad_dataframe",
            return_value=novos,
        ):
            return repositorio_oracle.atualizar_destboad_csv(self.caminho, data_inicio)

    def test_consulta_com_filtro_preserva_os_antigas(self) -> None:
        self.atualizar(
            pd.DataFrame(
                {
                    "OS": ["1", "2", "3"],
                    "ABERTURA_OS": ["10/01/2025", "05/03/2026", "sem data"],
                    "STATUS": ["FECHADA", "ABERTA", "ABERTA"],
                }
            )
        )

        resultado = self.atualizar(
            pd.DataFrame(
                {
                    "OS": ["2", "4"],
                    "ABERTURA_OS": ["05/03/2026", "06/03/2026"],
                    "STATUS": ["FECHADA", "ABERTA"],
                }
            ),
            date(2026, 3, 1),
        )

        salvo = ler_csv_destboad(self.caminho).set_index("OS")["STATUS"].to_dict()
        self.assertEqual(
            salvo,
            {"1": "FECHADA", "3": "ABERTA", "2": "FECHADA", "4": "ABERTA"},
        )
        self.assertEqual(resultado.registros_consultados, 2)

    def test_filtro_sem_base_completa_e_recusado(self) -> None:
        with self.assertRaisesRegex(ArquivoDestboadError, "sem o filtro"):
            self.atualizar(
                pd.DataFrame({"OS": ["1"], "ABERTURA_OS": ["01/01/2026"]}),
                date(2026, 1, 1),
            )

    def test_consulta_vazia_nao_apaga_o_arquivo(self) -> None:
        self.atualizar(pd.DataFrame({"OS": ["1"], "ABERTURA_OS": ["01/01/2026"]}))
        anterior = self.caminho.read_bytes()

        with self.assertRaisesRegex(ArquivoDestboadError, "nenhuma OS"):
            self.atualizar(pd.DataFrame({"OS": [], "ABERTURA_OS": []}))

        self.assertEqual(self.caminho.read_bytes(), anterior)


class ValidarSelectTest(unittest.TestCase):
    def test_bloqueia_comandos_de_escrita(self) -> None:
        for sql in (
            "delete from x",
            "select 1 from dual; drop table x",
            "select 1 from dual;\nUPDATE x set a = 1",
        ):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                repositorio_oracle.validar_select(sql)

    def test_aceita_nomes_que_contem_um_comando(self) -> None:
        repositorio_oracle.validar_select("SELECT data_update, created_by FROM os")


if __name__ == "__main__":
    unittest.main()
