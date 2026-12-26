import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from dashboard import auth, dashboard_2, data
from dashboard.config import DASHBOARD_2_MENU_ITEM
from dashboard.filters import aplicar_filtros
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "app.py"

COLUNAS = ["COD_CLIETE", "NOME", "OS", "PRODUTO", "DESCRICAO", "A1_PRACA", "ABERTURA_OS", "ABA_ITEM"]
COLUNAS += ["STATUS", "ABA_DESCSE", "ABA_QUANT"]


class OcorrenciasOsTest(unittest.TestCase):
    def test_conta_so_os_encerradas_uma_vez(self) -> None:
        linhas = [
            ["1", "Cliente", "01", "P1", "Validador", "BHZ", "05/09/2026", "01", "ENCERRADO", "Troca", "1"],
            ["1", "Cliente", "01", "P1", "Validador", "BHZ", "05/09/2026", "02", "ENCERRADO", "Limpeza", "2"],
            ["1", "Cliente", "02", "P1", "Validador", "BHZ", "06/10/2026", "01", "ENCERRADO", "Troca", "1"],
            ["1", "Cliente", "03", "P1", "Validador", "BHZ", "07/10/2026", "", "ENCERRADO", "", ""],
            ["1", "Cliente", "04", "P1", "Validador", "BHZ", "08/10/2026", "01", "ORCAMENTO", "Troca", "1"],
            ["1", "Cliente", "05", "P1", "Validador", "BHZ", "08/10/2026", "01", "ANALISE", "Troca", "1"],
        ]
        with tempfile.TemporaryDirectory() as pasta:
            csv = Path(pasta) / "destboad.csv"
            pd.DataFrame(linhas, columns=COLUNAS).assign(SERVICO_EXEC="SE-01").to_csv(
                csv, index=False
            )
            with patch.object(data, "CSV_DESTBOAD_BRUTO", csv):
                ocorrencias, servicos = data.carregar_os_e_servicos()
                do_banco = pd.DataFrame(
                    {
                        "id_contrato": ["1", "COT1", "9"],
                        "origem": ["Oracle", "Oracle", "Manutenção Filial"],
                        "qtd_servico": [99, 10, 20],
                    }
                )
                with patch.object(
                    data, "carregar_base_outra_tabela", return_value=do_banco
                ):
                    com_status = data.carregar_servicos_com_status()

        self.assertEqual(data.contar_orcamentos(ocorrencias, {}), 1)
        self.assertEqual(
            com_status.groupby("status")["qtd_servico"].sum().to_dict(),
            {"ENCERRADO": 4 + 10 + 20, "ORCAMENTO": 1, "ANALISE": 1},
        )
        encerradas = {"filtro_status": ["ENCERRADO"]}
        ocorrencias = aplicar_filtros(ocorrencias, encerradas)
        servicos = aplicar_filtros(servicos, encerradas)

        por_mes = ocorrencias.groupby("data_competencia")["qtd"].sum()
        self.assertEqual(
            por_mes.to_dict(),
            {pd.Timestamp("2026-09-01"): 1, pd.Timestamp("2026-10-01"): 1},
        )
        self.assertEqual(set(ocorrencias["nome_praca"]), {"BELO HORIZONTE"})
        por_tipo = data.montar_servicos_executados_por_tipo(servicos)
        self.assertEqual(
            dict(por_tipo.itertuples(index=False)), {"Troca": 2, "Limpeza": 2}
        )


