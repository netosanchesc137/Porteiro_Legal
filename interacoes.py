import json
import math
import random
from pathlib import Path


ARQUIVO = Path(__file__).with_name("modulos_interacao.json")
EVENTOS = {"chegada", "permanencia", "saida"}
MODOS = ("normal", "festa", "moradores")


def ler_modulos(modo=None):
    try:
        dados = json.loads(ARQUIVO.read_text(encoding="utf-8-sig"))
        intervalo = dados["intervalo_segundos"]
        modulos = dados["modulos"]
        if type(intervalo) not in (int, float) or not math.isfinite(intervalo) or intervalo <= 0:
            raise ValueError("intervalo_segundos deve ser um número positivo")
        if not isinstance(modulos, dict):
            raise ValueError("modulos deve ser um objeto")
        disponiveis = {}
        for modulo, configuracao in modulos.items():
            if not isinstance(configuracao, dict):
                raise ValueError(f"eventos inválidos no módulo {modulo}")
            modos = configuracao.get("modos", list(MODOS))
            if not isinstance(modos, list) or not modos or any(item not in MODOS for item in modos):
                raise ValueError(f"use normal, festa ou moradores em modos do módulo {modulo}")
            eventos = {chave: valor for chave, valor in configuracao.items() if chave != "modos"}
            if not eventos or eventos.keys() - EVENTOS:
                raise ValueError(f"eventos inválidos no módulo {modulo}")
            for frases in eventos.values():
                if not isinstance(frases, list) or not frases or any(
                    not isinstance(frase, str) or not frase.strip() for frase in frases
                ):
                    raise ValueError(f"inclua uma lista de frases no módulo {modulo}")
            if modo is None or modo in modos:
                disponiveis[modulo] = eventos
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as erro:
        raise SystemExit(f"Confira {ARQUIVO.name}: {erro}") from erro
    return intervalo, disponiveis


def atribuir_modulos(conexao, nome, modulos):
    conexao.execute("""
        CREATE TABLE IF NOT EXISTS perfis_interacao (
            nome TEXT PRIMARY KEY,
            modulos_json TEXT NOT NULL
        )
    """)
    conexao.execute("""
        INSERT INTO perfis_interacao (nome, modulos_json) VALUES (?, ?)
        ON CONFLICT(nome) DO UPDATE SET modulos_json = excluded.modulos_json
    """, (nome, json.dumps(modulos)))


def ler_perfis(conexao):
    tabela = conexao.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'perfis_interacao'"
    ).fetchone()
    if not tabela:
        return {}
    return {
        nome: json.loads(configuracao)
        for nome, configuracao in conexao.execute("SELECT nome, modulos_json FROM perfis_interacao")
    }


def editar_perfil(conexao, nome, modulos):
    tabela = conexao.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'amostras'"
    ).fetchone()
    existe = tabela and conexao.execute(
        "SELECT 1 FROM amostras WHERE nome = ? LIMIT 1", (nome,)
    ).fetchone()
    if not existe:
        raise SystemExit(f"Cadastro não encontrado: {nome}")
    atribuir_modulos(conexao, nome, modulos)


class Interacoes:
    def __init__(self, intervalo, modulos, perfis):
        self.intervalo = intervalo
        self.modulos = modulos
        self.perfis = perfis
        self.proxima_fala = {}
        self.ultimas_frases = {}
        self.encontros_anteriores = {}

    def escolher(self, nome, evento):
        frases = list(dict.fromkeys(
            frase
            for modulo in self.perfis.get(nome, [])
            for frase in self.modulos.get(modulo, {}).get(evento, [])
        ))
        if not frases:
            return None
        chave = (nome, evento)
        anterior = self.ultimas_frases.get(chave)
        opcoes = [frase for frase in frases if frase != anterior] or frases
        frase = random.choice(opcoes)
        self.ultimas_frases[chave] = frase
        anterior = self.encontros_anteriores.get(nome)
        historico = "É o primeiro encontro que tenho registrado."
        if anterior is not None:
            historico = f"Nosso último encontro foi em {anterior:%d/%m/%Y}, às {anterior:%H:%M}."
        return frase.replace("{historico}", historico).replace("{nome}", nome)

    def chegada(self, nome, agora, encontro_anterior=None):
        self.proxima_fala[nome] = agora + self.intervalo
        self.encontros_anteriores[nome] = encontro_anterior
        return self.escolher(nome, "chegada") or f"Olá, {nome}!"

    def permanencia(self, nome, agora):
        if agora < self.proxima_fala.get(nome, math.inf):
            return None
        self.proxima_fala[nome] = agora + self.intervalo
        return self.escolher(nome, "permanencia")

    def saida(self, nome):
        self.proxima_fala.pop(nome, None)
        frase = self.escolher(nome, "saida")
        self.encontros_anteriores.pop(nome, None)
        return frase
