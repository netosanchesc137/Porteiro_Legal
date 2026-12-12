from collections import deque
from threading import Condition, Event
from time import monotonic
from uuid import uuid4

from audio_prioritario import Cancelamento


FRASES_ENTRADA = {
    "olhar": ("Pedido para olhar", "Olá, olhe para a câmera, por favor."),
    "nome": ("Pedido do nome", "Ainda não conheço você. {meio} seu nome após o bipe, olhando para a câmera."),
    "repetir_nome": ("Novo pedido do nome", "{meio} seu nome novamente após o bipe."),
    "confirmar": ("Confirmação do nome", "Seu nome é {nome}? Se estiver correto, {acao} sim ou não."),
    "obrigado": ("Agradecimento", "Obrigado {nome}, vou avisar que você está aqui, aguarde."),
    "sem_nome": ("Resposta na porta sem nome confirmado", "Vou avisar que você está aqui, aguarde."),
    "aviso_nome": ("Aviso aos moradores com nome", "Atenção, {nome} está na porta aguardando."),
    "aviso_sem_nome": ("Aviso aos moradores sem nome", "Atenção, há uma pessoa aguardando na porta."),
}
TEMPOS_ENTRADA = {
    "olhar": ("Espera para olhar", 5),
    "nome": ("Espera inicial pelo nome", 12),
    "confirmar": ("Espera por Sim ou Não", 10),
    "digitar": ("Tempo para enviar após tocar no campo", 45),
    "apos_atendimento": ("Pausa antes dos outros modos", 3),
}
AJUDA_TEMPOS_ENTRADA = {
    "olhar": "Espera após cada pedido para olhar. O pedido pode ser feito até três vezes.",
    "nome": "Espera por tentativa, após o pedido e o bipe. Vale para falar o nome ou tocar no campo do Android.",
    "confirmar": "Espera por tentativa, após cada pergunta de confirmação. Aceita voz ou os botões Sim e Não.",
    "digitar": "Prazo único contado do primeiro toque no campo de nome até Enviar. Substitui a espera inicial. Cada tecla mantém o prazo original.",
    "apos_atendimento": "Pausa única depois dos avisos aos moradores. Só depois dela os outros modos da entrada podem falar.",
}
TOTAL_FOTOS = 20


def validar_configuracao(config):
    from string import Formatter

    frases, tempos = {}, {}
    for chave, (rotulo, original) in FRASES_ENTRADA.items():
        frase = config.get("frases", {}).get(chave, original).strip()
        campos = {campo for _, campo, _, _ in Formatter().parse(original) if campo is not None}
        if not frase or len(frase) > 240:
            raise ValueError(f"{rotulo} deve ter entre 1 e 240 caracteres.")
        for _, campo, formato, conversao in Formatter().parse(frase):
            if campo is not None and (campo not in campos or formato or conversao):
                raise ValueError(f"Marcador inválido em {rotulo}.")
        frases[chave] = frase
    for chave, (rotulo, padrao) in TEMPOS_ENTRADA.items():
        valor = int(config.get("tempos", {}).get(chave, padrao))
        if not 1 <= valor <= 120:
            raise ValueError(f"{rotulo} deve ficar entre 1 e 120 segundos.")
        tempos[chave] = valor
    return {"frases": frases, "tempos": tempos}


