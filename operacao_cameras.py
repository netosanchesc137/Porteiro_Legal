import json
import math
import sqlite3
import threading
import tkinter as tk
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4

import cv2
from PIL import Image, ImageFont, ImageTk

from desktop_dados import (agendar_interacao, atualizar_pendente, banco_desktop, concluir_pendente,
                           encerrar_fila, excluir_pendente, existe_tabela, iniciar_interacao,
                           listar_ambientes, momento_atual, registrar_pendente, terminar_interacao,
                           ultima_interacao)
from dispositivos import gravar_voz, modelo_fala, transcrever_confirmacao, transcrever_nome
from interacoes import Interacoes, intervalos_perfil, ler_modulos, ler_perfis
from porteiro import (LIMIAR_RECONHECIMENTO, QUADROS_PARA_CUMPRIMENTAR,
                     SEGUNDOS_PARA_NOVA_VISITA, carregar_amostras, desenhar_nomes,
                     falar, preparar_rosto, recortar_rosto, registrar_encontro)


def fonte_camera(fonte):
    return int(fonte) if fonte.isdecimal() else fonte


PRESENCA_AMBIENTE_SEGUNDOS = 60 * 60


class Presencas:
    def __init__(self, cameras):
        self.cameras = cameras
        self.vistas = {}

    def atualizar(self, deteccoes, agora):
        candidatos = {}
        saidas = set()
        for i, nomes in deteccoes.items():
            camera = self.cameras[i]
            if camera["funcao"] == "Saída":
                saidas.update(nomes)
            elif camera.get("ambiente_id") is not None:
                for nome in nomes:
                    candidatos.setdefault(nome, []).append(i)
        for nome, (_, instante) in list(self.vistas.items()):
            if nome in saidas or agora - instante >= PRESENCA_AMBIENTE_SEGUNDOS:
                del self.vistas[nome]
        for nome, ids in candidatos.items():
            if nome in saidas:
                continue
            anterior = self.vistas[nome][0] if nome in self.vistas else None
            if anterior in ids:
                camera_id = anterior
            else:
                camera_id = next((i for i in ids if self.cameras[i]["funcao"] == "Permanência"), ids[0])
            self.vistas[nome] = (camera_id, agora)

    def por_ambiente(self):
        ambientes = {}
        for nome, (i, _) in self.vistas.items():
            ambientes.setdefault(self.cameras[i]["ambiente_id"], {})[nome] = i
        return ambientes


class Captura:
    def __init__(self, fonte, reconectar=False):
        self.parar = threading.Event()
        self.quadro = None
        self.erro = False
        self.thread = threading.Thread(target=self.capturar, args=(fonte, reconectar), daemon=True)
        self.thread.start()

    def capturar(self, fonte, reconectar):
        while not self.parar.is_set():
            camera = cv2.VideoCapture()
            try:
                if isinstance(fonte, str):
                    camera.open(fonte, cv2.CAP_FFMPEG, [
                        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 4000,
                        cv2.CAP_PROP_READ_TIMEOUT_MSEC, 4000,
                    ])
                else:
                    camera.open(fonte)
                while not self.parar.is_set():
                    sucesso, quadro = camera.read()
                    if not sucesso:
                        break
                    self.erro = False
                    self.quadro = quadro
                    self.parar.wait(0.03)
            except cv2.error:
                pass
            finally:
                camera.release()
            self.erro = True
            self.quadro = None
            if not reconectar or self.parar.wait(2):
                break


