import argparse
import sys
from pathlib import Path

ARQUIVO_CSV = Path(__file__).with_name("bsa_serv_exce.csv")
PYTHON_DIR = Path(__file__).resolve().parents[1] / "Python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from dashboard.database import get_db_target_label
from Oracle.servicos_executados_pipeline import carregar_servicos_executados_csv


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Importa bsa_serv_exce.csv para servicos_executados. "
            "Por padrao, acrescenta somente registros ausentes no banco."
        )
    )
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument(
        "--adicionar-dados",
        "--adicionar_dados",
        "--append",
        dest="append",
        action="store_true",
        help=(
            "Insere somente as combinacoes que ainda nao existem no banco. Este ja "
            "e o padrao; mantenha para deixar a intencao explicita."
        ),
    )
    modo.add_argument(
        "--replace-periods",
        action="store_true",
        help=(
            "Substitui os meses presentes no CSV, apenas nas linhas desta mesma "
            "origem. Os dados do Oracle nos mesmos meses sao preservados."
        ),
    )
    modo.add_argument(
        "--replace-table",
        action="store_true",
        help="Apaga a tabela inteira antes de importar, inclusive os dados do Oracle.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    print(f"Destino: {get_db_target_label()}")
    resultado = carregar_servicos_executados_csv(
        ARQUIVO_CSV,
        substituir_tabela=args.replace_table,
        substituir_periodos_csv=args.replace_periods,
    )
    print(resultado.resumo())
    if resultado.alerta():
        print(f"Atencao: {resultado.alerta()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
