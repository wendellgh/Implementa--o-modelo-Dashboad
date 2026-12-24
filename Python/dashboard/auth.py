import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from typing import Any

import streamlit as st

from dashboard.ambiente import carregar_ambiente
from dashboard.config import PERFIL_ADMIN, USUARIOS_APP
from dashboard.database import first_non_empty, get_secret_value
from dashboard.senhas import gerar_hash_senha, verificar_senha

carregar_ambiente()

USUARIO_LOGADO_KEY = "usuario_logado"
AUTH_SESSION_TOKEN_KEY = "auth_session_token"
AUTH_CLEAR_BROWSER_FLAG_KEY = "auth_clear_browser_storage"
AUTH_IGNORAR_COOKIE_KEY = "auth_ignorar_cookie"
AUTH_COOKIE_KEY = "tacom_dashboard_auth_token"
AUTH_TOKEN_TTL_HOURS = 12
PERFIS_ADMIN = {PERFIL_ADMIN, "adm"}

logger = logging.getLogger(__name__)


def _normalizar_usuario(usuario: str) -> str:
    return usuario.strip().lower()


def _dados_publicos_usuario(usuario: str, dados_usuario: dict[str, Any]) -> dict[str, Any]:
    return {
        "usuario": usuario,
        "nome": str(dados_usuario.get("nome") or usuario),
        "perfil": str(dados_usuario.get("perfil") or ""),
        "prioridade": int(dados_usuario.get("prioridade") or 0),
    }


def _base64url_encode(valor: bytes) -> str:
    return base64.urlsafe_b64encode(valor).decode("ascii").rstrip("=")


def _base64url_decode(valor: str) -> bytes:
    padding = "=" * (-len(valor) % 4)
    return base64.urlsafe_b64decode(f"{valor}{padding}".encode("ascii"))


def _obter_configuracao(nome: str) -> str | None:
    return first_non_empty(get_secret_value(nome), os.getenv(nome))


def _hash_senha_configurado(usuario: str) -> str | None:
    return _obter_configuracao(f"DASHBOARD_SENHA_HASH_{usuario.upper()}")


def _hash_senha(usuario: str) -> str:
    """Hash do .env/secrets quando existir; senão, o da senha inicial."""
    return _hash_senha_configurado(usuario) or str(
        USUARIOS_APP[usuario].get("senha_hash") or ""
    )


def usuarios_com_senha_inicial() -> list[str]:
    return [usuario for usuario in USUARIOS_APP if not _hash_senha_configurado(usuario)]


@st.cache_resource(show_spinner=False)
def _segredo_temporario() -> bytes:
    return secrets.token_bytes(32)


@st.cache_resource(show_spinner=False)
def _hash_para_usuario_inexistente() -> str:
    return gerar_hash_senha(secrets.token_hex(16))


def _auth_secret() -> bytes:
    """Chave que assina o cookie de login.

    Sem DASHBOARD_AUTH_SECRET, sorteia uma chave que vale até o app reiniciar.
    Ela nunca pode ser derivada de algo que está no repositório: quem lê o código
    conseguiria assinar um cookie de administrador.
    """
    configurado = _obter_configuracao("DASHBOARD_AUTH_SECRET")
    return configurado.encode("utf-8") if configurado else _segredo_temporario()


def _token_ttl_segundos() -> int:
    ttl_horas = _obter_configuracao("DASHBOARD_AUTH_TTL_HOURS")
    if not ttl_horas:
        return AUTH_TOKEN_TTL_HOURS * 60 * 60

    try:
        return max(1, int(float(ttl_horas) * 60 * 60))
    except ValueError:
        return AUTH_TOKEN_TTL_HOURS * 60 * 60


def _assinar(conteudo: str) -> str:
    return _base64url_encode(
        hmac.new(_auth_secret(), conteudo.encode("utf-8"), hashlib.sha256).digest()
    )


def _textos_iguais(recebido: str, esperado: str) -> bool:
    # compare_digest so aceita str ASCII; em bytes, qualquer caractere e valido.
    return hmac.compare_digest(recebido.encode("utf-8"), esperado.encode("utf-8"))


def _fingerprint_senha(usuario: str) -> str:
    """Muda quando a senha muda, o que invalida os logins antigos."""
    return _assinar(f"senha:{usuario}:{_hash_senha(usuario)}")


def _criar_token_login(usuario: str) -> str:
    payload = {
        "usuario": usuario,
        "exp": int(time.time()) + _token_ttl_segundos(),
        "senha_fp": _fingerprint_senha(usuario),
    }
    payload_json = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    payload_b64 = _base64url_encode(payload_json)
    return f"{payload_b64}.{_assinar(payload_b64)}"


