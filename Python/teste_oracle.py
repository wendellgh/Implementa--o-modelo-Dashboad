"""Testa a conexão com o Oracle usando a mesma configuração do dashboard.

Uso: python Python/teste_oracle.py
"""

import json

import oracledb

from Oracle.conexao_oracle import get_oracle_config
from Oracle.repositorio_oracle import consultar_oracle_json

QUERY_TESTE = """
SELECT *
FROM "SIGA"."DESTBOAD"
WHERE ROWNUM <= 5
"""


def main() -> int:
    config = get_oracle_config()
    print("Testando a conexão com:")
    print(f"  Host:    {config['host']}:{config['port']}")
    print(f"  Serviço: {config['service_name']}")
    print(f"  Usuário: {config['user']}")
    print(f"  Oracle Client: {config['client_lib_dir'] or 'não configurado'}")

    try:
        registros = consultar_oracle_json(QUERY_TESTE)
    # Script de diagnostico: relata qualquer falha retornada pelo Oracle.
    except Exception as erro:  # noqa: BLE001
        print(f"\nFalha na consulta: {type(erro).__name__}: {erro}")
        return 1

    print(f"  Modo:    {'thin' if oracledb.is_thin_mode() else 'thick'}")
    print(f"\nConsulta concluída. Registros retornados: {len(registros)}")
    print(json.dumps(registros, indent=4, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
