"""Ed25519 signing keys for ledger events.

Private keys are stored as passphrase-encrypted PKCS#8 PEM files held outside
the case directory. (Storage in the operating system's credential store is
planned for the hardening phase.)
"""

from __future__ import annotations

from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from geoworkosint_verifier.events import key_id_for

MIN_PASSPHRASE_LENGTH = 12


class Signer:
    """A private signing key together with the identity it belongs to."""

    def __init__(self, private_key: Ed25519PrivateKey, user_id: str) -> None:
        self._key = private_key
        self.user_id = user_id
        raw = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.public_key_hex = raw.hex()
        self.key_id = key_id_for(self.public_key_hex)

    @classmethod
    def generate(cls, user_id: str) -> "Signer":
        return cls(Ed25519PrivateKey.generate(), user_id)

    def sign(self, message: bytes) -> str:
        return self._key.sign(message).hex()

    def to_pem(self, passphrase: str) -> bytes:
        if len(passphrase) < MIN_PASSPHRASE_LENGTH:
            raise ValueError(f"passphrase must be at least {MIN_PASSPHRASE_LENGTH} characters")
        return self._key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(passphrase.encode("utf-8")),
        )

    def save(self, path: Path | str, passphrase: str) -> None:
        path = Path(path)
        if path.exists():
            raise FileExistsError(f"{path} already exists; refusing to overwrite a key")
        path.write_bytes(self.to_pem(passphrase))

    @classmethod
    def load(cls, path: Path | str, passphrase: str, user_id: str) -> "Signer":
        key = serialization.load_pem_private_key(Path(path).read_bytes(), password=passphrase.encode("utf-8"))
        if not isinstance(key, Ed25519PrivateKey):
            raise TypeError("not an Ed25519 private key")
        return cls(key, user_id)
