"""Ed25519 signer for the fake engine."""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from hashlib import sha256
from typing import override

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from second_thought.application import dto
from second_thought.application.ports import Signer


class DemoSigner(Signer):
    """Sign reproducible receipts for the fake engine only.

    The fixture seed is deliberately public and is not a secret.
    """

    def __init__(self) -> None:
        seed = sha256(b"second-thought/public-demo-signing-fixture-v1").digest()
        self._key = Ed25519PrivateKey.from_private_bytes(seed)
        self._verify_key = self._key.public_key()

    @property
    @override
    def public_key(self) -> dto.SigningKey:
        return dto.SigningKey(
            key_id="fake-ed25519-v1",
            public_key=b64encode(self._verify_key.public_bytes_raw()).decode(),
        )

    @override
    def sign(self, payload: bytes) -> str:
        return b64encode(self._key.sign(payload)).decode()

    @override
    def verify(self, payload: bytes, signature: str) -> bool:
        try:
            self._verify_key.verify(b64decode(signature, validate=True), payload)
        except InvalidSignature, Base64Error, ValueError:
            return False
        return True
