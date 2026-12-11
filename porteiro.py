import argparse
import base64
import ctypes
import math
import sqlite3
import struct
import subprocess
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from interacoes import (MODOS, Interacoes, atribuir_modulos, editar_perfil, intervalos_perfil,
                       ler_modulos, ler_perfis)


BANCO = Path(__file__).with_name("cadastros.sqlite3")
# Distâncias menores indicam maior semelhança no LBPH.
LIMIAR_RECONHECIMENTO = 74.0
QUADROS_PARA_CUMPRIMENTAR = 5
SEGUNDOS_PARA_NOVA_VISITA = 10
ATIVACAO_PADRAO_ENTRADA = 2.5

SCRIPT_FALA = """
$ErrorActionPreference = 'Stop'
$texto = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
$saida = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
$sinal = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
$voz = New-Object -ComObject SAPI.SpVoice
if ($saida) {
    $dispositivos = $voz.GetAudioOutputs()
    $selecionado = $null
    foreach ($item in $dispositivos) {
        if ($item.Id -eq $saida -or $item.GetDescription() -eq $saida) {
            $selecionado = $item
            break
        }
    }
    if (-not $selecionado) { throw 'Saida de audio nao encontrada' }
    $voz.AudioOutput = $selecionado
}
$portugues = $voz.GetVoices('Language=416')
if ($portugues.Count -gt 0) {
    $voz.Voice = $portugues.Item(0)
}
if ($sinal) {
    $arquivo = New-Object -ComObject SAPI.SpFileStream
    $arquivo.Open($sinal, 0, $false)
    [void]$voz.SpeakStream($arquivo)
    $arquivo.Close()
}
if ($texto) {
    $voz.Rate = 2
    [void]$voz.Speak($texto, 16)
}
"""


def falar(texto, saida="", cancelar=None, ativacao_segundos=0):
    # O WAV abre a mesma saída que a fala. Texto vazio continua sendo o bipe do atendimento.
    if ativacao_segundos or not texto:
        duracao, amplitude, frequencia = (ativacao_segundos, 160, 170) if texto else (.15, 6500, 880)
        total = round(duracao * 16000)
        with tempfile.TemporaryDirectory() as pasta:
            sinal = Path(pasta) / "sinal.wav"
            with wave.open(str(sinal), "wb") as arquivo:
                arquivo.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                arquivo.writeframes(b"".join(struct.pack("<h", round(
                    amplitude * min(1, i / 160, (total - i - 1) / 160) * math.sin(i * math.tau * frequencia / 16000)
                )) for i in range(total)))
            return _reproduzir(texto, saida, cancelar, str(sinal), duracao)
    return _reproduzir(texto, saida, cancelar)


