"""Leitura de arquivos XML de NF-e / NFC-e (modelos 55 e 65)."""
import re
import xml.etree.ElementTree as ET


class NotaInvalida(Exception):
    """O arquivo não é uma NF-e que o sistema consiga ler."""


# Tabela oficial do campo tPag (meio de pagamento) -> (descrição, categoria)
FORMAS_PAGAMENTO = {
    "01": ("Dinheiro", "Dinheiro"),
    "02": ("Cheque", "Cheque"),
    "03": ("Cartão de crédito", "Cartão"),
    "04": ("Cartão de débito", "Cartão"),
    "05": ("Crédito loja", "Crédito loja"),
    "10": ("Vale alimentação", "Vale"),
    "11": ("Vale refeição", "Vale"),
    "12": ("Vale presente", "Vale"),
    "13": ("Vale combustível", "Vale"),
    "14": ("Duplicata mercantil", "Outros"),
    "15": ("Boleto bancário", "Boleto"),
    "16": ("Depósito bancário", "Transferência"),
    "17": ("PIX", "PIX"),
    "18": ("Transferência bancária / carteira digital", "Transferência"),
    "19": ("Programa de fidelidade / cashback", "Outros"),
    "20": ("PIX estático", "PIX"),
    "21": ("Crédito em loja", "Crédito loja"),
    "22": ("Pagamento eletrônico não informado", "Outros"),
    "90": ("Sem pagamento", "Sem pagamento"),
    "99": ("Outros", "Outros"),
}
RX_PIX = re.compile(r"\bpix\b", re.I)
RX_BOLETO = re.compile(r"\bboletos?\b", re.I)
RX_CHAVE_PIX = re.compile(
    r"(?:chave\s+)?pix\s*(?:\(\s*(?:cnpj|cpf|e-?mail|telefone|celular|aleat[óo]ria)\s*\))?\s*[:\-=]\s*([^\s;,|]{5,})",
    re.I,
)


def _pagamentos(inf, info_complementar, tem_duplicatas):
    dets = inf.findall("pag/detPag") or [p for p in inf.findall("pag") if p.find("tPag") is not None]
    pagamentos = []
    for dp in dets:
        cod = _t(dp, "tPag")
        cod = cod.zfill(2) if cod else ""
        descricao, categoria = FORMAS_PAGAMENTO.get(cod, (f"Código {cod}" if cod else "Não informado", "Outros"))
        if cod == "99" and _t(dp, "xPag"):
            descricao = _t(dp, "xPag")
        pagamentos.append({
            "codigo": cod,
            "forma": categoria,
            "descricao": descricao,
            "valor": _n(dp, "vPag"),
            "prazo": {"0": "À vista", "1": "A prazo"}.get(_t(dp, "indPag"), ""),
        })

    categorias = list(dict.fromkeys(p["forma"] for p in pagamentos))
    origem = "nfe" if categorias else ""
    generico = (not categorias or set(categorias) <= {"Outros"}
                or (categorias == ["Sem pagamento"] and tem_duplicatas))
    if generico:
        texto = " ".join([info_complementar] + [_t(dp, "xPag") for dp in dets])
        achados = [nome for nome, rx in (("PIX", RX_PIX), ("Boleto", RX_BOLETO)) if rx.search(texto)]
        if achados:
            categorias, origem = achados, "texto"

    chave_pix = ""
    m = RX_CHAVE_PIX.search(info_complementar or "")
    if m:
        candidata = m.group(1).rstrip(".)")
        if any(ch.isdigit() for ch in candidata) or "@" in candidata:
            chave_pix = candidata

    return pagamentos, " + ".join(categorias), origem, chave_pix


def _limpar_namespaces(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]


def _t(el, caminho):
    if el is None:
        return ""
    achado = el.find(caminho)
    if achado is None or achado.text is None:
        return ""
    return achado.text.strip()


def _n(el, caminho):
    valor = _t(el, caminho)
    try:
        return float(valor) if valor else 0.0
    except ValueError:
        return 0.0


def _documento(el):
    return _t(el, "CNPJ") or _t(el, "CPF") or _t(el, "idEstrangeiro")


