"""Controle de Notas Fiscais - aplicativo local.

Execute com:  python app.py            (abre em janela própria)
              python app.py --navegador (abre no navegador padrão)
"""
import io
import logging
import os
import json
import re
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
import zipfile
from datetime import datetime

from flask import Flask, g, jsonify, request, send_from_directory

import contas
import db
from danfe import ErroDanfe, gerar_danfe, nome_arquivo
from nfe_parser import NotaInvalida, parse_nfe

BASE = os.path.dirname(os.path.abspath(__file__))
TAMANHO_MAX_XML = 20 * 1024 * 1024
COR_VALIDA = re.compile(r"^#[0-9a-fA-F]{6}$")

os.makedirs(db.PASTA_DADOS, exist_ok=True)
logging.basicConfig(
    filename=os.path.join(db.PASTA_DADOS, "erros.log"),
    level=logging.WARNING,
    format="%(asctime)s %(levelname)s %(message)s",
)
logging.getLogger("werkzeug").setLevel(logging.ERROR)

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024
ultimo_ping = time.time()


# --------------------------------------------------------------------- utilidades
def conn():
    if "conn" not in g:
        g.conn = db.conectar()
    return g.conn


@app.teardown_appcontext
def fechar_conexao(_exc):
    c = g.pop("conn", None)
    if c is not None:
        c.close()


def agora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def erro(msg, codigo=400):
    return jsonify(erro=msg), codigo


