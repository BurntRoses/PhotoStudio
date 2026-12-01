[Setup]
AppId=org.photostudio.desktop
AppName=PhotoStudio
AppVersion={#PhotoStudioVersion}
DefaultDirName={localappdata}\Programs\PhotoStudio
DefaultGroupName=PhotoStudio
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\PhotoStudio.exe
SetupIconFile=PhotoStudio.ico
OutputBaseFilename=PhotoStudio-Windows-x64-Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "{#BuildRoot}\PhotoStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\PhotoStudio"; Filename: "{app}\PhotoStudio.exe"