def _validar_token_login(token: object) -> dict[str, Any] | None:
    if not isinstance(token, str) or "." not in token:
        return None

    payload_b64, assinatura = token.split(".", 1)
    if not _textos_iguais(assinatura, _assinar(payload_b64)):
        return None

    try:
        payload = json.loads(_base64url_decode(payload_b64).decode("utf-8"))
    except ValueError:
        return None

    usuario = _normalizar_usuario(str(payload.get("usuario") or ""))
    dados_usuario = USUARIOS_APP.get(usuario)
    if not dados_usuario:
        return None

    if int(payload.get("exp") or 0) < int(time.time()):
        return None

    if not _textos_iguais(
        str(payload.get("senha_fp") or ""),
        _fingerprint_senha(usuario),
    ):
        return None

    return _dados_publicos_usuario(usuario, dados_usuario)


def _gravar_cookie(valor: str, duracao_segundos: int) -> None:
    atributos = f"Max-Age={duracao_segundos}; Path=/; SameSite=Lax"
    st.html(
        f"""
        <script>
        document.cookie = {json.dumps(AUTH_COOKIE_KEY)} + "="
            + encodeURIComponent({json.dumps(valor)})
            + "; {atributos}"
            + (window.location.protocol === "https:" ? "; Secure" : "");
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def _restaurar_login_por_cookie() -> dict[str, Any] | None:
    # Os cookies chegam uma vez, na abertura da pagina. Depois de "Sair", o valor
    # antigo continua visivel nesta sessao e faria o login de novo.
    if st.session_state.get(AUTH_IGNORAR_COOKIE_KEY):
        return None

    token = st.context.cookies.get(AUTH_COOKIE_KEY, "")
    if not token:
        return None

    usuario_logado = _validar_token_login(token)
    if not usuario_logado:
        st.session_state[AUTH_CLEAR_BROWSER_FLAG_KEY] = True
        return None

    st.session_state[USUARIO_LOGADO_KEY] = usuario_logado
    st.session_state[AUTH_SESSION_TOKEN_KEY] = token
    return usuario_logado


def autenticar_usuario(usuario: str, senha: str) -> bool:
    usuario_normalizado = _normalizar_usuario(usuario)
    dados_usuario = USUARIOS_APP.get(usuario_normalizado)

    if not dados_usuario:
        # Mesmo custo de um usuario valido, para o tempo de resposta nao revelar
        # quais usuarios existem.
        verificar_senha(senha, _hash_para_usuario_inexistente())
        return False

    if not verificar_senha(senha, _hash_senha(usuario_normalizado)):
        logger.warning("Login recusado para o usuario '%s'.", usuario_normalizado)
        return False

    st.session_state[USUARIO_LOGADO_KEY] = _dados_publicos_usuario(
        usuario_normalizado,
        dados_usuario,
    )
    st.session_state[AUTH_SESSION_TOKEN_KEY] = _criar_token_login(usuario_normalizado)
    return True


def obter_usuario_logado() -> dict[str, Any] | None:
    token = st.session_state.get(AUTH_SESSION_TOKEN_KEY)
    if not token:
        return None

    usuario_logado = _validar_token_login(token)
    if usuario_logado is None:
        encerrar_sessao()
        return None

    st.session_state[USUARIO_LOGADO_KEY] = usuario_logado
    return usuario_logado


def usuario_esta_autenticado() -> bool:
    return obter_usuario_logado() is not None


def usuario_eh_admin() -> bool:
    usuario_logado = obter_usuario_logado()
    if not usuario_logado:
        return False

    return str(usuario_logado.get("perfil") or "").lower() in PERFIS_ADMIN


def encerrar_sessao() -> None:
    st.session_state.pop(USUARIO_LOGADO_KEY, None)
    st.session_state.pop(AUTH_SESSION_TOKEN_KEY, None)
    st.session_state[AUTH_CLEAR_BROWSER_FLAG_KEY] = True
    st.session_state[AUTH_IGNORAR_COOKIE_KEY] = True


def render_login() -> dict[str, Any]:
    usuario_logado = obter_usuario_logado() or _restaurar_login_por_cookie()
    limpar_cookie = st.session_state.pop(AUTH_CLEAR_BROWSER_FLAG_KEY, False)

    if usuario_logado:
        _gravar_cookie(
            st.session_state[AUTH_SESSION_TOKEN_KEY],
            _token_ttl_segundos(),
        )
        return usuario_logado

    if limpar_cookie:
        _gravar_cookie("", 0)

    _, col_centro, _ = st.columns([1, 1.2, 1])
    with col_centro:
        st.markdown(
            """
            <div style="text-align: center; margin-bottom: 1rem;">
                <h2 style="margin-bottom: 0.25rem;">Login</h2>
                <p style="margin: 0; opacity: 0.75;">
                    Informe seu usuário e senha para acessar o dashboard.
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )

        with st.form("form_login"):
            st.markdown(
                '<div class="login-form-marker"></div>',
                unsafe_allow_html=True,
            )
            usuario = st.text_input("Usuário")
            senha = st.text_input("Senha", type="password")
            enviar = st.form_submit_button("Entrar", type="primary", width="stretch")

        if enviar:
            if autenticar_usuario(usuario, senha):
                st.rerun()

            st.error("Usuário ou senha inválidos.")

    st.stop()
