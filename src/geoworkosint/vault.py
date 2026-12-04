"""Content-addressed, write-once evidence vault.

Objects are stored at ``vault/objects/sha256/ab/cd/<sha256>``. The path is the
identity: nothing else names an object. Objects are made read-only after
writing, and every read used for analysis re-verifies the hash.
"""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from geoworkosint_verifier.events import HEX64, VAULT_OBJECTS, object_relpath

CHUNK = 1 << 20


class IntegrityError(Exception):
    """A stored object no longer matches its hash."""


@dataclass(frozen=True)
class StoredObject:
    sha256: str
    sha3_256: str
    size_bytes: int
    already_present: bool


class Vault:
    def __init__(self, case_dir: Path | str) -> None:
        self.case_dir = Path(case_dir)
        self.objects = self.case_dir.joinpath(*VAULT_OBJECTS)
        self.tmp = self.case_dir / "vault" / "tmp"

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
        import io

        return self._put_stream(io.BytesIO(data))

    def _put_stream(self, stream) -> StoredObject:
        self.initialise()
        h, h3, size = hashlib.sha256(), hashlib.sha3_256(), 0
        fd, tmp_name = tempfile.mkstemp(dir=self.tmp, prefix="incoming-")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                for chunk in iter(lambda: stream.read(CHUNK), b""):
                    h.update(chunk)
                    h3.update(chunk)
                    size += len(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            sha = h.hexdigest()
            final = self.path_for(sha)
            if final.exists():
                # Deduplicate, but only after proving the stored copy is intact.
                self.verify(sha)
                tmp_path.unlink()
                return StoredObject(sha, h3.hexdigest(), size, already_present=True)
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp_path, final)
            os.chmod(final, stat.S_IREAD)
            return StoredObject(sha, h3.hexdigest(), size, already_present=False)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

    # ------------------------------------------------------------------ reading

    def verify(self, sha256: str) -> None:
        """Raise IntegrityError unless the stored object matches its name."""
        path = self.path_for(sha256)
        if not path.is_file():
            raise IntegrityError(f"object {sha256} is missing")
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
        data = path.read_bytes()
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
