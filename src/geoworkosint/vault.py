"""Content-addressed, write-once evidence vault.

Objects are stored at ``vault/objects/sha256/ab/cd/<sha256>``. The path is the
identity: nothing else names an object. Objects are made read-only after
writing, and every read used for analysis re-verifies the hash.

Encryption at rest (VAULT-07, optional extra ``encryption``). A case may be created with its vault
encrypted: each object is stored as an age file (X25519 recipient, through ``pyrage``, an established
format and implementation rather than first-party cryptography) still named by the SHA-256 of its
plaintext, and ``vault/encryption.json`` holds the case's age recipient and its identity, itself encrypted
with a passphrase (age scrypt). A process unlocks a case once (:func:`unlock`); every vault for that case
then decrypts on read and checks the plaintext's hash, so callers are unchanged. Without the identity the
standalone verifier can check that every object is present, not what it contains; the case's own
verification (or an export bundle, whose objects are plaintext) checks the contents.
"""

from __future__ import annotations

import hashlib
import io
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from geoworkosint_verifier.events import HEX64, VAULT_OBJECTS, object_relpath

CHUNK = 1 << 20
ENCRYPTION_FILE = "encryption.json"
ENCRYPTION_FORMAT = "geoworkosint/vault-encryption/v1"
_UNLOCKED: dict[str, object] = {}      # resolved case folder -> age identity, for this process only
_HOLDS: dict[str, int] = {}            # resolved case folder -> how many open cases unlocked it


def _hold(case_dir: Path | str, ident) -> None:
    k = str(Path(case_dir).resolve())
    _UNLOCKED[k] = ident
    _HOLDS[k] = _HOLDS.get(k, 0) + 1


class VaultLocked(Exception):
    """The vault is encrypted and this process has not been given its key."""


class WrongPassphrase(ValueError):
    """The passphrase given for an encrypted vault is not its passphrase."""


def _age():
    try:
        import pyrage
    except ImportError as exc:  # optional extra
        raise RuntimeError("encryption at rest needs the pyrage package (python -m pip install pyrage)") from exc
    return pyrage


