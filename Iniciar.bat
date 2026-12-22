@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Preparando o sistema pela primeira vez, aguarde...
  py -3.12 -m venv .venv 2>nul || python -m venv .venv
  if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Nao foi possivel encontrar o Python. Instale o Python 3.12 em python.org
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
)
start "" ".venv\Scripts\pythonw.exe" app.py