class ComparacaoTest(unittest.TestCase):
    def test_periodo_anterior_tem_a_mesma_quantidade_de_meses(self) -> None:
        for periodo, esperado in (
            (("2026-11-01", "2026-11-30"), ("2026-10-01", "2026-10-31")),
            (("2026-01-01", "2026-03-31"), ("2025-10-01", "2025-12-31")),
        ):
            anterior = dashboard_2.obter_periodo_anterior(tuple(map(pd.Timestamp, periodo)))
            self.assertEqual(anterior, tuple(map(pd.Timestamp, esperado)))

    def test_mes_em_andamento(self) -> None:
        for ultima_os, hoje, esperado in (
            ("2026-12-23", date(2026, 12, 26), "2026-12-01"),
            ("2026-11-28", date(2026, 12, 26), "2026-12-01"),
            ("2026-11-10", date(2026, 12, 26), "2026-11-01"),
        ):
            mes = dashboard_2.obter_mes_em_andamento(pd.Timestamp(ultima_os), hoje)
            self.assertEqual(mes, pd.Timestamp(esperado))

    def test_janela_acompanha_o_periodo(self) -> None:
        for periodo, primeiro, inicio in (
            (("2026-11-01", "2026-11-30"), "2020-01-01", "2025-12-01"),
            (("2025-01-01", "2026-11-30"), "2020-01-01", "2025-01-01"),
            (("2026-11-01", "2026-11-30"), "2026-09-01", "2026-09-01"),
        ):
            janela = dashboard_2.obter_janela_evolucao(
                tuple(map(pd.Timestamp, periodo)), pd.Timestamp(primeiro)
            )
            self.assertEqual(janela, (pd.Timestamp(inicio), pd.Timestamp("2026-11-01")))

    def test_media_ignora_o_mes_em_andamento(self) -> None:
        evolucao = pd.DataFrame(
            {"mes": pd.date_range("2026-10-01", periods=3, freq="MS"), "total_qtd": [10, 20, 1]}
        )
        media = dashboard_2.calcular_media_mensal(evolucao, pd.Timestamp("2026-12-01"))
        self.assertEqual(media, 15)

    def test_variacao(self) -> None:
        self.assertEqual(dashboard_2.descrever_variacao(110, 100), ("▲ 10,0%", "alta"))
        self.assertEqual(dashboard_2.descrever_variacao(75, 100), ("▼ 25,0%", "queda"))
        self.assertEqual(dashboard_2.descrever_variacao(100, 100), ("Estável", "neutra"))
        self.assertEqual(dashboard_2.descrever_variacao(5, 0)[1], "neutra")

    def test_ranking_calcula_participacao_sobre_o_total(self) -> None:
        df = pd.DataFrame({"praca": ["A", "B", "A", ""], "qtd": [1, 1, 2, 9]})
        ranking = dashboard_2.montar_ranking(df, "praca", "qtd")
        self.assertEqual(ranking["categoria"].tolist(), ["A", "B"])
        self.assertEqual(ranking["participacao"].tolist(), [75, 25])

    def test_cor_da_praca_nao_muda_com_o_filtro(self) -> None:
        historico = ["A", "B", "C", "D", "E", "F"]
        self.assertEqual(
            dashboard_2.atribuir_cores_pracas(["A", "B", "C", "D"], historico),
            {"A": 0, "B": 1, "C": 2, "D": 3},
        )
        self.assertEqual(
            dashboard_2.atribuir_cores_pracas(["F", "C", "A", "E"], historico),
            {"C": 2, "A": 0, "F": 1, "E": 3},
        )


class PaginaTest(unittest.TestCase):
    def test_pagina_abre_com_e_sem_dados_no_filtro(self) -> None:
        linhas = [
            ["1", "Cliente", str(n), "P1", "Validador", "BHZ", abertura, "01", "ENCERRADO", "Troca", "1"]
            for n, abertura in enumerate(["05/09/2024", "06/10/2024", "07/10/2024", "30/11/2024"])
        ]
        with tempfile.TemporaryDirectory() as pasta:
            csv = Path(pasta) / "destboad.csv"
            pd.DataFrame(linhas, columns=COLUNAS).assign(SERVICO_EXEC="SE-01").to_csv(
                csv, index=False
            )
            with (
                patch.dict(os.environ, {"DASHBOARD_AUTH_SECRET": "segredo do teste"}),
                patch.object(data, "CSV_DESTBOAD_BRUTO", csv),
                patch("dashboard.data.carregar_base", return_value=pd.DataFrame()),
            ):
                app = AppTest.from_file(str(APP), default_timeout=60)
                app.session_state[auth.AUTH_SESSION_TOKEN_KEY] = auth._criar_token_login("admin")
                app.session_state["pagina_atual"] = DASHBOARD_2_MENU_ITEM
                app.run()
                self.assertEqual([erro.value for erro in app.exception], [])
                textos = " ".join(item.value for item in app.markdown)
                self.assertIn("▼ 50,0% vs. Out/24 (2)", textos)
                self.assertIn("Belo Horizonte", textos)

                status = next(m for m in app.multiselect if m.label == "Status da OS")
                status.set_value(["ANALISE"]).run()
                self.assertEqual([erro.value for erro in app.exception], [])


if __name__ == "__main__":
    unittest.main()
