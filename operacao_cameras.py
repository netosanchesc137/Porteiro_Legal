import json
import math
import socket
import sqlite3
import threading
import tkinter as tk
from concurrent.futures import CancelledError, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import cv2
from PIL import Image, ImageFont, ImageTk

from atendimento_entrada import AtendimentoEntrada
from audio_prioritario import AudioPrioritario, Cancelamento
from desktop_dados import (agendar_interacao, banco_desktop,
                           encerrar_fila, existe_tabela, iniciar_interacao,
                           listar_ambientes, procurar_pessoa_cadastrada, reagendar_interacao, registrar_pendente, terminar_interacao,
                           ultima_interacao)
from dispositivos import gravar_voz, transcrever_confirmacao, transcrever_nome
from interacoes import (Interacoes, PRIORIDADE_ATENDIMENTO, PRIORIDADE_AVISO, PRIORIDADE_MODO,
                        intervalos_perfil, ler_modulos, ler_perfis, perfil_em_horario)
from painel_local import PainelLocal
from porteiro import (ATIVACAO_PADRAO_ENTRADA, LIMIAR_RECONHECIMENTO, QUADROS_PARA_CUMPRIMENTAR,
                     SEGUNDOS_PARA_NOVA_VISITA, carregar_amostras, desenhar_nomes,
                     falar, preparar_rosto, recortar_rosto, registrar_encontro)
from sensores import SensoresPresenca


def fonte_camera(fonte):
    return int(fonte) if fonte.isdecimal() else fonte


FONTE_WINDOWS = "dshow:"


def cameras_windows():
    try:
        from cv2_enumerate_cameras import enumerate_cameras
    except ImportError as erro:
        raise ValueError("Instale as dependências do requirements.txt para listar as câmeras do Windows.") from erro
    dispositivos = {}
    for camera in enumerate_cameras(cv2.CAP_DSHOW):
        if camera.path:
            dispositivos[f"{camera.name} · {camera.index}"] = (FONTE_WINDOWS + camera.path, camera.index)
    return dispositivos


def diagnosticar_video(fonte, abriu):
    if not isinstance(fonte, str) or not fonte.lower().startswith("rtsp://"):
        return "Não foi possível ler o vídeo da câmera."
    try:
        url = urlsplit(fonte)
        if not url.hostname:
            raise ValueError
        porta = url.port or 554
    except ValueError:
        return "Endereço RTSP inválido."
    try:
        with socket.create_connection((url.hostname, porta), timeout=2):
            pass
    except PermissionError:
        return "O Windows negou a conexão à porta RTSP da câmera."
    except ConnectionRefusedError:
        return "A câmera recusou a conexão à porta RTSP."
    except OSError:
        return "O PC não conseguiu alcançar a porta RTSP da câmera."
    if abriu:
        return "A conexão RTSP abriu, mas a câmera não enviou vídeo."
    return "A porta RTSP respondeu. Confira o endereço do stream e as credenciais."


PRESENCA_AMBIENTE_SEGUNDOS = 60 * 60
PRESENCA_FALA_SEGUNDOS = 5 * 60
SENSIBILIDADES = {
    "Conservadora": (8, .10, 2, 1.0, 1.15),
    "Equilibrada": (6, .075, 1, .65, .85),
    "Alta": (5, .05, 0, .4, .65),
}


class EvidenciaVisual:
    def __init__(self, segundos):
        self.segundos = segundos
        self.desde = None

    def confirmar(self, detectada, agora):
        if not detectada:
            self.desde = None
            return False
        if self.desde is None:
            self.desde = agora
        return agora - self.desde >= self.segundos