def encryption_settings(case_dir: Path | str) -> dict | None:
    import json
    p = Path(case_dir) / "vault" / ENCRYPTION_FILE
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def setup_encryption(case_dir: Path | str, passphrase: str) -> dict:
    """Create the case's age identity, store it encrypted with ``passphrase``, and unlock the vault."""
    import base64
    import json
    from .keys import MIN_PASSPHRASE_LENGTH
    if len(passphrase) < MIN_PASSPHRASE_LENGTH:
        raise ValueError(f"passphrase must be at least {MIN_PASSPHRASE_LENGTH} characters")
    age = _age()
    ident = age.x25519.Identity.generate()
    settings = {"format": ENCRYPTION_FORMAT, "scheme": "age-x25519", "recipient": str(ident.to_public()),
                "identity_age_scrypt_b64": base64.b64encode(age.passphrase.encrypt(str(ident).encode("ascii"), passphrase)).decode("ascii")}
    p = Path(case_dir) / "vault" / ENCRYPTION_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        raise FileExistsError("this vault already has encryption settings")
    p.write_text(json.dumps(settings, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    _hold(case_dir, ident)
    return settings


def unlock(case_dir: Path | str, passphrase: str) -> None:
    """Give this process the key of an encrypted vault (wrong passphrase: ValueError)."""
    import base64
    settings = encryption_settings(case_dir)
    if settings is None:
        return
    age = _age()
    try:
        text = age.passphrase.decrypt(base64.b64decode(settings["identity_age_scrypt_b64"]), passphrase).decode("ascii")
    except Exception as exc:
        raise WrongPassphrase("wrong passphrase for this case's vault") from exc
    ident = age.x25519.Identity.from_str(text.strip())
    if str(ident.to_public()) != settings["recipient"]:
        raise ValueError("the vault key does not match its recipient")
    _hold(case_dir, ident)


def vault_decryptor(case_dir: Path | str):
    """A function turning stored bytes into plaintext, for the verifier; None for a plain vault, and
    raises VaultLocked for an encrypted vault this process has not unlocked."""
    if encryption_settings(case_dir) is None:
        return None
    ident = _UNLOCKED.get(str(Path(case_dir).resolve()))
    if ident is None:
        raise VaultLocked("this case's vault is encrypted: give its passphrase to open it")
    return lambda data: _age().decrypt(data, [ident])


def release(case_dir: Path | str) -> None:
    """Undo one ``unlock`` (or ``setup_encryption``): when nothing in this process still holds the vault
    open, its key is forgotten, so a closed case's objects cannot be read without the passphrase again."""
    k = str(Path(case_dir).resolve())
    n = _HOLDS.get(k, 0) - 1
    if n > 0:
        _HOLDS[k] = n
    else:
        _HOLDS.pop(k, None)
        _UNLOCKED.pop(k, None)


def lock(case_dir: Path | str) -> None:
    """Forget the vault's key at once, whoever holds it open."""
    k = str(Path(case_dir).resolve())
    _UNLOCKED.pop(k, None)
    _HOLDS.pop(k, None)


class IntegrityError(Exception):
    """A stored object no longer matches its hash."""


@dataclass(frozen=True)
class StoredObject:
    sha256: str
    sha3_256: str
    size_bytes: int
    already_present: bool


class _HashingReader(io.RawIOBase):
    """Reads a stream while hashing it (SHA-256 and SHA3-256) and counting its bytes."""

    def __init__(self, stream) -> None:
        self.stream, self.sha256, self.sha3, self.size = stream, hashlib.sha256(), hashlib.sha3_256(), 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        data = self.stream.read(len(buffer))
        self.sha256.update(data)
        self.sha3.update(data)
        self.size += len(data)
        buffer[: len(data)] = data
        return len(data)


class Vault:
    def __init__(self, case_dir: Path | str) -> None:
        self.case_dir = Path(case_dir)
        self.objects = self.case_dir.joinpath(*VAULT_OBJECTS)
        self.tmp = self.case_dir / "vault" / "tmp"
        self.settings = encryption_settings(self.case_dir)

    @property
    def encrypted(self) -> bool:
        return self.settings is not None

    def _identity(self):
        ident = _UNLOCKED.get(str(self.case_dir.resolve()))
        if ident is None:
            raise VaultLocked("this case's vault is encrypted: unlock it with its passphrase first")
        return ident

    def _decrypt(self, stored: bytes) -> bytes:
        if not self.encrypted:
            return stored
        try:
            return _age().decrypt(stored, [self._identity()])
        except VaultLocked:
            raise
        except Exception as exc:
            raise IntegrityError(f"stored object cannot be decrypted: {exc}") from None

    def initialise(self) -> None:
        self.objects.mkdir(parents=True, exist_ok=True)
        self.tmp.mkdir(parents=True, exist_ok=True)

    def path_for(self, sha256: str) -> Path:
        return self.case_dir.joinpath(*object_relpath(sha256))

    def exists(self, sha256: str) -> bool:
        return self.path_for(sha256).is_file()

    # ------------------------------------------------------------------ writing

    def put_file(self, source: Path | str) -> StoredObject:
        with Path(source).open("rb") as fh:
            return self._put_stream(fh)

    def put_bytes(self, data: bytes) -> StoredObject:
        return self._put_stream(io.BytesIO(data))

    def _put_stream(self, stream) -> StoredObject:
        self.initialise()
        reader = _HashingReader(stream)
        fd, tmp_name = tempfile.mkstemp(dir=self.tmp, prefix="incoming-")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                if self.encrypted:
                    # encrypted as it is read, so the plaintext never reaches the disk
                    age = _age()
                    self._identity()                # writing needs the key too, so that reads can be checked
                    age.encrypt_io(reader, out, [age.x25519.Recipient.from_str(self.settings["recipient"])])
                else:
                    for chunk in iter(lambda: reader.read(CHUNK), b""):
                        out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            sha = reader.sha256.hexdigest()
            final = self.path_for(sha)
            if final.exists():
                # Deduplicate, but only after proving the stored copy is intact.
                self.verify(sha)
                tmp_path.unlink()
                return StoredObject(sha, reader.sha3.hexdigest(), reader.size, already_present=True)
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp_path, final)
            os.chmod(final, stat.S_IREAD)
            return StoredObject(sha, reader.sha3.hexdigest(), reader.size, already_present=False)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

    # ------------------------------------------------------------------ reading

    def verify(self, sha256: str) -> None:
        """Raise IntegrityError unless the stored object matches its name."""
        path = self.path_for(sha256)
        if not path.is_file():
            raise IntegrityError(f"object {sha256} is missing")
        if self.encrypted:
            self.read_verified(sha256)
            return
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(CHUNK), b""):
                h.update(chunk)
        if h.hexdigest() != sha256:
            raise IntegrityError(f"object {sha256} has been altered")

    def read_verified(self, sha256: str) -> bytes:
        """Read an object, checking the hash of exactly the bytes returned."""
        path = self.path_for(sha256)
        if not path.is_file():
            raise IntegrityError(f"object {sha256} is missing")
        data = self._decrypt(path.read_bytes())
        if hashlib.sha256(data).hexdigest() != sha256:
            raise IntegrityError(f"object {sha256} has been altered")
        return data

    def iter_hashes(self):
        if not self.objects.is_dir():
            return
        for path in self.objects.rglob("*"):
            if path.is_file() and HEX64.match(path.name):
                yield path.name

    # ----------------------------------------------------------------- deletion

    def remove(self, sha256: str) -> None:
        """Delete an object. Only the case layer may call this, after logging a tombstone."""
        path = self.path_for(sha256)
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        path.unlink()
