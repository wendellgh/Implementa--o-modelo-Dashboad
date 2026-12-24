import os
import threading
from functools import lru_cache

import streamlit as st
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.exc import ArgumentError
from streamlit.errors import StreamlitSecretNotFoundError

from dashboard.ambiente import carregar_ambiente
from dashboard.config import DB_SETTINGS

carregar_ambiente()

HOSTS_DO_DOCKER = frozenset({"postgres", "host.docker.internal"})
HOSTS_LOCAIS = frozenset({"localhost", "127.0.0.1", "::1"}) | HOSTS_DO_DOCKER
DESTINO_LOCAL = "local"
DESTINO_NEON = "neon"
TEMPO_LIMITE_CONEXAO_SEGUNDOS = 15
RECICLAR_CONEXAO_SEGUNDOS = 1800

_ddl_aplicado: set[tuple[str, str]] = set()
_ddl_lock = threading.Lock()


class ConfiguracaoBancoError(ValueError):
    """A configuração não permite decidir com segurança em qual banco conectar."""


def get_secret_value(path: str) -> str | None:
    parts = path.split(".")
    try:
        current = st.secrets
        for part in parts:
            current = current[part]
        return str(current)
    except (KeyError, TypeError, StreamlitSecretNotFoundError):
        return None


def first_non_empty(*values: str | None) -> str | None:
    for value in values:
        if value is None:
            continue
        texto = str(value).strip()
        if texto:
            return texto
    return None


def _normalize_database_url(url: str) -> str:
    trimmed = url.strip()
    if trimmed.startswith("postgres://"):
        return "postgresql://" + trimmed[len("postgres://") :]
    if trimmed.startswith("postgresql+psycopg://"):
        return "postgresql+psycopg2://" + trimmed[len("postgresql+psycopg://") :]
    if trimmed.startswith("postgresql://"):
        return "postgresql+psycopg2://" + trimmed[len("postgresql://") :]
    return trimmed


def _host_da_url(url: str) -> str:
    try:
        return str(make_url(url).host or "").lower()
    except ArgumentError:
        return ""


def _is_local_db_host(host: str | None) -> bool:
    return str(host or "").strip().lower() in HOSTS_LOCAIS


def _is_neon_host(host: str | None) -> bool:
    return str(host or "").strip().lower().endswith("neon.tech")


def _get_db_target() -> str | None:
    destino = first_non_empty(get_secret_value("DB_TARGET"), os.getenv("DB_TARGET"))
    if destino is None:
        return None

    destino = destino.lower()
    if destino not in {DESTINO_LOCAL, DESTINO_NEON}:
        raise ConfiguracaoBancoError(
            f"DB_TARGET inválido: '{destino}'. Use 'local' ou 'neon'."
        )
    return destino


def _get_database_urls() -> list[tuple[str, bool]]:
    """URLs em ordem de prioridade; o segundo valor marca as variáveis do Neon."""
    candidatas = [
        (get_secret_value("database.url") or get_secret_value("DATABASE_URL"), False),
        (get_secret_value("database.neon_url"), True),
        (get_secret_value("database.neon_database_url"), True),
        (get_secret_value("NEON_DATABASE_URL"), True),
        (get_secret_value("connections.postgresql.url"), False),
        (get_secret_value("connections.db.url"), False),
        (os.getenv("DATABASE_URL"), False),
        (os.getenv("NEON_DATABASE_URL"), True),
    ]
    return [
        (_normalize_database_url(url), variavel_neon)
        for url, variavel_neon in candidatas
        if url and url.strip()
    ]


