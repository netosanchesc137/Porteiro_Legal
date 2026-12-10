import ipaddress
import json
import socket
from tempfile import NamedTemporaryFile
from pathlib import Path
from time import monotonic


CONFIGURACAO = Path(__file__).with_name(".tuya-presenca.json")
DISPOSITIVOS = Path(__file__).with_name("devices.json")
PRESENTE = frozenset({"true", "1", "on", "presence", "present", "occupied", "detected"})
AUSENTE = frozenset({"false", "0", "off", "none", "no_presence", "absent", "unoccupied", "clear"})


def ler_configuracao():
    try:
        dados = json.loads(CONFIGURACAO.read_text(encoding="utf-8-sig"))
        hub = dados["hub"]
        sensores = dados["sensores"]
        if not isinstance(hub, dict) or not hub.get("device_id") or not isinstance(sensores, dict):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError) as erro:
        raise ValueError("Preencha a configuração do hub e dos sensores em .tuya-presenca.json.") from erro
    dispositivos = {}
    if DISPOSITIVOS.is_file():
        try:
            lista = json.loads(DISPOSITIVOS.read_text(encoding="utf-8-sig"))
            dispositivos = {item["id"]: item for item in lista}
        except (OSError, ValueError, KeyError, TypeError) as erro:
            raise ValueError("Não foi possível ler devices.json, gerado pelo assistente do TinyTuya.") from erro
    return hub, sensores, dispositivos


def interpretar_presenca(config, dps):
    dp = str(config.get("dp_presenca") or "")
    if not dp or dp not in dps:
        return None
    valor = str(dps[dp]).strip().casefold()
    positivos = config.get("valores_presenca", PRESENTE)
    negativos = config.get("valores_ausencia", AUSENTE)
    if not isinstance(positivos, (list, frozenset)) or not isinstance(negativos, (list, frozenset)):
        raise ValueError("Configure valores_presenca e valores_ausencia como listas.")
    if valor in {str(v).strip().casefold() for v in negativos}:
        return False
    if valor in {str(v).strip().casefold() for v in positivos}:
        return True
    return None


def sugestao_sensor(dispositivo):
    mapa = dispositivo.get("mapping") or {}
    for dp, dados in mapa.items():
        codigo = dados.get("code")
        if codigo == "presence_state":
            return dp, "presence, move", "none"
        if codigo in ("presence", "human_presence") and dados.get("type") == "Boolean":
            return dp, "true", "false"
    return "", "presence", "none"


def salvar_sensor(identificador, nome, dp, positivos, negativos):
    hub, sensores, dispositivos = ler_configuracao()
    anterior = sensores.get(identificador, {})
    if not (anterior.get("node_id") or dispositivos.get(identificador, {}).get("node_id")):
        raise ValueError("Atualize o devices.json pelo assistente TinyTuya para obter o node_id desse sensor.")
    if not nome or not dp.isdecimal() or not positivos or not negativos:
        raise ValueError("Informe o nome, o número do DP e os valores de presença e ausência.")
    if {v.casefold() for v in positivos} & {v.casefold() for v in negativos}:
        raise ValueError("Use valores diferentes para presença e ausência.")
    dados = json.loads(CONFIGURACAO.read_text(encoding="utf-8-sig"))
    dados["sensores"][identificador] = {**anterior, "nome": nome, "dp_presenca": dp,
                                       "valores_presenca": positivos, "valores_ausencia": negativos}
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIGURACAO.parent, delete=False) as arquivo:
        caminho = Path(arquivo.name)
        try:
            json.dump(dados, arquivo, ensure_ascii=False, indent=2)
            arquivo.write("\n")
            arquivo.close()
            caminho.replace(CONFIGURACAO)
        finally:
            caminho.unlink(missing_ok=True)


