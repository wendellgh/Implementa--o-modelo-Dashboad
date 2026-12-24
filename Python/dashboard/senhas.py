"""Hash e verificação de senhas com scrypt, da biblioteca padrão."""

import base64
import hashlib
import hmac
import secrets

ALGORITMO = "scrypt"
CUSTO_N = 2**14
BLOCO_R = 8
PARALELISMO_P = 5
TAMANHO_SAL = 16
TAMANHO_HASH = 32
LIMITE_MEMORIA_BYTES = 64 * 1024 * 1024


def _derivar(senha: str, sal: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        senha.encode("utf-8"),
        salt=sal,
        n=n,
        r=r,
        p=p,
        maxmem=LIMITE_MEMORIA_BYTES,
        dklen=TAMANHO_HASH,
    )


def gerar_hash_senha(senha: str) -> str:
    """Devolve ``scrypt:n:r:p:sal:hash``, sem ``$`` para não ser expandido no .env."""
    sal = secrets.token_bytes(TAMANHO_SAL)
    derivada = _derivar(senha, sal, CUSTO_N, BLOCO_R, PARALELISMO_P)
    return ":".join(
        [
            ALGORITMO,
            str(CUSTO_N),
            str(BLOCO_R),
            str(PARALELISMO_P),
            base64.urlsafe_b64encode(sal).decode("ascii"),
            base64.urlsafe_b64encode(derivada).decode("ascii"),
        ]
    )


def verificar_senha(senha: str, hash_armazenado: str) -> bool:
    try:
        algoritmo, n, r, p, sal, esperado = hash_armazenado.split(":")
        if algoritmo != ALGORITMO:
            return False
        derivada = _derivar(
            senha,
            base64.urlsafe_b64decode(sal),
            int(n),
            int(r),
            int(p),
        )
        return hmac.compare_digest(derivada, base64.urlsafe_b64decode(esperado))
    # binascii.Error (base64 invalido) tambem e um ValueError.
    except ValueError:
        return False