def _get_db_parts() -> dict[str, str | None]:
    return {
        "usuario": first_non_empty(
            get_secret_value("database.user")
            or get_secret_value("DB_USER"),
            get_secret_value("connections.postgresql.user"),
            get_secret_value("connections.postgresql.username"),
            get_secret_value("connections.db.user"),
            get_secret_value("connections.db.username"),
            os.getenv("DB_USER"),
            DB_SETTINGS["usuario"],
        ),
        "senha": first_non_empty(
            get_secret_value("database.password")
            or get_secret_value("DB_PASSWORD"),
            get_secret_value("connections.postgresql.password"),
            get_secret_value("connections.db.password"),
            os.getenv("DB_PASSWORD"),
            DB_SETTINGS["senha"],
        ),
        "host": first_non_empty(
            get_secret_value("database.host")
            or get_secret_value("DB_HOST"),
            get_secret_value("connections.postgresql.host"),
            get_secret_value("connections.db.host"),
            os.getenv("DB_HOST"),
            DB_SETTINGS["host"],
        ),
        "porta": first_non_empty(
            get_secret_value("database.port")
            or get_secret_value("DB_PORT"),
            get_secret_value("connections.postgresql.port"),
            get_secret_value("connections.db.port"),
            os.getenv("DB_PORT"),
            DB_SETTINGS["porta"],
        ),
        "banco": first_non_empty(
            get_secret_value("database.name")
            or get_secret_value("DB_NAME"),
            get_secret_value("connections.postgresql.database"),
            get_secret_value("connections.postgresql.dbname"),
            get_secret_value("connections.db.database"),
            get_secret_value("connections.db.dbname"),
            os.getenv("DB_NAME"),
            DB_SETTINGS["banco"],
        ),
        "sslmode": first_non_empty(
            get_secret_value("database.sslmode")
            or get_secret_value("DB_SSLMODE"),
            get_secret_value("connections.postgresql.sslmode"),
            get_secret_value("connections.postgresql.query.sslmode"),
            get_secret_value("connections.db.sslmode"),
            get_secret_value("connections.db.query.sslmode"),
            os.getenv("DB_SSLMODE"),
        ),
    }


def _get_local_db_config() -> dict[str, str | None]:
    for url, variavel_neon in _get_database_urls():
        if not variavel_neon and _is_local_db_host(_host_da_url(url)):
            return {"database_url": url}

    partes = _get_db_parts()
    # No Docker, DB_HOST aponta para o servico "postgres", e o "localhost" de
    # LOCAL_DATABASE_URL seria o proprio container do app.
    if str(partes["host"]).lower() in HOSTS_DO_DOCKER:
        return partes

    url_local = first_non_empty(os.getenv("LOCAL_DATABASE_URL"))
    if url_local and _is_local_db_host(_host_da_url(url_local)):
        return {"database_url": _normalize_database_url(url_local)}

    if _is_local_db_host(partes["host"]):
        return partes
    return {**DB_SETTINGS, "sslmode": None}


def _get_neon_db_config() -> dict[str, str | None]:
    for url, _ in _get_database_urls():
        if _is_neon_host(_host_da_url(url)):
            return {"database_url": url}

    partes = _get_db_parts()
    if _is_neon_host(partes["host"]):
        return partes

    raise ConfiguracaoBancoError(
        "DB_TARGET=neon, mas nenhum endereço do Neon foi configurado. "
        "Preencha NEON_DATABASE_URL no .env."
    )


def _get_db_config() -> dict[str, str | None]:
    """Decide o banco de destino.

    Com DB_TARGET definido, só aceita endereços daquele destino. Sem ele (caso do
    Streamlit Cloud), vale a primeira URL configurada e, na falta dela, DB_*.
    """
    destino = _get_db_target()
    if destino == DESTINO_LOCAL:
        return _get_local_db_config()
    if destino == DESTINO_NEON:
        return _get_neon_db_config()

    urls = _get_database_urls()
    if urls:
        return {"database_url": urls[0][0]}
    return _get_db_parts()


