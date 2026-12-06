"""Write the Windows version resource (file properties) for the PyInstaller build.

Usage: python packaging/version_info.py [output]   (default: packaging/version_info.txt)
The version is read from the package, so the file properties always match the program.
"""
import sys
from pathlib import Path

TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=({t}), prodvers=({t}), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('080904B0', [
      StringStruct('CompanyName', 'Wen Yi Leong'),
      StringStruct('FileDescription', 'GeoWork OSINT'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', 'GeoWorkOSINT'),
      StringStruct('LegalCopyright', 'Copyright (c) 2026 Wen Yi Leong. All rights reserved.'),
      StringStruct('OriginalFilename', 'GeoWorkOSINT.exe'),
      StringStruct('ProductName', 'GeoWork OSINT'),
      StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [2057, 1200])])
  ]
)
"""


def main(out: str) -> None:
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "src"))
    from geoworkosint import __version__ as v
    parts = ([int(x) for x in v.split("+")[0].split("-")[0].split(".")] + [0, 0, 0, 0])[:4]
    Path(out).write_text(TEMPLATE.format(t=", ".join(map(str, parts)), v=v), encoding="utf-8")
    print(f"version resource {v} -> {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent / "version_info.txt"))
