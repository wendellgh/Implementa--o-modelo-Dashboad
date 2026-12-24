"""Carrega as variáveis de ambiente do projeto, sempre na mesma ordem."""

from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

PYTHON_DIR = Path(__file__).resolve().parents[1]
RAIZ_PROJETO = PYTHON_DIR.parent


@lru_cache(maxsize=1)
def carregar_ambiente() -> None:
    """Lê o .env da raiz e usa o Python/.env apenas para o que faltar.

    Variáveis já definidas no processo (Docker, terminal) sempre prevalecem.
    Todos os módulos devem chamar esta função em vez de ``load_dotenv()``: sem
    caminho, a biblioteca procura o arquivo mais próximo de quem chamou, e o
    banco de destino passa a depender da ordem dos imports.
    """
    for caminho in (RAIZ_PROJETO / ".env", PYTHON_DIR / ".env"):
        load_dotenv(caminho, override=False)