def get_db_target_label() -> str:
    try:
        cfg = _get_db_config()
    except ConfiguracaoBancoError:
        return "configuracao-invalida"

    if cfg.get("database_url"):
        try:
            parsed = make_url(str(cfg["database_url"]))
            host = parsed.host or "host-indefinido"
            port = f":{parsed.port}" if parsed.port else ""
            database = parsed.database or "db-indefinido"
            return f"{host}{port}/{database}"
        except ArgumentError:
            return "url-invalida"

    return f"{cfg.get('host')}:{cfg.get('porta')}/{cfg.get('banco')}"


def get_db_target_kind() -> str:
    try:
        cfg = _get_db_config()
        url = cfg.get("database_url")
        host = str(make_url(str(url)).host or "") if url else str(cfg.get("host") or "")
    except (ConfiguracaoBancoError, ArgumentError):
        return "unknown"

    if _is_neon_host(host):
        return "neon"
    if _is_local_db_host(host):
        return "local"
    return "remote"


def get_db_target_info() -> dict[str, str]:
    kind = get_db_target_kind()
    titles = {
        "neon": "Neon ativo",
        "local": "Banco local",
        "remote": "Banco remoto",
        "unknown": "Banco indefinido",
    }
    return {
        "kind": kind,
        "title": titles.get(kind, "Banco"),
        "label": get_db_target_label(),
    }


def get_db_diagnostics() -> dict[str, object]:
    return {
        "DB_TARGET": first_non_empty(get_secret_value("DB_TARGET"), os.getenv("DB_TARGET")),
        "secret_DATABASE_URL": bool(first_non_empty(get_secret_value("DATABASE_URL"), get_secret_value("database.url"))),
        "secret_NEON_DATABASE_URL": bool(first_non_empty(get_secret_value("NEON_DATABASE_URL"), get_secret_value("database.neon_url"), get_secret_value("database.neon_database_url"))),
        "secret_DB_HOST": bool(get_secret_value("DB_HOST") or get_secret_value("database.host")),
        "secret_connections_postgresql_host": bool(get_secret_value("connections.postgresql.host")),
        "env_DATABASE_URL": bool(os.getenv("DATABASE_URL")),
        "env_NEON_DATABASE_URL": bool(os.getenv("NEON_DATABASE_URL")),
        "env_DB_HOST": bool(os.getenv("DB_HOST")),
    }


@lru_cache(maxsize=4)
def _criar_engine(url: URL, sslmode: str | None) -> Engine:
    connect_args: dict[str, object] = {
        "connect_timeout": TEMPO_LIMITE_CONEXAO_SEGUNDOS,
    }
    if sslmode:
        connect_args["sslmode"] = sslmode

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=RECICLAR_CONEXAO_SEGUNDOS,
        connect_args=connect_args,
    )


def get_engine() -> Engine:
    """Devolve o mesmo engine (e o mesmo pool de conexões) para cada destino."""
    cfg = _get_db_config()

    if cfg.get("database_url"):
        return _criar_engine(make_url(str(cfg["database_url"])), None)

    url = URL.create(
        drivername="postgresql+psycopg2",
        username=str(cfg["usuario"]),
        password=str(cfg["senha"]),
        host=str(cfg["host"]),
        port=int(str(cfg["porta"])),
        database=str(cfg["banco"]),
    )
    sslmode = cfg.get("sslmode")
    if _is_local_db_host(cfg.get("host")):
        sslmode = None
    return _criar_engine(url, sslmode)


def garantir_ddl(identificador: str, sql: str) -> None:
    """Executa um DDL idempotente uma única vez por banco neste processo.

    ALTER/CREATE a cada leitura pede um bloqueio exclusivo da tabela e faz a
    consulta esperar por qualquer carga em andamento.
    """
    engine = get_engine()
    chave = (engine.url.render_as_string(hide_password=True), identificador)
    if chave in _ddl_aplicado:
        return

    with _ddl_lock:
        if chave in _ddl_aplicado:
            return
        with engine.begin() as conn:
            conn.execute(text(sql))
        _ddl_aplicado.add(chave)