def olhos_no_rosto(detector, rosto, exigidos):
    if not exigidos:
        return True
    altura, largura = rosto.shape[:2]
    olhos = detector.detectMultiScale(
        rosto[round(.12 * altura):round(.60 * altura), :], scaleFactor=1.1,
        minNeighbors=5, minSize=(max(8, round(.12 * largura)),) * 2,
    )
    centros = [(x + w / 2, y + h / 2) for x, y, w, h in olhos]
    if exigidos == 1:
        return any(.15 * largura < x < .85 * largura for x, _ in centros)
    return any(
        .12 * largura < x < .48 * largura and .52 * largura < outro_x < .88 * largura
        and abs(y - outro_y) < .18 * altura
        for x, y in centros for outro_x, outro_y in centros
    )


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
            if nome in saidas or agora - instante >= PRESENCA_FALA_SEGUNDOS:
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

    def recente(self, pessoa, ambiente, agora):
        visto = self.vistas.get(pessoa)
        return (visto is not None and self.cameras[visto[0]].get("ambiente_id") == ambiente
                and agora - visto[1] < PRESENCA_FALA_SEGUNDOS)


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
            abriu = False
            erro_local = ""
            try:
                if isinstance(fonte, str) and fonte.startswith(FONTE_WINDOWS):
                    indice = next((indice for caminho, indice in cameras_windows().values() if caminho == fonte), None)
                    if indice is None:
                        erro_local = "A câmera selecionada não está disponível no Windows."
                    else:
                        abriu = camera.open(indice, cv2.CAP_DSHOW)
                        erro_local = "A câmera foi encontrada, mas não enviou vídeo. Confira se ela está em uso."
                elif isinstance(fonte, str):
                    abriu = camera.open(fonte, cv2.CAP_FFMPEG, [
                        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000,
                        cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000,
                    ])
                else:
                    abriu = camera.open(fonte)
                while abriu and not self.parar.is_set():
                    sucesso, quadro = camera.read()
                    if not sucesso:
                        break
                    self.erro = False
                    self.quadro = quadro
                    self.parar.wait(0.03)
            except cv2.error:
                pass
            except (ValueError, OSError) as erro:
                erro_local = str(erro)
            finally:
                camera.release()
            self.quadro = None
            if self.parar.is_set():
                break
            self.erro = erro_local or diagnosticar_video(fonte, abriu)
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
                if self.atender is not None:
                    if self.atender(entrada, nome):
                        self.avisos_entrada.add(nome)
                else:
                    self.avisos_entrada.add(nome)
                    self.emitir(entrada, f"Olá, {nome}! Vou avisar que você está na porta.")
            self.ativas[nome] = (agora, destino)


class FalhaAudio(RuntimeError):
    pass


def falar_na_entrada(camera, frase, cancelar):
    if cancelar.is_set():
        return False
    if camera["alto_falante_interno"]:
        raise FalhaAudio("selecione uma saída do Windows para o alto-falante da entrada")
    reproduzir = camera.get("audio_atendimento")
    sucesso = reproduzir(frase, cancelar) if reproduzir else falar(frase, camera["alto_falante"], cancelar)
    if sucesso:
        return True
    if cancelar.is_set():
        return False
    raise FalhaAudio("o alto-falante vinculado à entrada não reproduziu a fala")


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

    def mostrar(self, camera_id, quadro, mensagem="Sem vídeo"):
        tela = self.paineis[camera_id]
        if quadro is None:
            tela.configure(image="", text=mensagem)
            tela.foto = None
            return
        largura, altura = tela.winfo_width(), tela.winfo_height()
        if min(largura, altura) > 2:
            tela.foto = ImageTk.PhotoImage(miniatura(quadro, largura - 2, altura - 2), master=self.raiz)
            tela.configure(image=tela.foto, text="")


def detectar_pessoa(detector, quadro, limiar):
    h, w = quadro.shape[:2]
    escala = min(1, 384 / max(h, w))
    largura, altura = round(w * escala), round(h * escala)
    if largura < 64 or altura < 128:
        return False
    mini = cv2.resize(quadro, (largura, altura), interpolation=cv2.INTER_AREA)
    corpos, pesos = detector.detectMultiScale(mini, winStride=(8, 8), padding=(8, 8), scale=1.08)
    return any(peso >= limiar for _, peso in zip(corpos, pesos))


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


def publicar_fala(saida, ambiente, camera, modo, fala, publicar, cancelar, permitido, reproduzir=falar,
                  presenca_recente=lambda: True):
    momento = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    evento = {"momento_utc": momento, "ambiente": ambiente, "camera": camera,
              "modo": modo, "pessoa": fala.pessoa, "frase": fala.frase}
    try:
        if cancelar.is_set() or not permitido():
            estado = "cancelada" if presenca_recente() else "cancelada_sem_presenca"
            terminar_interacao(fala.registro, estado)
            return
        if not iniciar_interacao(fala.registro, momento, camera, fala.frase, fala.pessoa):
            return
    except sqlite3.Error as erro:
        publicar("ATIVIDADE", {**evento, "estado": f"Falha ao iniciar registro: {erro}"})
        return
    publicar("ATIVIDADE", {**evento, "estado": "Falando"})
    reproduzida = False
    try:
        reproduzida = reproduzir(fala.frase, saida, cancelar)
    finally:
        fim = monotonic()
        estado = "falada" if reproduzida else "interrompida" if cancelar.is_set() else "falhou"
        try:
            terminar_interacao(fala.registro, estado)
        except sqlite3.Error as erro:
            publicar("ATIVIDADE", {**evento, "estado": f"Falha ao salvar o resultado: {erro}"})
        else:
            texto = {"falada": "Frase reproduzida", "interrompida": "Fala interrompida",
                     "falhou": "Falha ao reproduzir"}
            publicar("ATIVIDADE", {**evento, "estado": texto[estado]})
    return fim


