import unittest
from unittest.mock import patch

import pandas as pd
from dashboard.tables import _estilizar_dataframe
from pandas.io.formats.style import Styler


@patch("dashboard.tables.tema_claro_ativo", return_value=True)
class TabelaNoTemaClaroTest(unittest.TestCase):
    def test_tabela_grande_aparece_sem_estilo_em_vez_de_dar_erro(self, _) -> None:
        limite = pd.get_option("styler.render.max_elements")
        grande = pd.DataFrame({"qtd": range(limite + 1)})

        self.assertIs(_estilizar_dataframe(grande), grande)
        self.assertIsInstance(_estilizar_dataframe(grande.head(10)), Styler)


if __name__ == "__main__":
    unittest.main()