@app.errorhandler(Exception)
def erro_inesperado(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return erro(e.description, e.code)
    logging.exception("Erro inesperado")
    return erro(f"Erro inesperado: {e}", 500)


def status_padrao_id(c):
    row = c.execute("SELECT id FROM status WHERE padrao = 1 ORDER BY ordem LIMIT 1").fetchone()
    if row is None:
        row = c.execute("SELECT id FROM status ORDER BY ordem LIMIT 1").fetchone()
    return row["id"]


# --------------------------------------------------------------------- páginas
@app.get("/")
def index():
    return send_from_directory(os.path.join(BASE, "static"), "index.html")


@app.get("/static/<path:nome>")
def arquivo_estatico(nome):
    """Logos e ícones da página (mesmos do site Contas a pagar)."""
    return send_from_directory(os.path.join(BASE, "static"), nome)


@app.get("/api/ping")
def ping():
    global ultimo_ping
    ultimo_ping = time.time()
    return jsonify(ok=True)


# --------------------------------------------------------------------- status
@app.get("/api/status")
def listar_status():
    c = conn()
    rows = c.execute(
        """SELECT s.*, COUNT(n.id) AS qtd, COALESCE(SUM(n.valor_total), 0) AS valor
           FROM status s LEFT JOIN notas n ON n.status_id = s.id
           GROUP BY s.id ORDER BY s.ordem, s.id"""
    ).fetchall()
    total = c.execute("SELECT COUNT(*) FROM notas").fetchone()[0]
    return jsonify(status=[dict(r) for r in rows], total=total)


@app.post("/api/status")
def criar_status():
    d = request.get_json(silent=True) or {}
    nome = (d.get("nome") or "").strip()
    cor = d.get("cor") or "#64748b"
    if not nome:
        return erro("Informe o nome do status.")
    if not COR_VALIDA.match(cor):
        return erro("Cor inválida.")
    c = conn()
    ordem = c.execute("SELECT COALESCE(MAX(ordem), 0) + 1 FROM status").fetchone()[0]
    try:
        c.execute("INSERT INTO status (nome, cor, ordem) VALUES (?, ?, ?)", (nome, cor, ordem))
        c.commit()
    except sqlite3.IntegrityError:
        return erro("Já existe um status com esse nome.")
    return jsonify(ok=True)


@app.put("/api/status/<int:sid>")
def editar_status(sid):
    d = request.get_json(silent=True) or {}
    c = conn()
    atual = c.execute("SELECT * FROM status WHERE id = ?", (sid,)).fetchone()
    if atual is None:
        return erro("Status não encontrado.", 404)
    nome = (d.get("nome") or atual["nome"]).strip()
    cor = d.get("cor") or atual["cor"]
    if not COR_VALIDA.match(cor):
        return erro("Cor inválida.")
    try:
        c.execute("UPDATE status SET nome = ?, cor = ? WHERE id = ?", (nome, cor, sid))
        if d.get("padrao"):
            c.execute("UPDATE status SET padrao = CASE WHEN id = ? THEN 1 ELSE 0 END", (sid,))
        if "mover" in d:  # -1 sobe, +1 desce
            lista = [r["id"] for r in c.execute("SELECT id FROM status ORDER BY ordem, id")]
            i = lista.index(sid)
            j = i + (1 if int(d["mover"]) > 0 else -1)
            if 0 <= j < len(lista):
                lista[i], lista[j] = lista[j], lista[i]
                for pos, x in enumerate(lista, start=1):
                    c.execute("UPDATE status SET ordem = ? WHERE id = ?", (pos, x))
        c.commit()
    except sqlite3.IntegrityError:
        return erro("Já existe um status com esse nome.")
    return jsonify(ok=True)


@app.delete("/api/status/<int:sid>")
def excluir_status(sid):
    c = conn()
    atual = c.execute("SELECT * FROM status WHERE id = ?", (sid,)).fetchone()
    if atual is None:
        return erro("Status não encontrado.", 404)
    if atual["padrao"]:
        return erro("Não é possível excluir o status em que as notas novas entram. Escolha outro como padrão antes.")
    qtd = c.execute("SELECT COUNT(*) FROM notas WHERE status_id = ?", (sid,)).fetchone()[0]
    if qtd:
        return erro(f"Existem {qtd} nota(s) neste status. Mova-as para outro status antes de excluir.")
    c.execute("DELETE FROM status WHERE id = ?", (sid,))
    c.commit()
    return jsonify(ok=True)


# --------------------------------------------------------------------- notas
CAMPOS_LISTA = """n.id, n.chave, n.numero, n.serie, n.modelo, n.tipo, n.natureza, n.emissao,
    n.emit_doc, n.emit_nome, n.emit_fantasia, n.emit_uf, n.dest_nome, n.valor_total,
    n.situacao_sefaz, n.status_id, n.observacao, n.importado_em, n.atualizado_em,
    n.forma_pagamento, n.forma_origem, n.pagamento_real,
    (SELECT COUNT(*) FROM site_parcelas sp WHERE sp.nota_id = n.id) AS site_total,
    (SELECT COUNT(*) FROM site_parcelas sp WHERE sp.nota_id = n.id AND sp.pago_em IS NOT NULL) AS site_pagas,
    (SELECT MAX(sp.pago_em) FROM site_parcelas sp WHERE sp.nota_id = n.id) AS site_pago_em,
    (SELECT COUNT(*) FROM site_parcelas sp WHERE sp.nota_id = n.id AND sp.pago_em IS NOT NULL
        AND sp.comprovantes = 0) AS site_sem_comprovante,
    s.nome AS status_nome, s.cor AS status_cor, s.ordem AS status_ordem,
    (SELECT group_concat(nt.tag_id) FROM nota_tags nt WHERE nt.nota_id = n.id) AS tag_ids"""


# Formas que podem ser marcadas como pagamento real (o que de fato aconteceu).
FORMAS_REAIS = ["PIX", "Boleto", "Cartão", "Transferência", "Dinheiro", "Cheque", "Débito automático", "Sem pagamento", "Outros"]
# Nos filtros vale o pagamento real; sem ele, o que a nota informa.
PAGAMENTO_EFETIVO = "COALESCE(NULLIF(n.pagamento_real, ''), n.forma_pagamento, '')"
CHAVE_FORNECEDOR = "COALESCE(NULLIF(n.emit_doc, ''), n.emit_nome, '')"
_DO_SITE = "EXISTS (SELECT 1 FROM site_parcelas sp WHERE sp.nota_id = n.id AND {})"
SITE_FILTROS = {
    "sem_comprovante": _DO_SITE.format("sp.pago_em IS NOT NULL AND sp.comprovantes = 0"),
    "paga": _DO_SITE.format("1") + " AND NOT " + _DO_SITE.format("sp.pago_em IS NULL"),
    "aberta": _DO_SITE.format("sp.pago_em IS NULL"),
    "fora": "NOT " + _DO_SITE.format("1"),
}


@app.get("/api/notas")
def listar_notas():
    a = request.args
    where, params = [], []
    if a.get("status", "").isdigit():
        where.append("n.status_id = ?")
        params.append(int(a["status"]))
    if a.get("tag", "").isdigit():
        where.append("EXISTS (SELECT 1 FROM nota_tags nt WHERE nt.nota_id = n.id AND nt.tag_id = ?)")
        params.append(int(a["tag"]))
    if a.get("pag") == "nenhuma":
        where.append(f"{PAGAMENTO_EFETIVO} = ''")
    elif a.get("pag"):
        where.append(f"(' + ' || {PAGAMENTO_EFETIVO} || ' + ') LIKE ?")
        params.append(f"% + {a['pag']} + %")
    site = SITE_FILTROS.get(a.get("site"))
    if site:
        where.append(site)
    if a.get("tipo"):
        where.append("n.tipo = ?")
        params.append(a["tipo"])
    if a.get("de"):
        where.append("substr(n.emissao, 1, 10) >= ?")
        params.append(a["de"])
    if a.get("ate"):
        where.append("substr(n.emissao, 1, 10) <= ?")
        params.append(a["ate"])
    if a.get("fornecedor"):
        where.append(f"{CHAVE_FORNECEDOR} = ?")
        params.append(a["fornecedor"])
    q = (a.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        cond = ["n.emit_nome LIKE ?", "n.emit_fantasia LIKE ?", "n.dest_nome LIKE ?",
                "n.natureza LIKE ?", "n.observacao LIKE ?",
                "EXISTS (SELECT 1 FROM nota_tags nt JOIN tags t ON t.id = nt.tag_id"
                " WHERE nt.nota_id = n.id AND t.nome LIKE ?)"]
        params += [like] * len(cond)
        digitos = re.sub(r"\D", "", q)
        if digitos:
            cond += ["n.numero = ?", "n.chave LIKE ?", "n.emit_doc LIKE ?", "n.dest_doc LIKE ?"]
            params += [digitos.lstrip("0") or "0", f"%{digitos}%", f"%{digitos}%", f"%{digitos}%"]
        where.append("(" + " OR ".join(cond) + ")")

    sql = f"SELECT {CAMPOS_LISTA} FROM notas n JOIN status s ON s.id = n.status_id"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY n.emissao DESC, n.id DESC LIMIT 5000"
    rows = conn().execute(sql, params).fetchall()
    return jsonify(notas=[dict(r) for r in rows])


# --------------------------------------------------------------------- dashboard
@app.get("/api/dashboard")
def dashboard():
    """Resumo das notas emitidas no período (de/ate). Os vencimentos e a última nota não dependem do período."""
    c = conn()
    cond, params = ["1 = 1"], []
    if request.args.get("de"):
        cond.append("substr(n.emissao, 1, 10) >= ?")
        params.append(request.args["de"])
    if request.args.get("ate"):
        cond.append("substr(n.emissao, 1, 10) <= ?")
        params.append(request.args["ate"])
    filtro = " AND ".join(cond)

    def consulta(sql, p=params):
        return [dict(r) for r in c.execute(sql, p)]

    soma = "COUNT(n.id) AS qtd, COALESCE(SUM(n.valor_total), 0) AS valor"
    pagamentos = {}
    for r in consulta(f"SELECT {PAGAMENTO_EFETIVO} AS forma FROM notas n WHERE {filtro}"):
        for forma in r["forma"].split(" + "):  # uma nota pode ter mais de uma forma
            pagamentos[forma] = pagamentos.get(forma, 0) + 1

    return jsonify(
        total=consulta(f"SELECT {soma}, COUNT(DISTINCT {CHAVE_FORNECEDOR}) AS fornecedores FROM notas n WHERE {filtro}")[0],
        status=consulta(
            f"""SELECT s.id, s.nome, s.cor, {soma}
                FROM status s LEFT JOIN notas n ON n.status_id = s.id AND {filtro}
                GROUP BY s.id ORDER BY s.ordem, s.id"""),
        tags=consulta(
            f"""SELECT t.id, t.nome, t.cor, {soma}
                FROM tags t JOIN nota_tags nt ON nt.tag_id = t.id JOIN notas n ON n.id = nt.nota_id
                WHERE {filtro} GROUP BY t.id ORDER BY qtd DESC, t.nome COLLATE NOCASE"""),
        sem_tag=consulta(
            f"""SELECT {soma} FROM notas n WHERE {filtro}
                AND NOT EXISTS (SELECT 1 FROM nota_tags nt WHERE nt.nota_id = n.id)""")[0],
        meses=consulta(
            f"""SELECT substr(n.emissao, 1, 7) AS mes, {soma} FROM notas n
                WHERE {filtro} AND n.emissao LIKE '____-__%' GROUP BY mes ORDER BY mes"""),
        fornecedores=consulta(
            f"""SELECT {CHAVE_FORNECEDOR} AS chave, {soma},
                       MAX(COALESCE(NULLIF(n.emit_fantasia, ''), n.emit_nome)) AS nome
                FROM notas n WHERE {filtro} GROUP BY {CHAVE_FORNECEDOR} ORDER BY valor DESC LIMIT 8"""),
        pagamentos=sorted(({"forma": k, "qtd": v} for k, v in pagamentos.items()), key=lambda x: -x["qtd"]),
        ultima=next(iter(consulta(
            """SELECT n.id, n.numero, n.emissao, COALESCE(NULLIF(n.emit_fantasia, ''), n.emit_nome) AS fornecedor
               FROM notas n WHERE n.emissao <> '' ORDER BY n.emissao DESC, n.id DESC LIMIT 1""", [])), None),
        vencimentos=consulta(
            """SELECT d.nota_id, d.numero AS parcela, d.vencimento, d.valor, n.numero,
                      COALESCE(NULLIF(n.emit_fantasia, ''), n.emit_nome) AS fornecedor
               FROM duplicatas d JOIN notas n ON n.id = d.nota_id
               WHERE substr(d.vencimento, 1, 10)
                     BETWEEN date('now', 'localtime') AND date('now', 'localtime', '+30 days')
               ORDER BY d.vencimento, d.id""", []),
    )


# --------------------------------------------------------------------- fornecedores
CAMPOS_FORNECEDOR = ["emit_doc", "emit_nome", "emit_fantasia", "emit_ie", "emit_endereco", "emit_bairro",
                     "emit_cep", "emit_municipio", "emit_uf", "emit_fone", "pix_chave"]


def _formas(texto):
    """Conjunto de formas; as que não existem no pagamento real (ex.: Vale) contam como Outros."""
    return {f if f in FORMAS_REAIS else "Outros" for f in (texto or "").split(" + ") if f}


@app.get("/api/fornecedores")
def listar_fornecedores():
    """Um fornecedor por CNPJ/CPF; cada dado cadastral vem da nota mais recente que o informa."""
    rows = conn().execute(
        f"""SELECT {CHAVE_FORNECEDOR} AS chave, {PAGAMENTO_EFETIVO} AS pagamento, n.emissao, n.valor_total,
                   n.forma_pagamento, n.pagamento_real,
                   {', '.join('n.' + x for x in CAMPOS_FORNECEDOR)}
            FROM notas n ORDER BY n.emissao DESC, n.id DESC"""
    ).fetchall()
    fornecedores = {}
    for r in rows:
        f = fornecedores.setdefault(r["chave"], {
            "chave": r["chave"], "qtd": 0, "total": 0, "ultima": r["emissao"], "pagamentos": {},
            "conferidas": 0, "certas": 0,
            **{x: "" for x in CAMPOS_FORNECEDOR},
        })
        f["qtd"] += 1
        f["total"] += r["valor_total"] or 0
        if r["pagamento_real"]:  # só dá para avaliar notas em que o pagamento real foi marcado
            f["conferidas"] += 1
            f["certas"] += _formas(r["forma_pagamento"]) == _formas(r["pagamento_real"])
        for x in CAMPOS_FORNECEDOR:
            f[x] = f[x] or r[x] or ""
        for forma in filter(None, r["pagamento"].split(" + ")):
            f["pagamentos"][forma] = f["pagamentos"].get(forma, 0) + 1
    return jsonify(fornecedores=list(fornecedores.values()))


@app.get("/api/notas/<int:nid>")
def obter_nota(nid):
    c = conn()
    nota = c.execute(
        """SELECT n.*, s.nome AS status_nome, s.cor AS status_cor
           FROM notas n JOIN status s ON s.id = n.status_id WHERE n.id = ?""",
        (nid,),
    ).fetchone()
    if nota is None:
        return erro("Nota não encontrada.", 404)
    d = dict(nota)
    d.pop("xml", None)
    d["itens"] = [dict(r) for r in c.execute("SELECT * FROM itens WHERE nota_id = ? ORDER BY n_item", (nid,))]
    d["duplicatas"] = [dict(r) for r in c.execute("SELECT * FROM duplicatas WHERE nota_id = ? ORDER BY vencimento", (nid,))]
    d["historico"] = [dict(r) for r in c.execute("SELECT * FROM historico WHERE nota_id = ? ORDER BY id DESC", (nid,))]
    d["pagamentos"] = [dict(r) for r in c.execute("SELECT * FROM pagamentos WHERE nota_id = ? ORDER BY id", (nid,))]
    d["site"] = [{**dict(r), "anexos": json.loads(r["anexos"] or "[]")} for r in c.execute(
        "SELECT * FROM site_parcelas WHERE nota_id = ? ORDER BY parcela, vencimento", (nid,))]
    d["tags"] = [dict(r) for r in c.execute(
        "SELECT t.* FROM tags t JOIN nota_tags nt ON nt.tag_id = t.id WHERE nt.nota_id = ? ORDER BY t.nome", (nid,))]
    return jsonify(d)


# --------------------------------------------------------------------- pagamentos vindos do site
def _formas_pagas(parcelas):
    """Formas de pagamento (forma, pago_em) das parcelas já pagas no site, nos nomes usados aqui.
    "Sem pagamento" em conta paga é só o texto que veio da nota, não o que aconteceu: não conta."""
    formas = set()
    for forma, pago_em in parcelas:
        if pago_em:
            for f in (forma or "").split(" + "):
                if f and f != "Sem pagamento":
                    formas.add(f if f in FORMAS_REAIS else "Outros")
    return formas


def _so_digitos(v):
    return re.sub(r"\D", "", str(v or ""))


@app.post("/api/site/sincronizar")
def sincronizar_site():
    """Recebe as contas do site e atualiza a cópia local: pagamento, forma e comprovantes de cada nota."""
    contas_site = (request.get_json(silent=True) or {}).get("contas")
    if not isinstance(contas_site, list) or not contas_site:
        return erro("O site não devolveu nenhuma conta; nada foi alterado.")
    c = conn()
    por_chave, por_numero = {}, {}
    for n in c.execute("SELECT id, chave, numero, emit_doc FROM notas"):
        por_chave[n["chave"]] = n["id"]
        por_numero[(_so_digitos(n["emit_doc"]), _so_digitos(n["numero"]).lstrip("0"))] = n["id"]

    achadas = {}
    for conta in contas_site:
        if conta.get("nota_chave"):
            ids = {por_chave.get(conta["nota_chave"])}
        else:  # lançada à mão no site: mesmo CNPJ e número de nota no campo documento
            doc = _so_digitos(conta.get("fornecedor_doc"))
            numeros = re.findall(r"\d+", conta.get("documento") or "")
            ids = {por_numero.get((doc, x.lstrip("0"))) for x in numeros} if doc else set()
        for nid in ids - {None}:
            achadas.setdefault(nid, []).append(conta)

    # Só muda o pagamento real quando o site mudou: o que foi marcado à mão depois continua valendo.
    antes = {}
    for r in c.execute("SELECT nota_id, forma, pago_em FROM site_parcelas"):
        antes.setdefault(r["nota_id"], []).append((r["forma"], r["pago_em"]))
    c.execute("DELETE FROM site_parcelas")
    mudaram = 0
    for nid, lista in achadas.items():
        for conta in lista:
            anexos = conta.get("anexos") or []
            c.execute(
                "INSERT OR REPLACE INTO site_parcelas VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (nid, str(conta.get("id")), conta.get("parcela"), conta.get("total_parcelas"),
                 conta.get("vencimento"), float(conta.get("valor") or 0), conta.get("forma_pagamento") or "",
                 conta.get("pago_em") or None, sum(a.get("tipo") == "comprovante" for a in anexos),
                 json.dumps(anexos, ensure_ascii=False), agora()))
        formas = _formas_pagas((x.get("forma_pagamento"), x.get("pago_em")) for x in lista)
        if formas and formas != _formas_pagas(antes.get(nid, [])):
            mudaram += _definir_pagamento_real(c, nid, formas)
    c.commit()
    return jsonify(ok=True, notas=len(achadas), formas_alteradas=mudaram)


# --------------------------------------------------------------------- tags
CORES_TAG = ["#2563eb", "#7c3aed", "#db2777", "#dc2626", "#ea580c", "#ca8a04", "#16a34a", "#0891b2", "#475569"]


def _obter_ou_criar_tag(c, nome):
    nome = re.sub(r"\s+", " ", nome or "").strip().lstrip("#").strip()[:40]
    if not nome:
        return None
    row = c.execute("SELECT id, nome FROM tags WHERE nome = ?", (nome,)).fetchone()
    if row:
        return dict(row)
    qtd = c.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
    cur = c.execute("INSERT INTO tags (nome, cor) VALUES (?, ?)", (nome, CORES_TAG[qtd % len(CORES_TAG)]))
    return {"id": cur.lastrowid, "nome": nome}


def _adicionar_tag(c, nid, tag):
    cur = c.execute("INSERT OR IGNORE INTO nota_tags (nota_id, tag_id) VALUES (?, ?)", (nid, tag["id"]))
    if cur.rowcount:
        c.execute("INSERT INTO historico (nota_id, data, descricao) VALUES (?, ?, ?)",
                  (nid, agora(), f"Tag “{tag['nome']}” adicionada"))
    return cur.rowcount > 0


def _remover_tag(c, nid, tag):
    cur = c.execute("DELETE FROM nota_tags WHERE nota_id = ? AND tag_id = ?", (nid, tag["id"]))
    if cur.rowcount:
        c.execute("INSERT INTO historico (nota_id, data, descricao) VALUES (?, ?, ?)",
                  (nid, agora(), f"Tag “{tag['nome']}” removida"))
    return cur.rowcount > 0


@app.get("/api/tags")
def listar_tags():
    rows = conn().execute(
        """SELECT t.*, COUNT(nt.nota_id) AS qtd FROM tags t
           LEFT JOIN nota_tags nt ON nt.tag_id = t.id
           GROUP BY t.id ORDER BY t.nome COLLATE NOCASE"""
    ).fetchall()
    return jsonify(tags=[dict(r) for r in rows])


@app.put("/api/tags/<int:tid>")
def editar_tag(tid):
    d = request.get_json(silent=True) or {}
    c = conn()
    atual = c.execute("SELECT * FROM tags WHERE id = ?", (tid,)).fetchone()
    if atual is None:
        return erro("Tag não encontrada.", 404)
    nome = re.sub(r"\s+", " ", d.get("nome") or atual["nome"]).strip().lstrip("#").strip()[:40]
    cor = d.get("cor") or atual["cor"]
    if not nome:
        return erro("Informe o nome da tag.")
    if not COR_VALIDA.match(cor):
        return erro("Cor inválida.")
    try:
        c.execute("UPDATE tags SET nome = ?, cor = ? WHERE id = ?", (nome, cor, tid))
        c.commit()
    except sqlite3.IntegrityError:
        return erro("Já existe uma tag com esse nome.")
    return jsonify(ok=True)


@app.delete("/api/tags/<int:tid>")
def excluir_tag(tid):
    c = conn()
    c.execute("DELETE FROM tags WHERE id = ?", (tid,))
    c.commit()
    return jsonify(ok=True)


@app.post("/api/notas/<int:nid>/tags")
def adicionar_tag_nota(nid):
    c = conn()
    if c.execute("SELECT 1 FROM notas WHERE id = ?", (nid,)).fetchone() is None:
        return erro("Nota não encontrada.", 404)
    tag = _obter_ou_criar_tag(c, (request.get_json(silent=True) or {}).get("nome"))
    if tag is None:
        return erro("Digite o nome da tag.")
    _adicionar_tag(c, nid, tag)
    c.execute("UPDATE notas SET atualizado_em = ? WHERE id = ?", (agora(), nid))
    c.commit()
    return jsonify(ok=True, tag=tag)


@app.delete("/api/notas/<int:nid>/tags/<int:tid>")
def remover_tag_nota(nid, tid):
    c = conn()
    tag = c.execute("SELECT id, nome FROM tags WHERE id = ?", (tid,)).fetchone()
    if tag is not None and _remover_tag(c, nid, dict(tag)):
        c.execute("UPDATE notas SET atualizado_em = ? WHERE id = ?", (agora(), nid))
    c.commit()
    return jsonify(ok=True)


def _mudar_status(c, nid, novo_id):
    atual = c.execute(
        "SELECT n.status_id, s.nome FROM notas n JOIN status s ON s.id = n.status_id WHERE n.id = ?", (nid,)
    ).fetchone()
    novo = c.execute("SELECT nome FROM status WHERE id = ?", (novo_id,)).fetchone()
    if atual is None or novo is None or atual["status_id"] == novo_id:
        return False
    c.execute("UPDATE notas SET status_id = ?, atualizado_em = ? WHERE id = ?", (novo_id, agora(), nid))
    c.execute(
        "INSERT INTO historico (nota_id, data, descricao) VALUES (?, ?, ?)",
        (nid, agora(), f"Status alterado de “{atual['nome']}” para “{novo['nome']}”"),
    )
    return True


def _definir_pagamento_real(c, nid, formas):
    """Grava o pagamento real da nota (lista de formas) e registra no histórico se mudou."""
    novo = " + ".join(f for f in FORMAS_REAIS if f in formas)
    row = c.execute("SELECT pagamento_real FROM notas WHERE id = ?", (nid,)).fetchone()
    if row is None:
        return False
    antigo = row["pagamento_real"] or ""
    if novo == antigo:
        return False
    c.execute("UPDATE notas SET pagamento_real = ?, atualizado_em = ? WHERE id = ?", (novo, agora(), nid))
    c.execute("INSERT INTO historico (nota_id, data, descricao) VALUES (?, ?, ?)",
              (nid, agora(), f"Pagamento real alterado de “{antigo or 'não definido'}” para “{novo or 'não definido'}”"))
    return True


@app.put("/api/notas/<int:nid>")
def editar_nota(nid):
    d = request.get_json(silent=True) or {}
    c = conn()
    atual = c.execute("SELECT pagamento_real FROM notas WHERE id = ?", (nid,)).fetchone()
    if atual is None:
        return erro("Nota não encontrada.", 404)
    if "pagamento_real" in d:
        formas = d["pagamento_real"]
        if not isinstance(formas, list) or any(f not in FORMAS_REAIS for f in formas):
            return erro("Forma de pagamento inválida.")
        _definir_pagamento_real(c, nid, formas)
    if "status_id" in d:
        _mudar_status(c, nid, int(d["status_id"]))
    if "observacao" in d:
        c.execute("UPDATE notas SET observacao = ?, atualizado_em = ? WHERE id = ?",
                  (str(d["observacao"]), agora(), nid))
        c.execute("INSERT INTO historico (nota_id, data, descricao) VALUES (?, ?, ?)",
                  (nid, agora(), "Observação atualizada"))
    c.commit()
    return jsonify(ok=True)


@app.post("/api/notas/lote")
def lote():
    d = request.get_json(silent=True) or {}
    ids = [int(x) for x in d.get("ids", [])]
    if not ids:
        return erro("Nenhuma nota selecionada.")
    c = conn()
    if d.get("acao") == "status":
        n = sum(_mudar_status(c, nid, int(d["status_id"])) for nid in ids)
        c.commit()
        return jsonify(ok=True, alteradas=n)
    if d.get("acao") == "danfe":
        return danfe_lote(c, ids)
    if d.get("acao") == "tag_adicionar":
        tag = _obter_ou_criar_tag(c, d.get("tag"))
        if tag is None:
            return erro("Digite o nome da tag.")
        n = sum(_adicionar_tag(c, nid, tag) for nid in ids)
        c.commit()
        return jsonify(ok=True, alteradas=n, tag=tag)
    if d.get("acao") == "tag_remover":
        nome = (d.get("tag") or "").strip().lstrip("#").strip()
        row = c.execute("SELECT id, nome FROM tags WHERE nome = ?", (nome,)).fetchone()
        if row is None:
            return erro(f"A tag “{nome}” não existe.")
        n = sum(_remover_tag(c, nid, dict(row)) for nid in ids)
        c.commit()
        return jsonify(ok=True, alteradas=n, tag=dict(row))
    if d.get("acao") == "excluir":
        c.executemany("DELETE FROM notas WHERE id = ?", [(i,) for i in ids])
        c.commit()
        return jsonify(ok=True, excluidas=len(ids))
    return erro("Ação inválida.")


@app.delete("/api/notas/<int:nid>")
def excluir_nota(nid):
    c = conn()
    c.execute("DELETE FROM notas WHERE id = ?", (nid,))
    c.commit()
    return jsonify(ok=True)


def pasta_downloads():
    pasta = os.path.join(os.path.expanduser("~"), "Downloads")
    os.makedirs(pasta, exist_ok=True)
    return pasta


@app.post("/api/notas/<int:nid>/danfe")
def danfe_nota(nid):
    """acao = 'abrir' (abre no leitor de PDF) ou 'salvar' (salva em Downloads)."""
    acao = (request.get_json(silent=True) or {}).get("acao", "abrir")
    nota = conn().execute(
        "SELECT numero, serie, modelo, chave, emit_nome, emit_fantasia, xml FROM notas WHERE id = ?", (nid,)
    ).fetchone()
    if nota is None or nota["xml"] is None:
        return erro("XML da nota não encontrado.", 404)
    if acao == "salvar":
        destino = os.path.join(pasta_downloads(), nome_arquivo(nota))
    else:
        destino = os.path.join(db.PASTA_DADOS, "danfe", f"DANFE-{nota['chave']}.pdf")
    try:
        gerar_danfe(nota["xml"], nota["modelo"], destino)
    except ErroDanfe as e:
        logging.exception("DANFE da nota %s", nid)
        return erro(str(e))
    except PermissionError:
        return erro("O PDF deste DANFE está aberto em outro programa. Feche-o e tente de novo.")
    if acao != "salvar":
        os.startfile(destino)
    return jsonify(ok=True, caminho=destino)


def danfe_lote(c, ids):
    pasta = os.path.join(pasta_downloads(), "DANFEs " + datetime.now().strftime("%Y-%m-%d %H-%M-%S"))
    gerados, falhas = 0, []
    for nid in ids:
        nota = c.execute(
            "SELECT numero, serie, modelo, chave, emit_nome, emit_fantasia, xml FROM notas WHERE id = ?", (nid,)
        ).fetchone()
        if nota is None or nota["xml"] is None:
            continue
        try:
            gerar_danfe(nota["xml"], nota["modelo"], os.path.join(pasta, nome_arquivo(nota)))
            gerados += 1
        except ErroDanfe as e:
            logging.exception("DANFE da nota %s", nid)
            falhas.append(f"Nota {nota['numero']}: {e}")
    if gerados:
        os.startfile(pasta)
    return jsonify(ok=True, gerados=gerados, falhas=falhas, pasta=pasta)


@app.post("/api/notas/<int:nid>/salvar-xml")
def salvar_xml(nid):
    row = conn().execute("SELECT chave, xml FROM notas WHERE id = ?", (nid,)).fetchone()
    if row is None or row["xml"] is None:
        return erro("XML não encontrado.", 404)
    pasta = pasta_downloads()
    caminho = os.path.join(pasta, f"{row['chave']}-nfe.xml")
    with open(caminho, "wb") as f:
        f.write(row["xml"])
    return jsonify(ok=True, caminho=caminho)


# --------------------------------------------------------------------- importação
def _importar_um(c, nome, dados):
    try:
        lido = parse_nfe(dados)
    except NotaInvalida as e:
        return {"arquivo": nome, "resultado": "erro", "mensagem": str(e)}
    except Exception as e:  # noqa: BLE001
        logging.exception("Falha ao ler %s", nome)
        return {"arquivo": nome, "resultado": "erro", "mensagem": f"Falha ao ler o arquivo: {e}"}

    nota = lido["nota"]
    existente = c.execute(
        f"SELECT {CAMPOS_LISTA} FROM notas n JOIN status s ON s.id = n.status_id WHERE n.chave = ?",
        (nota["chave"],),
    ).fetchone()
    if existente is not None:
        return {
            "arquivo": nome,
            "resultado": "duplicada",
            "mensagem": "Esta nota já estava cadastrada.",
            "nota": dict(existente),
        }

    sid = status_padrao_id(c)
    agora_ = agora()
    colunas = list(nota.keys()) + ["status_id", "arquivo_nome", "importado_em", "atualizado_em", "xml"]
    valores = list(nota.values()) + [sid, nome, agora_, agora_, dados]
    cur = c.execute(
        f"INSERT INTO notas ({', '.join(colunas)}) VALUES ({', '.join('?' * len(colunas))})", valores
    )
    nid = cur.lastrowid
    c.executemany(
        """INSERT INTO itens (nota_id, n_item, codigo, descricao, ncm, cfop, unidade,
                              quantidade, valor_unitario, valor_total)
           VALUES (:nota_id, :n_item, :codigo, :descricao, :ncm, :cfop, :unidade,
                   :quantidade, :valor_unitario, :valor_total)""",
        [{**i, "nota_id": nid} for i in lido["itens"]],
    )
    c.executemany(
        "INSERT INTO duplicatas (nota_id, numero, vencimento, valor) VALUES (:nota_id, :numero, :vencimento, :valor)",
        [{**dp, "nota_id": nid} for dp in lido["duplicatas"]],
    )
    c.executemany(
        "INSERT INTO pagamentos (nota_id, codigo, forma, descricao, valor, prazo) "
        "VALUES (:nota_id, :codigo, :forma, :descricao, :valor, :prazo)",
        [{**p, "nota_id": nid} for p in lido["pagamentos"]],
    )
    status_nome = c.execute("SELECT nome FROM status WHERE id = ?", (sid,)).fetchone()["nome"]
    c.execute(
        "INSERT INTO historico (nota_id, data, descricao) VALUES (?, ?, ?)",
        (nid, agora_, f"Nota importada do arquivo “{nome}” no status “{status_nome}”"),
    )
    c.commit()
    nova = c.execute(
        f"SELECT {CAMPOS_LISTA} FROM notas n JOIN status s ON s.id = n.status_id WHERE n.id = ?", (nid,)
    ).fetchone()
    return {"arquivo": nome, "resultado": "nova", "mensagem": "Nota adicionada.", "nota": dict(nova)}


@app.post("/api/importar")
def importar():
    c = conn()
    resultados = []
    for f in request.files.getlist("arquivos"):
        nome = f.filename or "arquivo"
        dados = f.read()
        if nome.lower().endswith(".zip") or dados[:4] == b"PK\x03\x04":
            try:
                with zipfile.ZipFile(io.BytesIO(dados)) as z:
                    xmls = [i for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(".xml")]
                    if not xmls:
                        resultados.append({"arquivo": nome, "resultado": "erro",
                                           "mensagem": "O ZIP não contém arquivos XML."})
                    for i in xmls:
                        rotulo = f"{nome} › {os.path.basename(i.filename)}"
                        if i.file_size > TAMANHO_MAX_XML:
                            resultados.append({"arquivo": rotulo, "resultado": "erro",
                                               "mensagem": "Arquivo grande demais para ser uma NF-e."})
                            continue
                        resultados.append(_importar_um(c, rotulo, z.read(i)))
            except zipfile.BadZipFile:
                resultados.append({"arquivo": nome, "resultado": "erro", "mensagem": "Arquivo ZIP inválido."})
        else:
            resultados.append(_importar_um(c, nome, dados))
    return jsonify(resultados=resultados)


# --------------------------------------------------------------------- contas a pagar
@app.get("/api/contas")
def listar_contas():
    return jsonify(contas=contas.listar(conn()))


@app.put("/api/contas")
def editar_contas():
    """itens = [[nota_id, parcela], ...] e incluir = true/false (vale para a nota toda)."""
    d = request.get_json(silent=True) or {}
    itens = [(int(n), int(p)) for n, p in d.get("itens", [])]
    if not itens:
        return erro("Nenhuma nota selecionada.")
    if "incluir" not in d:
        return erro("Ação inválida.")
    c = conn()
    c.executemany("UPDATE notas SET contas_pagar = ? WHERE id = ?",
                  [("1" if d["incluir"] else "0", n) for n in {n for n, _ in itens}])
    c.commit()
    return jsonify(ok=True)


def _mes_e_danfe():
    """Lê o mês pedido ('AAAA-MM' ou vazio) e devolve (mes, função que dá o PDF do DANFE da nota)."""
    mes = str((request.get_json(silent=True) or {}).get("mes") or "")
    if mes and not re.fullmatch(r"\d{4}-\d{2}", mes):
        raise ValueError("Mês inválido.")
    c = conn()

    def danfe(nid):
        """PDF do DANFE da nota; usa o que já foi gerado em dados/danfe quando existe."""
        nota = c.execute("SELECT chave, modelo, xml FROM notas WHERE id = ?", (nid,)).fetchone()
        if nota is None or nota["xml"] is None:
            return None
        destino = os.path.join(db.PASTA_DADOS, "danfe", f"DANFE-{nota['chave']}.pdf")
        try:
            if not os.path.exists(destino):
                gerar_danfe(nota["xml"], nota["modelo"], destino)
            with open(destino, "rb") as f:
                return f.read()
        except (ErroDanfe, OSError):
            logging.exception("DANFE da nota %s na exportação", nid)
            return None

    return mes, danfe


@app.post("/api/contas/exportar")
def exportar_contas():
    """Grava o arquivo para importar no site. mes = 'AAAA-MM' (emissão) ou vazio para todas."""
    try:
        mes, danfe = _mes_e_danfe()
    except ValueError as e:
        return erro(str(e))
    caminho, qtd, danfes, faltam = contas.exportar(contas.listar(conn()), pasta_downloads(), mes, danfe)
    if not caminho:
        return erro("Não há notas para exportar" + (" neste mês." if mes else "."))
    return jsonify(ok=True, caminho=caminho, qtd=qtd, danfes=danfes, sem_danfe=faltam)


@app.post("/api/contas/pacote")
def pacote_contas():
    """Mesmo conteúdo do arquivo, para enviar direto ao site aberto dentro do programa."""
    try:
        mes, danfe = _mes_e_danfe()
    except ValueError as e:
        return erro(str(e))
    pacote, faltam = contas.montar(contas.listar(conn()), mes, danfe)
    if not pacote:
        return erro("Não há notas para enviar" + (" neste mês." if mes else "."))
    return jsonify(ok=True, pacote=pacote, qtd=len(pacote["contas"]), sem_danfe=faltam)


# --------------------------------------------------------------------- inicialização
def _porta_livre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    porta = s.getsockname()[1]
    s.close()
    return porta


def _esperar_servidor(porta, limite=10):
    fim = time.time() + limite
    while time.time() < fim:
        try:
            with socket.create_connection(("127.0.0.1", porta), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)


def _abrir_no_navegador(url):
    """Abre no navegador e encerra o servidor quando a página fica 60 s sem dar sinal."""
    global ultimo_ping
    webbrowser.open(url)
    ultimo_ping = time.time()
    while time.time() - ultimo_ping < 60:
        time.sleep(5)


def main():
    db.inicializar()
    porta = _porta_livre()
    url = f"http://127.0.0.1:{porta}/"
    threading.Thread(
        target=lambda: app.run(host="127.0.0.1", port=porta, debug=False, use_reloader=False),
        daemon=True,
    ).start()
    _esperar_servidor(porta)

    if "--navegador" in sys.argv:
        _abrir_no_navegador(url)
        return
    try:
        # Identidade própria na barra de tarefas: mostra a logo da Fitthos, e não o ícone do Python.
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Fitthos.ControleNF")
    except Exception:
        pass
    try:
        import webview
        webview.create_window("Controle de Notas Fiscais", url, width=1400, height=880, min_size=(1000, 640))
        # Guarda o login do site (aberto dentro do programa) entre uma abertura e outra.
        icone = os.path.join(BASE, "static", "controlenf.ico")
        webview.start(gui="edgechromium", private_mode=False,
                      storage_path=os.path.join(db.PASTA_DADOS, "navegador"),
                      icon=icone if os.path.isfile(icone) else None)
    except Exception:
        logging.exception("Não foi possível abrir a janela própria; usando o navegador.")
        _abrir_no_navegador(url)


if __name__ == "__main__":
    main()
