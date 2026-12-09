import io
import json
import subprocess
import wave
from functools import lru_cache
from pathlib import Path


def saidas_windows():
    script = """
    $ErrorActionPreference = 'Stop'
    [Console]::OutputEncoding = [Text.Encoding]::UTF8
    $voz = New-Object -ComObject SAPI.SpVoice
    $nomes = @($voz.GetAudioOutputs() | ForEach-Object { $_.GetDescription() })
    ConvertTo-Json -InputObject $nomes -Compress
    """
    resultado = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, check=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return json.loads(resultado.stdout.decode("utf-8-sig"))


def microfones_windows():
    import sounddevice as sd

    return {
        f'{dispositivo["name"]} · {apis[dispositivo["hostapi"]]["name"]} · {i}': i
        for apis in [sd.query_hostapis()]
        for i, dispositivo in enumerate(sd.query_devices())
        if dispositivo["max_input_channels"] > 0
    }


@lru_cache(maxsize=1)
def modelo_fala():
    from vosk import Model

    caminho = Path(__file__).parent / ".modelos" / "vosk-model-small-pt-0.3"
    if not caminho.is_dir():
        raise ValueError("Instale o modelo local de fala em português. Consulte o README.")
    return Model(str(caminho))


def transcrever(voz, alternativas=None, fala_curta=False):
    import numpy as np
    from vosk import KaldiRecognizer

    with wave.open(io.BytesIO(voz), "rb") as arquivo:
        taxa = arquivo.getframerate()
        dados = arquivo.readframes(arquivo.getnframes())
    if taxa != 16000 and dados:
        amostras = np.frombuffer(dados, dtype="<i2")
        indices = np.arange(round(amostras.size * 16000 / taxa)) * taxa / 16000
        dados = np.interp(indices, np.arange(amostras.size), amostras).astype("<i2").tobytes()
    if fala_curta and dados:
        amostras = np.frombuffer(dados, dtype="<i2").astype(np.float32)
        pico = float(np.max(np.abs(amostras)))
        if 80 < pico < 10000:
            amostras *= min(4.0, 10000 / pico)
        dados = b"\0" * 3840 + amostras.astype("<i2").tobytes() + b"\0" * 5760
    argumentos = (modelo_fala(), 16000)
    if alternativas:
        reconhecedor = KaldiRecognizer(*argumentos, json.dumps(alternativas, ensure_ascii=False))
    else:
        reconhecedor = KaldiRecognizer(*argumentos)
    partes = []
    for inicio in range(0, len(dados), 8000):
        if reconhecedor.AcceptWaveform(dados[inicio:inicio + 8000]):
            partes.append(json.loads(reconhecedor.Result()))
    partes.append(json.loads(reconhecedor.FinalResult()))
    return " ".join(parte.get("text", "") for parte in partes).strip()


def transcrever_nome(voz):
    texto = transcrever(voz)
    for prefixo in ("o meu nome é ", "meu nome é ", "eu me chamo ", "eu sou "):
        if texto.startswith(prefixo):
            texto = texto[len(prefixo):]
            break
    return texto[:100].strip().title()


def transcrever_confirmacao(voz):
    afirmativas = ("sim", "sim está certo", "sim está correto", "sim é isso", "sim é esse", "isso mesmo")
    negativas = ("não", "não está certo", "não está correto", "não é esse", "não é isso")
    texto = transcrever(voz, [*afirmativas, *negativas, "[unk]"], fala_curta=True)
    if "não" in texto.split():
        return "não"
    if texto in afirmativas:
        return "sim"
    if texto:
        # A transcrição livre ajuda quando a gramática curta marcou parte da fala como desconhecida.
        texto = transcrever(voz, fala_curta=True)
        if "não" in texto.split():
            return "não"
        if texto in afirmativas:
            return "sim"
    return ""


def gravar_voz(microfone="", fonte_rtsp=None, segundos=4, cancelar=None):
    if fonte_rtsp:
        from imageio_ffmpeg import get_ffmpeg_exe

        from time import monotonic

        comando = [get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp",
                   "-i", fonte_rtsp, "-t", str(segundos), "-map", "0:a:0",
                   "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
        with subprocess.Popen(comando, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as processo:
            prazo = monotonic() + segundos + (2 if cancelar is not None else 8)
            while True:
                if cancelar is not None and cancelar.is_set():
                    processo.kill()
                    return b""
                if monotonic() >= prazo:
                    processo.kill()
                    raise TimeoutError("A câmera não retornou áudio a tempo.")
                try:
                    dados, _ = processo.communicate(timeout=.1)
                    break
                except subprocess.TimeoutExpired:
                    continue
        taxa = 16000
    else:
        import sounddevice as sd

        disponiveis = microfones_windows()
        dispositivo = disponiveis.get(microfone)
        if microfone and dispositivo is None:
            identificador = microfone.rsplit(" · ", 1)[0]
            correspondencias = [i for nome, i in disponiveis.items()
                                 if nome.rsplit(" · ", 1)[0] == identificador]
            if len(correspondencias) == 1:
                dispositivo = correspondencias[0]
        if microfone and dispositivo is None:
            raise ValueError("O microfone selecionado não está disponível.")
        taxa = int(sd.query_devices(dispositivo, "input")["default_samplerate"])
        with sd.RawInputStream(device=dispositivo, samplerate=taxa, channels=1, dtype="int16") as entrada:
            partes = []
            restantes = taxa * segundos
            while restantes:
                if cancelar is not None and cancelar.is_set():
                    return b""
                tamanho = min(taxa // 10, restantes)
                quadro, _ = entrada.read(tamanho)
                partes.append(bytes(quadro))
                restantes -= tamanho
            dados = b"".join(partes)
    if not dados:
        raise ValueError("O microfone não retornou áudio.")
    destino = io.BytesIO()
    with wave.open(destino, "wb") as arquivo:
        arquivo.setparams((1, 2, taxa, 0, "NONE", "not compressed"))
        arquivo.writeframes(dados)
    return destino.getvalue()


def mover_onvif(host, porta, usuario, senha, x, y):
    from onvif import ONVIFCamera
    from zeep.transports import Transport

    camera = ONVIFCamera(host, porta, usuario, senha,
                         transport=Transport(timeout=4, operation_timeout=4))
    perfis = camera.create_media_service().GetProfiles()
    perfil = next((item for item in perfis if item.PTZConfiguration is not None), None)
    if perfil is None:
        raise ValueError("A câmera não informou um perfil ONVIF com PTZ.")
    ptz = camera.create_ptz_service()
    ptz.ContinuousMove({
        "ProfileToken": perfil.token,
        "Velocity": {"PanTilt": {"x": x, "y": y}},
        "Timeout": "PT1S",
    })
