# PyInstaller specification for the packaged program (a folder holding GeoWorkOSINT.exe).
# Build from the repository root:  pyinstaller --noconfirm --clean packaging/geoworkosint.spec
#
# A folder rather than a single file: the parsers run in separate worker processes started from the same
# executable, and a single-file build would unpack itself again for every worker.

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"
PKG = SRC / "geoworkosint"

datas = [
    (str(PKG / "ui" / "web"), "geoworkosint/ui/web"),
    (str(PKG / "schemas"), "geoworkosint/schemas"),
    # Worker scripts run in separate processes (see packaging/launcher.py), so they ship as source too.
    (str(PKG / "extract" / "pyworker.py"), "geoworkosint/extract"),
    (str(PKG / "geodata" / "worker.py"), "geoworkosint/geodata"),
    # Method cards, so that reports from the packaged program cite them by hash (the package's own copy).
    (str(PKG / "method_cards"), "geoworkosint/method_cards"),
    # The verifier's source, which export bundles copy for their recipients.
    (str(SRC / "geoworkosint_verifier"), "geoworkosint_verifier"),
]
binaries = []
hiddenimports = collect_submodules("geoworkosint") + collect_submodules("geoworkosint_verifier")

# jsonschema imports rfc3987_syntax when it is installed (it is, through the locked build tools), and that
# reads a Lark grammar file at import; both packages' data files must travel with the program.
for name in ("skyfield_data", "jsonschema_specifications", "jsonschema", "rfc3987_syntax", "lark"):
    datas += collect_data_files(name)
for name in ("rasterio", "pyogrio", "pyproj", "shapely", "c2pa", "pikepdf", "skyfield", "webview", "gpxpy", "pyrage", "keyring"):
    try:
        d, b, h = collect_all(name)
    except Exception:          # an optional library that is not installed in the build environment
        continue
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(SRC)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "pandas", "IPython", "pytest", "hypothesis", "PIL.ImageQt", "PyQt5", "PyQt6", "PySide2"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GeoWorkOSINT",
    console=True,   # the console shows the address and stops the server when closed
    upx=False,      # UPX packing raises antivirus false positives
    debug=False,
    strip=False,
    icon=str(ROOT / "packaging" / "geoworkosint.ico"),
    version=str(ROOT / "packaging" / "version_info.txt") if (ROOT / "packaging" / "version_info.txt").exists() else None,
)
# The windowed program (0.12): the interface in its own window with no console, for the Start menu. It shares
# the folder, libraries and data with the console program, which it uses to run the isolated workers.
w = Analysis(
    [str(ROOT / "packaging" / "launcher_window.py")],
    pathex=[str(SRC)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "pandas", "IPython", "pytest", "hypothesis", "PIL.ImageQt", "PyQt5", "PyQt6", "PySide2"],
    noarchive=False,
)
wpyz = PYZ(w.pure)
wexe = EXE(
    wpyz,
    w.scripts,
    [],
    exclude_binaries=True,
    name="GeoWork OSINT",
    console=False,
    upx=False,
    debug=False,
    strip=False,
    icon=str(ROOT / "packaging" / "geoworkosint.ico"),
    version=str(ROOT / "packaging" / "version_info.txt") if (ROOT / "packaging" / "version_info.txt").exists() else None,
)
coll = COLLECT(exe, wexe, a.binaries, w.binaries, a.datas, w.datas, strip=False, upx=False, name="GeoWorkOSINT")
