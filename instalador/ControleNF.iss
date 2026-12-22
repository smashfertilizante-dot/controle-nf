; Instalador do ControleNF (Inno Setup 6). Gerado por instalador\publicar.ps1.
#ifndef Versao
  #define Versao "1.0.0"
#endif

[Setup]
AppId={{6C1E2B7A-4F3D-4C8E-9A51-C0E7F1A2B3D4}
AppName=ControleNF
AppVersion={#Versao}
AppVerName=ControleNF {#Versao}
AppPublisher=FITTHOS Agroscience
AppPublisherURL=https://github.com/smashfertilizante-dot/controle-nf
; Instala na pasta do usuário: não pede administrador e o atualizador consegue trocar os arquivos.
DefaultDirName={%USERPROFILE}\ControleNF
DisableDirPage=auto
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\saida
OutputBaseFilename=ControleNF-Setup
SetupIconFile=controlenf.ico
UninstallDisplayIcon={app}\ControleNF.exe
UninstallDisplayName=ControleNF
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "atalho"; Description: "Criar atalho na Área de Trabalho"; GroupDescription: "Atalhos:"

[Files]
Source: "..\saida\pacote\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\ControleNF"; Filename: "{app}\ControleNF.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\ControleNF"; Filename: "{app}\ControleNF.exe"; WorkingDir: "{app}"; Tasks: atalho

[Run]
Filename: "{app}\ControleNF.exe"; Description: "Abrir o ControleNF agora"; Flags: nowait postinstall skipifsilent

; A pasta "dados" (notas, banco e login) e a ".venv" não são apagadas ao desinstalar.
