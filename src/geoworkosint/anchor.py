"""External anchoring of ledger checkpoints.

An anchor provider receives the bytes produced by
:func:`geoworkosint_verifier.events.anchor_message` and returns a DER-encoded
RFC 3161 TimeStampResp. The response is stored base64-encoded in the ledger.
"""

from __future__ import annotations

import hashlib
import urllib.request
from typing import Protocol


class AnchorError(Exception):
    pass


class AnchorProvider(Protocol):
    name: str

    def timestamp(self, data: bytes) -> bytes:
        """Return a DER-encoded RFC 3161 TimeStampResp covering ``data``."""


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
            with urllib.request.urlopen(http_request, timeout=self.timeout) as resp:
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
