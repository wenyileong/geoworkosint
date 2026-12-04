"""A throwaway RFC 3161 time-stamping authority for tests.

Certificates are generated with ``cryptography``; responses are produced by the
``openssl ts -reply`` command, an implementation independent of the code under
test. Tests using it are skipped when the openssl command is unavailable.
"""

from __future__ import annotations

import datetime
import shutil
import subprocess
import tempfile
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

OPENSSL = shutil.which("openssl")

_CONFIG = """
[ tsa ]
default_tsa = tsa_config

[ tsa_config ]
dir = {dir}
serial = $dir/serial
crypto_device = builtin
signer_cert = $dir/tsa.crt
certs = $dir/tsa.crt
signer_key = $dir/tsa.key
signer_digest = sha256
default_policy = 1.2.3.4.1
other_policies = 1.2.3.4.5
digests = sha256, sha512
accuracy = secs:1
ordering = no
tsa_name = no
ess_cert_id_chain = no
ess_cert_id_alg = sha256
"""


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


class LocalTSA:
    name = "rfc3161:local-test-tsa"

    def __init__(self) -> None:
        if OPENSSL is None:
            raise RuntimeError("openssl not available")
        self.dir = Path(tempfile.mkdtemp(prefix="tsa-"))
        now = datetime.datetime.now(datetime.timezone.utc)
        self.root_key = ec.generate_private_key(ec.SECP256R1())
        self.root_cert = (
            x509.CertificateBuilder()
            .subject_name(_name("Test TSA Root"))
            .issuer_name(_name("Test TSA Root"))
            .public_key(self.root_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
            .sign(self.root_key, hashes.SHA256())
        )
        tsa_key = ec.generate_private_key(ec.SECP256R1())
        tsa_cert = (
            x509.CertificateBuilder()
            .subject_name(_name("Test TSA"))
            .issuer_name(self.root_cert.subject)
            .public_key(tsa_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING]), critical=True)
            .sign(self.root_key, hashes.SHA256())
        )
        (self.dir / "tsa.key").write_bytes(
            tsa_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        )
        (self.dir / "tsa.crt").write_bytes(tsa_cert.public_bytes(serialization.Encoding.PEM))
        (self.dir / "serial").write_text("01\n")
        (self.dir / "tsa.cnf").write_text(_CONFIG.format(dir=self.dir.as_posix()))
        self.calls = 0

    def timestamp(self, data: bytes) -> bytes:
        import rfc3161_client

        self.calls += 1
        request = (
            rfc3161_client.TimestampRequestBuilder()
            .data(data)
            .hash_algorithm(rfc3161_client.HashAlgorithm.SHA256)
            .nonce(nonce=True)
            .cert_request(cert_request=True)
            .build()
        )
        query = self.dir / f"q{self.calls}.tsq"
        reply = self.dir / f"r{self.calls}.tsr"
        query.write_bytes(request.as_bytes())
        subprocess.run(
            [OPENSSL, "ts", "-reply", "-config", str(self.dir / "tsa.cnf"), "-queryfile", str(query), "-out", str(reply)],
            check=True, capture_output=True,
        )
        return reply.read_bytes()


class FailingTSA:
    name = "rfc3161:https://unreachable.invalid"

    def timestamp(self, data: bytes) -> bytes:
        from geoworkosint.anchor import AnchorError

        raise AnchorError("could not reach https://unreachable.invalid: name resolution failed")