class AtendimentoEntrada:
    def __init__(self, executor, falar, ouvir, salvar, avisar, informar, parar, painel=False,
                 config=None, capturar=True, procurar_pessoa=None):
        self.executor = executor
        self.falar, self.ouvir, self.salvar = falar, ouvir, salvar
        self.avisar, self.informar, self.parar = avisar, informar, parar
        self.painel = painel
        config = validar_configuracao(config or {})
        self.frases, self.tempos = config["frases"], config["tempos"]
        self.capturar = capturar
        self.procurar_pessoa = procurar_pessoa
        self.condicao = Condition()
        self.futuro = None
        self.proximo = 0
        self.proxima_foto = 0
        self.amostras = deque(maxlen=TOTAL_FOTOS)
        self.rosto = False
        self.nome = ""
        self.reconheceu = Event()
        self.fase = ""
        self.sessao = ""
        self.pergunta = ""
        self.candidato = ""
        self.resposta = ""
        self.digitando = False
        self.prazo = 0
        self.jpeg = b""

    def ativo(self):
        return self.futuro is not None and not self.futuro.done()

    def acompanhar(self, agora, presente, rosto, nome, foto=None):
        with self.condicao:
            if not self.ativo():
                if not presente or agora < self.proximo:
                    return
                self.sessao = uuid4().hex
                self.nome = ""
                self.rosto = False
                self.reconheceu.clear()
                self.amostras.clear()
                self.proxima_foto = 0
                self.futuro = self.executor.submit(self.atender)
            self.rosto = self.rosto or rosto
            if nome and not self.nome:
                self.nome = nome
                self.reconheceu.set()
            if self.precisa_foto(agora) and foto and foto not in self.amostras:
                self.amostras.append(foto)
                self.proxima_foto = agora + .18
            self.condicao.notify_all()

    def estado(self):
        with self.condicao:
            return dict(sessao=self.sessao, pergunta=self.pergunta, fase=self.fase,
                        nome=self.candidato, video=bool(self.jpeg))

    def precisa_foto(self, agora):
        return (self.capturar and not self.reconheceu.is_set()
                and len(self.amostras) < TOTAL_FOTOS and agora >= self.proxima_foto)

    def responder(self, dados):
        with self.condicao:
            if (not self.fase or self.reconheceu.is_set() or self.parar.is_set()
                    or dados.get("sessao") != self.sessao
                    or dados.get("pergunta") != self.pergunta or self.resposta
                    or monotonic() >= self.prazo):
                return False
            valor = dados.get("valor")
            if self.fase == "nome" and valor == "digitando":
                if not self.digitando:
                    self.digitando = True
                    self.prazo = monotonic() + self.tempos["digitar"]
            elif self.fase == "nome" and isinstance(valor, str) and valor.startswith("nome:"):
                self.resposta = " ".join(valor[5:].split())[:80]
                if not self.resposta or not any(letra.isalpha() for letra in self.resposta):
                    self.resposta = ""
                    return False
            elif self.fase == "confirmacao" and valor in ("sim", "não"):
                self.resposta = valor
            else:
                return False
            self.condicao.notify_all()
            return True

    def dizer(self, texto, cancelar):
        self.informar(texto or "Sinal para começar a falar")
        try:
            self.falar(texto, cancelar)
        except Exception:
            self.informar("Falha ao reproduzir o áudio da entrada.")

    def esperar(self, segundos, cancelar, pronto=lambda: False):
        prazo = monotonic() + segundos
        with self.condicao:
            while not cancelar.is_set() and monotonic() < prazo and not pronto():
                self.condicao.wait(min(.1, max(0, prazo - monotonic())))

    def receber(self, fase, candidato, cancelar, pedido, bipe=False):
        encerra_voz = Event()
        espera = self.tempos["nome" if fase == "nome" else "confirmar"]
        with self.condicao:
            self.fase, self.candidato = fase, candidato
            self.pergunta = uuid4().hex
            self.resposta, self.digitando = "", False
            self.prazo = float("inf")
        try:
            self.dizer(pedido, cancelar)
            if bipe and not self.digitando and not self.resposta:
                self.dizer("", cancelar)
            with self.condicao:
                if not self.digitando:
                    self.prazo = monotonic() + espera
            if cancelar.is_set():
                return ""
            self.informar("Aguardando o nome" if fase == "nome" else "Aguardando sim ou não")
            voz = ""
            try:
                sinal_voz = Cancelamento(cancelar, encerra_voz,
                                        permitido=lambda: not self.resposta and not self.digitando)
                if not sinal_voz.is_set():
                    voz = self.ouvir(fase, espera, sinal_voz)
            except Exception:
                voz = ""
                self.informar("Áudio da entrada indisponível ou sem resposta.")
            with self.condicao:
                while not (cancelar.is_set() or self.resposta or (voz and not self.digitando)):
                    restante = self.prazo - monotonic()
                    if restante <= 0:
                        break
                    self.condicao.wait(min(.1, restante))
                return self.resposta or (voz if not self.digitando else "")
        finally:
            encerra_voz.set()
            with self.condicao:
                self.fase = self.candidato = ""

    def perguntar_nome(self, cancelar):
        meio = "Fale ou digite" if self.painel else "Fale"
        pedido = self.frases["nome"].format(meio=meio)
        for _ in range(3):
            if cancelar.is_set():
                break
            nome = self.receber("nome", "", cancelar, pedido, bipe=True)
            if not nome:
                continue
            acao = "diga ou aperte" if self.painel else "diga"
            for _ in range(3):
                if cancelar.is_set():
                    return ""
                frase = self.frases["confirmar"].format(nome=nome, acao=acao)
                decisao = self.receber("confirmacao", nome, cancelar, frase)
                if decisao == "sim":
                    return nome
                if decisao == "não":
                    pedido = self.frases["repetir_nome"].format(meio=meio)
                    break
            else:
                break
        return ""

    def atender(self):
        cancelar = Cancelamento(self.parar, self.reconheceu)
        try:
            with self.condicao:
                conhecido_no_inicio = self.reconheceu.is_set()
            for tentativa in range(3):
                sinal = self.parar if tentativa == 0 and conhecido_no_inicio else cancelar
                self.dizer(self.frases["olhar"], sinal)
                self.esperar(self.tempos["olhar"], cancelar, lambda: self.rosto)
                if cancelar.is_set() or self.rosto:
                    break
            # Um rosto visível pode precisar de alguns quadros para confirmar a identidade.
            if self.rosto and not cancelar.is_set():
                self.esperar(3, cancelar)
            nome = self.perguntar_nome(cancelar) if self.rosto and not cancelar.is_set() else ""
            pelo_nome = self.procurar_pessoa(nome) if nome and self.procurar_pessoa and not cancelar.is_set() else None
            if nome and not pelo_nome and not cancelar.is_set():
                self.dizer(self.frases["obrigado"].format(nome=nome), cancelar)
            if (self.capturar and self.rosto and not pelo_nome
                    and not cancelar.is_set() and len(self.amostras) < TOTAL_FOTOS):
                self.informar("Capturando fotos. Mantenha o rosto na câmera.")
                self.esperar(7, cancelar, lambda: len(self.amostras) >= TOTAL_FOTOS)
            if self.parar.is_set():
                return
            with self.condicao:
                conhecido = self.nome
                fotos = tuple(self.amostras)
            if conhecido or pelo_nome:
                nome = conhecido or pelo_nome
                if not conhecido:
                    self.informar(f"Cadastro localizado pelo nome informado: {nome}")
                self.dizer(self.frases["obrigado"].format(nome=nome), self.parar)
            else:
                if not nome:
                    self.dizer(self.frases["sem_nome"], self.parar)
                try:
                    self.salvar(fotos, nome)
                except Exception:
                    self.informar("Não foi possível salvar o cadastro pendente.")
            if not self.parar.is_set():
                self.avisar(nome)
                self.esperar(self.tempos["apos_atendimento"], self.parar)
        except Exception:
            self.informar("Não foi possível concluir o atendimento. Confira o áudio e o cadastro.")
        finally:
            with self.condicao:
                self.proximo = monotonic() + 180
                self.fase = self.candidato = self.sessao = ""
                self.informar("Atendimento encerrado · nova chamada disponível em 3 minutos.")
