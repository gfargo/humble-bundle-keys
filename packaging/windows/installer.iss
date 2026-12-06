; Inno Setup script for the Windows installer.
;   iscc /DVersion=0.7.2 /DArch=x64 packaging\windows\installer.iss
; Installs per user (no admin prompt) from dist\humble-bundle-keys.

#ifndef Version
  #define Version "0.0.0"
#endif
#ifndef Arch
  #define Arch "x64"
#endif

[Setup]
AppId={{6F2C1E4B-8D7A-4B9E-9C55-2B1F0E7A3D41}
AppName=Humble Bundle Keys
AppVersion={#Version}
AppPublisher=Griffen Fargo
AppPublisherURL=https://humble-bundle-keys.griffen.codes
DefaultDirName={localappdata}\Programs\Humble Bundle Keys
DefaultGroupName=Humble Bundle Keys
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed={#Arch}compatible
ArchitecturesInstallIn64BitMode={#Arch}compatible
OutputDir=..\..\dist
OutputBaseFilename=humble-bundle-keys-{#Version}-windows-{#Arch}-setup
SetupIconFile=..\icons\icon.ico
UninstallDisplayIcon={app}\humble-bundle-keys.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\..\LICENSE

[Files]
Source: "..\..\dist\humble-bundle-keys\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Humble Bundle Keys"; Filename: "{app}\humble-bundle-keys.exe"
Name: "{autodesktop}\Humble Bundle Keys"; Filename: "{app}\humble-bundle-keys.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Run]
Filename: "{app}\humble-bundle-keys.exe"; Description: "{cm:LaunchProgram,Humble Bundle Keys}"; Flags: nowait postinstall skipifsilent