class Visitas:
    def __init__(self, interacoes, cameras, emitir, registrar=registrar_encontro, atender=None):
        self.interacoes = interacoes
        self.cameras = cameras
        self.emitir = emitir
        self.registrar = registrar
        self.atender = atender
        self.ativas = {}
        self.encerradas = {}
        self.avisos_entrada = set()

    def gravar(self, nome, evento, camera_id):
        try:
            return self.registrar(nome, evento, self.cameras[camera_id]["nome"])
        except sqlite3.Error as erro:
            print(f"Falha ao registrar {evento}: {erro}", flush=True)
            return None

    def encerrar(self, nome, camera_id, agora, registrar_saida=True):
        if registrar_saida:
            self.gravar(nome, "saida", camera_id)
        self.ativas.pop(nome, None)
        self.avisos_entrada.discard(nome)
        self.encerradas[nome] = agora
        self.interacoes.registrar_saida(nome)

    def atualizar(self, deteccoes, agora):
        # Entrada tem prioridade sobre permanência quando ambas veem a chegada.
        vistos = {}
        for camera_id, nomes in deteccoes.items():
            for nome in nomes:
                vistos.setdefault(nome, []).append(camera_id)
        for nome, instante in list(self.encerradas.items()):
            if nome in vistos:
                self.encerradas[nome] = agora
            elif agora - instante >= SEGUNDOS_PARA_NOVA_VISITA:
                del self.encerradas[nome]
        for nome, (instante, camera_id) in list(self.ativas.items()):
            if nome not in vistos and agora - instante >= PRESENCA_AMBIENTE_SEGUNDOS:
                self.encerrar(nome, camera_id, agora, registrar_saida=False)
        for nome, ids in vistos.items():
            if nome in self.encerradas:
                continue
            entrada = next((i for i in ids if self.cameras[i]["funcao"] == "Entrada"), None)
            permanencia = next((i for i in ids if self.cameras[i]["funcao"] == "Permanência"), None)
            saida = next((i for i in ids if self.cameras[i]["funcao"] == "Saída"), None)
            if saida is not None and nome in self.ativas:
                self.encerrar(nome, saida, agora)
                continue
            destino = entrada if entrada is not None else permanencia
            if destino is None:
                continue
            if nome not in self.ativas:
                anterior = self.gravar(nome, "entrada", destino)
                self.interacoes.registrar_chegada(nome, anterior)
            if entrada is not None and nome not in self.avisos_entrada:
                self.avisos_entrada.add(nome)
                if self.atender is not None:
                    self.atender(entrada, nome)
                else:
                    self.emitir(entrada, f"Olá, {nome}! Vou avisar que você está na porta.")
            self.ativas[nome] = (agora, destino)


SAUDACAO_PRESENCA = "Olá, olhe para a câmera, por favor."
SEGUNDOS_NOME = 4
SEGUNDOS_CONFIRMACAO = 3


class FalhaAudio(RuntimeError):
    pass


def falar_na_entrada(camera, frase, cancelar):
    if cancelar.is_set():
        return False
    if camera["alto_falante_interno"]:
        raise FalhaAudio("selecione uma saída do Windows para o alto-falante da entrada")
    if falar(frase, camera["alto_falante"], cancelar):
        return True
    if cancelar.is_set():
        return False
    raise FalhaAudio("o alto-falante vinculado à entrada não reproduziu a fala")


