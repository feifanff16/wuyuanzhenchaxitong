from __future__ import annotations

import base64

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

pytest_plugins = []


def _encrypt_with_public_key(public_key_pem: str, password: str) -> str:
    public_key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    ciphertext = public_key.encrypt(
        password.encode("utf-8"),
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    return base64.b64encode(ciphertext).decode("utf-8")


def test_login_accepts_rsa_encrypted_password(client):
    public_key_resp = client.get("/api/auth/public-key")
    assert public_key_resp.status_code == 200, public_key_resp.text
    ciphertext = _encrypt_with_public_key(public_key_resp.json()["public_key_pem"], "UserA123")

    resp = client.post("/api/auth/login", json={
        "username": "user_a_test",
        "password_ciphertext": ciphertext,
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["user"]["username"] == "user_a_test"


def test_tab_header_prefers_authorization_over_cookie(user_b_client, user_a_client):
    token_a = user_a_client.cookies.get("access_token")
    assert token_a

    resp = user_b_client.get(
        "/api/auth/me",
        headers={
            "Authorization": f"Bearer {token_a}",
            "X-Auth-Tab": "tab-a",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["username"] == "user_a_test"
