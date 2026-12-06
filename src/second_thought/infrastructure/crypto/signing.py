"""Ed25519 receipts with a local development key or an injected signing seed."""

from base64 import b64decode, b64encode
from hashlib import sha256
from pathlib import Path
from typing import override

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from second_thought.application import dto
from second_thought.application.ports import Signer
from second_thought.infrastructure.crypto.master_key import load_master_key


def _key_id(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def verify_signature(key: dto.SigningKey, payload: bytes, signature: str) -> bool:
    try:
        raw = b64decode(key.public_key, validate=True)
        decoded = b64decode(signature, validate=True)
        if key.key_id != _key_id(raw) or b64encode(decoded).decode() != signature:
            return False
        Ed25519PublicKey.from_public_bytes(raw).verify(decoded, payload)
    except InvalidSignature, ValueError:
        return False
    return True


class ReceiptSigner(Signer):
    def __init__(self, configured: str | None, dev_path: Path) -> None:
        seed = load_master_key(configured, dev_path, setting="SIGNING_KEY")
        self._key = Ed25519PrivateKey.from_private_bytes(seed)
        raw = self._key.public_key().public_bytes_raw()
        self._public = dto.SigningKey(key_id=_key_id(raw), public_key=b64encode(raw).decode())

    @property
    @override
    def public_key(self) -> dto.SigningKey:
        return self._public

    @override
    def sign(self, payload: bytes) -> str:
        return b64encode(self._key.sign(payload)).decode()

    @override
    def verify(self, payload: bytes, signature: str) -> bool:
        return verify_signature(self.public_key, payload, signature)
