import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dashboard import auth
from dashboard.senhas import gerar_hash_senha, verificar_senha

SENHA = "senhá só do teste"


class SenhasTest(unittest.TestCase):
    def test_confere_somente_a_senha_certa(self) -> None:
        hash_senha = gerar_hash_senha(SENHA)

        self.assertTrue(verificar_senha(SENHA, hash_senha))
        self.assertFalse(verificar_senha(SENHA.upper(), hash_senha))
        self.assertNotEqual(hash_senha, gerar_hash_senha(SENHA))

    def test_hash_invalido_nunca_confere(self) -> None:
        for invalido in ("", "texto", "md5:1:1:1:YQ==:YQ==", "scrypt:x:8:5:YQ==:YQ=="):
            with self.subTest(invalido=invalido):
                self.assertFalse(verificar_senha("", invalido))


class LoginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.hash_senha = gerar_hash_senha(SENHA)

    def setUp(self) -> None:
        self.sessao: dict[str, object] = {}
        self.cookies: dict[str, str] = {}
        for contexto in (
            patch.object(auth.st, "session_state", self.sessao),
            patch.object(auth.st, "context", SimpleNamespace(cookies=self.cookies)),
            patch.object(auth, "get_secret_value", return_value=None),
            patch.dict(
                os.environ,
                {
                    "DASHBOARD_AUTH_SECRET": "segredo do teste",
                    "DASHBOARD_AUTH_TTL_HOURS": "1",
                    "DASHBOARD_SENHA_HASH_ADMIN": self.hash_senha,
                },
            ),
        ):
            contexto.start()
            self.addCleanup(contexto.stop)

    def test_login_exige_a_senha_certa(self) -> None:
        with self.assertLogs(auth.logger, "WARNING"):
            self.assertFalse(auth.autenticar_usuario("admin", "outra"))
        self.assertFalse(auth.autenticar_usuario("ninguem", SENHA))
        self.assertFalse(auth.usuario_esta_autenticado())

        self.assertTrue(auth.autenticar_usuario(" Admin ", SENHA))
        self.assertTrue(auth.usuario_eh_admin())

    def test_token_adulterado_ou_vencido_e_recusado(self) -> None:
        token = auth._criar_token_login("admin")
        conteudo, assinatura = token.split(".")
        self.assertIsNotNone(auth._validar_token_login(token))

        for invalido in (
            None,
            "",
            "sem ponto",
            f"{conteudo}x.{assinatura}",
            f"{conteudo}.{assinatura}x",
            f"{conteudo}.ação",
        ):
            with self.subTest(invalido=invalido):
                self.assertIsNone(auth._validar_token_login(invalido))

        with patch.object(auth.time, "time", return_value=time.time() + 3700):
            self.assertIsNone(auth._validar_token_login(token))

    def test_trocar_a_senha_ou_a_chave_derruba_os_logins_antigos(self) -> None:
        token = auth._criar_token_login("admin")

        for variavel, valor in (
            ("DASHBOARD_SENHA_HASH_ADMIN", gerar_hash_senha(SENHA)),
            ("DASHBOARD_AUTH_SECRET", "outro segredo"),
        ):
            with self.subTest(variavel), patch.dict(os.environ, {variavel: valor}):
                self.assertIsNone(auth._validar_token_login(token))

    def test_sair_nao_entra_de_novo_pelo_cookie(self) -> None:
        self.cookies[auth.AUTH_COOKIE_KEY] = auth._criar_token_login("admin")
        self.assertIsNotNone(auth._restaurar_login_por_cookie())
        self.assertTrue(auth.usuario_esta_autenticado())

        auth.encerrar_sessao()

        self.assertFalse(auth.usuario_esta_autenticado())
        self.assertIsNone(auth._restaurar_login_por_cookie())


if __name__ == "__main__":
    unittest.main()
