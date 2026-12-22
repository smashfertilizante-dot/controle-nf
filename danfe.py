"""Geração do DANFE (PDF) a partir do XML da nota."""
import os
import re


class ErroDanfe(Exception):
    pass


def _texto_xml(dados: bytes) -> str:
    dados = dados.lstrip(b"\xef\xbb\xbf")
    try:
        return dados.decode("utf-8")
    except UnicodeDecodeError:
        return dados.decode("latin-1")


def gerar_danfe(xml: bytes, modelo: str, destino: str) -> str:
    """Gera o PDF em `destino` e devolve o caminho. NF-e (55) ou NFC-e (65)."""
    texto = _texto_xml(xml)
    try:
        if modelo == "65":
            from brazilfiscalreport.danfce import Danfce
            pdf = Danfce(xml=texto)
        else:
            from brazilfiscalreport.danfe import Danfe
            pdf = Danfe(xml=texto)
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        pdf.output(destino)
    except Exception as e:  # noqa: BLE001
        raise ErroDanfe(f"Não foi possível gerar o DANFE desta nota ({type(e).__name__}: {e}).") from e
    return destino


def nome_arquivo(nota) -> str:
    """Ex.: 'DANFE 1234-1 Fornecedor Exemplo.pdf'."""
    emitente = nota["emit_fantasia"] or nota["emit_nome"] or ""
    emitente = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", emitente).strip()[:60]
    return f"DANFE {nota['numero']}-{nota['serie']} {emitente}".strip() + ".pdf"
