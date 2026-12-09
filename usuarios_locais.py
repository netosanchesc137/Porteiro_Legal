import hashlib
import hmac
import secrets

from desktop_dados import banco_desktop


def preparar_usuarios():
    with banco_desktop() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS contas_locais (
            nickname TEXT PRIMARY KEY, papel TEXT NOT NULL CHECK (papel IN ('admin', 'usuario')),
            sal BLOB NOT NULL, senha_hash BLOB NOT NULL
        )""")
        legado = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='usuarios_locais'").fetchone()
        if legado:
            db.execute("INSERT OR IGNORE INTO contas_locais SELECT papel, papel, sal, senha_hash FROM usuarios_locais")
            db.execute("DROP TABLE usuarios_locais")
        return bool(db.execute("SELECT 1 FROM contas_locais WHERE papel = 'admin'").fetchone())


def derivar(senha, sal):
    return hashlib.scrypt(senha.encode("utf-8"), salt=sal, n=16384, r=8, p=1)


def criar_conta(nickname, papel, senha):
    nickname = nickname.strip().casefold()
    if not 2 <= len(nickname) <= 40 or not all(c.isalnum() or c in "_.-" for c in nickname):
        raise ValueError("Use de 2 a 40 letras, números, pontos, hífens ou sublinhados no nickname.")
    if not 8 <= len(senha) <= 128:
        raise ValueError("Use entre 8 e 128 caracteres na senha.")
    sal = secrets.token_bytes(16)
    senha_hash = derivar(senha, sal)
    with banco_desktop() as db:
        resultado = db.execute("INSERT OR IGNORE INTO contas_locais VALUES (?, ?, ?, ?)",
                               (nickname, papel, sal, senha_hash))
        if not resultado.rowcount:
            raise ValueError("Já existe uma conta com esse nickname.")
    return nickname


def listar_contas():
    with banco_desktop() as db:
        return db.execute("SELECT nickname, papel FROM contas_locais ORDER BY nickname").fetchall()


def excluir_conta(nickname, conta_atual):
    if nickname == conta_atual:
        raise ValueError("Entre com outro administrador para excluir a conta em uso.")
    with banco_desktop() as db:
        db.execute("BEGIN IMMEDIATE")
        conta = db.execute("SELECT papel FROM contas_locais WHERE nickname=?", (nickname,)).fetchone()
        if conta and conta["papel"] == "admin" and db.execute(
                "SELECT COUNT(*) FROM contas_locais WHERE papel='admin'").fetchone()[0] <= 1:
            raise ValueError("É necessário manter pelo menos um administrador.")
        db.execute("DELETE FROM contas_locais WHERE nickname=?", (nickname,))


def autenticar(nickname, senha):
    if not 8 <= len(senha) <= 128:
        return None
    nickname = nickname.strip().casefold()
    with banco_desktop() as db:
        usuario = db.execute("SELECT papel, sal, senha_hash FROM contas_locais WHERE nickname=?", (nickname,)).fetchone()
    if usuario and hmac.compare_digest(derivar(senha, usuario["sal"]), usuario["senha_hash"]):
        return nickname, usuario["papel"]
    return None
