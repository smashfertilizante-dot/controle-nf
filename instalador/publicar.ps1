# Gera uma versão nova do ControleNF.
#   .\instalador\publicar.ps1 -Versao 1.0.1            -> só gera os arquivos em saida\
#   .\instalador\publicar.ps1 -Versao 1.0.1 -Publicar  -> gera e publica no GitHub (Release v1.0.1)
# Os programas instalados procuram a Release mais nova ao abrir e se atualizam sozinhos.
param(
  [Parameter(Mandatory = $true)][string]$Versao,
  [switch]$Publicar
)
$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent $PSScriptRoot
Set-Location $raiz
if ($Versao -notmatch '^\d+\.\d+\.\d+$') { throw "Use o formato 1.2.3" }

# 1. Versão
Set-Content -Path VERSION -Value $Versao -Encoding ascii -NoNewline

# 2. ControleNF.exe (abre o sistema e atualiza)
$venv = Join-Path $PSScriptRoot '.build-venv'
if (-not (Test-Path "$venv\Scripts\pyinstaller.exe")) {
  py -3.12 -m venv $venv
  & "$venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check pyinstaller
}
$build = Join-Path $raiz 'saida\build'
& "$venv\Scripts\pyinstaller.exe" --onefile --noconsole --clean --log-level WARN --name ControleNF `
  --icon "$PSScriptRoot\controlenf.ico" --distpath "$build\dist" --workpath "$build\work" --specpath $build `
  "$PSScriptRoot\ControleNF.py"
if ($LASTEXITCODE -ne 0) { throw "Falha ao gerar o ControleNF.exe" }

# 3. Pacote com os arquivos do programa (nunca inclui dados nem .venv)
$pacote = Join-Path $raiz 'saida\pacote'
if (Test-Path $pacote) { Remove-Item $pacote -Recurse -Force }
New-Item -ItemType Directory -Force "$pacote\static" | Out-Null
Copy-Item app.py, contas.py, danfe.py, db.py, nfe_parser.py, requirements.txt, Iniciar.bat, VERSION $pacote
Copy-Item static\* "$pacote\static"
Copy-Item "$build\dist\ControleNF.exe" $pacote
$zip = Join-Path $raiz 'saida\ControleNF-app.zip'
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path "$pacote\*" -DestinationPath $zip

# 4. Instalador
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
  Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Instale o Inno Setup 6 (winget install JRSoftware.InnoSetup)" }
& $iscc /Q "/DVersao=$Versao" "$PSScriptRoot\ControleNF.iss"
if ($LASTEXITCODE -ne 0) { throw "Falha ao gerar o instalador" }
Write-Host "Gerado: saida\ControleNF-Setup.exe e saida\ControleNF-app.zip (versão $Versao)"

# 5. Publicação no GitHub
if ($Publicar) {
  git add -A
  git commit -m "Versão $Versao"
  git push
  gh release create "v$Versao" "saida\ControleNF-Setup.exe" "saida\ControleNF-app.zip" `
    --title "ControleNF $Versao" --notes "Versão $Versao do ControleNF."
  Write-Host "Publicado: v$Versao"
}