class GatewayTuya:
    def __init__(self, ids):
        import tinytuya

        configuracao, sensores, dispositivos = ler_configuracao()
        hub_id = configuracao["device_id"]
        wizard = dispositivos.get(hub_id, {})
        chave = configuracao.get("local_key") or wizard.get("key")
        endereco = configuracao.get("ip") or wizard.get("ip")
        versao = configuracao.get("versao") or wizard.get("version")
        if not chave:
            raise ValueError("Obtenha a chave local do hub com o assistente do TinyTuya.")
        try:
            endereco = str(ipaddress.IPv4Address(endereco))
            versao = float(versao)
            if versao not in (3.1, 3.2, 3.3, 3.4, 3.5):
                raise ValueError
        except (TypeError, ValueError) as erro:
            raise ValueError("Informe o IPv4 e a versão do protocolo do hub Tuya.") from erro
        self.endereco = endereco
        self.hub = tinytuya.Device(hub_id, endereco, chave, version=versao, persist=True,
                                   connection_timeout=1.5, connection_retry_limit=1,
                                   connection_retry_delay=0, send_retry_limit=1)
        self.filhos = {}
        self.configuracoes = {}
        self.erros = {}
        for dispositivo in ids:
            config = sensores.get(dispositivo)
            if not isinstance(config, dict):
                self.erros[dispositivo] = "Cadastre o ID do sensor em .tuya-presenca.json."
                continue
            cid = config.get("node_id") or dispositivos.get(dispositivo, {}).get("node_id")
            if not cid:
                self.erros[dispositivo] = "O TinyTuya precisa do node_id do sensor Zigbee em devices.json."
                continue
            self.configuracoes[dispositivo] = config
            self.filhos[dispositivo] = tinytuya.Device(dispositivo, parent=self.hub, cid=str(cid))

    def estado(self, dispositivo, dps):
        return interpretar_presenca(self.configuracoes[dispositivo], dps)

    def consulta(self, dispositivo):
        if dispositivo in self.erros:
            raise ValueError(self.erros[dispositivo])
        resposta = self.filhos[dispositivo].status()
        if not isinstance(resposta, dict) or not isinstance(resposta.get("dps"), dict) or not resposta["dps"]:
            raise ValueError("O hub não retornou os dados do sensor. Confira a rede, a chave, a versão e o node_id.")
        return resposta["dps"]

    def solicitar_estado(self, dispositivo):
        self.filhos[dispositivo].status(nowait=True)

    def receber(self):
        resposta = self.hub.receive()
        if isinstance(resposta, dict) and isinstance(resposta.get("dps"), dict):
            filho = resposta.get("device")
            for dispositivo, configurado in self.filhos.items():
                if filho is configurado or resposta.get("cid") == configurado.cid:
                    return dispositivo, resposta["dps"]
        return None

    def fechar(self):
        self.hub.close()


def testar_tuya(dispositivo):
    gateway = GatewayTuya([dispositivo])
    try:
        if dispositivo in gateway.erros:
            raise ValueError(gateway.erros[dispositivo])
        try:
            dps = gateway.consulta(dispositivo)
        except (ValueError, OSError):
            try:
                with socket.create_connection((gateway.endereco, 6668), timeout=2):
                    pass
            except PermissionError as erro:
                raise ValueError("O Windows negou a conexão local ao hub na porta TCP 6668.") from erro
            except ConnectionRefusedError as erro:
                raise ValueError("O hub recusou a conexão na porta TCP 6668.") from erro
            except OSError as erro:
                raise ValueError("O PC não conseguiu alcançar a porta TCP 6668 do hub.") from erro
            dps = {}
        dp = str(gateway.configuracoes[dispositivo].get("dp_presenca") or "")
        # O hub pode responder primeiro com um DP de distância ou luminosidade.
        limite = monotonic() + 5
        while (not dps or (dp and dp not in dps)) and monotonic() < limite:
            evento = gateway.receber()
            if evento and evento[0] == dispositivo:
                dps.update(evento[1])
        if not dps:
            raise ValueError("O hub não retornou dados do sensor. Confira a rede, a chave, a versão e o node_id.")
        if dp and dp not in dps:
            raise ValueError(f"O sensor respondeu, mas ainda não enviou o DP {dp} de presença. "
                             "Mude a ocupação do ambiente e teste de novo.")
        estado = gateway.estado(dispositivo, dps)
        if estado is None:
            texto = json.dumps(dps, ensure_ascii=False)[:350]
            raise ValueError(f"Dados recebidos: {texto}. Confira o DP e os valores de presença e ausência na tela Sensores.")
        return estado
    finally:
        gateway.fechar()
