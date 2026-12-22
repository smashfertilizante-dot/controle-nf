"""Contas a pagar: parcelas das notas e arquivo de notas para o site (o controle de pagamento é feito no site)."""
import base64
import html
import json
import os
import re
from datetime import datetime

FORMATO = "controlenf-contas-a-pagar"
NAO_COBRA = re.compile(r"^\W*(dev|remessa|retorno|bonif|doa)", re.IGNORECASE)


def _fora(nota, tem_parcelas):
    """Motivo de a nota não ir para o site, ou '' se ela vai."""
    if nota["contas_pagar"] == "1":
        return ""
    if nota["contas_pagar"] == "0":
        return "Retirada por você"
    if nota["pagamento_real"] == "Sem pagamento":
        return "Marcada como sem pagamento"
    if tem_parcelas:
        return ""
    if NAO_COBRA.match(nota["natureza"] or ""):
        return "Devolução, remessa ou bonificação"
    # "Sem pagamento" escrito na nota não tira do site: às vezes a cobrança vem à parte.
    return ""


def listar(c):
    """Uma linha por parcela. Nota sem parcelas vira parcela única, sem vencimento (informado depois no site)."""
    parcelas = {}
    for d in c.execute("SELECT nota_id, vencimento, valor FROM duplicatas ORDER BY nota_id, id"):
        parcelas.setdefault(d["nota_id"], []).append((d["vencimento"] or "", d["valor"] or 0))
    contas = []
    for n in c.execute(
        """SELECT id, chave, numero, natureza, emissao, emit_doc, emit_nome, emit_fantasia, valor_total,
                  forma_pagamento, pagamento_real, pix_chave, contas_pagar FROM notas"""
    ):
        da_nota = parcelas.get(n["id"])
        fora = _fora(n, bool(da_nota))
        lista = da_nota or [("", n["valor_total"] or 0)]
        for i, (vencimento, valor) in enumerate(lista, start=1):
            contas.append({
                "nota_id": n["id"], "chave": n["chave"], "numero": n["numero"],
                "parcela": i, "total_parcelas": len(lista),
                "fornecedor": html.unescape(n["emit_nome"] or n["emit_fantasia"] or ""),  # razão social
                "fornecedor_doc": n["emit_doc"] or "",
                "natureza": n["natureza"] or "", "emissao": (n["emissao"] or "")[:10],
                "vencimento": vencimento[:10],
                "valor": round(valor, 2),
                "forma": n["pagamento_real"] or n["forma_pagamento"] or "",
                "pix_chave": n["pix_chave"] or "",
                "fora": fora,
            })
    contas.sort(key=lambda x: (x["emissao"] or "0000", x["nota_id"], x["parcela"]), reverse=True)
    return contas


def exportar(contas, pasta, mes="", danfe=None):
    """Grava o arquivo das notas para o site (que só acrescenta as que ainda não tem).
    mes = 'AAAA-MM' limita às notas emitidas naquele mês; vazio exporta todas.
    danfe(nota_id) devolve o PDF (bytes) ou None; vai no arquivo em base64 para o site guardar.
    Devolve (caminho, quantidade de parcelas, DANFEs incluídos, notas sem DANFE)."""
    pacote, faltam = montar(contas, mes, danfe)
    if not pacote:
        return None, 0, 0, 0
    nome = f"notas para o site {mes or 'todas'} ({datetime.now():%Y-%m-%d %Hh%M}).json"
    caminho = os.path.join(pasta, nome)
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(pacote, f, ensure_ascii=False, indent=1)
    return caminho, len(pacote["contas"]), len(pacote["danfes"]), faltam


def montar(contas, mes="", danfe=None):
    """Monta o pacote de notas no formato que o site importa (arquivo ou envio direto).
    Devolve (pacote ou None se não há notas, notas sem DANFE)."""
    agora = datetime.now().astimezone()
    dados = [{
        "chave_origem": f"{x['chave']}-{x['parcela']}",
        "nota_chave": x["chave"], "nota_numero": x["numero"],
        "parcela": x["parcela"], "total_parcelas": x["total_parcelas"],
        "fornecedor": x["fornecedor"], "fornecedor_doc": x["fornecedor_doc"],
        "descricao": x["natureza"], "emissao": x["emissao"] or None,
        "vencimento": x["vencimento"] or None, "valor": x["valor"],
        "forma_pagamento": x["forma"], "pix_chave": x["pix_chave"],
        "pago_em": None,
    } for x in contas if not x["fora"] and x["emissao"].startswith(mes)]
    if not dados:
        return None, 0
    danfes, faltam = {}, 0
    if danfe:
        notas = {x["chave"]: x["nota_id"] for x in contas if not x["fora"] and x["emissao"].startswith(mes)}
        for chave, nid in notas.items():
            pdf = danfe(nid)
            if pdf:
                danfes[chave] = base64.b64encode(pdf).decode("ascii")
            else:
                faltam += 1
    return {"formato": FORMATO, "versao": 1, "gerado_em": agora.isoformat(), "contas": dados, "danfes": danfes}, faltam