def perguntar_nome(camera, cancelar, saudacao=None, informar=lambda _: None):
    rtsp = camera["fonte"] if camera["microfone_interno"] else None
    microfone = camera["microfone"]
    if saudacao is not None and not saudacao.result():
        return ""
    if cancelar.is_set():
        return ""
    try:
        modelo_fala()
    except Exception as erro:
        raise FalhaAudio("o modelo de reconhecimento de fala em português não pôde ser carregado") from erro

    def ouvir(segundos, etapa):
        inicio = monotonic()
        try:
            audio = gravar_voz(microfone, rtsp, segundos=segundos, cancelar=cancelar)
        except Exception as erro:
            raise FalhaAudio(f"o microfone vinculado à entrada falhou ao captar {etapa}") from erro
        cancelar.wait(max(0, segundos - (monotonic() - inicio)))
        if not audio and not cancelar.is_set():
            raise FalhaAudio(f"o microfone não retornou áudio durante a captura de {etapa}")
        return audio

    pergunta = "Ainda não conheço você. Fale seu nome olhando para a câmera."
    for tentativa in range(1, 4):
        informar(f"Pedindo o nome, tentativa {tentativa} de 3")
        if not falar_na_entrada(camera, pergunta, cancelar):
            return ""
        informar(f"Ouvindo o nome, tentativa {tentativa} de 3 · {SEGUNDOS_NOME} segundos")
        audio = ouvir(SEGUNDOS_NOME, "o nome")
        if cancelar.is_set():
            return ""
        nome = transcrever_nome(audio)
        pergunta = "Diga seu nome novamente."
        if not nome:
            continue
        confirmacao = f"Seu nome é {nome}? Diga sim ou não. Pode responder."
        for _ in range(2):
            informar(f"Pedindo confirmação do nome {nome}")
            if not falar_na_entrada(camera, confirmacao, cancelar):
                return ""
            informar(f"Aguardando sim ou não para {nome} · {SEGUNDOS_CONFIRMACAO} segundos")
            resposta = ouvir(SEGUNDOS_CONFIRMACAO, "a confirmação")
            if cancelar.is_set():
                return ""
            decisao = transcrever_confirmacao(resposta)
            if decisao == "sim":
                informar(f"Nome confirmado: {nome}")
                return nome
            if decisao == "não":
                informar("A pessoa disse não. Pedindo o nome novamente.")
                break
            informar("A resposta não ficou clara.")
            confirmacao = "Não entendi. Diga apenas sim ou não. Pode responder."
    return ""


def avisar_apos_resposta(camera, frase, nome, saidas_internas, cancelar, informar, saudacao=None):
    try:
        if saudacao is not None:
            saudacao.result()
        falar_na_entrada(camera, frase, cancelar)
    except FalhaAudio as erro:
        informar(f"Falha de áudio: {erro}.")
    if cancelar.is_set():
        return
    aviso = (f"Atenção, {nome} está na porta aguardando." if nome
             else "Atenção, há uma pessoa aguardando na porta.")
    if not saidas_internas:
        informar("Vincule um alto-falante a um ambiente e habilite Receber avisos da entrada.")
        return
    falha = False
    for _ in range(3):
        for saida in saidas_internas:
            if cancelar.is_set():
                return
            if not falar(aviso, saida, cancelar):
                falha = True
                informar("Um alto-falante interno falhou ao reproduzir o aviso.")
    if not falha:
        informar("Aviso aos moradores repetido três vezes.")


def miniatura(quadro, largura, altura):
    imagem = Image.fromarray(cv2.cvtColor(quadro, cv2.COLOR_BGR2RGB))
    imagem.thumbnail((largura, altura), Image.Resampling.BILINEAR)
    return imagem


