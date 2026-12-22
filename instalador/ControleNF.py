# ControleNF.exe: abre o Controle de Notas Fiscais e, antes, procura atualização no GitHub.
#
# - Lê a versão instalada no arquivo VERSION.
# - Consulta a última versão publicada (GitHub Releases do repositório REPO).
# - Se houver versão nova, baixa o pacote ControleNF-app.zip e troca os arquivos do programa.
#   A pasta "dados" (notas, banco, login) e a pasta ".venv" nunca são tocadas.
# - Depois abre o programa, como o Iniciar.bat.
# Sem internet, ou se algo der errado na atualização, o programa abre na versão atual.
import ctypes
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile

REPO = "smashfertilizante-dot/controle-nf"
PACOTE = "ControleNF-app.zip"
PROTEGIDOS = {"dados", ".venv", "__pycache__"}
SEM_JANELA = 0x08000000  # CREATE_NO_WINDOW

PASTA = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
os.chdir(PASTA)
os.makedirs(os.path.join(PASTA, "dados"), exist_ok=True)
logging.basicConfig(filename=os.path.join(PASTA, "dados", "atualizacao.log"), level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")


def caixa(texto, icone=0x40):
    ctypes.windll.user32.MessageBoxW(None, texto, "ControleNF", icone)


def erro(texto):
    caixa(texto, 0x10)
    sys.exit(1)


def versao_local():
    try:
        with open(os.path.join(PASTA, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "0.0.0"


def numeros(v):
    v = v.strip().lstrip("vV")
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return (0,)


def baixar(url, destino=None, limite=6):
    req = urllib.request.Request(url, headers={"User-Agent": "ControleNF-atualizador",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=limite) as r:
        if destino is None:
            return r.read()
        with open(destino, "wb") as f:
            shutil.copyfileobj(r, f)


def hash_arquivo(caminho):
    try:
        with open(caminho, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def atualizar():
    """Devolve a versão nova instalada, ou None."""
    atual = versao_local()
    try:
        info = json.loads(baixar(f"https://api.github.com/repos/{REPO}/releases/latest"))
    except Exception as e:
        logging.info("Sem consulta de atualização (%s). Versão atual %s.", e, atual)
        return None
    nova = info.get("tag_name", "").lstrip("vV")
    if numeros(nova) <= numeros(atual):
        logging.info("Já está na última versão (%s).", atual)
        return None
    url = next((a["browser_download_url"] for a in info.get("assets", []) if a.get("name") == PACOTE), None)
    if not url:
        logging.warning("Versão %s publicada sem o pacote %s.", nova, PACOTE)
        return None

    logging.info("Atualizando de %s para %s.", atual, nova)
    temp = tempfile.mkdtemp(prefix="controlenf-")
    try:
        zip_local = os.path.join(temp, PACOTE)
        baixar(url, zip_local, limite=60)
        with zipfile.ZipFile(zip_local) as z:
            if z.testzip() is not None or "app.py" not in z.namelist():
                raise ValueError("pacote inválido")
            z.extractall(os.path.join(temp, "novo"))
        novo = os.path.join(temp, "novo")
        req_antes = hash_arquivo(os.path.join(PASTA, "requirements.txt"))
        exe_atual = os.path.abspath(sys.executable) if getattr(sys, "frozen", False) else None

        for raiz, pastas, arquivos in os.walk(novo):
            rel = os.path.relpath(raiz, novo)
            if rel.split(os.sep)[0] in PROTEGIDOS:
                continue
            pastas[:] = [p for p in pastas if not (rel == "." and p in PROTEGIDOS)]
            destino_dir = os.path.join(PASTA, rel) if rel != "." else PASTA
            os.makedirs(destino_dir, exist_ok=True)
            for nome in arquivos:
                origem = os.path.join(raiz, nome)
                destino = os.path.join(destino_dir, nome)
                if exe_atual and os.path.abspath(destino) == exe_atual:
                    # O Windows deixa renomear o .exe em uso; o antigo é apagado na próxima abertura.
                    velho = exe_atual + ".old"
                    if os.path.exists(velho):
                        os.remove(velho)
                    os.replace(exe_atual, velho)
                shutil.copy2(origem, destino)

        if hash_arquivo(os.path.join(PASTA, "requirements.txt")) != req_antes:
            python = os.path.join(PASTA, ".venv", "Scripts", "python.exe")
            if os.path.exists(python):
                subprocess.run([python, "-m", "pip", "install", "--disable-pip-version-check", "-q",
                                "-r", "requirements.txt"], check=False, creationflags=SEM_JANELA)
        logging.info("Atualizado para %s.", nova)
        return nova
    except Exception:
        logging.exception("Falha ao atualizar para %s; abrindo a versão atual.", nova)
        return None
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def preparar_ambiente():
    python = os.path.join(PASTA, ".venv", "Scripts", "python.exe")
    if os.path.exists(os.path.join(PASTA, ".venv", "Scripts", "pythonw.exe")):
        return
    caixa("Preparando o sistema pela primeira vez.\nPode levar alguns minutos. Clique em OK e aguarde.")
    for cmd in (["py", "-3.12", "-m", "venv", ".venv"], ["py", "-3", "-m", "venv", ".venv"],
                ["python", "-m", "venv", ".venv"]):
        try:
            subprocess.run(cmd, check=True, creationflags=SEM_JANELA)
            if os.path.exists(python):
                break
        except Exception:
            pass
    if not os.path.exists(python):
        erro("Não foi possível encontrar o Python.\nInstale o Python 3.12 em python.org e abra o ControleNF de novo.")
    r = subprocess.run([python, "-m", "pip", "install", "--disable-pip-version-check", "-q",
                        "-r", "requirements.txt"], creationflags=SEM_JANELA)
    if r.returncode != 0:
        erro("Não foi possível instalar o que o sistema precisa.\nVerifique a internet e tente de novo.")


def main():
    velho = (os.path.abspath(sys.executable) + ".old") if getattr(sys, "frozen", False) else None
    if velho and os.path.exists(velho):
        try:
            os.remove(velho)
        except OSError:
            pass
    if not os.path.exists(os.path.join(PASTA, "app.py")):
        erro("Não achei os arquivos do sistema.\nReinstale o ControleNF.")

    nova = None if "--sem-atualizar" in sys.argv else atualizar()
    preparar_ambiente()
    subprocess.Popen([os.path.join(PASTA, ".venv", "Scripts", "pythonw.exe"), "app.py"],
                     cwd=PASTA, creationflags=SEM_JANELA)
    if nova:
        caixa(f"O ControleNF foi atualizado para a versão {nova}.")


if __name__ == "__main__":
    main()
