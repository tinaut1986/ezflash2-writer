; Windows installer (Inno Setup 6). Built by .github/workflows/build-release.yml:
;   iscc /DVersion=X.Y.Z packaging\installer.iss
; Input: dist\EZFlash2Writer\ (PyInstaller), packaging\driver\wdi-simple.exe (libwdi, LGPLv3, built by
; packaging\driver\build_wdi_simple.ps1) and packaging\driver\ezdriver.ps1.
; Output: dist\EZFlash2Writer-X.Y.Z-win-x64-setup.exe
;
; Per-user install (no administrator rights), so the app can update itself: the updater runs a newer
; setup with /SILENT, which closes the app, installs and starts it again.
;
; The writer's WinUSB driver is the one step that needs an administrator: after copying the files, an
; interactive install that finds no driver runs driver\ezdriver.ps1 -Install elevated (one UAC prompt, a few
; seconds). Silent updates never ask. The uninstaller offers to remove the driver.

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
Source: "driver\wdi-simple.exe"; DestDir: "{app}\driver"; Flags: ignoreversion
Source: "driver\ezdriver.ps1"; DestDir: "{app}\driver"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; a new version replaces the whole program folder (old Qt or Python files must not stay behind)
Type: filesandordirs; Name: "{app}\_internal"
; Zadig, which earlier versions used for the driver
Type: files; Name: "{app}\driver\zadig.exe"
Type: files; Name: "{app}\driver\zadig.ini"

[UninstallDelete]
Type: files; Name: "{app}\driver\ezdriver.log"

[Icons]
Name: "{autoprograms}\EZ-Flash II Writer"; Filename: "{app}\EZFlash2Writer.exe"
Name: "{autodesktop}\EZ-Flash II Writer"; Filename: "{app}\EZFlash2Writer.exe"; Tasks: desktopicon

[Run]
; also after a silent update: the app starts again by itself
Filename: "{app}\EZFlash2Writer.exe"; Description: "{cm:LaunchProgram,EZ-Flash II Writer}"; Flags: nowait postinstall

[CustomMessages]
es.DriverInstalling=Instalando el driver USB del grabador...
en.DriverInstalling=Installing the writer's USB driver...
es.DriverNotInstalled=No se ha instalado el driver USB del grabador. Puedes instalarlo más tarde desde la app con «Instalar driver USB…».%n%nDetalles: %1
en.DriverNotInstalled=The writer's USB driver was not installed. You can install it later from the app with "Install USB driver…".%n%nDetails: %1
es.DriverRemoveAsk=¿Quitar también el driver USB del grabador EZ-Writer?%n%nPide permiso de administrador. Si otro programa usa el grabador, contesta No.
en.DriverRemoveAsk=Also remove the EZ-Writer's USB driver?%n%nIt asks for administrator rights. If another program uses the writer, answer No.

[Code]
function DriverScript(const Action: String): String;
begin
  Result := '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + ExpandConstant('{app}\driver\ezdriver.ps1')
    + '" ' + Action;
end;

// Setup is a 32-bit program: this starts the 32-bit PowerShell, and ezdriver.ps1 reaches the 64-bit pnputil
// through Sysnative. (The sysnative constant cannot be used here: an elevated start goes through a 64-bit
// Windows service, for which that folder does not exist.)
function PowerShellExe: String;
begin
  Result := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
end;

function DriverLog: String;
begin
  Result := ExpandConstant('{app}\driver\ezdriver.log');
end;

{ ezdriver.ps1 -Check: 0 = both identities of the writer have a driver, 1 = one has, 2 = none; -1 = could not run }
function DriverState: Integer;
var
  Code: Integer;
begin
  if Exec(PowerShellExe, DriverScript('-Check'), '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := Code
  else
    Result := -1;
end;

{ ezdriver.ps1 with administrator rights (UAC prompt); true when it ran and ended well }
function RunDriverScriptElevated(const Action: String): Boolean;
var
  Code: Integer;
begin
  Result := ShellExec('runas', PowerShellExe,
    DriverScript(Action + ' -Log "' + DriverLog + '"'),
    '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not WizardSilent and (DriverState <> 0) then
  begin
    WizardForm.StatusLabel.Caption := CustomMessage('DriverInstalling');
    if not RunDriverScriptElevated('-Install') then
      MsgBox(FmtMessage(CustomMessage('DriverNotInstalled'), [DriverLog]), mbInformation, MB_OK);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  State: Integer;
begin
  if (CurUninstallStep = usUninstall) and not UninstallSilent then
  begin
    State := DriverState;
    if ((State = 0) or (State = 1)) and (MsgBox(CustomMessage('DriverRemoveAsk'), mbConfirmation, MB_YESNO) = IDYES) then
      RunDriverScriptElevated('-Uninstall');
  end;
end;
