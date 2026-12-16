[Setup]
AppId=org.sovereignforlife.siri.local
AppName=SIRI Local
AppVersion=0.1.0
DefaultDirName={localappdata}\Programs\SIRI
UninstallDisplayIcon={app}\SIRI.exe
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..\..\artifacts\desktop
OutputBaseFilename=SIRI-Windows-x64
DisableProgramGroupPage=yes
WizardStyle=modern
Compression=lzma2
[Files]
Source: "..\..\artifacts\desktop\output\SIRI\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
[Icons]
Name: "{userprograms}\SIRI"; Filename: "{app}\SIRI.exe"
Name: "{userdesktop}\SIRI"; Filename: "{app}\SIRI.exe"
[Run]
Filename: "{app}\SIRI.exe"; Description: "Open SIRI"; Flags: postinstall nowait skipifsilent