def _reproduzir(texto, saida, cancelar, sinal="", duracao=0):
    # A frase segue pela entrada padrão como dados, preservando acentos e aspas.
    frase = b"\n".join(base64.b64encode(valor.encode("utf-8")) for valor in (texto, saida, sinal)) + b"\n"
    tempo_limite = max(10, len(texto) / 8) + duracao
    try:
        comando = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SCRIPT_FALA]
        if cancelar is None:
            subprocess.run(comando, input=frase, capture_output=True, check=True, timeout=tempo_limite,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            with subprocess.Popen(comando, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as processo:
                limite = monotonic() + tempo_limite
                entrada = frase
                while True:
                    if cancelar.is_set() or monotonic() >= limite:
                        processo.kill()
                        return False
                    try:
                        processo.communicate(input=entrada, timeout=.1)
                        return processo.returncode == 0
                    except subprocess.TimeoutExpired:
                        entrada = None
    except (OSError, subprocess.SubprocessError):
        print("Não foi possível reproduzir a frase pelo áudio do Windows.", flush=True)
        return False
    return True


def registrar_encontro(nome, evento="entrada", camera=""):
    # Grava em UTC para manter a hora inequívoca mesmo se o fuso do PC mudar.
    momento_utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    with closing(sqlite3.connect(BANCO)) as conexao, conexao:
        conexao.execute("BEGIN IMMEDIATE")
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS encontros (
                id INTEGER PRIMARY KEY,
                nome TEXT NOT NULL,
                momento_utc TEXT NOT NULL
            )
        """)
        colunas = {coluna[1] for coluna in conexao.execute("PRAGMA table_info(encontros)")}
        if "evento" not in colunas:
            conexao.execute("ALTER TABLE encontros ADD COLUMN evento TEXT NOT NULL DEFAULT 'entrada'")
        if "camera" not in colunas:
            conexao.execute("ALTER TABLE encontros ADD COLUMN camera TEXT NOT NULL DEFAULT ''")
        # Consulta antes de inserir para que a fala cite uma visita anterior.
        anterior = conexao.execute(
            "SELECT momento_utc FROM encontros WHERE nome = ? AND evento = 'entrada' "
            "ORDER BY momento_utc DESC, id DESC LIMIT 1",
            (nome,),
        ).fetchone()
        conexao.execute(
            "INSERT INTO encontros (nome, momento_utc, evento, camera) VALUES (?, ?, ?, ?)",
            (nome, momento_utc, evento, camera),
        )
    return datetime.fromisoformat(anterior[0]).astimezone() if anterior else None


def mostrar_historico():
    encontros = []
    if BANCO.exists():
        uri = BANCO.resolve().as_uri() + "?mode=ro"
        try:
            with closing(sqlite3.connect(uri, uri=True)) as conexao:
                tabela = conexao.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'encontros'"
                ).fetchone()
                if tabela:
                    encontros = conexao.execute(
                        "SELECT nome, momento_utc FROM encontros ORDER BY momento_utc DESC, id DESC"
                    ).fetchall()
        except sqlite3.Error as erro:
            raise SystemExit(f"Não foi possível consultar os encontros: {erro}") from erro

    if not encontros:
        print("Nenhum encontro registrado.")
        return

    print("Data e hora locais | Pessoa")
    for nome, momento_utc in encontros:
        momento_local = datetime.fromisoformat(momento_utc).astimezone()
        print(f"{momento_local:%d/%m/%Y %H:%M:%S} | {nome}")


class Cumprimentos:
    def __init__(self):
        self.quadros_seguidos = {}
        self.ultimo_quadro_cumprimentado = {}
        self.encerradas = []

    def atualizar(self, presentes, agora):
        # Quem some em um quadro perde a sequência de confirmação.
        self.quadros_seguidos = {
            rotulo: self.quadros_seguidos.get(rotulo, 0) + 1 for rotulo in presentes
        }
        self.encerradas = [
            rotulo
            for rotulo, instante in self.ultimo_quadro_cumprimentado.items()
            if agora - instante >= SEGUNDOS_PARA_NOVA_VISITA
        ]
        for rotulo in self.encerradas:
            del self.ultimo_quadro_cumprimentado[rotulo]
        for rotulo, quadros in self.quadros_seguidos.items():
            if rotulo in self.ultimo_quadro_cumprimentado:
                # Renova a presença para não repetir enquanto a pessoa permanece.
                self.ultimo_quadro_cumprimentado[rotulo] = agora
            elif quadros >= QUADROS_PARA_CUMPRIMENTAR:
                self.ultimo_quadro_cumprimentado[rotulo] = agora
                yield rotulo


def recortar_rosto(quadro, rosto):
    x, y, largura, altura = rosto
    # O fatiamento usa primeiro as linhas (y), depois as colunas (x).
    return quadro[max(0, y):y + altura, max(0, x):x + largura]


def preparar_rosto(cinza):
    return cv2.resize(cinza, (128, 128), interpolation=cv2.INTER_AREA)


def maximizar_janela(titulo):
    if not hasattr(ctypes, "windll"):
        return
    encontrar = ctypes.windll.user32.FindWindowW
    encontrar.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
    encontrar.restype = ctypes.c_void_p
    janela = encontrar(None, titulo)
    if janela:
        ctypes.windll.user32.ShowWindow(ctypes.c_void_p(janela), 3)


def carregar_amostras(detector):
    # O modo somente leitura preserva o cadastro e exige um banco existente.
    uri = BANCO.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conexao:
            registros = conexao.execute(
                "SELECT id, nome, imagem_png FROM amostras ORDER BY id"
            ).fetchall()
    except sqlite3.Error as erro:
        raise SystemExit(f"Não foi possível ler os cadastros: {erro}") from erro

    imagens, rotulos, nomes = [], [], []
    for id_amostra, nome, png in registros:
        cinza = None
        if png:
            cinza = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if cinza is not None:
            # A borda dá contexto ao detector, pois o PNG já é um recorte apertado.
            borda = cv2.copyMakeBorder(cinza, 15, 15, 15, 15, cv2.BORDER_REPLICATE)
            rostos = detector.detectMultiScale(
                borda, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30)
            )
            if len(rostos) == 1:
                if nome not in nomes:
                    nomes.append(nome)
                imagens.append(preparar_rosto(cinza))
                rotulos.append(nomes.index(nome))
                continue
        print(f"Amostra {id_amostra} ignorada: recorte inválido ou sem um único rosto.")
    return imagens, np.array(rotulos, dtype=np.int32), nomes


def desenhar_nomes(quadro, nomes_na_tela, fonte):
    imagem = Image.fromarray(cv2.cvtColor(quadro, cv2.COLOR_BGR2RGB))
    desenho = ImageDraw.Draw(imagem)
    for x, y, nome in nomes_na_tela:
        largura = desenho.textlength(nome, font=fonte)
        x = max(0, min(x, imagem.width - int(largura) - 6))
        topo = y - 28 if y >= 28 else y + 2
        desenho.rectangle((x, topo, x + largura + 6, topo + 25), fill="black")
        desenho.text((x + 3, topo + 2), nome, font=fonte, fill="white")
    return cv2.cvtColor(np.asarray(imagem), cv2.COLOR_RGB2BGR)


def salvar_amostra(nome, quadro, rosto, modulos=None):
    recorte = recortar_rosto(quadro, rosto)
    sucesso, imagem = cv2.imencode(".png", recorte)
    if not sucesso:
        print("Não foi possível preparar a imagem. Tente novamente.")
        return

    # O PNG e o nome são gravados juntos em uma transação.
    with closing(sqlite3.connect(BANCO)) as conexao, conexao:
        conexao.execute("""
            CREATE TABLE IF NOT EXISTS amostras (
                id INTEGER PRIMARY KEY,
                nome TEXT NOT NULL,
                imagem_png BLOB NOT NULL
            )
        """)
        conexao.execute(
            "INSERT INTO amostras (nome, imagem_png) VALUES (?, ?)",
            (nome, imagem.tobytes()),
        )
        if modulos is not None:
            atribuir_modulos(conexao, nome, modulos)
        total, = conexao.execute(
            "SELECT COUNT(*) FROM amostras WHERE nome = ?", (nome,)
        ).fetchone()
    print(f"Amostra salva para {nome}. Total: {total}.", flush=True)
    if modulos is not None:
        print(f"Módulos de {nome}: {', '.join(modulos) or 'nenhum'}", flush=True)
    return True


def executar(indice_camera, nome=None, reconhecer=False, modulos_cadastro=None,
             modo_interacao="normal", modulos_momento=None):
    # O OpenCV já inclui um classificador treinado para rostos de frente.
    caminho_modelo = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    detector = cv2.CascadeClassifier(str(caminho_modelo))
    if detector.empty():
        raise SystemExit("Não foi possível carregar o detector de rostos.")

    if reconhecer:
        imagens, rotulos, nomes = carregar_amostras(detector)
        if not imagens:
            raise SystemExit("Cadastre amostras válidas antes de iniciar o reconhecimento.")
        reconhecedor = cv2.face.LBPHFaceRecognizer_create(threshold=LIMIAR_RECONHECIMENTO)
        reconhecedor.train(imagens, rotulos)
        intervalo, modulos = ler_modulos()
        _, iniciais = ler_modulos(modo_interacao)
        with closing(sqlite3.connect(BANCO.resolve().as_uri() + "?mode=ro", uri=True)) as conexao:
            intervalos = intervalos_perfil(conexao, modo_interacao, intervalo, iniciais)
            if modulos_momento is not None:
                intervalos = {modo: intervalos.get(modo, intervalo) for modo in modulos_momento}
            interacoes = Interacoes(intervalos, modulos, ler_perfis(conexao))
        try:
            fonte = ImageFont.truetype("arial.ttf", 18)
        except OSError:
            fonte = ImageFont.load_default(size=18)
        print(f"Reconhecimento pronto com {len(imagens)} amostras de {len(nomes)} cadastro(s).")
        print(f"Modo de interação: {modo_interacao}.")

    if isinstance(indice_camera, str):
        camera = cv2.VideoCapture(indice_camera, cv2.CAP_FFMPEG, [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 4000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 4000,
        ])
    else:
        camera = cv2.VideoCapture(indice_camera)
    cumprimentos = Cumprimentos() if reconhecer else None
    fila_fala = ThreadPoolExecutor(max_workers=1) if reconhecer else None
    ultima_fala = None
    janela = "Porteiro Inteligente - pressione Q para sair"
    if nome:
        janela = "Porteiro Inteligente - C para capturar, Q para sair"
    elif reconhecer:
        janela = f"Porteiro Inteligente - modo {modo_interacao} - Q para sair"
    try:
        if not camera.isOpened():
            raise SystemExit(
                "Não foi possível abrir a câmera selecionada. "
                "Confira a conexão e as permissões ou tente outro índice com --camera."
            )

        cv2.namedWindow(janela, cv2.WINDOW_NORMAL)
        primeira_imagem = True
        estado_captura = "C: salvar rosto  |  Q: sair"
        amostras_sessao = 0
        while True:
            # read() devolve um indicador de sucesso e a imagem capturada.
            sucesso, quadro = camera.read()
            if not sucesso:
                raise SystemExit("Não foi possível ler um quadro da câmera.")

            # A detecção usa tons de cinza. A janela exibe o quadro colorido.
            cinza = cv2.cvtColor(quadro, cv2.COLOR_BGR2GRAY)
            rostos = detector.detectMultiScale(
                cinza, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30)
            )

            # No cadastro, desenha em uma cópia para salvar o rosto sem a moldura.
            exibicao = quadro.copy() if nome else quadro
            nomes_na_tela = []
            presentes = set()
            # Cada detecção contém o canto superior esquerdo, a largura e a altura.
            for x, y, largura, altura in rostos:
                cv2.rectangle(
                    exibicao, (x, y), (x + largura, y + altura), (0, 255, 0), 2
                )
                if reconhecer:
                    recorte = recortar_rosto(cinza, (x, y, largura, altura))
                    rotulo, _ = reconhecedor.predict(preparar_rosto(recorte))
                    nome_exibido = nomes[rotulo] if rotulo >= 0 else "Desconhecido"
                    nomes_na_tela.append((x, y, nome_exibido))
                    if rotulo >= 0:
                        presentes.add(rotulo)

            if nomes_na_tela:
                exibicao = desenhar_nomes(exibicao, nomes_na_tela, fonte)
            if cumprimentos is not None:
                agora = monotonic()
                chegadas = list(cumprimentos.atualizar(presentes, agora))
                for rotulo in cumprimentos.encerradas:
                    interacoes.registrar_saida(nomes[rotulo])
                for rotulo in chegadas:
                    encontro_anterior = None
                    try:
                        encontro_anterior = registrar_encontro(nomes[rotulo])
                    except sqlite3.Error as erro:
                        print(f"Não foi possível registrar o encontro: {erro}", flush=True)
                    # Uma tarefa por vez mantém o áudio em ordem e o vídeo responsivo.
                    interacoes.registrar_chegada(nomes[rotulo], encontro_anterior)
                    ultima_fala = fila_fala.submit(falar, f"Olá, {nomes[rotulo]}!")

                def emitir(_modo, fala):
                    nonlocal ultima_fala
                    if ultima_fala is not None and not ultima_fala.done():
                        return False
                    ultima_fala = fila_fala.submit(falar, fala.frase)
                    return True

                ativos = {nomes[i] for i in presentes if i in cumprimentos.ultimo_quadro_cumprimentado}
                interacoes.emitir_se_previsto("local", intervalos.keys(), ativos, agora, emitir)
            if nome:
                cv2.putText(exibicao, estado_captura, (10, 25), cv2.FONT_HERSHEY_SIMPLEX,
                            .6, (0, 0, 0), 4, cv2.LINE_AA)
                cv2.putText(exibicao, estado_captura, (10, 25), cv2.FONT_HERSHEY_SIMPLEX,
                            .6, (255, 255, 255), 1, cv2.LINE_AA)
            cv2.imshow(janela, exibicao)
            if primeira_imagem:
                maximizar_janela(janela)
                primeira_imagem = False
            # waitKey também permite que o OpenCV processe os eventos da janela.
            tecla = cv2.waitKey(1)
            if tecla in (ord("q"), ord("Q")):
                break
            if cv2.getWindowProperty(janela, cv2.WND_PROP_VISIBLE) < 1:
                break
            if nome and tecla in (ord("c"), ord("C")):
                if len(rostos) == 1:
                    try:
                        if salvar_amostra(nome, quadro, rostos[0], modulos_cadastro):
                            modulos_cadastro = None
                            amostras_sessao += 1
                            estado_captura = f"Fotos salvas nesta captura: {amostras_sessao}  |  C: salvar  Q: sair"
                    except (sqlite3.Error, cv2.error) as erro:
                        estado_captura = "Falha ao salvar. Pressione C para tentar novamente."
                        print(f"Falha ao salvar a amostra: {erro}", flush=True)
                else:
                    estado_captura = "Deixe um rosto visivel e pressione C."
                    print("Deixe exatamente um rosto visível e pressione C novamente.", flush=True)
    finally:
        # Libera a webcam e fecha a janela mesmo se ocorrer um erro.
        camera.release()
        cv2.destroyAllWindows()
        if fila_fala is not None:
            fila_fala.shutdown(wait=False, cancel_futures=True)


def main():
    argumentos = argparse.ArgumentParser(description="Detecta rostos ao vivo na webcam.")
    argumentos.add_argument(
        "--camera", type=int, default=0, help="índice da webcam (padrão: 0)"
    )
    modo = argumentos.add_mutually_exclusive_group()
    modo.add_argument("--cadastrar", metavar="NOME", help="ativa a captura de amostras com C")
    modo.add_argument("--reconhecer", action="store_true", help="exibe os nomes dos rostos reconhecidos")
    modo.add_argument("--historico", action="store_true", help="lista os encontros registrados no SQLite")
    modo.add_argument("--editar-perfil", metavar="NOME", help="atualiza os módulos de um cadastro existente")
    argumentos.add_argument("--modulos", nargs="*", metavar="MÓDULO", help="módulos a atribuir ao cadastro")
    argumentos.add_argument("--modo", choices=MODOS, help="modo de interação do reconhecimento (padrão: normal)")
    opcoes = argumentos.parse_args()
    if opcoes.modo is not None and not opcoes.reconhecer:
        argumentos.error("--modo exige --reconhecer")
    nome = opcoes.cadastrar if opcoes.editar_perfil is None else opcoes.editar_perfil
    if nome is not None:
        nome = nome.strip()
        if not nome:
            argumentos.error("informe um nome para o cadastro")
    if opcoes.modulos is not None:
        if nome is None:
            argumentos.error("--modulos exige --cadastrar ou --editar-perfil")
        _, modulos = ler_modulos()
        desconhecidos = set(opcoes.modulos) - modulos.keys()
        if desconhecidos:
            argumentos.error(f"módulos desconhecidos: {', '.join(sorted(desconhecidos))}")

    if opcoes.editar_perfil is not None:
        if opcoes.modulos is None:
            argumentos.error("informe --modulos seguido dos módulos desejados ou vazio para removê-los")
        if not BANCO.is_file():
            raise SystemExit("Nenhum cadastro encontrado.")
        try:
            with closing(sqlite3.connect(BANCO)) as conexao, conexao:
                editar_perfil(conexao, nome, opcoes.modulos)
        except sqlite3.Error as erro:
            raise SystemExit(f"Não foi possível atualizar o perfil: {erro}") from erro
        print(f"Módulos de {nome}: {', '.join(opcoes.modulos) or 'nenhum'}")
        return
    if opcoes.historico:
        mostrar_historico()
        return

    executar(opcoes.camera, nome, opcoes.reconhecer, opcoes.modulos, opcoes.modo or "normal")


if __name__ == "__main__":
    main()
