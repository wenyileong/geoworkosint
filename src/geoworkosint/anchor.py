"""External anchoring of ledger checkpoints.

An anchor provider receives the bytes produced by
:func:`geoworkosint_verifier.events.anchor_message` and returns a token, stored base64-encoded in the
ledger: a DER-encoded RFC 3161 TimeStampResp (``RFC3161Provider``), an OpenTimestamps proof
(``OpenTimestampsProvider``), or a transparency-log receipt (``geoworkosint.transparency``). Using more than
one kind means time attestation does not rest on a single authority.
"""

from __future__ import annotations

import hashlib
import urllib.request
from typing import Protocol
from .proc import NO_WINDOW


class AnchorError(Exception):
    pass


class AnchorProvider(Protocol):
    name: str

    def timestamp(self, data: bytes) -> bytes:
        """Return a token covering ``data`` (its kind is given by the provider's name)."""


class RFC3161Provider:
    """Requests a time-stamp token from an RFC 3161 time-stamping authority over HTTP(S)."""

    def __init__(self, url: str, timeout: float = 30.0) -> None:
        if not url.startswith(("https://", "http://")):
            raise ValueError("TSA URL must be http(s)")
        self.url = url
        self.timeout = timeout
        self.name = f"rfc3161:{url}"

    def timestamp(self, data: bytes) -> bytes:
        try:
            import rfc3161_client
        except ImportError as exc:  # pragma: no cover - depends on installation
            raise AnchorError("install the 'anchor' extra (rfc3161-client) to use RFC 3161 anchoring") from exc
        request = (
            rfc3161_client.TimestampRequestBuilder()
            .data(data)
            .hash_algorithm(rfc3161_client.HashAlgorithm.SHA256)
            .nonce(nonce=True)
            .cert_request(cert_request=True)
            .build()
        )
        http_request = urllib.request.Request(
            self.url,
            data=request.as_bytes(),
            headers={"Content-Type": "application/timestamp-query"},
            method="POST",
        )
        try:
            # The URL was checked to be http or https in __init__, so this cannot open file: or other schemes (bandit B310).
            with urllib.request.urlopen(http_request, timeout=self.timeout) as resp:  # nosec B310
                raw = resp.read()
        except OSError as exc:
            raise AnchorError(f"could not reach {self.url}: {exc}") from exc
        check_response(raw, data, expected_nonce=request.nonce)
        return raw


def check_response(raw: bytes, data: bytes, expected_nonce: int | None = None) -> None:
    """Basic sanity checks before a response is recorded."""
    import rfc3161_client

    try:
        response = rfc3161_client.decode_timestamp_response(raw)
    except Exception as exc:
        raise AnchorError(f"malformed time-stamp response: {exc}") from exc
    if int(response.status) not in (0, 1):
        raise AnchorError(f"time-stamp request refused (status {int(response.status)})")
    if response.tst_info.message_imprint.message != hashlib.sha256(data).digest():
        raise AnchorError("time-stamp response covers different data")
    if expected_nonce is not None and response.tst_info.nonce != expected_nonce:
        raise AnchorError("time-stamp response nonce does not match the request")


class OpenTimestampsProvider:
    """Anchors a checkpoint in Bitcoin through OpenTimestamps (LEDGER-05B), so that time attestation does not
    rest on one authority. The ``ots`` client (opentimestamps-client, LGPL-3.0: tier B, run as a separate
    program and never bundled) submits the message's hash to public calendars and returns a proof, at first
    pending; ``ots upgrade`` later completes it once the calendars' commitment is in a Bitcoin block, and
    ``ots verify`` checks it. The standalone verifier does not read the proof format (no first-party parsers);
    :func:`verify_opentimestamps` runs ``ots verify`` on a recorded anchor."""

    def __init__(self, ots_path: str | None = None, timeout: float = 120.0) -> None:
        import shutil
        self.ots = ots_path or shutil.which("ots")
        self.timeout = timeout
        self.name = "opentimestamps"

    def _run(self, args: list[str], cwd) -> "subprocess.CompletedProcess":
        import subprocess
        if not self.ots:
            raise AnchorError("the ots program (opentimestamps-client) is not installed")
        try:
            return subprocess.run([self.ots, *args], cwd=cwd, capture_output=True, timeout=self.timeout, stdin=subprocess.DEVNULL,
                                  **NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AnchorError(f"ots could not run: {exc}") from None

    def timestamp(self, data: bytes) -> bytes:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(prefix="gwo-ots-") as tmp:
            msg = Path(tmp) / "checkpoint.bin"
            msg.write_bytes(data)
            proc = self._run(["stamp", msg.name], tmp)
            proof = msg.with_name(msg.name + ".ots")
            if proc.returncode != 0 or not proof.is_file():
                raise AnchorError(f"ots stamp failed: {proc.stderr.decode(errors='replace')[-500:]}")
            return proof.read_bytes()

    def verify(self, data: bytes, proof: bytes) -> tuple[bool, str]:
        """Run ``ots verify``: (True, output) when the proof is complete and attests ``data``."""
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(prefix="gwo-ots-") as tmp:
            msg = Path(tmp) / "checkpoint.bin"
            msg.write_bytes(data)
            (Path(tmp) / "checkpoint.bin.ots").write_bytes(proof)
            proc = self._run(["verify", "checkpoint.bin.ots"], tmp)
            out = (proc.stdout + proc.stderr).decode(errors="replace").strip()
            return proc.returncode == 0, out


def verify_opentimestamps(case_dir, anchor_seq: int, provider: OpenTimestampsProvider | None = None) -> tuple[bool, str]:
    """Check an OpenTimestamps anchor recorded in a case with the ots program."""
    import base64
    from geoworkosint_verifier.events import anchor_message
    from .inventory import load_events
    events = load_events(case_dir)
    ev = events[anchor_seq]
    if ev["type"] != "anchor" or not str(ev["params"].get("provider", "")).startswith("opentimestamps") or ev["params"]["status"] != "ok":
        raise ValueError("that event is not a recorded OpenTimestamps anchor")
    cp = events[ev["params"]["checkpoint_seq"]]
    msg = anchor_message(ev["case_id"], cp["params"]["tree_size"], cp["params"]["root"])
    return (provider or OpenTimestampsProvider()).verify(msg, base64.b64decode(ev["params"]["token_b64"]))
