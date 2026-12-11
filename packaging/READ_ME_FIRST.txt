GeoWork OSINT
Evidence-grade geolocation and chronolocation workbench with a verifiable audit trail.
Development version: all of its tests use synthetic data, and it has not yet been externally
validated (build plan, Phase 10). Do not rely on it for real cases yet.

Installing it (recommended)
Run GeoWorkOSINT_<version>_setup.exe. It installs for you only (no administrator rights),
adds "GeoWork OSINT" to the Start menu, and can be removed from Settings > Apps. Two
options, off unless you tick them, let it open .gwbackup backups and add "Open in GeoWork
OSINT" to folders' right-click menu (for your account only; removed when you uninstall).
It changes nothing else on the computer. Uninstalling never removes your case folders.

Running it from this folder instead
1. Unzip the whole folder, then double-click "GeoWork OSINT.exe" inside it: the interface
   opens in its own window (Microsoft Edge WebView2, part of Windows 10 and 11). Or
   double-click GeoWorkOSINT.exe: a small console window opens (the engine) and the
   interface opens in your web browser. Everything runs on this computer, on the address
   127.0.0.1 only; nothing is sent over the internet.
2. Windows may warn that the program is unrecognised (it is not code-signed): choose
   "More info", then "Run anyway".
3. Press Quit in the interface (or File > Quit), or close the window, to finish.
Starting the program again while it runs brings the running copy forward rather than starting
a second one. Press Ctrl+K in the program to search its pages and actions, and ? for the
keyboard shortcuts.

Network
The program makes no network request of its own unless you switch on the update check in
its Settings page; that only asks GitHub for the latest published version.

Other ways to start it (from a command prompt in this folder)
  GeoWorkOSINT.exe --window          the interface in its own window instead of the browser
                                     (uses Microsoft Edge WebView2, part of Windows 10 and 11)
  GeoWorkOSINT.exe selftest          check this copy works end to end (about a minute)
  GeoWorkOSINT.exe verify CASE       check a case folder with the standalone verifier
  GeoWorkOSINT.exe verify --bundle BUNDLE
                                     check an export bundle
  GeoWorkOSINT.exe demo FOLDER       build an invented case and its export bundle
  GeoWorkOSINT.exe version

Optional tools
Metadata extraction uses ExifTool, MediaInfo, FFmpeg (ffprobe) and Apache Tika if they are
installed on this computer; they are not part of this program. The interface's About panel
shows which were found.

In this folder
- GeoWork OSINT.exe, GeoWorkOSINT.exe and _internal: the program (keep them together).
- README.md, CHANGELOG.md, docs: the project documentation and build plan.
- THIRD_PARTY_NOTICES.txt: licences of the components bundled in the program.
- sbom.cdx.json: the software bill of materials (CycloneDX), listing every component the
  program was built from, with versions and licences.
- SHA256SUMS.txt (beside the zip file): hashes to check the download.

Checking where it was built
GitHub signs a statement of the build that made each download. With the GitHub command-line
tool installed:  gh attestation verify GeoWorkOSINT_<version>_windows.zip --repo wenyileong/geoworkosint

Licence
No licence has been chosen yet for GeoWork OSINT's own code: all rights are reserved by the
author. Bundled components keep their own licences; see THIRD_PARTY_NOTICES.txt.

Source code
https://github.com/wenyileong/geoworkosint

Copyright (c) 2026 Wen Yi Leong.