def parse_nfe(dados: bytes) -> dict:
    """Retorna {'nota': {...}, 'itens': [...], 'duplicatas': [...]}."""
    dados = dados.lstrip(b"\xef\xbb\xbf").strip()
    if not dados:
        raise NotaInvalida("Arquivo vazio.")
    try:
        root = ET.fromstring(dados)
    except ET.ParseError as e:
        raise NotaInvalida(f"O arquivo não é um XML válido ({e}).")

    _limpar_namespaces(root)
    inf = root if root.tag == "infNFe" else root.find(".//infNFe")
    if inf is None:
        if root.tag == "cteProc" or root.find(".//infCte") is not None:
            raise NotaInvalida("Este XML é um CT-e (conhecimento de transporte), não uma NF-e.")
        if root.find(".//infEvento") is not None:
            raise NotaInvalida("Este XML é um evento (cancelamento, carta de correção etc.), não uma NF-e.")
        raise NotaInvalida("O XML não contém uma NF-e.")

    chave = re.sub(r"\D", "", inf.get("Id") or "")
    if len(chave) != 44:
        chave = re.sub(r"\D", "", _t(root, ".//protNFe/infProt/chNFe"))
    if len(chave) != 44:
        raise NotaInvalida("Não foi possível identificar a chave de acesso da nota.")

    ide = inf.find("ide")
    emit = inf.find("emit")
    dest = inf.find("dest")
    tot = inf.find("total/ICMSTot")
    prot = root.find(".//protNFe/infProt")

    cstat = _t(prot, "cStat")
    if prot is None:
        situacao = "Sem protocolo de autorização"
    elif cstat in ("100", "150"):
        situacao = "Autorizada"
    else:
        situacao = f"{cstat} - {_t(prot, 'xMotivo')}"

    tp = _t(ide, "tpNF")
    nota = {
        "chave": chave,
        "numero": _t(ide, "nNF"),
        "serie": _t(ide, "serie"),
        "modelo": _t(ide, "mod"),
        "tipo": {"0": "Entrada", "1": "Saída"}.get(tp, tp),
        "natureza": _t(ide, "natOp"),
        "emissao": _t(ide, "dhEmi") or _t(ide, "dEmi"),
        "emit_doc": _documento(emit),
        "emit_nome": _t(emit, "xNome"),
        "emit_fantasia": _t(emit, "xFant"),
        "emit_ie": _t(emit, "IE"),
        "emit_municipio": _t(emit, "enderEmit/xMun"),
        "emit_uf": _t(emit, "enderEmit/UF"),
        "emit_endereco": ", ".join(filter(None, (_t(emit, "enderEmit/" + x) for x in ("xLgr", "nro", "xCpl")))),
        "emit_bairro": _t(emit, "enderEmit/xBairro"),
        "emit_cep": _t(emit, "enderEmit/CEP"),
        "emit_fone": _t(emit, "enderEmit/fone"),
        "dest_doc": _documento(dest),
        "dest_nome": _t(dest, "xNome"),
        "dest_ie": _t(dest, "IE"),
        "dest_municipio": _t(dest, "enderDest/xMun"),
        "dest_uf": _t(dest, "enderDest/UF"),
        "valor_total": _n(tot, "vNF"),
        "valor_produtos": _n(tot, "vProd"),
        "valor_desconto": _n(tot, "vDesc"),
        "valor_frete": _n(tot, "vFrete"),
        "valor_seguro": _n(tot, "vSeg"),
        "valor_outros": _n(tot, "vOutro"),
        "valor_icms": _n(tot, "vICMS"),
        "valor_icms_st": _n(tot, "vST"),
        "valor_ipi": _n(tot, "vIPI"),
        "valor_pis": _n(tot, "vPIS"),
        "valor_cofins": _n(tot, "vCOFINS"),
        "protocolo": _t(prot, "nProt"),
        "situacao_sefaz": situacao,
        "info_complementar": _t(inf, "infAdic/infCpl"),
    }

    itens = []
    for pos, det in enumerate(inf.findall("det"), start=1):
        p = det.find("prod")
        try:
            n_item = int(det.get("nItem") or pos)
        except ValueError:
            n_item = pos
        itens.append({
            "n_item": n_item,
            "codigo": _t(p, "cProd"),
            "descricao": _t(p, "xProd"),
            "ncm": _t(p, "NCM"),
            "cfop": _t(p, "CFOP"),
            "unidade": _t(p, "uCom"),
            "quantidade": _n(p, "qCom"),
            "valor_unitario": _n(p, "vUnCom"),
            "valor_total": _n(p, "vProd"),
        })

    duplicatas = [
        {"numero": _t(d, "nDup"), "vencimento": _t(d, "dVenc"), "valor": _n(d, "vDup")}
        for d in inf.findall("cobr/dup")
    ]

    pagamentos, forma, origem, chave_pix = _pagamentos(inf, nota["info_complementar"], bool(duplicatas))
    nota["forma_pagamento"] = forma
    nota["forma_origem"] = origem
    nota["pix_chave"] = chave_pix

    return {"nota": nota, "itens": itens, "duplicatas": duplicatas, "pagamentos": pagamentos}
