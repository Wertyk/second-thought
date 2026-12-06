from second_thought.application.dto import SigningKey
from second_thought.infrastructure.crypto.demo_signer import DemoSigner


def test_demo_signature_round_trips_and_rejects_tampered_payload() -> None:
    signer = DemoSigner()
    payload = b"synthetic demo receipt"
    signature = signer.sign(payload)

    verifier = DemoSigner()
    assert verifier.verify(payload, signature)
    assert not verifier.verify(b"altered demo receipt", signature)


def test_demo_public_key_is_stable() -> None:
    assert DemoSigner().public_key == SigningKey(
        algorithm="Ed25519",
        key_id="fake-ed25519-v1",
        public_key="Sws1LK2L9v4CWmE2dxYPpZgBHyaqI6xCMrR2J3MANCc=",
    )
