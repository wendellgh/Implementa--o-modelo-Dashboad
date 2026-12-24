import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from dashboard import data
from dashboard.filters import aplicar_filtros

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


if __name__ == "__main__":
    unittest.main()
