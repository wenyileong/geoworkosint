"""Synthetic media with known metadata, built at test time (no real data).

Each builder returns the file path and the metadata deliberately written into
it, so tests can check that extractors and normalisers recover exactly that.
Builders skip the calling test when the tool they need is unavailable.
"""

from __future__ import annotations

import datetime
import json
import shutil
import subprocess
from pathlib import Path

import pytest

EXIFTOOL = shutil.which("exiftool")
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
MEDIAINFO = shutil.which("mediainfo")

JPEG_TRUTH = {
    "capture.datetime": "2026-03-14T09:21:07+08:00",
    "capture.gps.latitude": "3.139",
    "capture.gps.longitude": "101.6869",
    "capture.gps.altitude": "56.5",
    "capture.gps.datetime": "2026-03-14T01:21:07Z",
    "capture.heading": "123.4",
    "capture.heading_reference": "true_north",
    "device.make": "SynthCam",
    "device.model": "Model X1",
    "device.serial": "SN123",
    "lens.focal_length_mm": "4.25",
    "lens.focal_length_35mm_mm": "26",
    "software.name": "EditorPro 2.0",
}

VIDEO_TRUTH = {
    "media.encoded_datetime": "2026-03-14T01:21:07Z",
    "capture.gps.latitude": "3.139",
    "capture.gps.longitude": "101.6869",
    "media.width_px": 64,
    "media.height_px": 48,
}


def plain_jpeg(path: Path) -> Path:
    from PIL import Image

    Image.new("RGB", (64, 48), (200, 100, 50)).save(path, quality=90)
    return path


def tagged_jpeg(tmp: Path, name: str = "tagged.jpg", **overrides) -> Path:
    if EXIFTOOL is None:
        pytest.skip("exiftool not installed")
    path = plain_jpeg(tmp / name)
    tags = {
        "DateTimeOriginal": "2026:03:14 09:21:07", "OffsetTimeOriginal": "+08:00",
        "GPSLatitude": "3.1390", "GPSLatitudeRef": "N", "GPSLongitude": "101.6869", "GPSLongitudeRef": "E",
        "GPSAltitude": "56.5", "GPSAltitudeRef": "0", "GPSImgDirection": "123.4", "GPSImgDirectionRef": "T",
        "GPSDateStamp": "2026:03:14", "GPSTimeStamp": "01:21:07", "Make": "SynthCam", "Model": "Model X1",
        "Software": "EditorPro 2.0", "FocalLength": "4.25", "FocalLengthIn35mmFormat": "26", "SerialNumber": "SN123",
    }
    tags.update(overrides)
    args = [f"-{k}={v}" for k, v in tags.items() if v is not None]
    subprocess.run([EXIFTOOL, "-q", "-overwrite_original", *args, str(path)], check=True, capture_output=True)
    return path


def tagged_mp4(tmp: Path, name: str = "clip.mp4") -> Path:
    if FFMPEG is None:
        pytest.skip("ffmpeg not installed")
    path = tmp / name
    subprocess.run([
        FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=1:size=64x48:rate=10",
        "-f", "lavfi", "-i", "sine=duration=1", "-shortest", "-c:v", "mpeg4", "-c:a", "aac",
        "-metadata", "creation_time=2026-03-14T01:21:07.000000Z", "-metadata", "location=+03.1390+101.6869/",
        "-movflags", "use_metadata_tags", str(path),
    ], check=True, capture_output=True)
    return path


def tagged_pdf(tmp: Path, name: str = "doc.pdf") -> Path:
    import pikepdf

    path = tmp / name
    pdf = pikepdf.new()
    pdf.add_blank_page()
    pdf.add_blank_page()
    pdf.docinfo["/Title"] = "Synthetic memo"
    pdf.docinfo["/Author"] = "Test Author"
    pdf.docinfo["/Producer"] = "SynthPDF 1.0"
    pdf.docinfo["/Creator"] = "SynthWriter"
    pdf.docinfo["/CreationDate"] = "D:20260314092107+08'00'"
    pdf.docinfo["/ModDate"] = "D:20260315100000"
    pdf.save(path, fix_metadata_version=False)
    return path


def c2pa_signed_jpeg(tmp: Path, name: str = "signed.jpg") -> Path:
    c2pa = pytest.importorskip("c2pa")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.datetime.now(datetime.timezone.utc)

    def nm(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Synthetic Test Org")])

    rk, lk = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    window = dict(not_valid_before=now - datetime.timedelta(days=1), not_valid_after=now + datetime.timedelta(days=30))
    root = (x509.CertificateBuilder().subject_name(nm("Test C2PA Root")).issuer_name(nm("Test C2PA Root"))
            .public_key(rk.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(window["not_valid_before"]).not_valid_after(window["not_valid_after"])
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(rk.public_key()), critical=False)
            .sign(rk, hashes.SHA256()))
    leaf = (x509.CertificateBuilder().subject_name(nm("Test C2PA Signer")).issuer_name(root.subject)
            .public_key(lk.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(window["not_valid_before"]).not_valid_after(window["not_valid_after"])
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(rk.public_key()), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(lk.public_key()), critical=False)
            .sign(rk, hashes.SHA256()))
    certs = leaf.public_bytes(serialization.Encoding.PEM) + root.public_bytes(serialization.Encoding.PEM)
    key = lk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    signer = c2pa.Signer.from_info(c2pa.C2paSignerInfo(alg=b"es256", sign_cert=certs, private_key=key, ta_url=None))
    manifest = {"claim_generator_info": [{"name": "synthetic-test", "version": "1.0"}], "title": "synthetic",
                "assertions": [{"label": "c2pa.actions", "data": {"actions": [{"action": "c2pa.created",
                    "digitalSourceType": "http://cv.iptc.org/newscodes/digitalsourcetype/digitalCapture"}]}}]}
    base = plain_jpeg(tmp / ("base-" + name))
    out = tmp / name
    with base.open("rb") as src, out.open("w+b") as dst:
        c2pa.Builder(json.dumps(manifest)).sign(signer, "image/jpeg", src, dst)
    return out
