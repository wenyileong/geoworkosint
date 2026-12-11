; Windows installer for GeoWork OSINT (0.12). Built by the build-windows workflow with Inno Setup
; (InnoSetup licence, zlib-style; see compliance/licence_register.csv):
;     iscc /DAppVersion=0.12.0 packaging\installer.iss
; Installs for the current user only (no administrator rights), adds a Start-menu entry for the program's
; own window and one for the verifier's help, and registers an uninstaller. Two choices, both off unless ticked
; (0.14, UI-19), add file-manager integration for the current user only: opening .gwbackup backups, and an
; "Open in GeoWork OSINT" entry on folders' right-click menu. Both are removed by the uninstaller. Nothing else
; changes: no services, no start-up entries, nothing for other users. Case folders and settings are never
; removed by uninstalling.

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
ChangesAssociations=yes

[Tasks]
Name: "assocbackup"; Description: "Open GeoWork backups (.gwbackup) with GeoWork OSINT"; GroupDescription: "Optional, for your account only:"; Flags: unchecked
Name: "foldermenu"; Description: "Add ""Open in GeoWork OSINT"" to folders' right-click menu"; GroupDescription: "Optional, for your account only:"; Flags: unchecked

[Registry]
; .gwbackup: the program is offered for it (OpenWithProgids) and made its default only where nothing else claims it;
; uninstalling removes our values, and the keys too once nothing else is left in them
Root: HKCU; Subkey: "Software\Classes\.gwbackup"; ValueType: string; ValueName: ""; ValueData: "GeoWorkOSINT.Backup"; Flags: uninsdeletevalue uninsdeletekeyifempty createvalueifdoesntexist; Tasks: assocbackup
Root: HKCU; Subkey: "Software\Classes\.gwbackup\OpenWithProgids"; ValueType: string; ValueName: "GeoWorkOSINT.Backup"; ValueData: ""; Flags: uninsdeletevalue uninsdeletekeyifempty; Tasks: assocbackup
Root: HKCU; Subkey: "Software\Classes\GeoWorkOSINT.Backup"; ValueType: string; ValueName: ""; ValueData: "GeoWork OSINT backup"; Flags: uninsdeletekey; Tasks: assocbackup
Root: HKCU; Subkey: "Software\Classes\GeoWorkOSINT.Backup\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\GeoWork OSINT.exe,0"; Tasks: assocbackup
Root: HKCU; Subkey: "Software\Classes\GeoWorkOSINT.Backup\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\GeoWork OSINT.exe"" --open ""%1"""; Tasks: assocbackup
; folders: one menu entry, which opens the folder on the Case page (a case is checked; anything else is said)
Root: HKCU; Subkey: "Software\Classes\Directory\shell\GeoWorkOSINT"; ValueType: string; ValueName: ""; ValueData: "Open in GeoWork OSINT"; Flags: uninsdeletekey; Tasks: foldermenu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\GeoWorkOSINT"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\GeoWork OSINT.exe,0"; Tasks: foldermenu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\GeoWorkOSINT\command"; ValueType: string; ValueName: ""; ValueData: """{app}\GeoWork OSINT.exe"" --open ""%1"""; Tasks: foldermenu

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
