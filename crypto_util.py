"""Versleutelen/ontsleutelen met wachtwoord (AES-256-GCM, PBKDF2). Zelfde schema als de pagina in de browser."""
import os, json, base64
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
ITER = 200_000
def _key(pw, salt):
    return PBKDF2HMAC(hashes.SHA256(), 32, salt, ITER).derive(pw.encode())
def encrypt(data: bytes, pw: str) -> dict:
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(pw, salt)).encrypt(iv, data, None)
    b = lambda x: base64.b64encode(x).decode()
    return {"salt": b(salt), "iv": b(iv), "ct": b(ct), "iter": ITER}
def decrypt(blob: dict, pw: str) -> bytes:
    d = lambda k: base64.b64decode(blob[k])
    return AESGCM(_key(pw, d("salt"))).decrypt(d("iv"), d("ct"), None)
