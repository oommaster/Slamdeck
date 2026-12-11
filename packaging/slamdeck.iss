; Inno Setup script for the Windows installer. Built by .github/workflows/windows.yml:
;   iscc /DAppVersion=0.2.0 packaging\slamdeck.iss
; Installs per user (no admin prompt) into %LOCALAPPDATA%\Programs\Slamdeck.
; Your sounds and settings live elsewhere (%APPDATA%) and survive updates/uninstall.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6A2D1C9E-4F7B-4C1E-9B8E-5D3A1F2E7C40}
AppName=Slamdeck
AppVersion={#AppVersion}
AppPublisher=oommaster
AppPublisherURL=https://github.com/oommaster/Slamdeck
DefaultDirName={localappdata}\Programs\Slamdeck
DefaultGroupName=Slamdeck
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Slamdeck-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
UninstallDisplayIcon={app}\Slamdeck.exe
SetupIconFile=..\slamdeck\assets\slamdeck.ico

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start Slamdeck when I sign in to Windows"; GroupDescription: "Shortcuts:"; Flags: unchecked

[Files]
Source: "..\dist\Slamdeck\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Old files from a previous version (e.g. a removed library) would otherwise linger.
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\Slamdeck"; Filename: "{app}\Slamdeck.exe"
Name: "{autodesktop}\Slamdeck"; Filename: "{app}\Slamdeck.exe"; Tasks: desktopicon
Name: "{userstartup}\Slamdeck"; Filename: "{app}\Slamdeck.exe"; Tasks: startup

[Run]
; Also runs after a silent in-app update, which is how the new version restarts.
Filename: "{app}\Slamdeck.exe"; Description: "Start Slamdeck"; Flags: nowait postinstall
