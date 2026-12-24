import os
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import streamlit as st
from dashboard import auth
from dashboard.filters import NAVIGATION_GROUPS
from streamlit.testing.v1 import AppTest

from tests.apoio import BancoTemporarioTest

APP = Path(__file__).resolve().parents[1] / "app.py"
MESES = (date(2026, 9, 1), date(2026, 10, 1))


class PaginasComDadosTest(BancoTemporarioTest):
    def setUp(self) -> None:
        super().setUp()
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        csv_oracle = Path(pasta.name) / "destboad.csv"
        self.gravar_dados(csv_oracle)

        for contexto in (
            patch.dict(os.environ, {"DASHBOARD_AUTH_SECRET": "segredo do teste"}),
            patch("dashboard.data.CSV_DESTBOAD_BRUTO", csv_oracle),
            patch("dashboard.analise_falhas.CSV_DESTBOAD_BRUTO", csv_oracle),
        ):
            contexto.start()
            self.addCleanup(contexto.stop)
        st.cache_data.clear()
        st.cache_resource.clear()

    def gravar_dados(self, csv_oracle: Path) -> None:
        self.gravar(
            "base_historica_manutencao",
            pd.DataFrame(
                [
                    {
                        "data_ref": mes,
                        "data_competencia": mes,
                        "id_contrato": "COT1",
                        "contrato": "Transfacil",
                        "id_operadora": "OP27",
                        "operadora": "Transfácil",
                        "cod_equipamento": equipamento,
                        "equipamento": equipamento,
                        "frota": 100,
                        "qtd": 5,
                        "percentual": 5,
                    }
                    for mes in MESES
                    for equipamento in ("ATM", "CCIT")
                ]
            ),
        )
        self.gravar(
            "servicos_executados",
            pd.DataFrame(
                [
                    {
                        "DATA": f"{mes:%d/%m/%Y}",
                        "DATA_COMPETENCIA": mes,
                        "ID_CONTRATO": "000059",
                        "CONTRATO": "Transfacil",
                        "ID_EQUIPAMENTO": "EQ1",
                        "EQUIPAMENTO": "ATM",
                        "ID_OPERADORA": "000059",
                        "OPERADORA": "Transfácil",
                        "ID_SERVICO_EXECUTADO": "SE-01",
                        "SERVIC_EXECUTADO": "Troca",
                        "QTD_SERVICO": "3",
                        "PRACA": "BHZ",
                    }
                    for mes in MESES
                ]
            ),
        )
        pd.DataFrame(
            [
                {
                    "COD_CLIETE": "000059",
                    "NOME": "Transfacil",
                    "OS": f"0{numero}",
                    "PRODUTO": "EQ1",
                    "DESCRICAO": "ATM",
                    "A1_PRACA": "BHZ",
                    "ABERTURA_OS": f"{mes:%d/%m/%Y}",
                    "FECHAMENTO_OS": f"{mes:%d/%m/%Y}",
                    "MES": f"{mes:%m}",
                    "ANO": f"{mes:%Y}",
                    "ABA_ITEM": "01",
                    "STATUS": "ENCERRADO",
                    "SERVICO_EXEC": "SE-01",
                    "ABA_DESCSE": "Troca",
                    "ABA_QUANT": "1",
                    "DEF_RECLAMADO": "DR-11",
                    "MOTIVO": "Não liga",
                    "DEF_ENCONTRADO": "DE-125",
                    "AAG_DESCRI": "Não liga",
                }
                for numero, mes in enumerate(MESES, start=1)
            ]
        ).to_csv(csv_oracle, index=False, encoding="utf-8-sig")

    def test_todas_as_paginas_abrem_nos_dois_temas(self) -> None:
        paginas = [pagina for _, itens in NAVIGATION_GROUPS for _, pagina in itens]
        for pagina in paginas:
            for tema_claro in (False, True):
                with self.subTest(pagina=pagina, tema_claro=tema_claro):
                    app = AppTest.from_file(str(APP), default_timeout=60)
                    app.session_state[auth.AUTH_SESSION_TOKEN_KEY] = auth._criar_token_login(
                        "admin"
                    )
                    app.session_state["pagina_atual"] = pagina
                    app.session_state["tema_claro_ativo"] = tema_claro
                    app.run()

                    self.assertEqual([erro.value for erro in app.exception], [])
                    self.assertEqual([erro.value for erro in app.error], [])
                    self.assertEqual(app.session_state["pagina_atual"], pagina)
