; Windows installer (Inno Setup 6). Built by .github/workflows/build-release.yml:
;   iscc /DVersion=X.Y.Z packaging\installer.iss
; Input: dist\EZFlash2Writer\ (PyInstaller) and packaging\zadig.exe (Zadig, GPLv3, from libwdi's release).
; Output: dist\EZFlash2Writer-X.Y.Z-win-x64-setup.exe
;
; Per-user install (no administrator rights), so the app can update itself: the updater runs a newer
; setup with /SILENT, which closes the app, installs and starts it again.

#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6B0E8C51-3B7A-4C55-9D3C-2F7E5A1C9E21}
AppName=EZ-Flash II Writer
AppVersion={#Version}
AppVerName=EZ-Flash II Writer {#Version}
AppPublisher=tinaut1986
AppPublisherURL=https://github.com/tinaut1986/ezflash2-writer
AppSupportURL=https://github.com/tinaut1986/ezflash2-writer/issues
AppUpdatesURL=https://github.com/tinaut1986/ezflash2-writer/releases
DefaultDirName={localappdata}\Programs\EZ-Flash II Writer
DefaultGroupName=EZ-Flash II Writer
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=EZFlash2Writer-{#Version}-win-x64-setup
SetupIconFile=icon.ico
LicenseFile=..\LICENSE
UninstallDisplayIcon={app}\EZFlash2Writer.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\EZFlash2Writer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "zadig.exe"; DestDir: "{app}\driver"; Flags: ignoreversion
Source: "zadig.ini"; DestDir: "{app}\driver"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; a new version replaces the whole program folder (old Qt or Python files must not stay behind)
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\EZ-Flash II Writer"; Filename: "{app}\EZFlash2Writer.exe"
Name: "{autodesktop}\EZ-Flash II Writer"; Filename: "{app}\EZFlash2Writer.exe"; Tasks: desktopicon

[Run]
; also after a silent update: the app starts again by itself
Filename: "{app}\EZFlash2Writer.exe"; Description: "{cm:LaunchProgram,EZ-Flash II Writer}"; Flags: nowait postinstall
