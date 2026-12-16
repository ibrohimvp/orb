; Orb installer (Inno Setup 6). Built by build.ps1.
#ifndef AppVersion
  #define AppVersion "0.3"
#endif
#ifndef SrcDir
  #define SrcDir "..\build\dist\Orb"
#endif
#ifndef OutDir
  #define OutDir "..\build\release"
#endif

[Setup]
AppId={{6B1E7F2A-4C1D-4E7B-9E1A-5A0C3D2B9F41}
AppName=Orb
AppVersion={#AppVersion}
AppVerName=Orb {#AppVersion}
AppPublisher=Orb
DefaultDirName={autopf}\Orb
DefaultGroupName=Orb
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutDir}
OutputBaseFilename=Orb-Setup-{#AppVersion}
SetupIconFile=orb.ico
UninstallDisplayIcon={app}\Orb.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Orb"; Filename: "{app}\Orb.exe"
Name: "{group}\Orb - Fix ADB driver"; Filename: "powershell.exe"; Parameters: "-ExecutionPolicy Bypass -File ""{app}\adb-driver-fix.ps1"""; IconFilename: "{app}\Orb.exe"
Name: "{group}\{cm:UninstallProgram,Orb}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Orb"; Filename: "{app}\Orb.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Orb.exe"; Description: "{cm:LaunchProgram,Orb}"; Flags: nowait postinstall skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  rc: Integer;
begin
  { stop a running adb server so the update can replace its files }
  if FileExists(ExpandConstant('{app}\adb\adb.exe')) then
    Exec(ExpandConstant('{app}\adb\adb.exe'), 'kill-server', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Result := '';
end;

[UninstallRun]
Filename: "{app}\adb\adb.exe"; Parameters: "kill-server"; Flags: runhidden skipifdoesntexist; RunOnceId: "KillAdb"
