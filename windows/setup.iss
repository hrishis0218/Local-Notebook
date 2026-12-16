[Setup]
AppId=LocalNotebook.HrishikeshKamble.Preview
AppName=Local Notebook Preview
AppVersion=0.2.1
DefaultDirName={localappdata}\Programs\Local Notebook Preview
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
DisableProgramGroupPage=yes
OutputDir=..\release
OutputBaseFilename=Local-Notebook-Setup-x64
Compression=lzma2/max
SolidCompression=yes
SetupIconFile=..\bundle\book.ico
UninstallDisplayIcon={app}\book.ico

[Files]
Source: "..\bundle\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Local Notebook Preview"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\launch.py"""; WorkingDir: "{app}"; IconFilename: "{app}\book.ico"
Name: "{autodesktop}\Local Notebook Preview"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\launch.py"""; WorkingDir: "{app}"; IconFilename: "{app}\book.ico"
