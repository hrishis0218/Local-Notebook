[Setup]
AppId=LocalNotebook.HrishikeshKamble
AppName=Local Notebook
AppVersion=0.1.0
DefaultDirName={localappdata}\Programs\Local Notebook
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
DisableProgramGroupPage=yes
OutputDir=..\release
OutputBaseFilename=Local-Notebook-Setup-x64
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayIcon={app}\runtime\python.exe

[Files]
Source: "..\bundle\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Local Notebook"; Filename: "{app}\runtime\python.exe"; Parameters: """{app}\launch.py"""; WorkingDir: "{app}"
