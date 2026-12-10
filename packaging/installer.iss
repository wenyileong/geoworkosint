; Windows installer for GeoWork OSINT (0.12). Built by the build-windows workflow with Inno Setup
; (InnoSetup licence, zlib-style; see compliance/licence_register.csv):
;     iscc /DAppVersion=0.12.0 packaging\installer.iss
; Installs for the current user only (no administrator rights), adds a Start-menu entry for the program's
; own window and one for the verifier's help, and registers an uninstaller. It changes nothing else: no file
; associations, no services, no start-up entries. Case folders and settings are never removed by uninstalling.

#ifndef AppVersion
  #error AppVersion must be given: iscc /DAppVersion=x.y.z
#endif

[Setup]
AppId={{1E21AD31-3A67-40A8-AC7B-08F10D9D4701}
AppName=GeoWork OSINT
AppVersion={#AppVersion}
AppVerName=GeoWork OSINT {#AppVersion}
AppPublisher=Wen Yi Leong
AppPublisherURL=https://github.com/wenyileong/geoworkosint
DefaultDirName={localappdata}\Programs\GeoWork OSINT
DefaultGroupName=GeoWork OSINT
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\installer-out
OutputBaseFilename=GeoWorkOSINT_{#AppVersion}_setup
SetupIconFile=geoworkosint.ico
UninstallDisplayIcon={app}\GeoWork OSINT.exe
UninstallDisplayName=GeoWork OSINT {#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "..\dist\GeoWorkOSINT\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\GeoWork OSINT"; Filename: "{app}\GeoWork OSINT.exe"; WorkingDir: "{userdocs}"
Name: "{group}\GeoWork OSINT (in the browser)"; Filename: "{app}\GeoWorkOSINT.exe"; WorkingDir: "{userdocs}"
Name: "{group}\Read me first"; Filename: "{app}\READ_ME_FIRST.txt"
Name: "{group}\Uninstall GeoWork OSINT"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\GeoWork OSINT.exe"; Description: "Open GeoWork OSINT"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Only what the program itself wrote inside its own folder; nothing in the user's case folders or settings.
Type: filesandordirs; Name: "{app}\__pycache__"
