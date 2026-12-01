; Inno Setup script for AITOMIX. Compiled by installer/build.ps1, which passes:
;   /DMyAppVersion=x.y.z   /DSourceDir=<PyInstaller dist\AITOMIX>   /DOutputDir=<dist\installer>
;
; Updates: every version uses the same AppId, so running a newer Setup.exe upgrades
; the installed copy in place. Per-user install (no admin rights, no UAC prompt), so
; the in-app updater can run it silently. Settings (registry) and %APPDATA%\AITOMIX
; are left untouched by upgrades and by uninstall.

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppName "AITOMIX"
#define MyAppExe "AITOMIX.exe"

[Setup]
AppId={{6F3B2C1E-8A4D-4E57-9B1A-2C7D5E9F0A41}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=AITOMIX
VersionInfoVersion={#MyAppVersion}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename={#MyAppName}-Setup-{#MyAppVersion}
SetupIconFile=aitomix.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Close a running AITOMIX before replacing its files, and reopen it after an update
CloseApplications=force
RestartApplications=no
; Reuse the previous install folder/choices on upgrade
UsePreviousAppDir=yes
UsePreviousTasks=yes

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Remove the previous build's runtime first, so files dropped between versions don't linger
Type: filesandordirs; Name: "{app}\_internal"
; Older installers put the shortcut in a Start-menu subfolder; drop it so only the new one remains
Type: filesandordirs; Name: "{autoprograms}\{#MyAppName}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; Start menu: a single shortcut directly under Programs, so AITOMIX shows in the Windows
; Start menu / "All apps" list (and can be pinned). AppUserModelID matches the one the app
; sets at runtime, so the pinned/taskbar icon groups with the running window.
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExe}"; Comment: "{#MyAppName}"; AppUserModelID: "AITOMIX.DJ"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExe}"; AppUserModelID: "AITOMIX.DJ"; Tasks: desktopicon

[Run]
; Interactive install: optional "Launch AITOMIX" checkbox. Silent update (from the app): relaunch it.
Filename: "{app}\{#MyAppExe}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#MyAppExe}"; Flags: nowait; Check: RelaunchAfterSilentUpdate

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Code]
// Silent installs come from the in-app updater, which expects the app to reopen.
// Pass /NOLAUNCH for unattended deployments that must not start it.
function RelaunchAfterSilentUpdate: Boolean;
begin
  Result := WizardSilent and (Pos('/NOLAUNCH', UpperCase(GetCmdTail)) = 0);
end;