class Mosaico:
    def __init__(self, cameras, titulo, parar):
        self.raiz = tk.Tk()
        self.raiz.title(titulo)
        self.raiz.iconbitmap(default=str(Path(__file__).with_name("porteiro.ico")))
        self.raiz.state("zoomed")
        self.raiz.configure(bg="#122532")
        self.raiz.protocol("WM_DELETE_WINDOW", parar.set)
        self.raiz.bind("<KeyPress-q>", lambda _: parar.set())
        self.raiz.bind("<KeyPress-Q>", lambda _: parar.set())
        self.paineis = {}
        colunas = math.ceil(math.sqrt(len(cameras)))
        for coluna in range(colunas):
            self.raiz.columnconfigure(coluna, weight=1, uniform="camera")
        for linha in range(math.ceil(len(cameras) / colunas)):
            self.raiz.rowconfigure(linha, weight=1, uniform="camera")
        for j, (i, camera) in enumerate(cameras.items()):
            painel = tk.Frame(self.raiz, bg="#192e3d")
            painel.grid(row=j // colunas, column=j % colunas, padx=4, pady=4, sticky="nsew")
            painel.pack_propagate(False)
            tk.Label(painel, text=camera["nome"], bg="#192e3d", fg="white",
                     font=("Segoe UI", 11)).pack(fill="x", pady=6)
            tela = tk.Label(painel, text="Sem vídeo", bg="#122532", fg="white")
            tela.pack(fill="both", expand=True)
            self.paineis[i] = tela
        self.raiz.update_idletasks()

    def mostrar(self, camera_id, quadro):
        tela = self.paineis[camera_id]
        if quadro is None:
            tela.configure(image="", text="Sem vídeo")
            tela.foto = None
            return
        largura, altura = tela.winfo_width(), tela.winfo_height()
        if min(largura, altura) > 2:
            tela.foto = ImageTk.PhotoImage(miniatura(quadro, largura - 2, altura - 2), master=self.raiz)
            tela.configure(image=tela.foto, text="")


class CadastroEntrada:
    def __init__(self, camera, executor, avisar, informar):
        self.camera = camera
        self.executor = executor
        self.avisar = avisar
        self.informar = informar
        self.reiniciar()

    def reiniciar(self):
        self.amostras = deque(maxlen=5)
        self.entrada = None
        self.futuro = None
        self.cancelar = threading.Event()
        self.cancelar_saudacao = threading.Event()
        self.saudacao = None
        self.ultima_presenca = None
        self.foi_reconhecido = False
        self.proxima_amostra = 0

    def acompanhar(self, agora, recorte=None, reconhecido=False, presente=False):
        if presente or recorte is not None or reconhecido:
            self.ultima_presenca = agora
            if self.saudacao is None:
                self.informar("Presença detectada na entrada")
                self.saudacao = self.executor.submit(
                    falar_na_entrada, self.camera, SAUDACAO_PRESENCA, self.cancelar_saudacao
                )
        if reconhecido and not self.foi_reconhecido:
            self.cancelar.set()
            if self.entrada is not None:
                with banco_desktop() as db:
                    excluir_pendente(db, self.entrada)
            self.entrada = None
            self.futuro = None
            self.foi_reconhecido = True
        if self.futuro is not None and self.futuro.done():
            try:
                nome = self.futuro.result()
            except Exception as erro:
                motivo = str(erro) if isinstance(erro, FalhaAudio) else "o reconhecimento de fala falhou"
                self.informar(f"Falha de áudio: {motivo}. As fotos ficam disponíveis para revisão.")
                nome = None
            self.futuro = None
            if self.entrada is not None and nome is not None and concluir_pendente(self.entrada, nome):
                mensagem = (f"Obrigado, {nome}. Vou avisar que você está aqui. Aguarde."
                            if nome else "Vou avisar que você está aqui. Aguarde.")
                self.avisar(mensagem, nome)
        if recorte is None:
            if self.entrada is None:
                self.amostras.clear()
            if (self.futuro is None and self.ultima_presenca is not None
                    and agora - self.ultima_presenca >= SEGUNDOS_PARA_NOVA_VISITA):
                self.encerrar()
                self.reiniciar()
            return
        if self.foi_reconhecido or not self.camera.get("cadastro_automatico") or agora < self.proxima_amostra:
            return
        ok, png = cv2.imencode(".png", recorte)
        if not ok:
            return
        dados = png.tobytes()
        if self.entrada is None:
            self.amostras.append(dados)
            if len(self.amostras) == self.amostras.maxlen:
                self.entrada = registrar_pendente(self.amostras)
                self.futuro = self.executor.submit(
                    perguntar_nome, self.camera, self.cancelar, self.saudacao, self.informar
                )
        else:
            atualizar_pendente(self.entrada, dados)
            self.proxima_amostra = agora + 1

    def encerrar(self):
        self.cancelar_saudacao.set()
        self.cancelar.set()


def detectar_pessoa(detector, quadro):
    h, w = quadro.shape[:2]
    escala = min(1, 384 / max(h, w))
    largura, altura = round(w * escala), round(h * escala)
    if largura < 64 or altura < 128:
        return False
    mini = cv2.resize(quadro, (largura, altura), interpolation=cv2.INTER_AREA)
    corpos, pesos = detector.detectMultiScale(mini, winStride=(8, 8), padding=(8, 8), scale=1.08)
    return any(peso >= .55 for _, peso in zip(corpos, pesos))


def configurar_ambientes(cameras, ambientes):
    por_id = {ambiente["id"]: ambiente for ambiente in ambientes}
    saidas = [a["alto_falante"] for a in ambientes if a["recebe_avisos"] and a["alto_falante"]]
    for camera in cameras.values():
        ambiente = por_id.get(camera.get("ambiente_id"))
        if ambiente is not None:
            for chave in ("microfone", "alto_falante"):
                if not camera.get(chave) and ambiente[chave]:
                    camera[chave] = ambiente[chave]
        elif camera["funcao"] == "Permanência" and not camera["alto_falante_interno"]:
            saidas.append(camera["alto_falante"])
    return list(dict.fromkeys(saidas))


def publicar_fala(saida, ambiente, camera, modo, fala, publicar):
    momento = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    evento = {"momento_utc": momento, "ambiente": ambiente, "camera": camera,
              "modo": modo, "pessoa": fala.pessoa, "frase": fala.frase}
    try:
        if not iniciar_interacao(fala.registro, momento, camera, fala.frase):
            return
    except sqlite3.Error as erro:
        publicar("ATIVIDADE", {**evento, "estado": f"Falha ao iniciar registro: {erro}"})
        return
    publicar("ATIVIDADE", {**evento, "estado": "Falando"})
    reproduzida = False
    try:
        reproduzida = falar(fala.frase, saida)
    finally:
        try:
            terminar_interacao(fala.registro, "falada" if reproduzida else "falhou")
        except sqlite3.Error as erro:
            publicar("ATIVIDADE", {**evento, "estado": f"Falha ao salvar o resultado: {erro}"})
        else:
            publicar("ATIVIDADE", {**evento, "estado": "Frase reproduzida" if reproduzida else "Falha ao reproduzir"})


def operar(parar):
    sessao = uuid4().hex
    intervalo, modulos = ler_modulos()
    with banco_desktop() as db:
        momento = momento_atual(db)
        if not momento:
            raise SystemExit("Cadastre e selecione um momento antes de iniciar.")
        intervalos = intervalos_perfil(db, momento, intervalo, ())
        cameras = {r["id"]: dict(r) for r in db.execute("SELECT * FROM cameras ORDER BY id")}
        ambientes = listar_ambientes(db)
        perfis = ler_perfis(db)
        observacoes = {r["nome"]: r["observacoes"] for r in db.execute("SELECT nome, observacoes FROM detalhes_pessoa")}
        tem_amostras = existe_tabela(db, "amostras")
    if not cameras:
        cameras = {0: {"nome": "Webcam local", "fonte": "0", "funcao": "Entrada",
                       "alto_falante": "", "alto_falante_interno": False}}
    interacoes = Interacoes(intervalos, modulos, perfis, observacoes=observacoes, consultar_historico=ultima_interacao,
                           cancelar_fala=lambda identificador: terminar_interacao(identificador, "cancelada"))
    presencas = Presencas(cameras)
    detector = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"))
    imagens, rotulos, nomes = carregar_amostras(detector) if tem_amostras else ([], [], [])
    reconhecedor = None
    if imagens:
        reconhecedor = cv2.face.LBPHFaceRecognizer_create(threshold=LIMIAR_RECONHECIMENTO)
        reconhecedor.train(imagens, rotulos)
    try:
        fonte = ImageFont.truetype("arial.ttf", 18)
    except OSError:
        fonte = ImageFont.load_default(size=18)

    mosaico = Mosaico(cameras, f"Câmeras do Porteiro Inteligente - {momento}", parar)
    capturas = {i: Captura(fonte_camera(c["fonte"]), reconectar=True) for i, c in cameras.items()}
    filas, tarefas = {}, {}
    entradas = {i: c for i, c in cameras.items() if c["funcao"] == "Entrada"}
    conversas = ThreadPoolExecutor(max_workers=max(2, 2 * len(entradas)))
    saidas_internas = configurar_ambientes(cameras, ambientes)
    agendamentos = []
    nomes_ambientes = {a["id"]: a["nome"] for a in ambientes}
    for ambiente in ambientes:
        vinculadas = [i for i, camera in cameras.items() if camera.get("ambiente_id") == ambiente["id"]]
        modos = set(json.loads(ambiente["modulos_json"]))
        if vinculadas and modos:
            agendamentos.append((ambiente["id"], ambiente["alto_falante"], modos))
    detector_corpo = cv2.HOGDescriptor()
    detector_corpo.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
    verificacoes_corpo = {}

    trava_eventos = threading.Lock()

    def publicar(tipo, valores):
        with trava_eventos:
            print(f"{tipo} {json.dumps(valores)}", flush=True)

    def emitir_na_saida(saida, funcao, *argumentos):
        if tarefas.get(saida) is not None and not tarefas[saida].done():
            return False
        if saida not in filas:
            filas[saida] = ThreadPoolExecutor(max_workers=1)
        tarefas[saida] = filas[saida].submit(funcao, *argumentos)
        return True

    def emitir(i, frase):
        camera = cameras[i]
        if not camera["alto_falante_interno"]:
            return emitir_na_saida(camera["alto_falante"], falar, frase, camera["alto_falante"])
        return False

    def informar(i, mensagem):
        camera = cameras[i]
        publicar("ATIVIDADE", {
            "momento_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "ambiente": nomes_ambientes.get(camera.get("ambiente_id"), camera["nome"]),
            "camera": camera["nome"],
            "estado": mensagem,
        })

    def avisar(i, frase, nome, cancelar, saudacao=None):
        conversas.submit(avisar_apos_resposta, cameras[i], frase, nome, saidas_internas,
                         cancelar, lambda mensagem: informar(i, mensagem), saudacao)

    cadastros = {
        i: CadastroEntrada(c, conversas,
                           lambda frase, nome, i=i: avisar(i, frase, nome, parar),
                           lambda mensagem, i=i: informar(i, mensagem))
        for i, c in entradas.items()
    }

    def atender_conhecido(i, nome):
        informar(i, f"Pessoa reconhecida na entrada: {nome}")
        avisar(i, f"Olá, {nome}! Vou avisar que você está na porta.", nome, parar, cadastros[i].saudacao)

    visitas = Visitas(interacoes, cameras, emitir, atender=atender_conhecido)
    ultimos, contagens, deteccoes, com_video = {}, {}, {}, set()
    estado_anterior = None
    try:
        while not parar.is_set():
            mosaico.raiz.update()
            agora = monotonic()
            for i, captura in capturas.items():
                quadro = captura.quadro
                if quadro is None:
                    deteccoes.pop(i, None)
                    contagens.pop(i, None)
                    ultimos.pop(i, None)
                    verificacoes_corpo.pop(i, None)
                    if i in com_video:
                        com_video.remove(i)
                        mosaico.mostrar(i, None)
                    if i in cadastros:
                        cadastros[i].acompanhar(agora)
                    continue
                if ultimos.get(i) is quadro:
                    continue
                ultimos[i] = quadro
                cinza = cv2.cvtColor(quadro, cv2.COLOR_BGR2GRAY)
                rostos = detector.detectMultiScale(cinza, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
                labels = []
                imagem = quadro.copy()
                conhecidos = set()
                for x, y, w, h in rostos:
                    cv2.rectangle(imagem, (x, y), (x + w, y + h), (0, 255, 0), 2)
                    rotulo = -1
                    if reconhecedor is not None:
                        recorte = recortar_rosto(cinza, (x, y, w, h))
                        rotulo, _ = reconhecedor.predict(preparar_rosto(recorte))
                    nome = nomes[rotulo] if rotulo >= 0 else "Desconhecido"
                    labels.append((x, y, nome))
                    if rotulo >= 0:
                        conhecidos.add(nome)
                anterior = contagens.get(i, {})
                contagens[i] = {nome: anterior.get(nome, 0) + 1 for nome in conhecidos}
                deteccoes[i] = {n for n in conhecidos if contagens[i][n] >= QUADROS_PARA_CUMPRIMENTAR}
                if i in cadastros:
                    rosto = recortar_rosto(quadro, rostos[0]) if len(rostos) == 1 and not conhecidos else None
                    prazo, corpo = verificacoes_corpo.get(i, (0, False))
                    if not len(rostos) and agora >= prazo:
                        corpo = detectar_pessoa(detector_corpo, quadro)
                        verificacoes_corpo[i] = agora + .5, corpo
                    cadastros[i].acompanhar(agora, rosto, reconhecido=len(rostos) == 1 and bool(deteccoes[i]),
                                             presente=bool(len(rostos)) or corpo)
                if labels:
                    imagem = desenhar_nomes(imagem, labels, fonte)
                com_video.add(i)
                mosaico.mostrar(i, imagem)
            visitas.atualizar(deteccoes, agora)
            presencas.atualizar(deteccoes, agora)
            presentes_por_ambiente = presencas.por_ambiente()
            for ambiente_id, saida, modos in agendamentos:
                presentes = {nome: i for nome, i in presentes_por_ambiente.get(ambiente_id, {}).items()
                             if nome in visitas.ativas}

                def saida_da_pessoa(pessoa):
                    i = presentes[pessoa]
                    if saida is not None:
                        return saida
                    return None if cameras[i]["alto_falante_interno"] else cameras[i]["alto_falante"]

                def audio_disponivel(pessoa):
                    destino = saida_da_pessoa(pessoa)
                    emissao = tarefas.get(destino)
                    return destino is not None and (emissao is None or emissao.done())

                def agendar(modo, fala):
                    previsto = datetime.now(timezone.utc) + timedelta(seconds=max(0, fala.quando - agora))
                    return agendar_interacao(
                        previsto.isoformat(timespec="milliseconds"), nomes_ambientes[ambiente_id],
                        cameras[presentes[fala.pessoa]]["nome"], modo, fala.pessoa, fala.frase, sessao,
                    )

                def emitir_agendada(modo, fala):
                    destino = saida_da_pessoa(fala.pessoa)
                    return emitir_na_saida(destino, publicar_fala, destino, nomes_ambientes[ambiente_id],
                                           cameras[presentes[fala.pessoa]]["nome"], modo, fala, publicar)

                interacoes.emitir_se_previsto(ambiente_id, modos, presentes, agora,
                                              emitir_agendada, audio_disponivel, agendar)
            estado = {i: [i in com_video, sorted(deteccoes.get(i, ()), key=str.casefold)] for i in cameras}
            if estado != estado_anterior:
                publicar("ESTADO", estado)
                estado_anterior = estado
            parar.wait(0.02)
    finally:
        parar.set()
        for cadastro in cadastros.values():
            cadastro.encerrar()
        for captura in capturas.values():
            captura.parar.set()
        for captura in capturas.values():
            captura.thread.join(timeout=4.5)
        mosaico.raiz.destroy()
        for fila in filas.values():
            fila.shutdown(wait=True)
        conversas.shutdown(wait=False, cancel_futures=True)
        encerrar_fila(sessao)
