import os

import oracledb
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

from dashboard.ambiente import carregar_ambiente
from dashboard.database import first_non_empty, get_secret_value

carregar_ambiente()

_ORACLE_CLIENT_INICIADO = False
_ORACLE_ENGINE = None

WINDOWS_ORACLE_CLIENT_LIB_DIR = r"C:\oracle\instantclient_19_32"


def _get_oracle_client_lib_dir() -> str | None:
    client_lib_dir = first_non_empty(
        get_secret_value("oracle.client_lib_dir")
        or get_secret_value("ORACLE_CLIENT_LIB_DIR"),
        os.getenv("ORACLE_CLIENT_LIB_DIR"),
    )

    if (
        os.name == "nt"
        and (not client_lib_dir or not os.path.exists(client_lib_dir))
        and os.path.exists(WINDOWS_ORACLE_CLIENT_LIB_DIR)
    ):
        return WINDOWS_ORACLE_CLIENT_LIB_DIR

    return client_lib_dir


def get_oracle_config() -> dict[str, str | None]:
    return {
        "user": first_non_empty(
            get_secret_value("oracle.user") or get_secret_value("ORACLE_USER"),
            os.getenv("ORACLE_USER"),
        ),
        "password": first_non_empty(
            get_secret_value("oracle.password")
            or get_secret_value("ORACLE_PASSWORD"),
            os.getenv("ORACLE_PASSWORD"),
        ),
        "host": first_non_empty(
            get_secret_value("oracle.host") or get_secret_value("ORACLE_HOST"),
            os.getenv("ORACLE_HOST"),
        ),
        "port": first_non_empty(
            get_secret_value("oracle.port") or get_secret_value("ORACLE_PORT"),
            os.getenv("ORACLE_PORT"),
            "1521",
        ),
        "service_name": first_non_empty(
            get_secret_value("oracle.service_name")
            or get_secret_value("ORACLE_SERVICE_NAME"),
            os.getenv("ORACLE_SERVICE_NAME"),
        ),
        "client_lib_dir": _get_oracle_client_lib_dir(),
    }


def iniciar_oracle_client() -> None:
    global _ORACLE_CLIENT_INICIADO

    if _ORACLE_CLIENT_INICIADO or not oracledb.is_thin_mode():
        return

    client_lib_dir = get_oracle_config()["client_lib_dir"]

    if not client_lib_dir:
        return

    if not os.path.exists(client_lib_dir):
        raise FileNotFoundError(
            f"A pasta do Oracle Instant Client não foi encontrada: {client_lib_dir}"
        )

    client_library = "oci.dll" if os.name == "nt" else "libclntsh.so"

    client_library_path = os.path.join(
        client_lib_dir,
        client_library,
    )

    if not os.path.exists(client_library_path):
        raise FileNotFoundError(
            f"Biblioteca do Oracle Instant Client não encontrada: {client_library_path}"
        )

    oracledb.init_oracle_client(lib_dir=client_lib_dir)

    _ORACLE_CLIENT_INICIADO = True


def _validar_config_oracle(cfg: dict) -> None:
    campos_obrigatorios = [
        "user",
        "password",
        "host",
        "service_name",
    ]

    for campo in campos_obrigatorios:
        if not cfg.get(campo):
            raise ValueError(
                f"ORACLE_{campo.upper()} não foi configurado em Secrets ou variável de ambiente"
            )


def get_oracle_connection():
    iniciar_oracle_client()

    cfg = get_oracle_config()

    _validar_config_oracle(cfg)

    dsn = oracledb.makedsn(
        cfg["host"],
        int(str(cfg["port"])),
        service_name=cfg["service_name"],
    )

    return oracledb.connect(
        user=cfg["user"],
        password=cfg["password"],
        dsn=dsn,
    )


def get_oracle_engine():
    global _ORACLE_ENGINE

    if _ORACLE_ENGINE is not None:
        return _ORACLE_ENGINE

    iniciar_oracle_client()

    cfg = get_oracle_config()

    _validar_config_oracle(cfg)

    url = URL.create(
        drivername="oracle+oracledb",
        username=cfg["user"],
        password=cfg["password"],
        host=cfg["host"],
        port=int(str(cfg["port"])),
        query={
            "service_name": cfg["service_name"],
        },
    )

    _ORACLE_ENGINE = create_engine(
        url,
        pool_pre_ping=True,
    )

    return _ORACLE_ENGINE
