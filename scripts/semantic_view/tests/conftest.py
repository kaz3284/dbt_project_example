import sys
from pathlib import Path

import pytest

# スクリプトは scripts/semantic_view/ から直接 import する（パッケージにしていない）
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="session")
def rsa_key():
    """テスト用の使い捨ての RSA 鍵。"""
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def rsa_key_pem(rsa_key) -> str:
    from cryptography.hazmat.primitives import serialization

    return rsa_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
