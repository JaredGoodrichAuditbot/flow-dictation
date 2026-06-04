; Inno Setup script - turns dist\flow\ into a normal Windows installer.
; Built automatically by MAKE_INSTALLER.bat (which also installs Inno Setup),
; or open this file in the Inno Setup Compiler and click Build.
; Produces:  Output\FlowSetup.exe

#define AppName "Flow Dictation"
#define AppVersion "1.0.0"
#define AppExe "flow.exe"

[Setup]
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Flow
DefaultDirName={autopf}\Flow
DefaultGroupName=Flow Dictation
DisableProgramGroupPage=yes
DisableDirPage=auto
UninstallDisplayIcon={app}\{#AppExe}
OutputBaseFilename=FlowSetup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Admin so the global Right-Ctrl hotkey works in every app, incl. elevated ones.
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup";     Description: "Start Flow automatically when Windows starts"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "dist\flow\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\Flow Dictation";    Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall Flow";    Filename: "{uninstallexe}"
Name: "{autodesktop}\Flow Dictation"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{userstartup}\Flow Dictation"; Filename: "{app}\{#AppExe}"; Tasks: startup

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch Flow now"; Flags: nowait postinstall skipifsilent
