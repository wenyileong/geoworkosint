@echo off
rem Builds dist\GeoWorkOSINT\GeoWorkOSINT.exe on Windows from this source folder and self-tests it.
rem Requires Python 3.12 or 3.13 (python.org installer, "Add python.exe to PATH" ticked). Run from the project folder.
setlocal
cd /d "%~dp0\.."
python -m venv .build-venv || goto :error
call .build-venv\Scripts\activate.bat || goto :error
python -m pip install --upgrade pip || goto :error
python -m pip install --require-hashes --no-deps -r requirements\build-windows.txt || goto :error
python -m pip install --no-deps --no-build-isolation . || goto :error
python packaging\version_info.py || goto :error
pyinstaller --noconfirm --clean packaging\geoworkosint.spec || goto :error
dist\GeoWorkOSINT\GeoWorkOSINT.exe selftest || goto :error
python packaging\third_party_notices.py dist\GeoWorkOSINT\THIRD_PARTY_NOTICES.txt dist\GeoWorkOSINT || goto :error
copy /y packaging\READ_ME_FIRST.txt dist\GeoWorkOSINT\ >nul
copy /y README.md dist\GeoWorkOSINT\ >nul
copy /y CHANGELOG.md dist\GeoWorkOSINT\ >nul
echo.
echo Built and self-tested: %CD%\dist\GeoWorkOSINT\GeoWorkOSINT.exe
pause
exit /b 0
:error
echo.
echo Build failed. See the messages above.
pause
exit /b 1
