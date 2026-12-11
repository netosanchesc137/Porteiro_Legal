import json
import math
import random
import re
import unicodedata
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


ARQUIVO = Path(__file__).with_name("modulos_interacao.json")
MODOS = ("normal", "festa", "moradores")
PRIORIDADE_ATENDIMENTO = 100
PRIORIDADE_AVISO = 90
PRIORIDADE_MODO = 10


def perfil_em_horario(perfil, momento):
    if not perfil:
        return False
    dias = perfil["dias"]
    inicio, fim = perfil["inicio"], perfil["fim"]
    atual, dia = momento.strftime("%H:%M"), momento.weekday()
    if inicio == fim:
        return dia in dias
    if inicio < fim:
        return dia in dias and inicio <= atual < fim
    return (dia in dias and atual >= inicio) or ((dia - 1) % 7 in dias and atual < fim)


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
                raise ValueError(f"configuração inválida no modo {modulo}")
            modos = configuracao.get("modos", list(MODOS))
            if not isinstance(modos, list) or any(not isinstance(item, str) for item in modos):
                raise ValueError(f"perfis iniciais inválidos no modo {modulo}")
            frases = configuracao.get("frases")
            if frases is None:
                # Lê catálogos antigos preservando a ordem e o conteúdo das frases.
                frases = []
                for chave in ("chegada", "permanencia", "saida"):
                    antigas = configuracao.get(chave, [])
                    if not isinstance(antigas, list):
                        raise ValueError(f"lista de frases inválida no modo {modulo}")
                    frases.extend(antigas)
            if not isinstance(frases, list) or not frases or any(
                not isinstance(frase, str) or not frase.strip() for frase in frases
            ):
                raise ValueError(f"inclua uma lista de frases no modo {modulo}")
            if modo is None or modo in modos:
                disponiveis[modulo] = frases
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as erro:
        raise SystemExit(f"Confira {ARQUIVO.name}: {erro}") from erro
    return intervalo, disponiveis


def intervalos_perfil(conexao, nome, padrao, modos_iniciais):
    tabela = conexao.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'momentos'"
    ).fetchone()
    if not tabela:
        return {modo: padrao for modo in modos_iniciais}
    perfil = conexao.execute("SELECT * FROM momentos WHERE nome = ?", (nome,)).fetchone()
    if perfil is None:
        return {modo: padrao for modo in modos_iniciais}
    campos = [r[1] for r in conexao.execute("PRAGMA table_info(momentos)")]
    dados = dict(zip(campos, perfil))
    padrao = dados.get("intervalo_segundos") or padrao
    definidos = json.loads(dados.get("intervalos_json") or "{}")
    return {modo: definidos.get(modo, padrao) for modo in json.loads(dados["modulos_json"])}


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


@dataclass
class FalaProgramada:
    quando: float
    sorteio: float
    pessoa: str
    original: str
    frase: str
    registro: int | None = None


