"""Assemble THIRD_PARTY_NOTICES.txt for the packaged program from the environment it was built in.

Usage: python packaging/third_party_notices.py OUTPUT [BUILT_FOLDER]

Every installed distribution except the build tools is listed with its version and declared licence, and
the licence and notice files it ships are reproduced in full. Wheels of the geospatial libraries carry the
native libraries they bundle (GDAL, PROJ, GEOS and their dependencies); their notices are reproduced where
the wheel provides them. When BUILT_FOLDER is given, only distributions whose code is in the built program
are listed. Run it in the same environment as the build, after the build.
"""

from __future__ import annotations

import platform
import sys
from importlib import metadata
from pathlib import Path

BUILD_ONLY = {"pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph", "pefile",
              "pywin32-ctypes", "macholib", "packaging", "geoworkosint"}
NOTICE_WORDS = ("licen", "copying", "notice", "authors")

HEADER = """GeoWork OSINT {version}: third-party notices
{bar}

The packaged program (the GeoWorkOSINT folder and GeoWorkOSINT.exe) bundles the third-party
components listed below. Each remains under its own licence, reproduced after the table where the
component ships its licence text. GeoWork OSINT's own code is not licensed for redistribution yet (all
rights reserved by the author; see README.md); that applies only to its own code, not to these
components.

Not bundled: ExifTool, MediaInfo, FFmpeg/ffprobe and Apache Tika are found on the computer if installed
(licence policy, Tier B); they are not part of this program.

Also bundled: CPython {py} (PSF License Version 2, with the licences of its own bundled parts), the
PyInstaller bootloader (GPL-2.0-or-later with the Bootloader Exception, which permits distributing the
bundled program on any terms) and, on Windows, the Microsoft Visual C++ runtime (redistribution permitted
under its licence terms).

"""


def _licence(dist: metadata.Distribution) -> str:
    md = dist.metadata
    expr = md.get("License-Expression")
    if expr:
        return expr
    lic = (md.get("License") or "").strip()
    if lic and len(lic) < 80 and "\n" not in lic:
        return lic
    classifiers = [c.split("::")[-1].strip() for c in md.get_all("Classifier") or [] if c.startswith("License ::")]
    return "; ".join(classifiers) or ("see licence text below" if lic else "not stated")


def _notice_files(dist: metadata.Distribution) -> list[tuple[str, str]]:
    out = []
    for f in dist.files or []:
        name = f.name.lower()
        if any(w in name for w in NOTICE_WORDS) and not name.endswith((".py", ".pyc", ".pyi")):
            p = Path(str(dist.locate_file(f)))
            if p.is_file() and p.stat().st_size < 600_000:
                out.append((str(f), p.read_text(encoding="utf-8", errors="replace").strip()))
    return out


def _in_build(dist: metadata.Distribution, built: Path | None) -> bool:
    if built is None:
        return True
    internal = built / "_internal" if (built / "_internal").is_dir() else built
    tops = (dist.read_text("top_level.txt") or "").split()
    if not tops:
        tops = sorted({str(f).split("/")[0] for f in dist.files or [] if not str(f).split("/")[0].endswith((".dist-info", ".data"))})
    return any((internal / t).exists() or (internal / f"{t}.libs").exists() or any(internal.glob(f"{t}*.so")) or
               any(internal.glob(f"{t}*.pyd")) for t in tops if t and not t.startswith(("_", ".")) and t.isidentifier())


def main(out: str, built: str | None = None) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from geoworkosint import __version__
    built_dir = Path(built) if built else None
    dists = {}
    for d in metadata.distributions():
        name = (d.metadata.get("Name") or "").strip()
        if not name or name.lower() in BUILD_ONLY or name.lower() in dists:
            continue
        if _in_build(d, built_dir):
            dists[name.lower()] = d
    rows = sorted(dists.values(), key=lambda d: d.metadata["Name"].lower())
    title = f"GeoWork OSINT {__version__}: third-party notices"
    text = HEADER.format(version=__version__, bar="=" * len(title), py=platform.python_version())
    text += f"{'Component':<34}  {'Version':<12}  Licence\n{'-' * 34}  {'-' * 12}  {'-' * 40}\n"
    for d in rows:
        text += f"{d.metadata['Name'][:34]:<34}  {d.version[:12]:<12}  {_licence(d)}\n"
    bar = "=" * 78
    for d in rows:
        for rel, body in _notice_files(d):
            text += f"\n{bar}\n{d.metadata['Name']} {d.version}: {rel}\n{bar}\n\n{body}\n"
    Path(out).write_text(text, encoding="utf-8")
    print(f"{len(rows)} components -> {out}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
