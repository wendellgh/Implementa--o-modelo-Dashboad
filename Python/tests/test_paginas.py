import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from dashboard import auth
from dashboard.config import ORACLE_DESTBOAD_MENU_ITEM
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "app.py"


class AcessoAsPaginasTest(unittest.TestCase):
    def setUp(self) -> None:
        for contexto in (
            patch.dict(os.environ, {"DASHBOARD_AUTH_SECRET": "segredo do teste"}),
            patch("dashboard.data.carregar_base", return_value=pd.DataFrame()),
            patch(
                "Oracle.servicos_executados_pipeline.obter_ultima_competencia_servicos",
                return_value=None,
            ),
        ):
            contexto.start()
            self.addCleanup(contexto.stop)

    def abrir(self, pagina: str, usuario: str = "admin") -> AppTest:
        app = AppTest.from_file(str(APP), default_timeout=60)
        app.session_state[auth.AUTH_SESSION_TOKEN_KEY] = auth._criar_token_login(usuario)
        app.session_state["pagina_atual"] = pagina
        app.run()
        self.assertEqual([erro.value for erro in app.exception], [])
        return app

    def botao(self, app: AppTest, rotulo: str):
        return next(botao for botao in app.main.button if botao.label == rotulo)

    def test_base_vazia_indica_a_tela_de_carga(self) -> None:
        app = self.abrir("Dashboard")
        self.assertIn(ORACLE_DESTBOAD_MENU_ITEM, app.warning[0].value)

        app = self.abrir(ORACLE_DESTBOAD_MENU_ITEM)
        self.assertFalse(self.botao(app, "Consultar Oracle").disabled)

    def test_usuario_comum_nao_abre_a_tela_de_carga(self) -> None:
        app = self.abrir(ORACLE_DESTBOAD_MENU_ITEM, usuario="usuario")

        self.assertEqual(app.session_state["pagina_atual"], "Dashboard")
        self.assertNotIn("Consultar Oracle", [botao.label for botao in app.main.button])

    def test_apagar_a_tabela_inteira_exige_confirmacao(self) -> None:
        app = self.abrir(ORACLE_DESTBOAD_MENU_ITEM)

        app.radio(key="modo_carga_oracle").set_value("Substituir a tabela inteira").run()
        self.assertTrue(self.botao(app, "Consultar Oracle").disabled)

        app.checkbox(key="confirmar_tabela_oracle").check().run()
        self.assertFalse(self.botao(app, "Consultar Oracle").disabled)

    def test_csv_oracle_danificado_mostra_so_a_orientacao(self) -> None:
        with tempfile.TemporaryDirectory() as pasta:
            csv = Path(pasta) / "destboad.csv"
            csv.write_bytes(b"OS,PRODUTO\n01,EQ1\n" + b"\0" * 64)
            with (
                patch("dashboard.data.CSV_DESTBOAD_BRUTO", csv),
                patch("dashboard.analise_falhas.CSV_DESTBOAD_BRUTO", csv),
            ):
                app = self.abrir("Análise de Falhas")

        self.assertIn("danificado", app.error[0].value)
        self.assertIn("Atualizar Oracle", app.info[0].value)
        self.assertFalse(self.botao(app, "Atualizar Oracle").disabled)


if __name__ == "__main__":
    unittest.main()
