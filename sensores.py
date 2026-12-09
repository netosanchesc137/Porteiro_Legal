import json
import re
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from tuya_presenca import GatewayTuya, testar_tuya


ARQUIVO_HA = Path(__file__).with_name(".home-assistant.json")


def entidade_valida(entidade):
    return re.fullmatch(r"(?:binary_sensor\.[a-z0-9_]+|tuya\.[a-zA-Z0-9_-]+)", entidade) is not None


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def consultar_sensor(entidade):
    if not entidade_valida(entidade):
        raise ValueError("Informe binary_sensor.nome ou tuya.DEVICE_ID.")
    if entidade.startswith("tuya."):
        return testar_tuya(entidade.removeprefix("tuya."))
    try:
        dados = json.loads(ARQUIVO_HA.read_text(encoding="utf-8-sig"))
        endereco, token = dados["url"].strip().rstrip("/"), dados["token"].strip()
        url = urlsplit(endereco)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or url.query or url.fragment or not token):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as erro:
        raise ValueError("Configure a URL e o token do Home Assistant em .home-assistant.json.") from erro
    requisicao = Request(f"{endereco}/api/states/{entidade}", headers={"Authorization": f"Bearer {token}"})
    try:
        with build_opener(SemRedirecionamento()).open(requisicao, timeout=2) as resposta:
            estado = json.load(resposta).get("state")
    except HTTPError as erro:
        if erro.code in (401, 403):
            raise ValueError("O Home Assistant rejeitou o token.") from erro
        if erro.code == 404:
            raise ValueError("A entidade não foi encontrada no Home Assistant.") from erro
        raise ValueError("O Home Assistant retornou um erro ao consultar o sensor.") from erro
    except (URLError, OSError, ValueError, AttributeError) as erro:
        raise ValueError("Não foi possível obter o estado do sensor no Home Assistant.") from erro
    return {"on": True, "off": False}.get(estado) if isinstance(estado, str) else None


class SensoresPresenca:
    def __init__(self, entidades):
        self.parar = Event()
        self.estados = {}
        self.threads = []
        entidades = sorted(set(entidades) - {""})
        ids_tuya = [entidade.removeprefix("tuya.") for entidade in entidades if entidade.startswith("tuya.")]
        for entidade in entidades:
            if not entidade.startswith("tuya."):
                self.iniciar(self.atualizar, entidade)
        if ids_tuya:
            self.iniciar(self.atualizar_tuya, ids_tuya)

    def iniciar(self, destino, argumento):
        thread = Thread(target=destino, args=(argumento,), daemon=True)
        thread.start()
        self.threads.append(thread)

    def atualizar(self, entidade):
        while not self.parar.is_set():
            try:
                estado = consultar_sensor(entidade)
            except ValueError:
                estado = None
            self.estados[entidade] = (estado, monotonic())
            self.parar.wait(1.0)

    def atualizar_tuya(self, ids):
        while not self.parar.is_set():
            try:
                gateway = GatewayTuya(ids)
            except (ValueError, ImportError, OSError):
                self.parar.wait(5)
                continue
            try:
                if gateway.filhos:
                    self.monitorar_gateway(gateway)
                else:
                    self.parar.wait(5)
            except (ValueError, OSError):
                self.parar.wait(1)
            finally:
                gateway.fechar()

    def monitorar_gateway(self, gateway):
        proxima_consulta = 0
        while not self.parar.is_set():
            if monotonic() >= proxima_consulta:
                for dispositivo in gateway.filhos:
                    if self.parar.is_set():
                        return
                    try:
                        dps = gateway.consulta(dispositivo)
                    except (ValueError, OSError):
                        continue
                    self.registrar_tuya(gateway, dispositivo, dps)
                proxima_consulta = monotonic() + 5
            evento = gateway.receber()
            if evento:
                self.registrar_tuya(gateway, *evento)
            self.parar.wait(.1)

    def registrar_tuya(self, gateway, dispositivo, dps):
        dp = str(gateway.configuracoes[dispositivo].get("dp_presenca") or "")
        if dp in dps:
            self.estados[f"tuya.{dispositivo}"] = (gateway.estado(dispositivo, dps), monotonic())

    def estado(self, entidade):
        valor, momento = self.estados.get(entidade, (None, 0))
        validade = 15 if entidade.startswith("tuya.") else 6
        return valor if monotonic() - momento < validade else None

    def fechar(self):
        self.parar.set()
        for thread in self.threads:
            thread.join(timeout=2.5)
