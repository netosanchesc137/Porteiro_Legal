import hmac
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread


CONFIGURACAO = Path(__file__).with_name(".painel-android.json")


def ler_painel():
    if not CONFIGURACAO.exists():
        return None
    dados = json.loads(CONFIGURACAO.read_text(encoding="utf-8-sig"))
    ipaddress.IPv4Address(dados["ip"])
    if (not isinstance(dados.get("token"), str) or len(dados["token"]) < 32
            or not dados["token"].isascii() or not 1024 <= int(dados["porta"]) <= 65535):
        raise ValueError("Confira a porta e o token do painel Android.")
    dados["camera"] = int(dados["camera"])
    dados["porta"] = int(dados["porta"])
    return dados


class PainelLocal:
    def __init__(self, config, atendimento):
        pagina = Path(__file__).with_name("painel_entrada.html").read_bytes()
        token = ("Bearer " + config["token"]).encode("ascii")

        class Requisicao(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(3)

            def log_message(self, formato, *args):
                pass

            def enviar(self, status, dados=b"", tipo="text/plain"):
                self.send_response(status)
                self.send_header("Content-Type", tipo)
                self.send_header("Content-Length", str(len(dados)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Frame-Options", "DENY")
                self.end_headers()
                if dados:
                    self.wfile.write(dados)

            def autorizada(self):
                cabecalho = self.headers.get("Authorization", "").encode("utf-8")
                if hmac.compare_digest(cabecalho, token):
                    return True
                self.enviar(401)
                return False

            def do_GET(self):
                if self.path == "/":
                    self.enviar(200, pagina, "text/html; charset=utf-8")
                elif self.path in ("/estado", "/imagem") and self.autorizada():
                    if self.path == "/estado":
                        dados = json.dumps(atendimento.estado()).encode("utf-8")
                        self.enviar(200, dados, "application/json")
                    else:
                        jpeg = atendimento.jpeg
                        if jpeg:
                            self.enviar(200, jpeg, "image/jpeg")
                        else:
                            self.enviar(204)
                elif self.path not in ("/estado", "/imagem"):
                    self.enviar(404)

            def do_POST(self):
                if self.path != "/responder":
                    self.enviar(404)
                    return
                if not self.autorizada():
                    return
                try:
                    tamanho = int(self.headers.get("Content-Length", "0"))
                    if not 0 < tamanho <= 1024:
                        raise ValueError
                    dados = json.loads(self.rfile.read(tamanho))
                    if not isinstance(dados, dict):
                        raise ValueError
                except (ValueError, OSError):
                    self.enviar(400)
                    return
                self.enviar(204 if atendimento.responder(dados) else 409)

        self.servidor = ThreadingHTTPServer((config.get("ip", "127.0.0.1"), int(config["porta"])), Requisicao)
        self.thread = Thread(target=self.servidor.serve_forever, daemon=True)
        self.thread.start()

    def fechar(self):
        self.servidor.shutdown()
        self.servidor.server_close()
        self.thread.join()
