import os

import oracledb
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

try:
    import streamlit as st
    from streamlit.errors import StreamlitSecretNotFoundError
except ImportError:
    st = None

load_dotenv()

_ORACLE_CLIENT_INICIADO = False
_ORACLE_ENGINE = None

WINDOWS_ORACLE_CLIENT_LIB_DIR = r"C:\oracle\instantclient_19_32"


def _get_secret_value(path: str) -> str | None:
    if st is None:
        return None

    parts = path.split(".")

    try:
        current = st.secrets

        for part in parts:
            current = current[part]

        return str(current)

    except (KeyError, TypeError, StreamlitSecretNotFoundError):
        return None


def _first_non_empty(*values: str | None) -> str | None:
    for value in values:
        if value is None:
            continue

        text = str(value).strip()

        if text:
            return text

    return None


def _get_oracle_client_lib_dir() -> str | None:
    client_lib_dir = _first_non_empty(
        _get_secret_value("oracle.client_lib_dir")
        or _get_secret_value("ORACLE_CLIENT_LIB_DIR"),
        os.getenv("ORACLE_CLIENT_LIB_DIR"),
    )

    if (
        os.name == "nt"
        and (not client_lib_dir or not os.path.exists(client_lib_dir))
        and os.path.exists(WINDOWS_ORACLE_CLIENT_LIB_DIR)
    ):
        return WINDOWS_ORACLE_CLIENT_LIB_DIR

    return client_lib_dir


def _get_oracle_config() -> dict[str, str | None]:
    return {
        "user": _first_non_empty(
            _get_secret_value("oracle.user") or _get_secret_value("ORACLE_USER"),
            os.getenv("ORACLE_USER"),
        ),
        "password": _first_non_empty(
            _get_secret_value("oracle.password")
            or _get_secret_value("ORACLE_PASSWORD"),
            os.getenv("ORACLE_PASSWORD"),
        ),
        "host": _first_non_empty(
            _get_secret_value("oracle.host") or _get_secret_value("ORACLE_HOST"),
            os.getenv("ORACLE_HOST"),
        ),
        "port": _first_non_empty(
            _get_secret_value("oracle.port") or _get_secret_value("ORACLE_PORT"),
            os.getenv("ORACLE_PORT"),
            "1521",
        ),
        "service_name": _first_non_empty(
            _get_secret_value("oracle.service_name")
            or _get_secret_value("ORACLE_SERVICE_NAME"),
            os.getenv("ORACLE_SERVICE_NAME"),
        ),
        "client_lib_dir": _get_oracle_client_lib_dir(),
    }


def iniciar_oracle_client() -> None:
    global _ORACLE_CLIENT_INICIADO

    if _ORACLE_CLIENT_INICIADO or not oracledb.is_thin_mode():
        return

    client_lib_dir = _get_oracle_config()["client_lib_dir"]

    if not client_lib_dir:
        return

    if not os.path.exists(client_lib_dir):
        raise FileNotFoundError(
            f"A pasta do Oracle Instant Client nao foi encontrada: {client_lib_dir}"
        )

    client_library = "oci.dll" if os.name == "nt" else "libclntsh.so"

    client_library_path = os.path.join(
        client_lib_dir,
        client_library,
    )

    if not os.path.exists(client_library_path):
        raise FileNotFoundError(
            f"Biblioteca do Oracle Instant Client nao encontrada: {client_library_path}"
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
                f"ORACLE_{campo.upper()} nao foi configurado em Secrets ou variavel de ambiente"
            )


def get_oracle_connection():
    iniciar_oracle_client()

    cfg = _get_oracle_config()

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

    cfg = _get_oracle_config()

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