class Interacoes:
    def __init__(self, intervalos, modulos, perfis, observacoes=None, consultar_historico=None,
                 cancelar_fala=None):
        self.intervalos = intervalos
        self.modulos = modulos
        self.perfis = perfis
        self.em_reproducao = {}
        self.ultima_fala_no_ambiente = {}
        self.ultimas_frases = {}
        self.frases_usadas = {}
        self.fila = {}
        self.ultimas_pessoas = {}
        self.pessoas_usadas = {}
        self.encontros_anteriores = {}
        self.observacoes = observacoes or {}
        self.consultar_historico = consultar_historico
        self.cancelar_fala = cancelar_fala

    def escolher(self, modo, ambiente):
        frases = self.modulos[modo]
        chave = (ambiente, modo)
        usadas = self.frases_usadas.setdefault(chave, set())
        opcoes = [frase for frase in frases if frase not in usadas]
        if not opcoes:
            usadas.clear()
            opcoes = frases
        anterior = self.ultimas_frases.get(chave)
        alternativas = [frase for frase in opcoes if frase != anterior]
        return random.choice(alternativas or opcoes)

    def renderizar(self, frase, nome):
        anterior = self.encontros_anteriores.get(nome)
        historico = "É o primeiro encontro que tenho registrado."
        if anterior is not None:
            historico = f"Nosso último encontro foi em {anterior:%d/%m/%Y}, às {anterior:%H:%M}."
        observacao = self.observacoes.get(nome) or "sem observação registrada"
        campos = {
            "nome": nome, "historico": historico,
            "observacao": observacao, "nome, observacao": observacao,
            "historico ultima data": anterior.strftime("%d/%m/%Y") if anterior else "data ainda não registrada",
            "historico ultima hora": anterior.strftime("%H:%M") if anterior else "hora ainda não registrada",
        }
        ultima = None

        def substituir(marcador):
            nonlocal ultima
            texto = unicodedata.normalize("NFD", marcador.group(1).casefold())
            chave = " ".join("".join(c for c in texto if not unicodedata.combining(c)).split())
            if chave in campos:
                return campos[chave]
            prefixo = "historico interacao "
            coluna = chave.removeprefix(prefixo)
            if chave.startswith(prefixo) and coluna in ("data", "hora", "ambiente", "camera", "modo", "pessoa", "frase"):
                if ultima is None:
                    ultima = self.consultar_historico(nome) if self.consultar_historico else {}
                if coluna in ("data", "hora") and ultima.get("momento_utc"):
                    instante = datetime.fromisoformat(ultima["momento_utc"]).astimezone()
                    return instante.strftime("%d/%m/%Y" if coluna == "data" else "%H:%M")
                return ultima.get(coluna) or "sem registro"
            return marcador.group(0)

        return re.sub(r"\{([^{}]+)\}", substituir, frase)

    def registrar_chegada(self, nome, encontro_anterior=None):
        self.encontros_anteriores[nome] = encontro_anterior

    def registrar_saida(self, nome):
        self.encontros_anteriores.pop(nome, None)
        for chave, fala in list(self.fila.items()):
            if fala.pessoa == nome:
                self.remover_da_fila(chave, "cancelada_sem_presenca")

    def remover_da_fila(self, chave, estado="cancelada"):
        fala = self.fila.pop(chave)
        if self.cancelar_fala and fala.registro is not None:
            self.cancelar_fala(fala.registro, estado)

    def escolher_pessoa(self, ambiente, modo, pessoas, preferida=None):
        chave = (ambiente, modo)
        usadas = self.pessoas_usadas.setdefault(chave, set())
        diferentes = [pessoa for pessoa in pessoas if pessoa != self.ultimas_pessoas.get(ambiente)]
        elegiveis = diferentes or pessoas
        alternativas = [pessoa for pessoa in elegiveis if pessoa not in usadas]
        if not alternativas:
            usadas.clear()
            alternativas = elegiveis
        return preferida if preferida in alternativas else random.choice(alternativas)

    def emitir_se_previsto(self, ambiente, modos, presentes, agora, emitir, pode_emitir=None, agendar=None,
                           intervalos=None, prioridades=None, reagendar=None, presenca_recente=None):
        intervalos = self.intervalos if intervalos is None else intervalos
        prioridades = prioridades or {}
        ativos = intervalos.keys() & self.modulos.keys() & modos
        futuro = self.em_reproducao.get(ambiente)
        if futuro is not None and futuro.done():
            del self.em_reproducao[ambiente]
            try:
                fim = futuro.result()
            except Exception:
                fim = None
            if fim is not None:
                self.ultima_fala_no_ambiente[ambiente] = fim
        fim = self.ultima_fala_no_ambiente.get(ambiente)
        for chave in list(self.fila):
            if chave[0] != ambiente:
                continue
            if presenca_recente is not None and not presenca_recente(self.fila[chave].pessoa):
                self.remover_da_fila(chave, "cancelada_sem_presenca")
            elif chave[1] not in ativos:
                self.remover_da_fila(chave)
        elegiveis = {}
        for modo in sorted(ativos):
            chave = (ambiente, modo)
            pessoas = sorted(nome for nome in presentes if modo in self.perfis.get(nome, ()))
            fala = self.fila.get(chave)
            quando = fim + intervalos[modo] if fim is not None else agora
            if fala is not None and fala.pessoa not in pessoas:
                self.remover_da_fila(chave)
                fala = None
            if not pessoas:
                continue
            elegiveis[modo] = pessoas
            if ambiente in self.em_reproducao:
                continue
            if fala is None:
                pessoa = self.escolher_pessoa(ambiente, modo, pessoas)
                original = self.escolher(modo, ambiente)
                fala = FalaProgramada(quando, random.random(), pessoa, original, self.renderizar(original, pessoa))
                if agendar is not None:
                    fala.registro = agendar(modo, fala)
                self.fila[chave] = fala
            elif fim is not None and fala.quando != quando:
                fala.quando = quando
                if reagendar is not None and fala.registro is not None:
                    reagendar(fala)
        if ambiente in self.em_reproducao:
            return
        prontos = [(fala.quando, -prioridades.get(modo, PRIORIDADE_MODO), fala.sorteio, modo)
                   for (local, modo), fala in self.fila.items()
                   if local == ambiente and modo in ativos and fala.quando <= agora]
        if prontos:
            _, _, _, modo = min(prontos)
            chave = (ambiente, modo)
            fala = self.fila[chave]
            fala.pessoa = self.escolher_pessoa(ambiente, modo, elegiveis[modo], fala.pessoa)
            if pode_emitir is not None and not pode_emitir(fala.pessoa):
                return
            # Atualiza os marcadores quando chega a hora, pois o histórico pode ter mudado.
            fala.frase = self.renderizar(fala.original, fala.pessoa)
            resultado = emitir(modo, fala)
            if resultado:
                if isinstance(resultado, Future):
                    self.em_reproducao[ambiente] = resultado
                else:
                    self.ultima_fala_no_ambiente[ambiente] = agora
                self.ultimas_frases[chave] = fala.original
                self.frases_usadas[chave].add(fala.original)
                self.pessoas_usadas[chave].add(fala.pessoa)
                self.ultimas_pessoas[ambiente] = fala.pessoa
                del self.fila[chave]
