"""Banco de dados SQLite (arquivo dados/notas.db)."""
import os
import sqlite3

BASE = os.path.dirname(os.path.abspath(__file__))
PASTA_DADOS = os.path.join(BASE, "dados")
DB_PATH = os.path.join(PASTA_DADOS, "notas.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS status (
    id      INTEGER PRIMARY KEY,
    nome    TEXT NOT NULL UNIQUE,
    cor     TEXT NOT NULL,
    ordem   INTEGER NOT NULL DEFAULT 0,
    padrao  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS notas (
    id                INTEGER PRIMARY KEY,
    chave             TEXT NOT NULL UNIQUE,
    numero            TEXT,
    serie             TEXT,
    modelo            TEXT,
    tipo              TEXT,
    natureza          TEXT,
    emissao           TEXT,
    emit_doc          TEXT,
    emit_nome         TEXT,
    emit_fantasia     TEXT,
    emit_ie           TEXT,
    emit_municipio    TEXT,
    emit_uf           TEXT,
    dest_doc          TEXT,
    dest_nome         TEXT,
    dest_ie           TEXT,
    dest_municipio    TEXT,
    dest_uf           TEXT,
    valor_total       REAL DEFAULT 0,
    valor_produtos    REAL DEFAULT 0,
    valor_desconto    REAL DEFAULT 0,
    valor_frete       REAL DEFAULT 0,
    valor_seguro      REAL DEFAULT 0,
    valor_outros      REAL DEFAULT 0,
    valor_icms        REAL DEFAULT 0,
    valor_icms_st     REAL DEFAULT 0,
    valor_ipi         REAL DEFAULT 0,
    valor_pis         REAL DEFAULT 0,
    valor_cofins      REAL DEFAULT 0,
    protocolo         TEXT,
    situacao_sefaz    TEXT,
    info_complementar TEXT,
    status_id         INTEGER NOT NULL REFERENCES status(id),
    observacao        TEXT NOT NULL DEFAULT '',
    arquivo_nome      TEXT,
    importado_em      TEXT NOT NULL,
    atualizado_em     TEXT NOT NULL,
    xml               BLOB
);
CREATE INDEX IF NOT EXISTS idx_notas_status  ON notas(status_id);
CREATE INDEX IF NOT EXISTS idx_notas_emissao ON notas(emissao);

CREATE TABLE IF NOT EXISTS itens (
    id             INTEGER PRIMARY KEY,
    nota_id        INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    n_item         INTEGER,
    codigo         TEXT,
    descricao      TEXT,
    ncm            TEXT,
    cfop           TEXT,
    unidade        TEXT,
    quantidade     REAL,
    valor_unitario REAL,
    valor_total    REAL
);
CREATE INDEX IF NOT EXISTS idx_itens_nota ON itens(nota_id);

CREATE TABLE IF NOT EXISTS duplicatas (
    id         INTEGER PRIMARY KEY,
    nota_id    INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    numero     TEXT,
    vencimento TEXT,
    valor      REAL
);
CREATE INDEX IF NOT EXISTS idx_dup_nota ON duplicatas(nota_id);

CREATE TABLE IF NOT EXISTS historico (
    id        INTEGER PRIMARY KEY,
    nota_id   INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    data      TEXT NOT NULL,
    descricao TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hist_nota ON historico(nota_id);

CREATE TABLE IF NOT EXISTS tags (
    id   INTEGER PRIMARY KEY,
    nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
    cor  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nota_tags (
    nota_id INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (nota_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_nota_tags_tag ON nota_tags(tag_id);

CREATE TABLE IF NOT EXISTS pagamentos (
    id        INTEGER PRIMARY KEY,
    nota_id   INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    codigo    TEXT,
    forma     TEXT,
    descricao TEXT,
    valor     REAL,
    prazo     TEXT
);
CREATE INDEX IF NOT EXISTS idx_pag_nota ON pagamentos(nota_id);

-- Contas a pagar: o que foi informado sobre cada parcela (1, 2, 3... na ordem da nota).
CREATE TABLE IF NOT EXISTS contas_pagar (
    nota_id    INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    parcela    INTEGER NOT NULL,
    vencimento TEXT,
    pago_em    TEXT,
    PRIMARY KEY (nota_id, parcela)
);

-- Cópia do que está no site Contas a pagar: pagamento e comprovantes de cada conta da nota.
CREATE TABLE IF NOT EXISTS site_parcelas (
    nota_id       INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    conta_id      TEXT NOT NULL,
    parcela       INTEGER,
    total         INTEGER,
    vencimento    TEXT,
    valor         REAL,
    forma         TEXT,
    pago_em       TEXT,
    comprovantes  INTEGER NOT NULL DEFAULT 0,
    anexos        TEXT,
    atualizado_em TEXT,
    PRIMARY KEY (nota_id, conta_id)
);
"""

COLUNAS_NOVAS_NOTAS = ["forma_pagamento", "forma_origem", "pix_chave", "pagamento_real",
                       "emit_endereco", "emit_bairro", "emit_cep", "emit_fone",
                       "contas_pagar"]  # '1' inclui e '0' retira a nota do contas a pagar; vazio segue a regra


def _migrar(conn):
    """Atualiza bancos criados por versões anteriores do sistema."""
    existentes = {r[1] for r in conn.execute("PRAGMA table_info(notas)")}
    for col in COLUNAS_NOVAS_NOTAS:
        if col not in existentes:
            conn.execute(f"ALTER TABLE notas ADD COLUMN {col} TEXT")

    # Notas importadas antes da leitura da forma de pagamento: relê o XML guardado.
    from nfe_parser import parse_nfe
    pendentes = conn.execute("SELECT id, xml FROM notas WHERE forma_pagamento IS NULL AND xml IS NOT NULL").fetchall()
    for row in pendentes:
        try:
            lido = parse_nfe(row["xml"])
        except Exception:  # noqa: BLE001
            conn.execute("UPDATE notas SET forma_pagamento = '' WHERE id = ?", (row["id"],))
            continue
        n = lido["nota"]
        conn.execute("UPDATE notas SET forma_pagamento = ?, forma_origem = ?, pix_chave = ? WHERE id = ?",
                     (n["forma_pagamento"], n["forma_origem"], n["pix_chave"], row["id"]))
        conn.execute("DELETE FROM pagamentos WHERE nota_id = ?", (row["id"],))
        conn.executemany(
            "INSERT INTO pagamentos (nota_id, codigo, forma, descricao, valor, prazo) "
            "VALUES (:nota_id, :codigo, :forma, :descricao, :valor, :prazo)",
            [{**p, "nota_id": row["id"]} for p in lido["pagamentos"]],
        )

    # Notas importadas antes da aba de fornecedores: completa endereço e telefone do emitente.
    pendentes = conn.execute("SELECT id, xml FROM notas WHERE emit_endereco IS NULL AND xml IS NOT NULL").fetchall()
    for row in pendentes:
        try:
            n = parse_nfe(row["xml"])["nota"]
        except Exception:  # noqa: BLE001
            n = {}
        conn.execute("UPDATE notas SET emit_endereco = ?, emit_bairro = ?, emit_cep = ?, emit_fone = ? WHERE id = ?",
                     (*(n.get(x, "") for x in ("emit_endereco", "emit_bairro", "emit_cep", "emit_fone")), row["id"]))


STATUS_INICIAIS = [
    ("Novo", "#2563eb", 1, 1),
    ("Em andamento", "#d97706", 2, 0),
    ("Concluído", "#16a34a", 3, 0),
]


def conectar():
    os.makedirs(PASTA_DADOS, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def inicializar():
    conn = conectar()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _migrar(conn)
        if conn.execute("SELECT COUNT(*) FROM status").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO status (nome, cor, ordem, padrao) VALUES (?, ?, ?, ?)",
                STATUS_INICIAIS,
            )
        conn.commit()
    finally:
        conn.close()