def modos_dos_perfis(perfis, horario):
    audivel = False
    intervalos = {}
    for perfil in perfis:
        if not perfil["audivel"] or not perfil_em_horario(perfil, horario):
            continue
        audivel = True
        for modo, intervalo in perfil["intervalos"].items():
            intervalos[modo] = min(intervalos.get(modo, intervalo), intervalo)
    return audivel, intervalos


def operar(parar, painel_config=None):
    sessao = uuid4().hex
    intervalo, modulos = ler_modulos()
    with banco_desktop() as db:
        perfis_horario = {
            r["nome"]: {"inicio": r["hora_inicio"], "fim": r["hora_fim"], "dias": set(json.loads(r["dias_json"])),
                        "audivel": bool(r["audivel"]), "intervalos": intervalos_perfil(db, r["nome"], intervalo, ())}
            for r in db.execute("SELECT nome, hora_inicio, hora_fim, dias_json, audivel FROM momentos").fetchall()
        }
        cameras = {r["id"]: dict(r) for r in db.execute("SELECT * FROM cameras ORDER BY id")}
        ambientes = listar_ambientes(db)
        ativacao_audio = dict(db.execute("SELECT dispositivo, ativacao_segundos FROM dispositivos_audio "
                                        "WHERE tipo='alto_falante' AND ativacao_segundos IS NOT NULL"))
        perfis = ler_perfis(db)
        observacoes = {r["nome"]: r["observacoes"] for r in db.execute("SELECT nome, observacoes FROM detalhes_pessoa")}
        tem_amostras = existe_tabela(db, "amostras")
    if not cameras:
        cameras = {0: {"nome": "Webcam local", "fonte": "0", "funcao": "Entrada",
                       "alto_falante": "", "alto_falante_interno": False}}
    interacoes = Interacoes({}, modulos, perfis, observacoes=observacoes, consultar_historico=ultima_interacao,
                           cancelar_fala=terminar_interacao)
    presencas = Presencas(cameras)
    detector = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"))
    detector_olhos = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_eye_tree_eyeglasses.xml"))
    imagens, rotulos, nomes = carregar_amostras(detector) if tem_amostras else ([], [], [])
    reconhecedor = None
    if imagens:
        reconhecedor = cv2.face.LBPHFaceRecognizer_create(threshold=LIMIAR_RECONHECIMENTO)
        reconhecedor.train(imagens, rotulos)
    try:
        fonte = ImageFont.truetype("arial.ttf", 18)
    except OSError:
        fonte = ImageFont.load_default(size=18)

    mosaico = Mosaico(cameras, "Câmeras do Porteiro Inteligente", parar)
    capturas = {i: Captura(fonte_camera(c["fonte"]), reconectar=True) for i, c in cameras.items()}
    audio = AudioPrioritario()
    entradas = {i: c for i, c in cameras.items() if c["funcao"] == "Entrada"}
    conversas = ThreadPoolExecutor(max_workers=max(2, 2 * len(entradas)))
    configurar_ambientes(cameras, ambientes)
    for camera in entradas.values():
        if not camera["alto_falante_interno"]:
            ativacao_audio.setdefault(camera["alto_falante"], ATIVACAO_PADRAO_ENTRADA)
    ultimo_audio = {}

    def reproduzir(frase, saida, cancelar):
        if cancelar.is_set():
            return False
        espera = ativacao_audio.get(saida, 0) if frase and monotonic() - ultimo_audio.get(saida, -float("inf")) >= 5 else 0
        sucesso = falar(frase, saida, cancelar, ativacao_segundos=espera)
        if sucesso:
            ultimo_audio[saida] = monotonic()
        return sucesso
    agendamentos = []
    nomes_ambientes = {a["id"]: a["nome"] for a in ambientes}
    configuracoes = {a["id"]: [perfis_horario[nome] for nome in json.loads(a["perfis_json"])
                               if nome in perfis_horario] for a in ambientes}
    prioridades = {a["id"]: json.loads(a["prioridades_json"]) for a in ambientes}
    audio_habilitado = {}
    modos_habilitados = {}
    sensores_ativos = {}
    for ambiente in ambientes:
        vinculadas = [i for i, camera in cameras.items() if camera.get("ambiente_id") == ambiente["id"]]
        modos = set(json.loads(ambiente["modulos_json"]))
        if vinculadas and modos:
            agendamentos.append((ambiente["id"], ambiente["alto_falante"], modos))
    detector_corpo = cv2.HOGDescriptor()
    detector_corpo.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
    verificacoes_corpo = {}
    sensibilidade = {i: SENSIBILIDADES.get(c.get("sensibilidade"), SENSIBILIDADES["Conservadora"])
                     for i, c in cameras.items()}
    sinais_visuais = {i: EvidenciaVisual(sensibilidade[i][3]) for i in entradas}
    entradas_confirmadas = set()
    entidades = {a["id"]: a["sensor_entidade"] for a in ambientes if a["sensor_entidade"]}
    sensores = SensoresPresenca(entidades.values())

    trava_eventos = threading.Lock()

    def publicar(tipo, valores):
        with trava_eventos:
            print(f"{tipo} {json.dumps(valores)}", flush=True)

    def emitir(i, frase):
        camera = cameras[i]
        if not camera["alto_falante_interno"]:
            return reproduzir_atendimento(i, frase, parar)
        return False

    def reproduzir_atendimento(i, frase, cancelar):
        camera = cameras[i]
        ambiente = camera.get("ambiente_id")
        def permitido():
            return (audio_habilitado.get(ambiente, False) or (i in cadastros and cadastros[i].ativo()))

        if not permitido() or cancelar.is_set():
            return False
        saida = camera["alto_falante"]
        prioridade = PRIORIDADE_ATENDIMENTO + 1 if i in entradas else PRIORIDADE_ATENDIMENTO
        futuro = audio.enviar(saida, prioridade, lambda sinal: reproduzir(
            frase, saida, Cancelamento(sinal, cancelar, parar, permitido=permitido)
        ))
        try:
            return futuro.result()
        except CancelledError:
            return False

    for i in entradas:
        cameras[i]["audio_atendimento"] = lambda frase, cancelar, i=i: reproduzir_atendimento(i, frase, cancelar)

    def informar(i, mensagem):
        camera = cameras[i]
        publicar("ATIVIDADE", {
            "momento_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "ambiente": nomes_ambientes.get(camera.get("ambiente_id"), camera["nome"]),
            "camera": camera["nome"],
            "estado": mensagem,
        })

    def distribuir_aviso(frase, camera_id):
        destinos = {}
        for ambiente in ambientes:
            a = ambiente["id"]
            saida = ambiente["alto_falante"]
            if not (ambiente["recebe_avisos"] and saida and audio_habilitado.get(a)):
                continue
            prioridade = prioridades[a].get("aviso", PRIORIDADE_AVISO)
            if saida not in destinos or prioridade > destinos[saida][0]:
                destinos[saida] = (prioridade, a, ambiente["nome"])

        if not destinos:
            informar(camera_id, "Nenhum ambiente está habilitado para receber o aviso da entrada.")
        avisos = []
        for saida, (prioridade, a, nome) in destinos.items():
            def repetir(sinal, a=a, saida=saida, nome=nome):
                cancelar = Cancelamento(sinal, parar, permitido=lambda: audio_habilitado.get(a, False))
                if cancelar.is_set():
                    return
                publicar("ATIVIDADE", {"momento_utc": datetime.now(timezone.utc).isoformat(),
                                        "ambiente": nome, "estado": "Aviso da entrada", "frase": frase})
                for _ in range(3):
                    if cancelar.is_set():
                        break
                    reproduzir(frase, saida, cancelar)

            avisos.append(audio.enviar(saida, prioridade, repetir))
        while avisos and not parar.is_set():
            _, avisos = wait(avisos, timeout=.2)

    def ouvir(camera, fase, espera, cancelar):
        fonte = camera["fonte"] if camera["microfone_interno"] else None
        dados = gravar_voz(camera["microfone"], fonte, segundos=espera, cancelar=cancelar)
        if not dados or cancelar.is_set():
            return ""
        return (transcrever_nome if fase == "nome" else transcrever_confirmacao)(dados)

    def salvar(i, fotos, nome):
        if cameras[i].get("cadastro_automatico"):
            registrar_pendente(fotos, nome)
            informar(i, "Cadastro pendente para revisão.")

    def avisar(i, nome):
        frases = cadastros[i].frases
        frase = frases["aviso_nome"].format(nome=nome) if nome else frases["aviso_sem_nome"]
        distribuir_aviso(frase, i)

    camera_painel = int(painel_config["camera"]) if painel_config else None
    with banco_desktop() as db:
        registro = db.execute("SELECT valor FROM preferencias_desktop WHERE chave='atendimento_entrada'").fetchone()
    config_atendimento = json.loads(registro["valor"]) if registro else None
    cadastros = {
        i: AtendimentoEntrada(conversas, lambda frase, cancelar, c=c: falar_na_entrada(c, frase, cancelar),
                               lambda fase, espera, cancelar, c=c: ouvir(c, fase, espera, cancelar),
                               lambda fotos, nome, i=i: salvar(i, fotos, nome),
                               lambda nome, i=i: avisar(i, nome),
                               lambda mensagem, i=i: informar(i, mensagem), parar, i == camera_painel,
                               config_atendimento, bool(c.get("cadastro_automatico")), procurar_pessoa_cadastrada)
        for i, c in entradas.items()
    }
    painel = None
    if camera_painel in cadastros:
        try:
            painel = PainelLocal(painel_config, cadastros[camera_painel])
        except OSError as erro:
            cadastros[camera_painel].painel = False
            mensagem = ("O IPv4 do painel mudou. Atualize o endereço em Telas Android."
                        if getattr(erro, "winerror", None) == 10049
                        else "Não foi possível abrir o painel Android na porta configurada.")
            informar(camera_painel, mensagem)

    def atendimento_ocupa(ambiente):
        return any((cadastro.ativo() or (monotonic() >= cadastro.proximo
                    and sinais_visuais[i].desde is not None and sensores_ativos.get(ambiente) is True))
                   for i, cadastro in cadastros.items()
                   if cameras[i].get("ambiente_id") == ambiente)

    visitas = Visitas(interacoes, cameras, emitir, atender=lambda i, nome: True)
    ultimos, contagens, deteccoes, com_video = {}, {}, {}, set()
    mensagens_video = {}
    estado_anterior = None
    proximo_jpeg = 0
    video_ate = 0

    def atualizar_previa(i, imagem, agora):
        nonlocal proximo_jpeg
        if not painel or i != camera_painel or agora >= video_ate or agora < proximo_jpeg:
            return
        altura, largura = imagem.shape[:2]
        escala = min(1, 960 / max(altura, largura))
        tamanho = (max(1, round(largura * escala)), max(1, round(altura * escala)))
        mini = cv2.resize(imagem, tamanho, interpolation=cv2.INTER_AREA)
        ok, jpeg = cv2.imencode(".jpg", mini)
        cadastros[i].jpeg = jpeg.tobytes() if ok else b""
        proximo_jpeg = agora + .2
    try:
        while not parar.is_set():
            mosaico.raiz.update()
            agora = monotonic()
            horario_local = datetime.now().astimezone()
            ocupacao = {a: sensores.estado(entidade) for a, entidade in entidades.items()}
            sensores_ativos.update(ocupacao)
            if painel:
                if ocupacao.get(cameras[camera_painel].get("ambiente_id")) is True:
                    video_ate = agora + 10
                elif agora >= video_ate:
                    cadastros[camera_painel].jpeg = b""
            for a, perfis in configuracoes.items():
                audio_habilitado[a], modos_habilitados[a] = modos_dos_perfis(perfis, horario_local)
            novos_quadros = set()
            for i, captura in capturas.items():
                quadro = captura.quadro
                if quadro is None:
                    deteccoes.pop(i, None)
                    contagens.pop(i, None)
                    ultimos.pop(i, None)
                    verificacoes_corpo.pop(i, None)
                    com_video.discard(i)
                    mensagem = captura.erro or "Conectando à câmera…"
                    if mensagens_video.get(i) != mensagem:
                        mensagens_video[i] = mensagem
                        mosaico.mostrar(i, None, mensagem)
                        if captura.erro:
                            informar(i, mensagem)
                    if i in cadastros:
                        sinais_visuais[i].confirmar(False, agora)
                        entradas_confirmadas.discard(i)
                        cadastros[i].acompanhar(agora, False, False, "")
                        if i == camera_painel:
                            cadastros[i].jpeg = b""
                    continue
                if ultimos.get(i) is quadro:
                    continue
                ultimos[i] = quadro
                ambiente = cameras[i].get("ambiente_id")
                precisa_sensor = cameras[i]["funcao"] != "Saída" or ambiente in entidades
                if precisa_sensor and ocupacao.get(ambiente) is not True:
                    deteccoes.pop(i, None)
                    contagens.pop(i, None)
                    verificacoes_corpo.pop(i, None)
                    if i in cadastros:
                        sinais_visuais[i].confirmar(False, agora)
                        entradas_confirmadas.discard(i)
                        cadastros[i].acompanhar(agora, False, False, "")
                    com_video.add(i)
                    mensagens_video.pop(i, None)
                    atualizar_previa(i, quadro, agora)
                    mosaico.mostrar(i, quadro)
                    continue
                cinza = cv2.cvtColor(quadro, cv2.COLOR_BGR2GRAY)
                vizinhos, proporcao, olhos, _, limiar_corpo = sensibilidade[i]
                minimo = max(30, round(min(cinza.shape) * proporcao))
                rostos = detector.detectMultiScale(cinza, scaleFactor=1.1, minNeighbors=vizinhos,
                                                   minSize=(minimo, minimo))
                labels = []
                imagem = quadro.copy()
                conhecidos = set()
                rostos_validos = []
                for x, y, w, h in rostos:
                    caixa = (x, y, w, h)
                    recorte = recortar_rosto(cinza, caixa)
                    rotulo = -1
                    if reconhecedor is not None:
                        rotulo, _ = reconhecedor.predict(preparar_rosto(recorte))
                    if rotulo < 0 and not olhos_no_rosto(detector_olhos, recorte, olhos):
                        continue
                    rostos_validos.append(caixa)
                    cv2.rectangle(imagem, (x, y), (x + w, y + h), (0, 255, 0), 2)
                    nome = nomes[rotulo] if rotulo >= 0 else "Desconhecido"
                    labels.append((x, y, nome))
                    if rotulo >= 0:
                        conhecidos.add(nome)
                anterior = contagens.get(i, {})
                contagens[i] = {nome: anterior.get(nome, 0) + 1 for nome in conhecidos}
                deteccoes[i] = {n for n in conhecidos if contagens[i][n] >= QUADROS_PARA_CUMPRIMENTAR}
                novos_quadros.add(i)
                if i in cadastros:
                    ambiente = cameras[i].get("ambiente_id")
                    liberada = ocupacao.get(ambiente) is True
                    prazo, repeticoes = verificacoes_corpo.get(i, (0, 0))
                    if not liberada or rostos_validos:
                        verificacoes_corpo.pop(i, None)
                        repeticoes = 0
                    elif (ambiente in entidades or olhos < 2) and agora >= prazo:
                        repeticoes = repeticoes + 1 if detectar_pessoa(detector_corpo, quadro, limiar_corpo) else 0
                        verificacoes_corpo[i] = agora + .5, repeticoes
                    confirmada = sinais_visuais[i].confirmar(liberada and (bool(rostos_validos) or repeticoes >= 2), agora)
                    if confirmada:
                        if i not in entradas_confirmadas and not audio_habilitado.get(ambiente):
                            informar(i, "Presença visual confirmada · áudio pausado pelo perfil")
                        entradas_confirmadas.add(i)
                    else:
                        entradas_confirmadas.discard(i)
                    rosto = (recortar_rosto(quadro, rostos_validos[0])
                             if confirmada and len(rostos_validos) == 1 and not conhecidos else None)
                    cadastro = cadastros[i]
                    if audio_habilitado.get(ambiente) or cadastro.ativo():
                        foto = None
                        captura_inicial = not cadastro.ativo() and agora >= cadastro.proximo and cadastro.capturar
                        if rosto is not None and (captura_inicial or (cadastro.ativo() and cadastro.precisa_foto(agora))):
                            ok, png = cv2.imencode(".png", rosto)
                            if ok:
                                foto = png.tobytes()
                        cadastro.acompanhar(agora, confirmada, bool(rostos_validos),
                                            next(iter(sorted(deteccoes[i])), ""), foto)
                atualizar_previa(i, imagem, agora)
                if labels:
                    imagem = desenhar_nomes(imagem, labels, fonte)
                com_video.add(i)
                mensagens_video.pop(i, None)
                mosaico.mostrar(i, imagem)
            deteccoes_liberadas = {
                i: nomes for i, nomes in deteccoes.items()
                if cameras[i]["funcao"] == "Saída"
                or (ocupacao.get(cameras[i].get("ambiente_id")) is True
                    and (i not in entradas or i in entradas_confirmadas))
            }
            visitas.atualizar(deteccoes_liberadas, agora)
            presencas.atualizar({i: deteccoes_liberadas[i] for i in novos_quadros
                                 if i in deteccoes_liberadas}, agora)
            presentes_por_ambiente = presencas.por_ambiente()
            for ambiente_id, saida, modos in agendamentos:
                presentes = {nome: i for nome, i in presentes_por_ambiente.get(ambiente_id, {}).items()
                             if nome in visitas.ativas and ocupacao.get(ambiente_id) is True}
                intervalos = modos_habilitados[ambiente_id]
                ordem_modos = prioridades[ambiente_id].get("modos", {})

                def saida_da_pessoa(pessoa):
                    i = presentes[pessoa]
                    if saida is not None:
                        return saida
                    return None if cameras[i]["alto_falante_interno"] else cameras[i]["alto_falante"]

                def audio_disponivel(pessoa):
                    return saida_da_pessoa(pessoa) is not None

                def agendar(modo, fala):
                    previsto = datetime.now(timezone.utc) + timedelta(seconds=max(0, fala.quando - agora))
                    return agendar_interacao(
                        previsto.isoformat(timespec="milliseconds"), nomes_ambientes[ambiente_id],
                        cameras[presentes[fala.pessoa]]["nome"], modo, fala.pessoa, fala.frase, sessao,
                    )

                def reagendar(fala):
                    previsto = datetime.now(timezone.utc) + timedelta(seconds=max(0, fala.quando - agora))
                    reagendar_interacao(fala.registro, previsto.isoformat(timespec="milliseconds"))

                def emitir_agendada(modo, fala):
                    destino = saida_da_pessoa(fala.pessoa)
                    if destino is None:
                        return False
                    prioridade = ordem_modos.get(modo, PRIORIDADE_MODO)
                    if atendimento_ocupa(ambiente_id):
                        return False
                    camera = cameras[presentes[fala.pessoa]]["nome"]

                    def presenca_recente(a=ambiente_id, pessoa=fala.pessoa):
                        return presencas.recente(pessoa, a, monotonic())

                    def permitido(a=ambiente_id, pessoa=fala.pessoa):
                        return (audio_habilitado.get(a, False) and sensores_ativos.get(a) is True
                                and pessoa in visitas.ativas and presencas.recente(pessoa, a, monotonic())
                                and modo in modos_habilitados.get(a, {})
                                and not atendimento_ocupa(a))

                    return audio.enviar(
                        destino, prioridade,
                        lambda sinal, a=ambiente_id: publicar_fala(
                            destino, nomes_ambientes[a], camera, modo, fala, publicar,
                            Cancelamento(sinal, parar, permitido=permitido), permitido, reproduzir, presenca_recente
                        ),
                    )

                interacoes.emitir_se_previsto(ambiente_id, modos, presentes, agora,
                                              emitir_agendada, audio_disponivel, agendar,
                                              intervalos=intervalos, prioridades=ordem_modos, reagendar=reagendar,
                                              presenca_recente=lambda pessoa: presencas.recente(pessoa, ambiente_id, agora))
            estado = {i: [i in com_video, sorted(deteccoes.get(i, ()), key=str.casefold),
                          ocupacao.get(c["ambiente_id"] if "ambiente_id" in c else None)]
                      for i, c in cameras.items()}
            if estado != estado_anterior:
                publicar("ESTADO", estado)
                estado_anterior = estado
            parar.wait(0.02)
    finally:
        parar.set()
        sensores.fechar()
        if painel:
            painel.fechar()
        for captura in capturas.values():
            captura.parar.set()
        for captura in capturas.values():
            captura.thread.join(timeout=4.5)
        mosaico.raiz.destroy()
        audio.fechar()
        conversas.shutdown(wait=False, cancel_futures=True)
        encerrar_fila(sessao)
