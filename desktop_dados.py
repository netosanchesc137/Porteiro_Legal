import json
import sqlite3
import unicodedata
from contextlib import closing, contextmanager

from interacoes import ler_modulos
from porteiro import BANCO


@contextmanager
def banco_desktop():
    with closing(sqlite3.connect(BANCO)) as db, db:
        db.row_factory = sqlite3.Row
        yield db


def preparar_banco():
    with banco_desktop() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS detalhes_pessoa (
                nome TEXT PRIMARY KEY, apelido TEXT, relacao TEXT, voz_wav BLOB
            );
            CREATE TABLE IF NOT EXISTS cameras (
                id INTEGER PRIMARY KEY, nome TEXT NOT NULL, fonte TEXT NOT NULL,
                funcao TEXT NOT NULL, cadastro_automatico INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS momentos (
                nome TEXT PRIMARY KEY, descricao TEXT NOT NULL, modulos_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS preferencias_desktop (
                chave TEXT PRIMARY KEY, valor TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cadastros_pendentes (
                id INTEGER PRIMARY KEY, voz_wav BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rostos_pendentes (
                cadastro INTEGER NOT NULL, imagem_png BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS dispositivos_audio (
                id INTEGER PRIMARY KEY, nome TEXT NOT NULL COLLATE NOCASE,
                tipo TEXT NOT NULL CHECK(tipo IN ('microfone', 'alto_falante')),
                dispositivo TEXT NOT NULL,
                UNIQUE(tipo, nome), UNIQUE(tipo, dispositivo)
            );
            CREATE TABLE IF NOT EXISTS ambientes (
                id INTEGER PRIMARY KEY, nome TEXT NOT NULL COLLATE NOCASE UNIQUE,
                microfone_id INTEGER, alto_falante_id INTEGER,
                recebe_avisos INTEGER NOT NULL DEFAULT 1, modulos_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS historico_interacoes (
                id INTEGER PRIMARY KEY, momento_utc TEXT NOT NULL,
                ambiente TEXT NOT NULL, camera TEXT NOT NULL DEFAULT '',
                modo TEXT NOT NULL, pessoa TEXT NOT NULL,
                frase TEXT NOT NULL, estado TEXT NOT NULL DEFAULT 'falada',
                sessao TEXT NOT NULL DEFAULT ''
            );
        """)
        if "observacoes" not in {r["name"] for r in db.execute("PRAGMA table_info(detalhes_pessoa)")}:
            db.execute("ALTER TABLE detalhes_pessoa ADD COLUMN observacoes TEXT NOT NULL DEFAULT ''")
        colunas_historico = {r["name"] for r in db.execute("PRAGMA table_info(historico_interacoes)")}
        for coluna, padrao in (("camera", ""), ("estado", "falada"), ("sessao", "")):
            if coluna not in colunas_historico:
                db.execute(f"ALTER TABLE historico_interacoes ADD COLUMN {coluna} TEXT NOT NULL DEFAULT '{padrao}'")
        db.execute("CREATE INDEX IF NOT EXISTS interacoes_pessoa_data "
                   "ON historico_interacoes (pessoa, momento_utc DESC, id DESC)")
        colunas = {linha["name"] for linha in db.execute("PRAGMA table_info(cameras)")}
        if "sensibilidade" not in colunas:
            db.execute("ALTER TABLE cameras ADD COLUMN sensibilidade TEXT NOT NULL DEFAULT 'Conservadora'")
        if "sensor_entidade" not in {r["name"] for r in db.execute("PRAGMA table_info(ambientes)")}:
            db.execute("ALTER TABLE ambientes ADD COLUMN sensor_entidade TEXT NOT NULL DEFAULT ''")
        for coluna in ("microfone", "alto_falante", "onvif_host", "onvif_usuario", "onvif_senha"):
            if coluna not in colunas:
                db.execute(f"ALTER TABLE cameras ADD COLUMN {coluna} TEXT NOT NULL DEFAULT ''")
        for coluna in ("microfone_interno", "alto_falante_interno", "ptz"):
            if coluna not in colunas:
                db.execute(f"ALTER TABLE cameras ADD COLUMN {coluna} INTEGER NOT NULL DEFAULT 0")
        if "onvif_porta" not in colunas:
            db.execute("ALTER TABLE cameras ADD COLUMN onvif_porta INTEGER NOT NULL DEFAULT 80")
        if "ambiente_id" not in colunas:
            db.execute("ALTER TABLE cameras ADD COLUMN ambiente_id INTEGER")
        for tipo in ("microfone", "alto_falante"):
            db.execute(f"INSERT OR IGNORE INTO dispositivos_audio (nome, tipo, dispositivo) "
                       f"SELECT DISTINCT {tipo}, ?, {tipo} FROM cameras WHERE {tipo} <> ''", (tipo,))
        if "nome_informado" not in {r["name"] for r in db.execute("PRAGMA table_info(cadastros_pendentes)")}:
            db.execute("ALTER TABLE cadastros_pendentes ADD COLUMN nome_informado TEXT NOT NULL DEFAULT ''")
        if "numero" not in {r["name"] for r in db.execute("PRAGMA table_info(cadastros_pendentes)")}:
            db.execute("ALTER TABLE cadastros_pendentes ADD COLUMN numero INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE cadastros_pendentes SET numero=id")
        if "intervalo_segundos" not in {r["name"] for r in db.execute("PRAGMA table_info(momentos)")}:
            db.execute("ALTER TABLE momentos ADD COLUMN intervalo_segundos REAL")
        if "intervalos_json" not in {r["name"] for r in db.execute("PRAGMA table_info(momentos)")}:
            db.execute("ALTER TABLE momentos ADD COLUMN intervalos_json TEXT NOT NULL DEFAULT '{}'")
        if "ativacao_segundos" not in {r["name"] for r in db.execute("PRAGMA table_info(dispositivos_audio)")}:
            db.execute("ALTER TABLE dispositivos_audio ADD COLUMN ativacao_segundos REAL")
        colunas_perfil = {r["name"] for r in db.execute("PRAGMA table_info(momentos)")}
        for campo, padrao in (("dias_json", "[0,1,2,3,4,5,6]"), ("hora_inicio", "00:00"), ("hora_fim", "00:00")):
            if campo not in colunas_perfil:
                db.execute(f"ALTER TABLE momentos ADD COLUMN {campo} TEXT NOT NULL DEFAULT '{padrao}'")
        if "audivel" not in colunas_perfil:
            db.execute("ALTER TABLE momentos ADD COLUMN audivel INTEGER NOT NULL DEFAULT 1")
        colunas_ambiente = {r["name"] for r in db.execute("PRAGMA table_info(ambientes)")}
        if "perfil" not in colunas_ambiente:
            db.execute("ALTER TABLE ambientes ADD COLUMN perfil TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE ambientes SET perfil = ?", (momento_atual(db),))
        if "perfis_json" not in colunas_ambiente:
            db.execute("ALTER TABLE ambientes ADD COLUMN perfis_json TEXT NOT NULL DEFAULT '[]'")
            db.executemany("UPDATE ambientes SET perfis_json=? WHERE id=?", [
                (json.dumps([r["perfil"]], ensure_ascii=False), r["id"])
                for r in db.execute("SELECT id, perfil FROM ambientes WHERE perfil <> ''")
            ])
        if "prioridades_json" not in colunas_ambiente:
            db.execute("ALTER TABLE ambientes ADD COLUMN prioridades_json TEXT NOT NULL DEFAULT '{}'")
        if not db.execute("SELECT 1 FROM preferencias_desktop WHERE chave = 'momentos_iniciais'").fetchone():
            for nome in ("normal", "festa", "moradores"):
                _, modulos = ler_modulos(nome)
                db.execute(
                    "INSERT OR IGNORE INTO momentos (nome, descricao, modulos_json) VALUES (?, ?, ?)",
                    (nome, "", json.dumps(list(modulos), ensure_ascii=False)),
                )
            db.execute("INSERT INTO preferencias_desktop VALUES ('momentos_iniciais', '1')")


def momento_atual(db):
    linha = db.execute(
        "SELECT valor FROM preferencias_desktop WHERE chave = 'momento'"
    ).fetchone()
    if linha:
        return linha["valor"]
    primeira = db.execute("SELECT nome FROM momentos ORDER BY nome <> 'normal', nome LIMIT 1").fetchone()
    return primeira["nome"] if primeira else ""


def agendar_interacao(momento_utc, ambiente, camera, modo, pessoa, frase, sessao):
    with banco_desktop() as db:
        db.execute("BEGIN IMMEDIATE")
        anterior = db.execute("SELECT valor FROM preferencias_desktop WHERE chave='ultima_interacao'").fetchone()
        maior = db.execute("SELECT COALESCE(MAX(id), 0) FROM historico_interacoes").fetchone()[0]
        identificador = max(maior, int(anterior[0]) if anterior else 0) + 1
        db.execute("INSERT OR REPLACE INTO preferencias_desktop VALUES ('ultima_interacao', ?)", (str(identificador),))
        return db.execute(
            "INSERT INTO historico_interacoes (id, momento_utc, ambiente, camera, modo, pessoa, frase, estado, sessao) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'aguardando', ?)",
            (identificador, momento_utc, ambiente, camera, modo, pessoa, frase, sessao),
        ).lastrowid


def reagendar_interacao(interacao_id, momento_utc):
    with banco_desktop() as db:
        db.execute("UPDATE historico_interacoes SET momento_utc=? WHERE id=? AND estado='aguardando'",
                   (momento_utc, interacao_id))


def iniciar_interacao(interacao_id, momento_utc, camera, frase, pessoa=None):
    with banco_desktop() as db:
        return db.execute(
            "UPDATE historico_interacoes SET estado='falando', momento_utc=?, camera=?, frase=?, "
            "pessoa=COALESCE(?, pessoa) WHERE id=? AND estado='aguardando'",
            (momento_utc, camera, frase, pessoa, interacao_id),
        ).rowcount == 1


def terminar_interacao(interacao_id, estado):
    anterior = "aguardando" if estado in ("cancelada", "cancelada_sem_presenca") else "falando"
    with banco_desktop() as db:
        db.execute("UPDATE historico_interacoes SET estado=? WHERE id=? AND estado=?",
                   (estado, interacao_id, anterior))


def encerrar_fila(sessao):
    with banco_desktop() as db:
        db.execute("UPDATE historico_interacoes SET estado='cancelada' WHERE sessao=? AND estado='aguardando'",
                   (sessao,))


def ultima_interacao(pessoa):
    with banco_desktop() as db:
        linha = db.execute(
            "SELECT momento_utc, ambiente, camera, modo, pessoa, frase FROM historico_interacoes "
            "WHERE pessoa = ? AND estado = 'falada' ORDER BY momento_utc DESC, id DESC LIMIT 1", (pessoa,)
        ).fetchone()
    return dict(linha) if linha else {}


def existe_tabela(db, nome):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (nome,)
    ).fetchone() is not None


def procurar_pessoa_cadastrada(nome):
    def comparar(valor):
        sem_acentos = "".join(c for c in unicodedata.normalize("NFD", valor.casefold())
                              if not unicodedata.combining(c))
        return " ".join(sem_acentos.split())

    procurado = comparar(nome)
    if not procurado:
        return None
    with banco_desktop() as db:
        pessoas = list(db.execute("SELECT nome, apelido FROM detalhes_pessoa"))
        if existe_tabela(db, "amostras"):
            pessoas.extend(db.execute("SELECT DISTINCT nome, NULL FROM amostras"))
    correspondencias = {cadastrado for cadastrado, apelido in pessoas
                        if any(comparar(valor) == procurado for valor in (cadastrado, apelido) if valor)}
    return next(iter(correspondencias)) if len(correspondencias) == 1 else None


def excluir_pessoa(db, nome):
    db.execute("DELETE FROM detalhes_pessoa WHERE nome = ?", (nome,))
    if existe_tabela(db, "amostras"):
        db.execute("DELETE FROM amostras WHERE nome = ?", (nome,))
    if existe_tabela(db, "perfis_interacao"):
        db.execute("DELETE FROM perfis_interacao WHERE nome = ?", (nome,))


def fotos_pessoa(db, nome, pendente=None):
    if pendente is not None:
        return db.execute("SELECT rowid, imagem_png FROM rostos_pendentes WHERE cadastro = ? ORDER BY rowid",
                          (pendente,)).fetchall()
    if existe_tabela(db, "amostras"):
        return db.execute("SELECT id, imagem_png FROM amostras WHERE nome = ? ORDER BY id", (nome,)).fetchall()
    return []


def excluir_fotos_pessoa(db, nome, pendente, ids):
    if pendente is not None:
        db.executemany("DELETE FROM rostos_pendentes WHERE cadastro = ? AND rowid = ?",
                       [(pendente, i) for i in ids])
    elif existe_tabela(db, "amostras"):
        db.executemany("DELETE FROM amostras WHERE nome = ? AND id = ?", [(nome, i) for i in ids])


def excluir_momento(db, nome):
    for ambiente in db.execute("SELECT id, perfis_json FROM ambientes").fetchall():
        perfis = json.loads(ambiente["perfis_json"])
        if nome in perfis:
            salvar_perfis_ambiente(db, ambiente["id"], [perfil for perfil in perfis if perfil != nome])
    db.execute("DELETE FROM momentos WHERE nome = ?", (nome,))
    db.execute("DELETE FROM preferencias_desktop WHERE chave = 'momento' AND valor = ?", (nome,))


def listar_ambientes(db):
    return db.execute("""
        SELECT a.*, m.dispositivo AS microfone, s.dispositivo AS alto_falante
        FROM ambientes a
        LEFT JOIN dispositivos_audio m ON m.id = a.microfone_id
        LEFT JOIN dispositivos_audio s ON s.id = a.alto_falante_id
        ORDER BY a.nome
    """).fetchall()


def salvar_perfis_ambiente(db, ambiente_id, perfis):
    perfis = list(dict.fromkeys(perfis))
    db.execute("UPDATE ambientes SET perfil=?, perfis_json=? WHERE id=?",
               (perfis[0] if perfis else "", json.dumps(perfis, ensure_ascii=False), ambiente_id))


def salvar_ambiente(db, ambiente_id, nome, microfone_id, alto_falante_id,
                    recebe_avisos, modulos, cameras, sensor_entidade="", perfil="", prioridades=None):
    perfis = ([perfil] if perfil else []) if isinstance(perfil, str) else perfil
    dados = (nome, microfone_id, alto_falante_id, int(recebe_avisos),
             json.dumps(modulos, ensure_ascii=False), sensor_entidade,
             json.dumps(prioridades or {}, ensure_ascii=False))
    if ambiente_id is None:
        ambiente_id = db.execute(
            "INSERT INTO ambientes (nome, microfone_id, alto_falante_id, recebe_avisos, modulos_json, sensor_entidade, prioridades_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", dados,
        ).lastrowid
    else:
        db.execute("UPDATE ambientes SET nome=?, microfone_id=?, alto_falante_id=?, recebe_avisos=?, "
                   "modulos_json=?, sensor_entidade=?, prioridades_json=? WHERE id=?", (*dados, ambiente_id))
    salvar_perfis_ambiente(db, ambiente_id, perfis)
    db.execute("UPDATE cameras SET ambiente_id = NULL WHERE ambiente_id = ?", (ambiente_id,))
    db.executemany("UPDATE cameras SET ambiente_id = ? WHERE id = ?",
                   [(ambiente_id, camera_id) for camera_id in cameras])
    return ambiente_id


def excluir_ambiente(db, ambiente_id):
    db.execute("UPDATE cameras SET ambiente_id = NULL WHERE ambiente_id = ?", (ambiente_id,))
    db.execute("DELETE FROM ambientes WHERE id = ?", (ambiente_id,))


def registrar_pendente(imagens, nome=""):
    with banco_desktop() as db:
        # O campo legado fica vazio em cadastros novos.
        db.execute("BEGIN IMMEDIATE")
        anterior = db.execute("SELECT valor FROM preferencias_desktop WHERE chave = 'ultimo_pendente'").fetchone()
        maior_id = db.execute("SELECT COALESCE(MAX(id), 0) FROM cadastros_pendentes").fetchone()[0]
        entrada = max(maior_id, int(anterior[0]) if anterior else 0) + 1
        db.execute("INSERT OR REPLACE INTO preferencias_desktop VALUES ('ultimo_pendente', ?)", (str(entrada),))
        anterior_numero = db.execute("SELECT valor FROM preferencias_desktop WHERE chave='ultimo_numero_pendente'").fetchone()
        maior_numero = db.execute("SELECT COALESCE(MAX(numero), 0) FROM cadastros_pendentes").fetchone()[0]
        numero = max(maior_numero, int(anterior_numero[0]) if anterior_numero else 0) + 1
        db.execute("INSERT OR REPLACE INTO preferencias_desktop VALUES ('ultimo_numero_pendente', ?)", (str(numero),))
        db.execute("INSERT INTO cadastros_pendentes (id, numero, voz_wav) VALUES (?, ?, X'')", (entrada, numero))
        db.executemany("INSERT INTO rostos_pendentes VALUES (?, ?)", [(entrada, img) for img in imagens])
        _nome_pendente(db, entrada, nome)
    return entrada


def _nome_pendente(db, entrada, nome):
    if not nome:
        anterior = db.execute("SELECT valor FROM preferencias_desktop WHERE chave = 'ultimo_sem_nome'").fetchone()
        numero = int(anterior[0]) if anterior else 0
        while True:
            numero += 1
            nome = f"Não identificado {numero}"
            tabelas = [("cadastros_pendentes", "nome_informado"), ("detalhes_pessoa", "nome")]
            if existe_tabela(db, "amostras"):
                tabelas.append(("amostras", "nome"))
            if not any(db.execute(f"SELECT 1 FROM {tabela} WHERE {campo} = ? LIMIT 1", (nome,)).fetchone()
                       for tabela, campo in tabelas):
                break
        db.execute("INSERT OR REPLACE INTO preferencias_desktop VALUES ('ultimo_sem_nome', ?)", (str(numero),))
    db.execute("UPDATE cadastros_pendentes SET nome_informado = ? WHERE id = ?", (nome, entrada))
    return nome


def excluir_pendente(db, entrada):
    db.execute("DELETE FROM rostos_pendentes WHERE cadastro = ?", (entrada,))
    db.execute("DELETE FROM cadastros_pendentes WHERE id = ?", (entrada,))
    db.execute("DELETE FROM preferencias_desktop WHERE chave IN ('ultimo_sem_nome', 'ultimo_numero_pendente') "
               "AND NOT EXISTS (SELECT 1 FROM cadastros_pendentes)")


def validar_pendente(db, entrada, nome):
    db.execute("""
        CREATE TABLE IF NOT EXISTS amostras (
            id INTEGER PRIMARY KEY, nome TEXT NOT NULL, imagem_png BLOB NOT NULL
        )
    """)
    db.execute("INSERT INTO amostras (nome, imagem_png) "
               "SELECT ?, imagem_png FROM rostos_pendentes WHERE cadastro = ?", (nome, entrada))
    excluir_pendente(db, entrada)
