"""Ed25519 signing keys for ledger events.

Private keys are kept either as passphrase-encrypted PKCS#8 PEM files held outside the case directory, or
in the operating system's credential store (Windows Credential Manager, macOS Keychain, the Secret Service
on Linux) through the ``keyring`` library (PLAT-02, optional extra ``keystore``). In the credential store
the key is held as PKCS#8 PEM, encrypted with a passphrase too if one is given, under the service
``GeoWork OSINT`` and the key's id.
"""

from __future__ import annotations

from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from geoworkosint_verifier.events import key_id_for

MIN_PASSPHRASE_LENGTH = 12
KEYRING_SERVICE = "GeoWork OSINT"


def _keyring():
    try:
        import keyring
    except ImportError as exc:  # optional extra
        raise RuntimeError("the operating system's credential store needs the keyring package "
                           "(python -m pip install keyring)") from exc
    return keyring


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

    # ------------------------------------------------------------ operating system credential store
    def save_to_keyring(self, passphrase: str | None = None, *, backend=None) -> str:
        """Store this key in the credential store under its key id (which is returned). Refuses to overwrite."""
        kr = backend or _keyring()
        if kr.get_password(KEYRING_SERVICE, self.key_id) is not None:
            raise FileExistsError(f"{self.key_id} is already in the credential store; refusing to overwrite a key")
        enc = (serialization.BestAvailableEncryption(passphrase.encode("utf-8")) if passphrase
               else serialization.NoEncryption())
        if passphrase is not None and len(passphrase) < MIN_PASSPHRASE_LENGTH:
            raise ValueError(f"passphrase must be at least {MIN_PASSPHRASE_LENGTH} characters")
        pem = self._key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, enc)
        kr.set_password(KEYRING_SERVICE, self.key_id, f"{self.user_id}\n{pem.decode('ascii')}")
        return self.key_id

    @classmethod
    def load_from_keyring(cls, key_id: str, passphrase: str | None = None, *, backend=None) -> "Signer":
        kr = backend or _keyring()
        stored = kr.get_password(KEYRING_SERVICE, key_id)
        if stored is None:
            raise KeyError(f"{key_id} is not in the credential store")
        user_id, _, pem = stored.partition("\n")
        key = serialization.load_pem_private_key(pem.encode("ascii"), password=passphrase.encode("utf-8") if passphrase else None)
        if not isinstance(key, Ed25519PrivateKey):
            raise TypeError("not an Ed25519 private key")
        signer = cls(key, user_id)
        if signer.key_id != key_id:
            raise ValueError("the stored key does not match its id")
        return signer

    @staticmethod
    def delete_from_keyring(key_id: str, *, backend=None) -> None:
        (backend or _keyring()).delete_password(KEYRING_SERVICE, key_id)
