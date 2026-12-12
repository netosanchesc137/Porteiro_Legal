import ctypes
import io
import ipaddress
import json
import math
import os
import queue
import sqlite3
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import winsound
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from time import monotonic
from tkinter import messagebox, simpledialog, ttk

import cv2
from PIL import Image, ImageTk

from atendimento_entrada import AJUDA_TEMPOS_ENTRADA, FRASES_ENTRADA, TEMPOS_ENTRADA, validar_configuracao

from desktop_dados import (banco_desktop, excluir_ambiente, excluir_fotos_pessoa, excluir_momento,
                           excluir_pendente, excluir_pessoa, existe_tabela, fotos_pessoa,
                           listar_ambientes, preparar_banco, salvar_ambiente, salvar_perfis_ambiente,
                           validar_pendente)
from dispositivos import gravar_voz, microfones_windows, mover_onvif, saidas_windows
from interacoes import (ARQUIVO, PRIORIDADE_AVISO, PRIORIDADE_MODO,
                        atribuir_modulos, ler_modulos, ler_perfis)
from operacao_cameras import FONTE_WINDOWS, SENSIBILIDADES, Captura, cameras_windows, fonte_camera, miniatura, operar
from painel_local import CONFIGURACAO, ler_painel
from usuarios_locais import autenticar, criar_conta, excluir_conta, listar_contas, preparar_usuarios
from porteiro import ATIVACAO_PADRAO_ENTRADA, falar, salvar_amostra
from sensores import consultar_sensor, entidade_valida
from tema_gamer import (FUNDO, NEON, ROXO, TEXTO, TEXTO_SUAVE, VERDE, VERMELHO,
                         CINZA, aplicar_tema)
from tuya_presenca import ler_configuracao, salvar_sensor, sugestao_sensor


PASTA = Path(__file__).resolve().parent
FUNCOES = ("Entrada", "Saída", "Permanência")
AUDIO_TIPOS = {"Microfone": "microfone", "Alto-falante": "alto_falante"}
AUDIO_PADRAO = "Padrão do Windows"


def salvar_catalogo(dados):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=ARQUIVO.parent, delete=False) as arquivo:
        temporario = Path(arquivo.name)
        try:
            json.dump(dados, arquivo, ensure_ascii=False, indent=2)
            arquivo.write("\n")
            arquivo.close()
            os.replace(temporario, ARQUIVO)
        finally:
            temporario.unlink(missing_ok=True)


class Aplicativo:
    def __init__(self, raiz, administrador, nickname):
        self.raiz = raiz
        self.administrador = administrador
        self.nickname = nickname
        self.previa = None
        self.processo = None
        self.servico = None
        self.estados = {}
        self.atividades = {}
        self.versao_atividades = 0
        self.tarefas = ThreadPoolExecutor(max_workers=2)
        self.estado_operacao = tk.StringVar(value="Parado")
        raiz.title("Porteiro Inteligente")
        raiz.geometry("1020x700")
        raiz.minsize(640, 460)
        raiz.state("zoomed")
        raiz.configure(bg=FUNDO)
        raiz.iconbitmap(default=str(PASTA / "porteiro.ico"))
        raiz.protocol("WM_DELETE_WINDOW", self.fechar)
        aplicar_tema(raiz)

        self.menu = tk.Menu(raiz)
        opcoes = (
            ("Início", self.home, False),
            ("Histórico", self.historico, False),
            ("Modos e frases", self.modulos, True),
            ("Perfil", self.perfis, False),
            ("Pessoas", self.pessoas, True),
            ("Áudio", self.audio, True),
            ("Câmeras", self.cameras, True),
            ("Sensores", self.sensores, True),
            ("Ambientes", self.ambientes, False),
            ("Tela Android", self.painel_android, True),
            ("Atendimento entrada", self.configurar_atendimento, True),
            ("Administrador", self.contas, True),
        )
        self.atalhos = [(texto, abrir) for texto, abrir, restrito in opcoes if administrador or not restrito]
        for texto, abrir in self.atalhos:
            self.menu.add_command(label=texto, command=abrir)
        self.corpo = ttk.Frame(raiz, padding=26)
        self.corpo.pack(fill="both", expand=True)
        ttk.Label(self.corpo, text="Porteiro Inteligente", style="Titulo.TLabel").place(
            relx=.5, rely=.47, anchor="center"
        )
        raiz.after(1400, self.home)

    def tela(self, titulo):
        self.parar_previa()
        self.raiz.configure(menu=self.menu)
        for filho in self.corpo.winfo_children():
            filho.destroy()
        ttk.Label(self.corpo, text=titulo, style="Titulo.TLabel").pack(anchor="w", pady=(0, 18))
        atalhos = ttk.Frame(self.corpo)
        atalhos.pack(side="bottom", fill="x", pady=(6, 0))
        atalhos.columnconfigure(0, weight=1)
        botoes = [ttk.Button(atalhos, text=texto, command=abrir) for texto, abrir in self.atalhos]
        largura_botao = max(botao.winfo_reqwidth() + 5 for botao in botoes)
        colunas_atuais = 0

        def organizar(largura):
            nonlocal colunas_atuais
            colunas = max(1, min(6, largura // largura_botao))
            if colunas == colunas_atuais:
                return
            colunas_atuais = colunas
            for indice, botao in enumerate(botoes):
                linha, coluna = divmod(indice, colunas)
                botao.grid(row=linha, column=coluna, sticky="w", padx=(0, 5), pady=(0, 3))

        organizar(max(640, self.raiz.winfo_width()) - 52)
        atalhos.bind("<Configure>", lambda evento: organizar(evento.width))

    def contas(self):
        if not self.administrador:
            return
        self.tela("Administrador")
        lateral, form = self.colunas()
        tabela = ttk.Treeview(lateral, columns=("nickname", "tipo"), show="headings", height=12)
        tabela.heading("nickname", text="Nickname")
        tabela.heading("tipo", text="Tipo")
        for conta in listar_contas():
            papel = "Administrador" if conta["papel"] == "admin" else "Usuário comum"
            tabela.insert("", "end", iid=conta["nickname"], values=(conta["nickname"], papel))
        tabela.pack(fill="both", expand=True)
        nickname = self.campo(form, "Nickname da nova conta")
        papel = self.campo(form, "Tipo de conta", "Usuário comum", ["Usuário comum", "Administrador"])
        senha = tk.StringVar()
        repeticao = tk.StringVar()
        for rotulo, valor in (("Senha", senha), ("Repita a senha", repeticao)):
            ttk.Label(form, text=rotulo).pack(anchor="w", pady=(8, 3))
            ttk.Entry(form, textvariable=valor, show="*").pack(fill="x")

        def criar():
            try:
                if senha.get() != repeticao.get():
                    raise ValueError("As senhas precisam ser iguais.")
                criar_conta(nickname.get(), "admin" if papel.get() == "Administrador" else "usuario", senha.get())
            except (ValueError, sqlite3.Error) as erro:
                messagebox.showerror("Administrador", str(erro))
                return
            self.contas()

        def excluir():
            selecionados = tabela.selection()
            if not selecionados:
                return
            escolhido = selecionados[0]
            if messagebox.askyesno("Excluir conta", f"Excluir a conta {escolhido}?"):
                try:
                    excluir_conta(escolhido, self.nickname)
                except (ValueError, sqlite3.Error) as erro:
                    messagebox.showerror("Administrador", str(erro))
                    return
                self.contas()

        tabela.configure(selectmode="browse")
        ttk.Button(lateral, text="Excluir conta selecionada", command=excluir).pack(anchor="w", pady=8)
        ttk.Button(form, text="Criar conta", command=criar).pack(anchor="w", pady=8)

    def configurar_atendimento(self):
        if not self.administrador:
            return
        self.tela("Atendimento na entrada")
        with banco_desktop() as db:
            registro = db.execute("SELECT valor FROM preferencias_desktop WHERE chave='atendimento_entrada'").fetchone()
        config = validar_configuracao(json.loads(registro["valor"]) if registro else {})
        abas = ttk.Notebook(self.corpo)
        abas.pack(fill="both", expand=True)
        frases = ttk.Frame(abas, padding=12)
        tempos = ttk.Frame(abas, padding=12)
        abas.add(frases, text="Frases")
        abas.add(tempos, text="Tempos de espera")
        campos_frases = {chave: self.campo(frases, rotulo, config["frases"][chave])
                         for chave, (rotulo, _) in FRASES_ENTRADA.items()}
        ttk.Label(frases, text="Use {nome} para o nome da pessoa, {meio} no pedido do nome e "
                                "{acao} na confirmação. As opções de falar e digitar dependem do painel Android.",
                  wraplength=720).pack(anchor="w", pady=8)
        campos_tempos = {}
        for chave, (rotulo, _) in TEMPOS_ENTRADA.items():
            campos_tempos[chave] = self.campo(tempos, f"{rotulo} (segundos)", config["tempos"][chave])
            ttk.Label(tempos, text=AJUDA_TEMPOS_ENTRADA[chave], wraplength=720).pack(anchor="w", pady=(3, 0))

        def salvar():
            try:
                dados = validar_configuracao({
                    "frases": {chave: campo.get() for chave, campo in campos_frases.items()},
                    "tempos": {chave: campo.get() for chave, campo in campos_tempos.items()},
                })
                with banco_desktop() as db:
                    db.execute("INSERT OR REPLACE INTO preferencias_desktop VALUES ('atendimento_entrada', ?)",
                               (json.dumps(dados, ensure_ascii=False),))
            except (ValueError, sqlite3.Error) as erro:
                messagebox.showerror("Atendimento na entrada", str(erro))
                return
            aviso.set("Configuração salva. Use Stop e Play se o atendimento estiver em operação.")

        acoes = ttk.Frame(self.corpo)
        acoes.pack(anchor="w", pady=8)
        ttk.Button(acoes, text="Salvar", command=salvar).pack(side="left")
        aviso = tk.StringVar()
        ttk.Label(acoes, textvariable=aviso).pack(side="left", padx=8)

    def painel_android(self):
        if not self.administrador:
            return
        self.tela("Telas Android")
        with banco_desktop() as db:
            cameras = db.execute("SELECT id, nome FROM cameras WHERE funcao = 'Entrada' ORDER BY nome").fetchall()
        area = ttk.Frame(self.corpo)
        area.pack(fill="both", expand=True)
        quadro = self.painel_rolavel(area)
        try:
            atual = ler_painel() or {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            atual = {}
        opcoes = {f'{c["nome"]} · {c["id"]}': c["id"] for c in cameras}
        selecionada = next((k for k, v in opcoes.items() if v == atual.get("camera")), next(iter(opcoes), ""))
        camera = self.campo(quadro, "Câmera da entrada", selecionada, list(opcoes), somente_leitura=True)
        ip = self.campo(quadro, "IPv4 do PC na rede local", atual.get("ip", ""))
        link = tk.StringVar()
        ttk.Label(quadro, text="Link para abrir no celular (gerado pelo Porteiro)").pack(anchor="w", pady=(8, 3))
        ttk.Entry(quadro, textvariable=link, state="readonly").pack(fill="x")
        aviso = tk.StringVar()
        ttk.Label(quadro, textvariable=aviso).pack(anchor="w")

        def mostrar(dados):
            link.set(f'http://{dados["ip"]}:{dados["porta"]}/#{dados["token"]}' if dados else "")

        def ativar():
            try:
                endereco = ipaddress.IPv4Address(ip.get().strip())
                if not endereco.is_private or endereco.is_unspecified or endereco.is_loopback or endereco.is_link_local:
                    raise ValueError
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as verificacao:
                        verificacao.bind((str(endereco), 0))
                except OSError:
                    messagebox.showerror("Telas Android", "Esse IPv4 não está disponível neste PC. Confira o IPv4 atual com ipconfig.",
                                         parent=self.raiz)
                    return
                dados = dict(ip=str(endereco), porta=8765, camera=opcoes[camera.get()],
                             token=atual.get("token") or secrets.token_urlsafe(32))
                CONFIGURACAO.write_text(json.dumps(dados), encoding="utf-8")
            except (OSError, ValueError, KeyError):
                messagebox.showerror("Telas Android", "Confira o IPv4 local e selecione uma câmera de entrada.",
                                     parent=self.raiz)
                return
            atual.update(dados)
            mostrar(dados)
            aviso.set("Copie o link completo. Use Stop e Play para aplicar a configuração.")

        def desativar():
            try:
                CONFIGURACAO.unlink(missing_ok=True)
            except OSError:
                messagebox.showerror("Telas Android", "Não foi possível desativar a configuração.", parent=self.raiz)
                return
            atual.clear()
            mostrar(None)
            aviso.set("Painel desativado. Use Stop e Play para fechar o acesso.")

        def copiar():
            if link.get():
                self.raiz.clipboard_clear()
                self.raiz.clipboard_append(link.get())
                aviso.set("Link completo copiado.")

        botoes = ttk.Frame(quadro)
        botoes.pack(anchor="w", pady=10)
        ttk.Button(botoes, text="Ativar painel", command=ativar).pack(side="left")
        ttk.Button(botoes, text="Copiar link", command=copiar).pack(side="left", padx=8)
        ttk.Button(botoes, text="Desativar painel", command=desativar).pack(side="left")
        instrucoes = ttk.LabelFrame(quadro, text="Como abrir no Android", padding=10)
        instrucoes.pack(fill="x")
        for instrucao in (
            "1. Conecte o celular e o PC à mesma rede local. No PC que roda o Porteiro, "
            "execute ipconfig no PowerShell e informe o IPv4 do adaptador ligado a essa rede.",
            "2. Selecione a câmera da entrada e clique em Ativar painel. O Porteiro preenche o link com "
            "o IPv4 deste PC, a porta 8765 e uma chave de acesso depois de #.",
            "3. Em Início, clique em Play. Se o Porteiro já estiver rodando, clique em Stop, espere "
            "o status Parado e clique em Play novamente.",
            "4. Use Copiar link e abra o endereço completo no Chrome do Android, incluindo o # e a chave. "
            "Mantenha o link em privado. A imagem aparece quando o sensor da entrada detecta presença.",
        ):
            texto = ttk.Label(instrucoes, text=instrucao, wraplength=360, justify="left")
            texto.pack(fill="x", pady=3)
            texto.bind("<Configure>", lambda evento, label=texto:
                       label.configure(wraplength=max(1, evento.width)))
        mostrar(atual)

    def parar_previa(self):
        if self.previa:
            self.previa.parar.set()
            self.previa = None

    def fechar(self):
        self.parar_previa()
        self.parar_operacao()
        self.tarefas.shutdown(wait=False, cancel_futures=True)
        self.raiz.destroy()

    def campo(self, pai, rotulo, valor="", opcoes=None, somente_leitura=False):
        ttk.Label(pai, text=rotulo).pack(anchor="w", pady=(8, 3))
        variavel = tk.StringVar(value=valor or "")
        if opcoes is None:
            ttk.Entry(pai, textvariable=variavel, state="readonly" if somente_leitura else "normal").pack(fill="x")
        else:
            ttk.Combobox(pai, textvariable=variavel, values=opcoes, state="readonly").pack(fill="x")
        return variavel

    def lista(self, pai, valores, selecionados=()):
        quadro = ttk.Frame(pai)
        quadro.pack(fill="x", pady=(4, 8))
        variaveis = {}
        for i, valor in enumerate(valores):
            variaveis[valor] = tk.BooleanVar(value=valor in selecionados)
            ttk.Checkbutton(quadro, text=valor, variable=variaveis[valor]).grid(
                row=i // 3, column=i % 3, sticky="w", padx=(0, 12))
        return lambda: [valor for valor, marcado in variaveis.items() if marcado.get()]

    def colunas(self):
        painel = ttk.Frame(self.corpo)
        painel.pack(fill="both", expand=True)
        painel.columnconfigure(1, weight=1)
        painel.rowconfigure(0, weight=1)
        esquerda = ttk.Frame(painel, width=225)
        esquerda.grid(row=0, column=0, sticky="ns", padx=(0, 16))
        esquerda.pack_propagate(False)
        direita = ttk.Frame(painel)
        direita.grid(row=0, column=1, sticky="nsew")
        return esquerda, direita

    def painel_rolavel(self, pai):
        canvas = tk.Canvas(pai, bg=FUNDO, highlightthickness=0, width=1, height=1)
        barra = ttk.Scrollbar(pai, orient="vertical", command=canvas.yview)
        barra.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=barra.set)
        conteudo = ttk.Frame(canvas, padding=10)
        janela = canvas.create_window(0, 0, window=conteudo, anchor="nw")
        conteudo.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda evento: canvas.itemconfigure(janela, width=evento.width))
        return conteudo

    def iniciar(self, argumentos):
        if self.servico_ativo() or (self.processo and self.processo.poll() is None):
            messagebox.showinfo("Câmera em uso", "Use Stop na Home ou feche a captura com Q.")
            return None
        self.parar_previa()
        python = Path(sys.executable).with_name("python.exe")
        self.processo = subprocess.Popen(
            [str(python), *argumentos], cwd=PASTA, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return self.processo

    def servico_ativo(self):
        return self.servico is not None and self.servico.poll() is None

    def parar_operacao(self):
        if self.servico_ativo() and not self.servico.stdin.closed:
            self.servico.stdin.close()
            self.estado_operacao.set("Parando…")

    def janela(self, titulo):
        janela = tk.Toplevel(self.raiz)
        janela.title(titulo)
        janela.iconbitmap(str(PASTA / "porteiro.ico"))
        janela.state("zoomed")
        return janela

    def tarefa(self, funcao, concluida, falhou=None):
        futuro = self.tarefas.submit(funcao)

        def conferir():
            if not futuro.done():
                self.raiz.after(100, conferir)
                return
            try:
                valor = futuro.result()
            except Exception as erro:
                if falhou is not None:
                    falhou()
                mensagem = str(erro) if isinstance(erro, ValueError) else (
                    "Confira a conexão, as permissões e as dependências do dispositivo."
                )
                messagebox.showerror("Dispositivo", mensagem)
                return
            concluida(valor)
        conferir()

    def ver_fotos(self, titulo, nome, pendente=None, atualizada=None):
        janela = self.janela(titulo)
        controles = ttk.Frame(janela, padding=10)
        controles.pack(side="bottom", fill="x")
        galeria = ttk.Frame(janela, padding=10)
        galeria.pack(fill="both", expand=True)
        galeria.grid_propagate(False)
        pagina = 0
        colunas, linhas = 15, 8
        capacidade = colunas * linhas
        selecionadas = set()
        with banco_desktop() as db:
            fotos = fotos_pessoa(db, nome, pendente)
        status = ttk.Label(controles)
        status.pack(side="left", padx=10)
        for coluna in range(colunas):
            galeria.columnconfigure(coluna, weight=1, uniform="foto")
        for linha in range(linhas):
            galeria.rowconfigure(linha, weight=1, uniform="foto")

        def mostrar_status():
            total = (len(fotos) + capacidade - 1) // capacidade
            status.configure(text=f"Página {pagina + 1} de {total} · {len(selecionadas)} selecionada(s)"
                             if total else "Nenhuma foto disponível")
            anterior.configure(state="normal" if pagina else "disabled")
            proxima.configure(state="normal" if pagina + 1 < total else "disabled")
            deletar.configure(state="normal" if selecionadas else "disabled")

        def marcar(i, botao):
            if i in selecionadas:
                selecionadas.remove(i)
            else:
                selecionadas.add(i)
            botao.configure(relief="sunken" if i in selecionadas else "raised",
                            bg=ROXO if i in selecionadas else FUNDO)
            mostrar_status()

        def mudar(delta):
            nonlocal pagina
            total = (len(fotos) + capacidade - 1) // capacidade
            pagina = min(max(0, pagina + delta), max(0, total - 1))
            for filho in galeria.winfo_children():
                filho.destroy()
            largura = max(1, ((galeria.winfo_width() if galeria.winfo_width() > 1
                              else janela.winfo_screenwidth()) - 20) // colunas - 14)
            altura = max(1, ((galeria.winfo_height() if galeria.winfo_height() > 1
                             else janela.winfo_screenheight() - 110) - 20) // linhas - 14)
            inicio = pagina * capacidade
            for indice, (i, dados) in enumerate(fotos[inicio:inicio + capacidade]):
                botao = tk.Button(galeria, bg=ROXO if i in selecionadas else FUNDO,
                                  relief="sunken" if i in selecionadas else "raised", borderwidth=3)
                botao.configure(command=lambda i=i, b=botao: marcar(i, b))
                try:
                    with Image.open(io.BytesIO(dados)) as imagem:
                        imagem.thumbnail((largura, altura))
                        botao.foto = ImageTk.PhotoImage(imagem, master=janela)
                    botao.configure(image=botao.foto)
                except (OSError, ValueError):
                    botao.configure(text="Indisponível", wraplength=largura)
                botao.grid(row=indice // colunas, column=indice % colunas, padx=3, pady=3, sticky="nsew")
            mostrar_status()

        def excluir():
            nonlocal fotos
            if not selecionadas or not messagebox.askyesno(
                "Excluir fotos", f"Excluir {len(selecionadas)} foto(s) selecionada(s)?", parent=janela
            ):
                return
            try:
                with banco_desktop() as db:
                    excluir_fotos_pessoa(db, nome, pendente, selecionadas)
                    fotos = fotos_pessoa(db, nome, pendente)
            except sqlite3.Error:
                messagebox.showerror("Excluir fotos", "Não foi possível excluir as fotos.", parent=janela)
                return
            selecionadas.clear()
            mudar(0)
            if atualizada is not None:
                atualizada(len(fotos))

        anterior = ttk.Button(controles, text="Anterior", command=lambda: mudar(-1))
        anterior.pack(side="left")
        proxima = ttk.Button(controles, text="Próxima", command=lambda: mudar(1))
        proxima.pack(side="left", padx=5)
        deletar = ttk.Button(controles, text="Excluir fotos", command=excluir, state="disabled")
        deletar.pack(side="right")
        janela.bind("<Delete>", lambda _: excluir())
        janela.after_idle(lambda: mudar(0))

    def home(self):
        self.tela("Início")
        with banco_desktop() as db:
            cameras = [(r["id"], r["nome"]) for r in db.execute("SELECT id, nome FROM cameras ORDER BY nome")]
            ambientes = [r[0] for r in db.execute("SELECT nome FROM ambientes ORDER BY nome")]
        bloco = ttk.Frame(self.corpo)
        bloco.pack(fill="x")

        def reconhecer():
            if self.servico_ativo():
                return
            if self.processo and self.processo.poll() is None:
                messagebox.showinfo("Câmera em uso", "Feche a captura facial com Q.")
                return
            self.parar_previa()
            python = Path(sys.executable).with_name("python.exe")
            self.servico = subprocess.Popen(
                [str(python), str(PASTA / "desktop.pyw"), "--operar"],
                cwd=PASTA, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            )
            processo = self.servico
            mensagens = queue.SimpleQueue()

            def ler_status():
                for linha in processo.stdout:
                    tipo, _, valor = linha.partition(" ")
                    if tipo in ("ESTADO", "ATIVIDADE"):
                        try:
                            mensagens.put((tipo, json.loads(valor)))
                        except ValueError:
                            continue
                processo.stdout.close()

            threading.Thread(target=ler_status, daemon=True).start()
            self.estado_operacao.set("Em operação")
            self.atividades.clear()
            self.versao_atividades += 1

            def acompanhar():
                while not mensagens.empty():
                    tipo, valores = mensagens.get()
                    if tipo == "ESTADO":
                        self.estados = {int(i): estado for i, estado in valores.items()}
                    else:
                        recentes = self.atividades.setdefault(valores["ambiente"], deque(maxlen=15))
                        recentes.appendleft(valores)
                        self.versao_atividades += 1
                if self.servico_ativo():
                    self.raiz.after(250, acompanhar)
                else:
                    processo.stdin.close()
                    self.estados = {}
                    self.estado_operacao.set("Parado" if processo.returncode == 0 else "A operação terminou com erro.")
            acompanhar()

        acoes = ttk.Frame(bloco)
        acoes.pack(anchor="w")
        ttk.Button(acoes, text="Play", command=reconhecer).pack(side="left", padx=(0, 8))
        ttk.Button(acoes, text="Stop", command=self.parar_operacao).pack(side="left")
        faixa_status = ttk.Frame(bloco)
        faixa_status.pack(anchor="w", pady=(8, 0))
        ttk.Label(faixa_status, text="Status do Sistema: ", font=("Segoe UI", 10, "bold"), foreground=NEON).pack(side="left")
        rotulo_status = ttk.Label(faixa_status, textvariable=self.estado_operacao)
        rotulo_status.pack(side="left")
        quadro_atividade = ttk.LabelFrame(self.corpo, text="Atividade por ambiente", padding=8)
        atividade = self.tabela_interacoes(quadro_atividade, ao_vivo=True)
        atividade.configure(height=8)
        versao_exibida = -1

        def atualizar_atividades():
            nonlocal versao_exibida
            if versao_exibida == self.versao_atividades:
                return
            versao_exibida = self.versao_atividades
            atividade.delete(*atividade.get_children())
            for ambiente in sorted(set(ambientes) | self.atividades.keys(), key=str.casefold):
                recentes = self.atividades.get(ambiente, ())
                grupo = atividade.insert("", "end", text=ambiente, open=True,
                                         values=("", recentes[0]["estado"] if recentes else "Aguardando atividade"))
                for evento in recentes:
                    atividade.insert(grupo, "end", values=self.valores_interacao(evento, ao_vivo=True))

        monitor = ttk.LabelFrame(self.corpo, text="Câmeras", padding=12)
        monitor.pack(fill="x", pady=(15, 0))
        quadro_atividade.pack(fill="both", expand=True, pady=(12, 0))
        ttk.Label(monitor, text="Câmera").grid(row=0, column=0, sticky="w")
        ttk.Label(monitor, text="Sensor").grid(row=0, column=1, padx=16)
        ttk.Label(monitor, text="Vídeo").grid(row=0, column=2, padx=16)
        ttk.Label(monitor, text="Reconhecimento").grid(row=0, column=3, padx=16)
        ttk.Label(monitor, text="Pessoas reconhecidas").grid(row=0, column=4, sticky="w", padx=(8, 0))
        monitor.columnconfigure(4, weight=1)
        marcadores = {}
        for linha, (i, nome) in enumerate(cameras or [(0, "Webcam local")], 1):
            ttk.Label(monitor, text=nome).grid(row=linha, column=0, sticky="w", pady=4)
            quadrados = []
            for coluna in (1, 2, 3):
                marcador = tk.Frame(monitor, width=15, height=15, bg=CINZA)
                marcador.grid(row=linha, column=coluna)
                quadrados.append(marcador)
            pessoas = ttk.Label(monitor, text="—")
            pessoas.grid(row=linha, column=4, sticky="w", padx=(8, 0))
            marcadores[i] = (*quadrados, pessoas)

        legenda = ttk.Frame(monitor)
        legenda.grid(row=len(marcadores) + 1, column=0, columnspan=5, sticky="w", pady=(9, 0))
        for cor, texto in ((VERDE, "Presença, vídeo ativo ou reconhecimento"),
                           (VERMELHO, "Sem presença ou sem vídeo"),
                           (CINZA, "Sensor indisponível, câmera parada ou sem reconhecimento")):
            tk.Frame(legenda, width=13, height=13, bg=cor).pack(side="left")
            ttk.Label(legenda, text=texto).pack(side="left", padx=(5, 14))

        def atualizar_indicadores():
            if not monitor.winfo_exists():
                return
            atualizar_atividades()
            rotulo_status.configure(foreground=VERDE if self.estado_operacao.get() == "Em operação" else TEXTO)
            for i, (sensor, video, reconhecimento, pessoas) in marcadores.items():
                conectado, nomes, presenca = self.estados.get(i, (False, (), None))
                sensor.configure(bg={True: VERDE, False: VERMELHO, None: CINZA}[presenca])
                video.configure(bg=VERDE if conectado else VERMELHO if i in self.estados else CINZA)
                reconhecimento.configure(bg=VERDE if nomes else CINZA)
                pessoas.configure(text=", ".join(nomes) if nomes else "—")
            self.raiz.after(250, atualizar_indicadores)

        atualizar_indicadores()

    def pessoas(self, selecionada="", pendente=None):
        if not self.administrador:
            return
        self.tela("Cadastro de pessoas")
        lateral, form = self.colunas()
        botoes = ttk.Frame(form)
        botoes.pack(side="bottom", fill="x", pady=(6, 0))
        form = self.painel_rolavel(form)
        with banco_desktop() as db:
            nomes = {linha[0] for linha in db.execute("SELECT nome FROM detalhes_pessoa")}
            if existe_tabela(db, "amostras"):
                nomes.update(linha[0] for linha in db.execute("SELECT DISTINCT nome FROM amostras"))
            pessoa = db.execute("SELECT * FROM detalhes_pessoa WHERE nome = ?", (selecionada,)).fetchone()
            perfil = ler_perfis(db).get(selecionada, [])
            total = db.execute("SELECT COUNT(*) FROM amostras WHERE nome = ?", (selecionada,)).fetchone()[0] if existe_tabela(db, "amostras") else 0
            pendencias = {str(r["numero"]): r["id"] for r in db.execute(
                "SELECT id, numero FROM cadastros_pendentes ORDER BY id")}
            registro = db.execute("SELECT nome_informado FROM cadastros_pendentes WHERE id = ?", (pendente,)).fetchone()
            if registro:
                total = db.execute("SELECT COUNT(*) FROM rostos_pendentes WHERE cadastro = ?", (pendente,)).fetchone()[0]
        ttk.Button(lateral, text="Nova pessoa", command=self.pessoas).pack(fill="x", pady=(0, 6))
        pessoas = tk.Listbox(lateral, exportselection=False, width=24)
        pessoas.pack(fill="both", expand=True)
        for item in sorted(nomes, key=str.casefold):
            pessoas.insert("end", item)
        pessoas.bind("<<ListboxSelect>>", lambda _: self.pessoas(pessoas.get(pessoas.curselection()[0])) if pessoas.curselection() else None)
        if pendencias:
            numero = next((n for n, i in pendencias.items() if i == pendente), "")
            pendente_escolhido = self.campo(lateral, "Cadastro pendente", numero, list(pendencias))
            ttk.Button(lateral, text="Revisar", command=lambda: self.pessoas(
                pendente=pendencias[pendente_escolhido.get()]) if pendente_escolhido.get() else None).pack(fill="x", pady=6)
        nome = self.campo(form, "Nome", registro["nome_informado"] if registro else selecionada,
                          somente_leitura=bool(selecionada))
        apelido = self.campo(form, "Apelido", pessoa["apelido"] if pessoa else "")
        relacao = self.campo(form, "Relação com os moradores", pessoa["relacao"] if pessoa else "",
                            ("Morador", "Parente", "Amigo", "Outro"))
        ttk.Label(form, text="Observações").pack(anchor="w", pady=(8, 3))
        observacoes = tk.Text(form, width=1, height=3, wrap="word", font=("Segoe UI", 10))
        observacoes.insert("1.0", pessoa["observacoes"] if pessoa else "")
        observacoes.pack(fill="x")
        contador_fotos = tk.StringVar(value=f"Amostras faciais: {total}")
        ttk.Label(form, textvariable=contador_fotos).pack(anchor="w", pady=(12, 0))
        ttk.Label(form, text="Modos de interação").pack(anchor="w", pady=(8, 0))
        _, catalogo = ler_modulos()
        modulos = self.lista(form, list(catalogo), perfil)
        def salvar():
            pessoa_nome = nome.get().strip()
            if not pessoa_nome:
                messagebox.showerror("Cadastro", "Informe o nome da pessoa.")
                return None
            with banco_desktop() as db:
                if registro:
                    if not db.execute("SELECT 1 FROM cadastros_pendentes WHERE id = ?", (pendente,)).fetchone():
                        messagebox.showerror("Cadastro", "Este cadastro pendente já foi processado.")
                        return None
                    if not db.execute("SELECT 1 FROM rostos_pendentes WHERE cadastro = ? LIMIT 1", (pendente,)).fetchone():
                        messagebox.showerror("Cadastro", "É necessária uma foto para validar este cadastro.")
                        return None
                    if pessoa_nome in nomes and not messagebox.askyesno(
                        "Cadastro existente", f"Adicionar estas amostras e atualizar o perfil de {pessoa_nome}?"
                    ):
                        return None
                    validar_pendente(db, pendente, pessoa_nome)
                db.execute("INSERT INTO detalhes_pessoa (nome, apelido, relacao, observacoes) VALUES (?, ?, ?, ?) "
                           "ON CONFLICT(nome) DO UPDATE SET apelido=excluded.apelido, "
                           "relacao=excluded.relacao, observacoes=excluded.observacoes",
                           (pessoa_nome, apelido.get().strip(), relacao.get(),
                            observacoes.get("1.0", "end-1c").strip()))
                atribuir_modulos(db, pessoa_nome, modulos())
            return pessoa_nome

        def capturar():
            if not nome.get().strip():
                messagebox.showerror("Cadastro", "Informe o nome da pessoa antes de capturar.")
                return
            with banco_desktop() as db:
                cameras = db.execute(
                    "SELECT id, nome, fonte FROM cameras ORDER BY funcao <> 'Entrada', nome"
                ).fetchall()
            opcoes = {f'{c["nome"]} · {c["id"]}': c["id"] for c in cameras}
            if not any(c["fonte"] == "0" for c in cameras):
                opcoes["Webcam local · 0"] = 0
            janela = self.janela("Escolher câmera para captura")
            janela.transient(self.raiz)
            janela.grab_set()
            quadro = ttk.Frame(janela, padding=24)
            quadro.pack(fill="both", expand=True)
            escolhida = self.campo(quadro, "Câmera", next(iter(opcoes)), list(opcoes))

            def confirmar():
                pessoa_nome = salvar()
                if not pessoa_nome:
                    return
                processo = self.iniciar([str(PASTA / "desktop.pyw"), "--capturar-rosto",
                                         str(opcoes[escolhida.get()]), pessoa_nome])
                if processo is None:
                    return
                janela.destroy()

                def acompanhar():
                    if processo.poll() is None:
                        self.raiz.after(250, acompanhar)
                        return
                    if processo.returncode:
                        messagebox.showerror("Captura facial", "A captura foi interrompida. Confira a câmera selecionada.")
                    if form.winfo_exists():
                        self.pessoas(pessoa_nome)
                acompanhar()

            ttk.Button(quadro, text="Iniciar captura", command=confirmar).pack(anchor="w", pady=12)

        def excluir():
            if registro:
                if messagebox.askyesno("Excluir pendência", "Descartar as imagens deste cadastro?"):
                    with banco_desktop() as db:
                        excluir_pendente(db, pendente)
                    self.pessoas()
                return
            if messagebox.askyesno("Excluir pessoa", f"Excluir {selecionada}, suas amostras e seu perfil?"):
                with banco_desktop() as db:
                    excluir_pessoa(db, selecionada)
                self.pessoas()

        def atualizar_total(quantidade):
            if form.winfo_exists():
                contador_fotos.set(f"Amostras faciais: {quantidade}")
                ver_botao.configure(state="normal" if quantidade else "disabled")

        if registro:
            ver_botao = ttk.Button(botoes, text="Ver rostos", command=lambda: self.ver_fotos(
                "Amostras para revisão", "", pendente, atualizar_total),
                state="normal" if total else "disabled")
            ver_botao.grid(row=0, column=0, sticky="w", padx=(0, 6))
            ttk.Button(botoes, text="Validar e salvar", command=lambda: self.pessoas(n) if (n := salvar()) else None).grid(
                row=0, column=1, sticky="w")
            ttk.Button(botoes, text="Excluir", command=excluir).grid(row=1, column=0, sticky="w", pady=(3, 0))
            return
        ttk.Button(botoes, text="Capturar rosto", command=capturar).grid(row=0, column=0, sticky="w", padx=(0, 6))
        ttk.Button(botoes, text="Salvar", command=lambda: self.pessoas(n) if (n := salvar()) else None).grid(
            row=0, column=1, sticky="w")
        if selecionada:
            ver_botao = ttk.Button(botoes, text="Ver fotos", command=lambda: self.ver_fotos(
                f"Fotos de {selecionada}", selecionada, atualizada=atualizar_total),
                state="normal" if total else "disabled")
            ver_botao.grid(row=1, column=0, sticky="w", pady=(3, 0))
            ttk.Button(botoes, text="Excluir", command=excluir).grid(row=1, column=1, sticky="w", pady=(3, 0))

    def audio(self, dispositivo_id=None):
        if not self.administrador:
            return
        self.tela("Cadastro de áudio")
        lateral, form = self.colunas()
        with banco_desktop() as db:
            dispositivos = db.execute("SELECT * FROM dispositivos_audio ORDER BY tipo, nome").fetchall()
        atual = next((r for r in dispositivos if r["id"] == dispositivo_id), None)
        ttk.Button(lateral, text="Novo dispositivo", command=self.audio).pack(fill="x")
        for rotulo_tipo, chave in AUDIO_TIPOS.items():
            grupo = [item for item in dispositivos if item["tipo"] == chave]
            if grupo:
                ttk.Label(lateral, text=rotulo_tipo).pack(anchor="w", pady=(10, 2))
            for item in grupo:
                ttk.Button(lateral, text=item["nome"],
                           command=lambda i=item["id"]: self.audio(i)).pack(fill="x", pady=(3, 0))
        rotulo = next((texto for texto, chave in AUDIO_TIPOS.items() if atual and chave == atual["tipo"]), "Microfone")
        tipo = self.campo(form, "Tipo", rotulo, None if atual else tuple(AUDIO_TIPOS),
                          somente_leitura=bool(atual))
        nome = self.campo(form, "Nome para exibir nas câmeras", atual["nome"] if atual else "")
        dispositivo = self.campo(form, "Dispositivo do Windows", atual["dispositivo"] if atual else "")
        ativacao_painel = ttk.Frame(form)
        segundos_salvos = atual["ativacao_segundos"] if atual else None
        ativacao = self.campo(ativacao_painel, "Ativação do alto-falante (segundos)",
                             str(segundos_salvos) if segundos_salvos is not None else "")
        ttk.Label(ativacao_painel, text="Use o menor tempo que permite ouvir o início da fala, por exemplo 2,5. "
                  "Use 0 para desligar. Em branco, o Porteiro usa 2,5 segundos na entrada e 0 nas demais saídas.",
                  wraplength=650).pack(anchor="w", pady=4)

        def tempo_ativacao():
            valor = ativacao.get().strip().replace(",", ".")
            if not valor:
                return None
            try:
                segundos = float(valor)
            except ValueError:
                segundos = -1
            if not 0 <= segundos <= 10:
                raise ValueError("Informe de 0 a 10 segundos para ativar o alto-falante.")
            return segundos

        def testar_saida():
            try:
                segundos = tempo_ativacao()
            except ValueError as erro:
                messagebox.showerror("Áudio", str(erro))
                return
            hardware = dispositivo.get().strip()
            if not hardware:
                messagebox.showinfo("Áudio", "Selecione um alto-falante do Windows.")
                return
            self.tarefa(lambda: falar("Olá, olhe para a câmera, por favor.", hardware,
                                     ativacao_segundos=ATIVACAO_PADRAO_ENTRADA if segundos is None else segundos),
                        lambda sucesso: messagebox.showinfo("Áudio", "Teste concluído." if sucesso else "A saída não reproduziu o teste."))

        ttk.Button(ativacao_painel, text="Testar ativação e fala", command=testar_saida).pack(anchor="w", pady=4)

        def mostrar_ativacao(*_):
            if tipo.get() == "Alto-falante":
                ativacao_painel.pack(fill="x", before=botoes)
            else:
                ativacao_painel.pack_forget()

        def procurar():
            obter = microfones_windows if tipo.get() == "Microfone" else saidas_windows

            def mostrar(opcoes):
                janela = self.janela("Dispositivos de áudio do Windows")
                escolhido = self.campo(janela, "Dispositivo", dispositivo.get(), list(opcoes))

                def selecionar():
                    if escolhido.get() in opcoes:
                        dispositivo.set(escolhido.get())
                        janela.destroy()

                ttk.Button(janela, text="Selecionar", command=selecionar).pack(pady=8)
            self.tarefa(obter, mostrar)

        def salvar():
            chave = AUDIO_TIPOS[tipo.get()]
            alias, hardware = nome.get().strip(), dispositivo.get().strip()
            if not alias or not hardware:
                messagebox.showerror("Áudio", "Informe o nome e selecione um dispositivo do Windows.")
                return
            try:
                segundos = tempo_ativacao() if chave == "alto_falante" else None
                with banco_desktop() as db:
                    if atual:
                        db.execute("UPDATE dispositivos_audio SET nome=?, dispositivo=?, ativacao_segundos=? WHERE id=?",
                                   (alias, hardware, segundos, dispositivo_id))
                        db.execute(f"UPDATE cameras SET {chave} = ? WHERE {chave} = ?",
                                   (hardware, atual["dispositivo"]))
                        identificador = dispositivo_id
                    else:
                        identificador = db.execute(
                            "INSERT INTO dispositivos_audio (nome, tipo, dispositivo, ativacao_segundos) VALUES (?, ?, ?, ?)",
                            (alias, chave, hardware, segundos),
                        ).lastrowid
            except ValueError as erro:
                messagebox.showerror("Áudio", str(erro))
                return
            except sqlite3.IntegrityError:
                messagebox.showerror("Áudio", "O nome ou o dispositivo já foi cadastrado neste tipo.")
                return
            self.audio(identificador)

        def excluir():
            if atual is None or not messagebox.askyesno("Áudio", f'Excluir {atual["nome"]}?'):
                return
            chave = AUDIO_TIPOS[tipo.get()]
            with banco_desktop() as db:
                camera = db.execute(f"SELECT 1 FROM cameras WHERE {chave} = ?", (atual["dispositivo"],)).fetchone()
                ambiente = db.execute(f"SELECT 1 FROM ambientes WHERE {chave}_id = ?", (dispositivo_id,)).fetchone()
                if camera or ambiente:
                    messagebox.showerror("Áudio", "Remova o vínculo nas câmeras e nos ambientes antes de excluir.")
                    return
                db.execute("DELETE FROM dispositivos_audio WHERE id = ?", (dispositivo_id,))
            self.audio()

        botoes = ttk.Frame(form)
        botoes.pack(anchor="w", pady=12)
        ttk.Button(botoes, text="Escolher dispositivo do Windows", command=procurar).pack(side="left")
        ttk.Button(botoes, text="Salvar", command=salvar).pack(side="left", padx=6)
        ttk.Button(botoes, text="Excluir", command=excluir,
                   state="normal" if atual else "disabled").pack(side="left")
        tipo.trace_add("write", mostrar_ativacao)
        mostrar_ativacao()

    def testar_presenca(self, entidade):
        if not entidade_valida(entidade):
            messagebox.showerror("Sensor de presença", "Escolha um sensor ou informe binary_sensor.nome ou tuya.DEVICE_ID.")
            return
        textos = {True: "Presença detectada.", False: "Sem presença detectada.", None: "Sensor indisponível."}
        self.tarefa(lambda: consultar_sensor(entidade),
                    lambda estado: messagebox.showinfo("Sensor de presença", textos[estado]))

    def sensores(self, selecionado=""):
        if not self.administrador:
            return
        self.tela("Cadastro de sensores")
        try:
            _, cadastrados, dispositivos = ler_configuracao()
        except ValueError as erro:
            ttk.Label(self.corpo, text=str(erro), wraplength=700).pack(anchor="w")
            ttk.Button(self.corpo, text="Atualizar", command=self.sensores).pack(anchor="w", pady=8)
            return
        lateral, form = self.colunas()
        acoes = ttk.Frame(form)
        acoes.pack(side="bottom", fill="x", pady=(6, 0))
        abas = ttk.Notebook(form)
        abas.pack(fill="both", expand=True)
        cadastro = ttk.Frame(abas)
        instrucoes = ttk.Frame(abas)
        abas.add(cadastro, text="Configuração")
        abas.add(instrucoes, text="Como configurar e testar")
        form = self.painel_rolavel(cadastro)
        ajuda = self.painel_rolavel(instrucoes)
        ttk.Button(lateral, text="Atualizar lista", command=self.sensores).pack(fill="x")
        for identificador, config in cadastrados.items():
            rotulo = config.get("nome") or dispositivos.get(identificador, {}).get("name") or identificador
            ttk.Button(lateral, text=rotulo, command=lambda i=identificador: self.sensores(i)).pack(fill="x", pady=(5, 0))
        ttk.Label(form, text="Pareie o sensor no Smart Life com o hub usado pelo Porteiro. Depois atualize o snapshot "
                            "com o assistente TinyTuya e clique em Atualizar lista.",
                  wraplength=680).pack(anchor="w")
        ttk.Label(form, text=r".\.venv\Scripts\python.exe -m tinytuya wizard").pack(anchor="w", pady=(4, 8))
        candidatos = {i: d for i, d in dispositivos.items() if d.get("node_id")}
        rotulos = {f'{candidatos.get(i, {}).get("name") or "Sensor Tuya"} · {i}': i
                   for i in dict.fromkeys([*cadastrados, *candidatos])}
        atual = next((rotulo for rotulo, i in rotulos.items() if i == selecionado), "")
        escolha = self.campo(form, "Dispositivo Zigbee", atual, ["", *rotulos])
        nome = self.campo(form, "Nome para exibir nos ambientes")
        dp = self.campo(form, "DP de presença (número do ponto de dados que informa a ocupação, ex. 1)")
        positivos = self.campo(form, "Valores de presença (estados de ambiente ocupado, ex. presence, move)")
        negativos = self.campo(form, "Valores de ausência (estados de ambiente vazio, ex. none)")

        def carregar(*_):
            identificador = rotulos.get(escolha.get(), "")
            dispositivo = candidatos.get(identificador, {})
            config = cadastrados.get(identificador, {})
            dp_sugerido, positivo, negativo = sugestao_sensor(dispositivo)
            nome.set(config.get("nome", dispositivo.get("name", "")))
            dp.set(config.get("dp_presenca", dp_sugerido))
            positivos.set(", ".join(map(str, config.get("valores_presenca", [positivo]))))
            negativos.set(", ".join(map(str, config.get("valores_ausencia", [negativo]))))
            salvar_botao.configure(state="normal" if identificador else "disabled")
            testar_botao.configure(state="normal" if identificador in cadastrados else "disabled")

        def salvar():
            identificador = rotulos[escolha.get()]
            presenca = [valor.strip() for valor in positivos.get().split(",") if valor.strip()]
            ausencia = [valor.strip() for valor in negativos.get().split(",") if valor.strip()]
            try:
                salvar_sensor(identificador, nome.get().strip(), dp.get().strip(), presenca, ausencia)
            except (OSError, ValueError) as erro:
                messagebox.showerror("Sensores", str(erro))
                return
            self.sensores(identificador)
            messagebox.showinfo("Sensores", "Sensor salvo. Teste a leitura e selecione o sensor em Ambientes.")

        salvar_botao = ttk.Button(acoes, text="Salvar sensor", command=salvar)
        salvar_botao.pack(side="left")
        testar_botao = ttk.Button(acoes, text="Testar sensor salvo",
                                  command=lambda: self.testar_presenca(f"tuya.{rotulos[escolha.get()]}"))
        testar_botao.pack(side="left", padx=8)
        for instrucao in (
            "1. Selecione o dispositivo Zigbee e confira os valores sugeridos. O DP é um número. "
            "Use o ponto que informa a ocupação do ambiente. Nos radares da Entrada e da Sala, ele é o DP 1.",
            "2. Digite os valores enviados pelo sensor, separados por vírgula e sem aspas. "
            "Nos radares da Entrada e da Sala, presence e move indicam presença, e none indica ausência. "
            "Um sensor booleano pode usar true para presença e false para ausência.",
            "3. Salve e clique em Testar sensor salvo com alguém no ambiente. Em seguida, saia, aguarde a indicação "
            "de ausência no Smart Life e teste novamente. Se a mensagem mostrar somente o DP 9 nesses radares, "
            "o hub informou a distância. Mude a ocupação e repita o teste para receber o DP 1.",
            "4. Quando os dois testes derem certo, selecione o sensor em Ambientes e salve. "
            "Se o Porteiro estiver em operação, use Stop e Play para aplicar o vínculo.",
        ):
            texto = ttk.Label(ajuda, text=instrucao, wraplength=300, justify="left")
            texto.pack(fill="x", pady=4)
            texto.bind("<Configure>", lambda evento, label=texto:
                       label.configure(wraplength=max(1, evento.width)))
        escolha.trace_add("write", carregar)
        carregar()

    def ambientes(self, ambiente_id=None, editar_modos=False, posicao_modos=0, mensagem=""):
        self.tela("Cadastro de ambientes")
        lateral, form = self.colunas()
        with banco_desktop() as db:
            ambientes = listar_ambientes(db)
            cameras = db.execute("SELECT id, nome, ambiente_id FROM cameras ORDER BY nome").fetchall()
            dispositivos = db.execute("SELECT id, nome, tipo FROM dispositivos_audio ORDER BY nome").fetchall()
            perfis = [r[0] for r in db.execute("SELECT nome FROM momentos ORDER BY nome")]
        atual = next((a for a in ambientes if a["id"] == ambiente_id), None)
        perfis_ativos = json.loads(atual["perfis_json"]) if atual else []

        def escolher_perfis(pai):
            ttk.Label(pai, text="Perfis do ambiente").pack(anchor="w", pady=(8, 3))
            ttk.Label(pai, text="Marque os perfis que podem funcionar neste ambiente. Cada perfil segue seus dias e horários.",
                      wraplength=650).pack(anchor="w")
            return self.lista(pai, perfis, perfis_ativos)
        if self.administrador:
            ttk.Button(lateral, text="Novo ambiente", command=self.ambientes).pack(fill="x")
        for ambiente in ambientes:
            ttk.Button(lateral, text=ambiente["nome"], command=lambda i=ambiente["id"]: self.ambientes(i)).pack(
                fill="x", pady=(5, 0)
            )
        if not self.administrador:
            if not atual:
                ttk.Label(form, text="Selecione um ambiente.").pack(anchor="w")
                return
            perfis_marcados = escolher_perfis(form)
            recebe = tk.BooleanVar(value=bool(atual["recebe_avisos"]))
            ttk.Checkbutton(form, text="Receber avisos da entrada neste alto-falante", variable=recebe).pack(
                anchor="w", pady=8)

            def salvar_preferencias():
                with banco_desktop() as db:
                    db.execute("BEGIN IMMEDIATE")
                    ambiente = db.execute("SELECT alto_falante_id FROM ambientes WHERE id=?", (ambiente_id,)).fetchone()
                    if not ambiente:
                        return
                    if recebe.get() and ambiente["alto_falante_id"] is None:
                        messagebox.showerror("Ambientes", "Peça ao administrador para vincular um alto-falante.")
                        return
                    salvar_perfis_ambiente(db, ambiente_id, perfis_marcados())
                    db.execute("UPDATE ambientes SET recebe_avisos=? WHERE id=?",
                               (int(recebe.get()), ambiente_id))
                self.ambientes(ambiente_id)

            ttk.Button(form, text="Salvar", command=salvar_preferencias).pack(anchor="w")
            return
        botoes = ttk.Frame(form)
        botoes.pack(side="bottom", fill="x", pady=(8, 0))
        abas = ttk.Notebook(form)
        abas.pack(fill="both", expand=True)
        aba_configuracao = ttk.Frame(abas)
        modos_painel = ttk.Frame(abas, padding=12)
        abas.add(aba_configuracao, text="Configuração")
        abas.add(modos_painel, text="Modos e prioridades")
        configuracao = self.painel_rolavel(aba_configuracao)
        if editar_modos:
            abas.select(modos_painel)
        ttk.Button(configuracao, text="Editar modos e prioridades",
                   command=lambda: abas.select(modos_painel)).pack(anchor="w")
        nome = self.campo(configuracao, "Nome do ambiente", atual["nome"] if atual else "")
        perfis_marcados = escolher_perfis(configuracao)

        def dispositivo(rotulo, tipo):
            opcoes = {"Sem vínculo": None}
            opcoes.update({f'{r["nome"]} · {r["id"]}': r["id"] for r in dispositivos if r["tipo"] == tipo})
            atual_id = atual[f"{tipo}_id"] if atual else None
            selecionado = next((nome for nome, i in opcoes.items() if i == atual_id), "Sem vínculo")
            escolha = self.campo(configuracao, rotulo, selecionado, list(opcoes))
            return lambda: opcoes[escolha.get()]

        microfone = dispositivo("Microfone do ambiente", "microfone")
        alto = dispositivo("Alto-falante do ambiente", "alto_falante")
        try:
            _, sensores_tuya, _ = ler_configuracao()
        except ValueError:
            sensores_tuya = {}
        opcoes_sensores = {f'{c.get("nome") or "Sensor Tuya"} · {i}': f"tuya.{i}" for i, c in sensores_tuya.items()}
        anterior = atual["sensor_entidade"] if atual else ""
        rotulo = next((r for r, entidade in opcoes_sensores.items() if entidade == anterior), anterior)
        ttk.Label(configuracao, text="Sensor de presença").pack(anchor="w", pady=(8, 3))
        sensor = tk.StringVar(value=rotulo)
        ttk.Combobox(configuracao, textvariable=sensor, values=["", *opcoes_sensores]).pack(fill="x")
        ttk.Label(configuracao, text="Selecione um sensor cadastrado em Sensores ou informe binary_sensor.nome "
                  "para Home Assistant. Teste com o ambiente ocupado e vazio.",
                  wraplength=650).pack(anchor="w", pady=(4, 0))

        def entidade_sensor():
            valor = sensor.get().strip()
            return opcoes_sensores.get(valor, valor)

        ttk.Button(configuracao, text="Testar sensor",
                   command=lambda: self.testar_presenca(entidade_sensor())).pack(anchor="w", pady=(4, 0))
        recebe = tk.BooleanVar(value=not atual or bool(atual["recebe_avisos"]))
        ttk.Checkbutton(configuracao, text="Receber avisos da entrada neste alto-falante", variable=recebe).pack(
            anchor="w", pady=8
        )
        ttk.Label(configuracao, text="Câmeras do ambiente").pack(anchor="w")
        rotulos_camera = {f'{c["nome"]} · {c["id"]}': c for c in cameras}
        vinculadas = [rotulo for rotulo, c in rotulos_camera.items() if atual and c["ambiente_id"] == ambiente_id]
        escolhidas = self.lista(configuracao, list(rotulos_camera), vinculadas)
        _, catalogo = ler_modulos()
        marcados = set(json.loads(atual["modulos_json"])) if atual else set()
        prioridades = json.loads(atual["prioridades_json"]) if atual else {}
        ttk.Label(modos_painel, text="Marque os modos e ajuste as prioridades de 0 a 100. "
                                   "Na entrada, os modos aguardam todo o atendimento.",
                  wraplength=650).pack(anchor="w", pady=(0, 8))
        canvas = tk.Canvas(modos_painel, bg=FUNDO, highlightthickness=0)
        barra = ttk.Scrollbar(modos_painel, orient="vertical", command=canvas.yview)
        barra.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=barra.set)
        grade = ttk.Frame(canvas, padding=(0, 0, 12, 0))
        janela_grade = canvas.create_window(0, 0, window=grade, anchor="nw")
        grade.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda evento: canvas.itemconfigure(janela_grade, width=evento.width))
        if editar_modos:
            canvas.after_idle(canvas.yview_moveto, posicao_modos)
        grade.columnconfigure(0, weight=1)
        ttk.Label(grade, text="Atendimento e modos").grid(row=0, column=0, sticky="w")
        ttk.Label(grade, text="Prioridade").grid(row=0, column=1)
        def rolar(evento):
            canvas.yview_scroll(-int(evento.delta / 120), "units")

        for widget in (canvas, grade, barra):
            widget.bind("<MouseWheel>", rolar)
        campos_prioridade = {}
        for linha, (chave, texto, padrao) in enumerate((
            ("aviso", "Aviso de visitante na porta", PRIORIDADE_AVISO),
        ), 1):
            ttk.Label(grade, text=texto).grid(row=linha, column=0, sticky="w")
            var = tk.StringVar(value=str(prioridades.get(chave, padrao)))
            ttk.Spinbox(grade, from_=0, to=100, width=8, textvariable=var).grid(row=linha, column=1, padx=10, pady=2)
            campos_prioridade[chave] = var
        modos = {}
        for linha, modo in enumerate(catalogo, 3):
            marcado = tk.BooleanVar(value=modo in marcados)
            valor = tk.StringVar(value=str(prioridades.get("modos", {}).get(modo, PRIORIDADE_MODO)))
            caixa = ttk.Checkbutton(grade, text=modo, variable=marcado)
            caixa.grid(row=linha, column=0, sticky="w", pady=2)
            caixa.bind("<MouseWheel>", rolar)
            ttk.Spinbox(grade, from_=0, to=100, width=8, textvariable=valor).grid(row=linha, column=1, padx=10, pady=2)
            modos[modo] = (marcado, valor)

        def salvar():
            if not nome.get().strip():
                messagebox.showerror("Ambientes", "Informe o nome do ambiente.")
                return
            if recebe.get() and alto() is None:
                messagebox.showerror("Ambientes", "Vincule um alto-falante ou desmarque Receber avisos.")
                return
            entidade = entidade_sensor()
            if entidade and not entidade_valida(entidade):
                messagebox.showerror("Ambientes", "Informe binary_sensor.nome ou tuya.DEVICE_ID.")
                return
            selecionadas = [rotulos_camera[r] for r in escolhidas()]
            modos_ativos = [modo for modo, (marcado, _) in modos.items() if marcado.get()]
            try:
                valores = {chave: int(var.get()) for chave, var in campos_prioridade.items()}
                valores_modos = {modo: int(modos[modo][1].get()) for modo in modos_ativos}
                if any(not 0 <= valor <= 100 for valor in (*valores.values(), *valores_modos.values())):
                    raise ValueError
            except ValueError:
                messagebox.showerror("Ambientes", "Informe prioridades inteiras de 0 a 100.")
                return
            valores["modos"] = {m: valor for m, valor in prioridades.get("modos", {}).items() if m in modos}
            valores["modos"].update(valores_modos)
            if any(c["ambiente_id"] not in (None, ambiente_id) for c in selecionadas):
                if not messagebox.askyesno("Ambientes", "Mover as câmeras selecionadas dos ambientes anteriores?"):
                    return
            try:
                with banco_desktop() as db:
                    novo = salvar_ambiente(db, ambiente_id, nome.get().strip(), microfone(), alto(),
                                           recebe.get(), modos_ativos, [c["id"] for c in selecionadas], entidade,
                                           perfis_marcados(), valores)
            except sqlite3.IntegrityError:
                messagebox.showerror("Ambientes", "Já existe um ambiente com esse nome.")
                return
            aviso_salvo = "Ambiente atualizado." if atual else "Ambiente criado."
            self.ambientes(novo, editar_modos=abas.select() == str(modos_painel), posicao_modos=canvas.yview()[0],
                           mensagem=aviso_salvo + " Use Stop e Play se a operação estiver ativa.")

        def excluir():
            if messagebox.askyesno("Ambientes", f'Excluir {atual["nome"]} e desvincular suas câmeras?'):
                with banco_desktop() as db:
                    excluir_ambiente(db, ambiente_id)
                self.ambientes()

        ttk.Button(botoes, text="Salvar alterações" if atual else "Salvar ambiente", command=salvar).pack(side="left")
        ttk.Button(botoes, text="Excluir", command=excluir,
                   state="normal" if atual else "disabled").pack(side="left", padx=6)
        ttk.Label(botoes, text=mensagem, wraplength=420).pack(side="left", padx=6)

    def cameras(self, camera_id=None):
        if not self.administrador:
            return
        self.tela("Cadastro de câmeras")
        lateral, form = self.colunas()
        with banco_desktop() as db:
            cameras = db.execute("SELECT * FROM cameras ORDER BY nome").fetchall()
            dispositivos = db.execute("SELECT * FROM dispositivos_audio ORDER BY nome").fetchall()
            ambientes = listar_ambientes(db)
        atual = next((r for r in cameras if r["id"] == camera_id), None)
        ttk.Button(lateral, text="Nova câmera", command=self.cameras).pack(fill="x")
        for registro in cameras:
            ttk.Button(lateral, text=registro["nome"],
                       command=lambda r=registro: self.cameras(r["id"])).pack(fill="x", pady=(5, 0))
        acoes = ttk.Frame(form)
        acoes.pack(side="bottom", fill="x", pady=(6, 0))
        abas = ttk.Notebook(form)
        abas.pack(fill="both", expand=True)
        paineis = []
        for titulo in ("Vídeo", "Áudio", "Motores ONVIF"):
            aba = ttk.Frame(abas)
            abas.add(aba, text=titulo)
            paineis.append(self.painel_rolavel(aba))
        video, audio, motores = paineis
        nome = self.campo(video, "Nome", atual["nome"] if atual else "")
        fonte_salva = atual["fonte"] if atual else "0"
        fontes_usb = {"Câmera do Windows cadastrada": fonte_salva} if fonte_salva.startswith(FONTE_WINDOWS) else {}
        fonte = self.campo(video, "Fonte de vídeo (Windows, RTSP ou índice)", next(iter(fontes_usb), fonte_salva))

        def fonte_selecionada():
            valor = fonte.get().strip()
            return fontes_usb.get(valor, valor)

        def procurar_camera():
            def mostrar(opcoes):
                if not video.winfo_exists():
                    return
                if not opcoes:
                    messagebox.showinfo("Câmeras do Windows", "Nenhuma câmera foi encontrada.")
                    return
                janela = self.janela("Câmeras do Windows")
                selecionada = next((nome for nome, (caminho, _) in opcoes.items()
                                    if caminho == fonte_selecionada()), next(iter(opcoes)))
                escolha = self.campo(janela, "Dispositivo de vídeo", selecionada, list(opcoes))

                def selecionar():
                    rotulo = escolha.get()
                    fontes_usb[rotulo] = opcoes[rotulo][0]
                    fonte.set(rotulo)
                    janela.destroy()

                ttk.Button(janela, text="Selecionar", command=selecionar).pack(pady=8)
            self.tarefa(cameras_windows, mostrar)

        ttk.Button(video, text="Escolher câmera do Windows", command=procurar_camera).pack(anchor="w", pady=(4, 0))
        funcao = self.campo(video, "Função", atual["funcao"] if atual else FUNCOES[0], FUNCOES)
        automatico = tk.BooleanVar(value=bool(atual and atual["cadastro_automatico"]))
        ttk.Checkbutton(video, text="Permitir cadastro automático na entrada",
                        variable=automatico).pack(anchor="w", pady=8)
        nivel = atual["sensibilidade"] if atual else "Conservadora"
        sensibilidade = tk.StringVar(value=nivel if nivel in SENSIBILIDADES else "Conservadora")
        opcoes_sensibilidade = ttk.LabelFrame(video, text="Sensibilidade da detecção", padding=8)
        opcoes_sensibilidade.pack(fill="x")
        caixas_sensibilidade = {opcao: tk.BooleanVar(value=opcao == sensibilidade.get()) for opcao in SENSIBILIDADES}

        def marcar_sensibilidade(opcao):
            sensibilidade.set(opcao)
            for outro, marcada in caixas_sensibilidade.items():
                marcada.set(outro == opcao)

        for opcao, marcada in caixas_sensibilidade.items():
            ttk.Checkbutton(opcoes_sensibilidade, text=opcao, variable=marcada,
                            command=lambda opcao=opcao: marcar_sensibilidade(opcao)).pack(anchor="w")
        area_previa = ttk.Frame(video)
        area_previa.pack(fill="both", expand=True, pady=8)
        imagem = ttk.Label(area_previa, text="Prévia da câmera", anchor="center")
        imagem.pack(side="left", fill="both", expand=True)
        ambiente = next((r for r in ambientes if atual and atual["ambiente_id"] == r["id"]), None)

        def vinculo(rotulo, chave):
            opcao_padrao = f'Usar do ambiente ({ambiente["nome"]})' if ambiente and ambiente[chave] else AUDIO_PADRAO
            opcoes = {opcao_padrao: ""}
            for item in dispositivos:
                if item["tipo"] == chave:
                    opcoes[f'{item["nome"]} · {item["id"]}'] = item["dispositivo"]
            hardware = atual[chave] if atual else ""
            if hardware and hardware not in opcoes.values():
                opcoes["Dispositivo anterior"] = hardware
            selecionado = next(nome for nome, valor in opcoes.items() if valor == hardware)
            var = self.campo(audio, rotulo, selecionado, list(opcoes))
            return lambda efetivo=False: opcoes[var.get()] or (
                ambiente[chave] if efetivo and ambiente and ambiente[chave] else ""
            )

        microfone = vinculo("Microfone vinculado", "microfone")
        alto = vinculo("Alto-falante vinculado", "alto_falante")
        mic_interno = tk.BooleanVar(value=bool(atual and atual["microfone_interno"]))
        alto_interno = tk.BooleanVar(value=bool(atual and atual["alto_falante_interno"]))
        ttk.Checkbutton(audio, text="Usar microfone interno pelo RTSP, se disponível",
                        variable=mic_interno).pack(anchor="w", pady=(12, 0))
        ttk.Checkbutton(audio, text="Reservar alto-falante interno (envio remoto indisponível)",
                        variable=alto_interno).pack(anchor="w")
        teste_audio = tk.StringVar()
        ttk.Label(audio, textvariable=teste_audio).pack(anchor="w", pady=5)
        ttk.Button(audio, text="Testar alto-falante",
                   command=lambda: self.tarefa(
                       lambda saida=alto(True): falar("Teste de áudio do Porteiro Inteligente.", saida),
                       lambda ok: teste_audio.set("Frase reproduzida." if ok else "A saída do Windows não reproduziu a frase."),
                   )).pack(anchor="w")

        ttk.Button(audio, text="Abrir cadastro de áudio", command=self.audio).pack(anchor="w", pady=4)

        audio_teste = None

        def liberar_teste():
            if audio.winfo_exists():
                botao_teste.configure(state="normal")
                botao_ouvir.configure(state="normal" if audio_teste else "disabled")

        def testar_microfone():
            nonlocal audio_teste
            protocolo = fonte.get().strip()
            if mic_interno.get() and not protocolo.startswith("rtsp://"):
                messagebox.showerror("Microfone", "Informe a fonte RTSP para o microfone interno.")
                return
            entrada = microfone(True)
            rtsp = protocolo if mic_interno.get() else None
            audio_teste = None
            botao_teste.configure(state="disabled")
            botao_ouvir.configure(state="disabled")
            teste_audio.set("Gravando amostra de teste…")

            def gravado(amostra):
                nonlocal audio_teste
                if audio.winfo_exists():
                    audio_teste = amostra
                    teste_audio.set("Teste gravado. Clique em Ouvir teste.")
                    liberar_teste()

            def falha_gravacao():
                teste_audio.set("Falha ao gravar o teste.")
                liberar_teste()

            self.tarefa(lambda: gravar_voz(entrada, rtsp, segundos=2), gravado, falha_gravacao)

        def ouvir_teste():
            amostra = audio_teste
            if amostra is None:
                return
            botao_teste.configure(state="disabled")
            botao_ouvir.configure(state="disabled")
            teste_audio.set("Reproduzindo pelo alto-falante padrão do Windows…")

            def terminou(mensagem):
                teste_audio.set(mensagem)
                liberar_teste()

            self.tarefa(lambda: winsound.PlaySound(amostra, winsound.SND_MEMORY),
                        lambda _: terminou("Reprodução concluída."),
                        lambda: terminou("Falha ao reproduzir o teste."))

        controles_audio = ttk.Frame(audio)
        controles_audio.pack(anchor="w", pady=4)
        botao_teste = ttk.Button(controles_audio, text="Testar microfone", command=testar_microfone)
        botao_teste.pack(side="left", padx=(0, 6))
        botao_ouvir = ttk.Button(controles_audio, text="Ouvir teste", command=ouvir_teste, state="disabled")
        botao_ouvir.pack(side="left")

        ptz = tk.BooleanVar(value=bool(atual and atual["ptz"]))
        ttk.Checkbutton(motores, text="Habilitar controle de movimento ONVIF", variable=ptz).pack(anchor="w")
        host = self.campo(motores, "Endereço ONVIF", atual["onvif_host"] if atual else "")
        porta = self.campo(motores, "Porta ONVIF", atual["onvif_porta"] if atual else "80")
        usuario = self.campo(motores, "Usuário ONVIF", atual["onvif_usuario"] if atual else "")
        ttk.Label(motores, text="Senha ONVIF").pack(anchor="w", pady=(8, 3))
        senha = tk.StringVar(value=atual["onvif_senha"] if atual else "")
        ttk.Entry(motores, textvariable=senha, show="*").pack(fill="x")

        def mover(x, y):
            if not ptz.get() or not host.get().strip() or not porta.get().isdecimal():
                messagebox.showerror("ONVIF", "Habilite o controle e informe o endereço e a porta ONVIF.")
                return
            dados = (host.get().strip(), int(porta.get()), usuario.get(), senha.get(), x, y)
            self.tarefa(lambda: mover_onvif(*dados), lambda _: None)

        direcoes = ttk.LabelFrame(area_previa, text="Direção ONVIF", padding=8)
        direcoes.pack(side="right", anchor="center", padx=(10, 0))
        for rotulo, x, y, linha, coluna in (
            ("↑", 0, .35, 0, 1), ("←", -.35, 0, 1, 0), ("→", .35, 0, 1, 2), ("↓", 0, -.35, 2, 1),
        ):
            ttk.Button(direcoes, text=rotulo, width=4, command=lambda x=x, y=y: mover(x, y)).grid(
                row=linha, column=coluna)

        def atualizar(previa):
            if self.previa is not previa:
                return
            if previa.erro:
                imagem.configure(text=previa.erro, image="")
                return
            quadro = previa.quadro
            if quadro is not None:
                rgb = Image.fromarray(cv2.cvtColor(quadro, cv2.COLOR_BGR2RGB))
                rgb.thumbnail((max(1, min(480, area_previa.winfo_width() - direcoes.winfo_width() - 10)), 280))
                imagem.foto = ImageTk.PhotoImage(rgb)
                imagem.configure(image=imagem.foto, text="")
            self.raiz.after(45, atualizar, previa)

        def testar():
            if self.servico_ativo() or (self.processo and self.processo.poll() is None):
                messagebox.showinfo("Câmera em uso", "Use Stop na Home ou feche a captura com Q.")
                return
            if not fonte_selecionada():
                messagebox.showerror("Câmera", "Informe a fonte de vídeo.")
                return
            self.parar_previa()
            imagem.configure(text="Conectando à câmera…", image="")
            self.previa = Captura(fonte_camera(fonte_selecionada()))
            atualizar(self.previa)

        def salvar():
            if not porta.get().isdecimal() or not 1 <= int(porta.get()) <= 65535:
                messagebox.showerror("Câmera", "Informe uma porta ONVIF de 1 a 65535.")
                return
            dados = (nome.get().strip(), fonte_selecionada(), funcao.get(), int(automatico.get()),
                     microfone(), alto(), int(mic_interno.get()), int(alto_interno.get()),
                     int(ptz.get()), host.get().strip(), int(porta.get()), usuario.get(), senha.get(), sensibilidade.get())
            if not all(dados[:3]):
                messagebox.showerror("Câmera", "Preencha nome, fonte e função.")
                return
            if mic_interno.get() and not dados[1].startswith("rtsp://"):
                messagebox.showerror("Câmera", "O microfone interno de rede precisa de uma fonte RTSP.")
                return
            with banco_desktop() as db:
                duplicada = db.execute("SELECT 1 FROM cameras WHERE fonte = ? AND id IS NOT ?",
                                       (dados[1], camera_id)).fetchone()
                if duplicada:
                    messagebox.showerror("Câmera", "Já existe uma câmera cadastrada com essa fonte.")
                    return
                if atual:
                    db.execute("UPDATE cameras SET nome=?, fonte=?, funcao=?, cadastro_automatico=?, "
                               "microfone=?, alto_falante=?, microfone_interno=?, alto_falante_interno=?, "
                               "ptz=?, onvif_host=?, onvif_porta=?, onvif_usuario=?, onvif_senha=?, sensibilidade=? WHERE id=?",
                               (*dados, camera_id))
                    novo_id = camera_id
                else:
                    novo_id = db.execute("INSERT INTO cameras (nome, fonte, funcao, cadastro_automatico, "
                                         "microfone, alto_falante, microfone_interno, alto_falante_interno, "
                                         "ptz, onvif_host, onvif_porta, onvif_usuario, onvif_senha, sensibilidade) "
                                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", dados).lastrowid
            self.cameras(novo_id)

        def excluir():
            if messagebox.askyesno("Excluir câmera", f'Excluir {atual["nome"]}?'):
                with banco_desktop() as db:
                    db.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))
                self.cameras()

        ttk.Button(acoes, text="Testar vídeo", command=testar).pack(side="left", padx=(0, 8))
        ttk.Button(acoes, text="Salvar", command=salvar).pack(side="left")
        if atual:
            ttk.Button(acoes, text="Excluir", command=excluir).pack(side="left", padx=8)

    def perfis(self, selecionado=""):
        self.tela("Perfis da casa")
        lateral, form = self.colunas()
        with banco_desktop() as db:
            momentos = db.execute("SELECT * FROM momentos ORDER BY nome").fetchall()
        atual = next((r for r in momentos if r["nome"] == selecionado), None)
        if self.administrador:
            ttk.Button(lateral, text="Novo perfil", command=self.perfis).pack(fill="x")
        for registro in momentos:
            ttk.Button(lateral, text=registro["nome"],
                       command=lambda r=registro: self.perfis(r["nome"])).pack(fill="x", pady=(5, 0))
        if not self.administrador and not atual:
            ttk.Label(form, text="Selecione um perfil.").pack(anchor="w")
            return
        acoes = ttk.Frame(form)
        acoes.pack(side="bottom", fill="x", pady=(6, 0))
        nome = self.campo(form, "Nome do perfil", selecionado, somente_leitura=bool(selecionado))
        descricao = self.campo(form, "Descrição", atual["descricao"] if atual else "",
                               somente_leitura=not self.administrador)
        horario = ttk.LabelFrame(form, text="Horário de funcionamento", padding=8)
        horario.pack(fill="x", pady=(8, 0))
        inicio = tk.StringVar(value=atual["hora_inicio"] if atual else "00:00")
        fim = tk.StringVar(value=atual["hora_fim"] if atual else "00:00")
        for coluna, (rotulo, campo) in enumerate((("Início", inicio), ("Fim", fim))):
            ttk.Label(horario, text=rotulo).grid(row=0, column=coluna * 2, sticky="w")
            ttk.Entry(horario, textvariable=campo, width=7).grid(row=0, column=coluna * 2 + 1, padx=(4, 12))
        ttk.Label(horario, text="HH:MM · horários iguais: dia inteiro").grid(row=1, column=0, columnspan=7, sticky="w")
        dias_salvos = set(json.loads(atual["dias_json"])) if atual else set(range(7))
        audivel = tk.BooleanVar(value=not atual or bool(atual["audivel"]))
        dias = []
        for dia, rotulo in enumerate(("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")):
            marcado = tk.BooleanVar(value=dia in dias_salvos)
            ttk.Checkbutton(horario, text=rotulo, variable=marcado).grid(row=2, column=dia, sticky="w", padx=3)
            dias.append(marcado)
        ttk.Checkbutton(horario, text="Permitir áudio", variable=audivel,
                        state="normal" if self.administrador else "disabled").grid(
            row=3, column=0, columnspan=7, sticky="w", pady=(4, 0))
        intervalo_padrao, catalogo = ler_modulos()
        segundos_atuais = atual["intervalo_segundos"] if atual and atual["intervalo_segundos"] is not None else intervalo_padrao
        ativos = set(json.loads(atual["modulos_json"])) if atual else set()
        definidos = json.loads(atual["intervalos_json"]) if atual else {}
        ttk.Label(form, text="Modos e intervalos deste perfil").pack(anchor="w", pady=(12, 0))
        area = ttk.Frame(form)
        area.pack(fill="both", expand=True, pady=8)
        canvas = tk.Canvas(area, bg=FUNDO, highlightthickness=0, width=1, height=1)
        barras = ttk.Scrollbar(area, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=barras.set)
        barras.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        grade = ttk.Frame(canvas)
        janela_grade = canvas.create_window(0, 0, window=grade, anchor="nw")
        grade.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(janela_grade, width=e.width))
        grade.columnconfigure(0, weight=1)
        ttk.Label(grade, text="Modo").grid(row=0, column=0, sticky="w")
        ttk.Label(grade, text="Intervalo (minutos)").grid(row=0, column=1, sticky="e", padx=8)
        campos = {}
        for linha, modo in enumerate(catalogo, 1):
            marcado = tk.BooleanVar(value=modo in ativos)
            minutos = tk.StringVar(value=f"{definidos.get(modo, segundos_atuais) / 60:.12g}".replace(".", ","))
            ttk.Checkbutton(grade, text=modo, variable=marcado).grid(row=linha, column=0, sticky="w", pady=3)
            entrada = ttk.Entry(grade, textvariable=minutos, width=10)
            entrada.grid(row=linha, column=1, sticky="e", padx=8, pady=3)
            entrada.configure(state="normal" if self.administrador and marcado.get() else "disabled")
            if self.administrador:
                marcado.trace_add("write", lambda *_, e=entrada, var=marcado:
                                 e.configure(state="normal" if var.get() else "disabled"))
            campos[modo] = (marcado, minutos)

        def salvar():
            chave = nome.get().strip()
            if not chave:
                messagebox.showerror("Perfil", "Informe o nome do perfil.")
                return
            try:
                horas = [datetime.strptime(var.get().strip(), "%H:%M").strftime("%H:%M") for var in (inicio, fim)]
            except ValueError:
                messagebox.showerror("Perfil", "Digite os horários no formato HH:MM.")
                return
            dias_json = json.dumps([i for i, var in enumerate(dias) if var.get()])
            if not self.administrador:
                modos_json = json.dumps([modo for modo, (marcado, _) in campos.items() if marcado.get()],
                                        ensure_ascii=False)
                with banco_desktop() as db:
                    db.execute("UPDATE momentos SET modulos_json=?, dias_json=?, hora_inicio=?, hora_fim=? WHERE nome=?",
                               (modos_json, dias_json, *horas, selecionado))
                self.perfis(selecionado)
                return
            intervalos = {}
            for modo, (marcado, minutos) in campos.items():
                if marcado.get():
                    try:
                        segundos = float(minutos.get().strip().replace(",", ".")) * 60
                        if not math.isfinite(segundos) or segundos <= 0:
                            raise ValueError
                    except ValueError:
                        messagebox.showerror("Perfil", f"Informe um intervalo positivo em minutos para {modo}.")
                        return
                    intervalos[modo] = segundos
            with banco_desktop() as db:
                db.execute("""INSERT INTO momentos (nome, descricao, modulos_json, intervalos_json,
                           dias_json, hora_inicio, hora_fim, audivel) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                           ON CONFLICT(nome) DO UPDATE SET descricao=excluded.descricao,
                           modulos_json=excluded.modulos_json, intervalos_json=excluded.intervalos_json,
                           dias_json=excluded.dias_json, hora_inicio=excluded.hora_inicio,
                           hora_fim=excluded.hora_fim, audivel=excluded.audivel""",
                           (chave, descricao.get().strip(), json.dumps(list(intervalos), ensure_ascii=False),
                            json.dumps(intervalos, ensure_ascii=False),
                            dias_json, *horas, int(audivel.get())))
            self.perfis(chave)

        def excluir():
            if messagebox.askyesno("Excluir perfil", f"Excluir {selecionado}?"):
                with banco_desktop() as db:
                    excluir_momento(db, selecionado)
                self.perfis()
        ttk.Button(acoes, text="Salvar", command=salvar).pack(side="left")
        if atual and self.administrador:
            ttk.Button(acoes, text="Excluir", command=excluir).pack(side="left", padx=8)

    def modulos(self, selecionado=""):
        if not self.administrador:
            return
        self.tela("Modos e frases")
        lateral, form = self.colunas()
        dados = json.loads(ARQUIVO.read_text(encoding="utf-8-sig"))
        catalogo = dados["modulos"]
        atual = catalogo.get(selecionado, {})
        _, frases_por_modo = ler_modulos()
        ttk.Button(lateral, text="Novo modo", command=self.modulos).pack(fill="x")
        ttk.Label(lateral, text="Selecione um modo para editar").pack(anchor="w", pady=(6, 0))
        lista = ttk.Frame(lateral)
        lista.pack(fill="both", expand=True)
        escolhas = tk.Listbox(lista, exportselection=False, width=24)
        barra = ttk.Scrollbar(lista, orient="vertical", command=escolhas.yview)
        barra.pack(side="right", fill="y")
        escolhas.configure(yscrollcommand=barra.set)
        escolhas.pack(side="left", fill="both", expand=True)
        for modulo in catalogo:
            escolhas.insert("end", modulo)
        if selecionado in catalogo:
            indice = list(catalogo).index(selecionado)
            escolhas.selection_set(indice)
            escolhas.see(indice)
        escolhas.bind("<<ListboxSelect>>", lambda _: self.modulos(escolhas.get(escolhas.curselection()[0])) if escolhas.curselection() else None)
        nome = self.campo(form, "Nome do modo", selecionado, somente_leitura=bool(selecionado))
        ttk.Label(form, text="Frases").pack(anchor="w", pady=(8, 2))
        ttk.Label(form, text="Uma frase por linha. Use {nome}, {observação}, {histórico última data} "
                             "ou {histórico interação frase} para personalizar.",
                  wraplength=650).pack(anchor="w", pady=(0, 8))
        acoes = ttk.Frame(form)
        acoes.pack(side="bottom", anchor="w", pady=(6, 0))
        area_editor = ttk.Frame(form)
        area_editor.pack(fill="both", expand=True)
        editor = tk.Text(area_editor, width=1, height=4, wrap="word", font=("Segoe UI", 11))
        barra_editor = ttk.Scrollbar(area_editor, orient="vertical", command=editor.yview)
        editor.configure(yscrollcommand=barra_editor.set)
        barra_editor.pack(side="right", fill="y")
        editor.insert("1.0", "\n".join(frases_por_modo.get(selecionado, [])))
        editor.pack(side="left", fill="both", expand=True)

        def salvar():
            chave = nome.get().strip()
            frases = [linha.strip() for linha in editor.get("1.0", "end").splitlines() if linha.strip()]
            if not chave or not frases:
                messagebox.showerror("Modo", "Informe o nome e pelo menos uma frase.")
                return
            if chave in catalogo and chave != selecionado:
                messagebox.showerror("Modo", "Já existe um modo com esse nome.")
                return
            catalogo[chave] = {"frases": frases}
            if "modos" in atual:
                catalogo[chave]["modos"] = atual["modos"]
            salvar_catalogo(dados)
            self.modulos(chave)

        def excluir():
            if messagebox.askyesno("Excluir modo", f"Excluir {selecionado} dos cadastros e perfis da casa?"):
                del catalogo[selecionado]
                with banco_desktop() as db:
                    for pessoa, modulos in ler_perfis(db).items():
                        if selecionado in modulos:
                            atribuir_modulos(db, pessoa, [m for m in modulos if m != selecionado])
                    for momento, selecionados, definidos in db.execute(
                        "SELECT nome, modulos_json, intervalos_json FROM momentos"
                    ).fetchall():
                        modulos = json.loads(selecionados)
                        if selecionado in modulos:
                            intervalos = json.loads(definidos)
                            intervalos.pop(selecionado, None)
                            db.execute("UPDATE momentos SET modulos_json = ?, intervalos_json = ? WHERE nome = ?",
                                       (json.dumps([m for m in modulos if m != selecionado], ensure_ascii=False),
                                        json.dumps(intervalos, ensure_ascii=False), momento))
                    for ambiente_id, selecionados in db.execute("SELECT id, modulos_json FROM ambientes").fetchall():
                        modulos = json.loads(selecionados)
                        if selecionado in modulos:
                            db.execute("UPDATE ambientes SET modulos_json = ? WHERE id = ?",
                                       (json.dumps([m for m in modulos if m != selecionado], ensure_ascii=False), ambiente_id))
                    salvar_catalogo(dados)
                self.modulos()
        ttk.Button(acoes, text="Salvar alterações" if selecionado else "Salvar modo", command=salvar).pack(side="left")
        if selecionado:
            ttk.Button(acoes, text="Excluir", command=excluir).pack(side="left", padx=8)

    @staticmethod
    def valores_interacao(evento, ao_vivo=False):
        momento = datetime.fromisoformat(evento["momento_utc"]).astimezone()
        if ao_vivo:
            inicio = (momento.strftime("%H:%M:%S"), evento["estado"])
        else:
            inicio = (momento.strftime("%d/%m/%Y"), momento.strftime("%H:%M:%S"), evento["ambiente"])
        estado = () if ao_vivo else ({"aguardando": "Aguardando", "falando": "Falando", "falada": "Falada",
                                     "falhou": "Falha no áudio", "cancelada": "Cancelada",
                                     "cancelada_sem_presenca": "Cancelada por falta de presença",
                                     "interrompida": "Interrompida"}.get(evento["estado"], ""),)
        return (*inicio, evento.get("camera", ""), evento.get("modo", ""), evento.get("pessoa", ""), *estado,
                evento.get("frase", ""))

    def tabela_interacoes(self, pai, ao_vivo=False):
        suporte = ttk.Frame(pai)
        suporte.pack(fill="both", expand=True)
        campos = ("hora", "estado", "camera", "modo", "pessoa", "frase") if ao_vivo else (
            "data", "hora", "ambiente", "camera", "modo", "pessoa", "estado", "frase")
        rotulos = ("Hora", "Atividade", "Câmera", "Modo", "Pessoa", "Frase") if ao_vivo else (
            "Data", "Hora", "Ambiente", "Câmera", "Modo", "Pessoa", "Situação", "Frase")
        tabela = ttk.Treeview(suporte, columns=campos, show="tree headings" if ao_vivo else "headings",
                              height=5 if ao_vivo else 12)
        if ao_vivo:
            tabela.heading("#0", text="Ambiente")
            tabela.column("#0", width=145, stretch=False)
        larguras = (72, 210, 115, 110, 115, 305) if ao_vivo else (85, 75, 105, 110, 115, 115, 230, 310)
        for coluna, rotulo, largura in zip(campos, rotulos, larguras):
            tabela.heading(coluna, text=rotulo)
            tabela.column(coluna, width=largura, stretch=coluna in ("frase", "estado"))
        barra = ttk.Scrollbar(suporte, command=tabela.yview)
        tabela.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        tabela.pack(side="left", fill="both", expand=True)
        detalhe = tk.StringVar()
        ttk.Label(pai, textvariable=detalhe, wraplength=850).pack(anchor="w", pady=(3, 0))

        def mostrar_frase(_):
            if tabela.selection():
                valores = tabela.item(tabela.selection()[0], "values")
                if valores:
                    detalhe.set(valores[-1] if len(valores) == len(campos) and valores[-1] else
                                valores[1] if ao_vivo else "")

        tabela.bind("<<TreeviewSelect>>", mostrar_frase)
        return tabela

    def historico(self):
        self.tela("Histórico")
        abas = ttk.Notebook(self.corpo)
        abas.pack(fill="both", expand=True)
        visitas = ttk.Frame(abas, padding=8)
        interacoes = ttk.Frame(abas, padding=8)
        abas.add(visitas, text="Visitas")
        abas.add(interacoes, text="Interações")
        acoes_visitas = ttk.Frame(visitas)
        acoes_visitas.pack(side="bottom", anchor="w", pady=6)
        tabela = ttk.Treeview(visitas, columns=("hora", "pessoa", "evento", "camera"), show="headings")
        tabela.heading("hora", text="Data e hora")
        tabela.heading("pessoa", text="Pessoa")
        tabela.heading("evento", text="Evento")
        tabela.heading("camera", text="Câmera")
        tabela.column("hora", width=210, stretch=False)
        barra = ttk.Scrollbar(visitas, command=tabela.yview)
        tabela.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        tabela.pack(fill="both", expand=True)
        def atualizar_visitas():
            tabela.delete(*tabela.get_children())
            with banco_desktop() as db:
                if existe_tabela(db, "encontros"):
                    colunas = {r["name"] for r in db.execute("PRAGMA table_info(encontros)")}
                    campos = "evento, camera" if {"evento", "camera"} <= colunas else "'entrada', ''"
                    for identificador, nome, quando, evento, camera in db.execute(
                        f"SELECT id, nome, momento_utc, {campos} FROM encontros ORDER BY momento_utc DESC, id DESC"
                    ):
                        local = datetime.fromisoformat(quando).astimezone()
                        tabela.insert("", "end", iid=str(identificador), values=(local.strftime("%d/%m/%Y %H:%M:%S"), nome,
                                                         "Saída" if evento == "saida" else "Entrada", camera))

        legenda = ttk.Frame(interacoes)
        legenda.pack(fill="x", pady=(0, 8))
        ttk.Label(legenda, text="Legenda:").pack(side="left", padx=(0, 8))
        for cor, texto in ((VERDE, "Aguardando ou reproduzindo"), (TEXTO, "Fala concluída"),
                           (TEXTO_SUAVE, "Cancelada ou interrompida"), (VERMELHO, "Falha no áudio")):
            ttk.Label(legenda, text=texto, foreground=cor).pack(side="left", padx=(0, 13))
        falas = self.tabela_interacoes(interacoes)
        for estado, cor in (("aguardando", VERDE), ("falando", VERDE),
                            ("falada", TEXTO), ("cancelada", TEXTO_SUAVE), ("interrompida", TEXTO_SUAVE),
                            ("cancelada_sem_presenca", TEXTO_SUAVE),
                            ("falhou", VERMELHO)):
            falas.tag_configure(estado, foreground=cor)
        registros_exibidos = None

        def atualizar():
            nonlocal registros_exibidos
            with banco_desktop() as db:
                eventos = db.execute(
                    """SELECT id, momento_utc, ambiente, camera, modo, pessoa, frase, estado
                       FROM historico_interacoes
                       ORDER BY CASE WHEN estado IN ('aguardando', 'falando') THEN 0 ELSE 1 END,
                           CASE WHEN estado IN ('aguardando', 'falando') THEN momento_utc END,
                           momento_utc DESC, id DESC"""
                ).fetchall()
            if registros_exibidos == eventos:
                return
            registros_exibidos = eventos
            selecionados = falas.selection()
            linhas_antigas = set(falas.get_children())
            for posicao, evento in enumerate(eventos):
                identificador = str(evento["id"])
                valores = self.valores_interacao(dict(evento))
                if identificador in linhas_antigas:
                    linhas_antigas.remove(identificador)
                    falas.item(identificador, values=valores, tags=(evento["estado"],))
                    falas.move(identificador, "", posicao)
                else:
                    falas.insert("", posicao, iid=identificador, values=valores, tags=(evento["estado"],))
            if linhas_antigas:
                falas.delete(*linhas_antigas)
            falas.selection_set([i for i in selecionados if falas.exists(i)])

        def acompanhar_interacoes():
            if not falas.winfo_exists():
                return
            if abas.select() == str(interacoes):
                atualizar()
            self.raiz.after(1500, acompanhar_interacoes)

        acoes_falas = ttk.Frame(interacoes)
        acoes_falas.pack(anchor="w", pady=6)
        ttk.Button(acoes_visitas, text="Atualizar", command=atualizar_visitas).pack(side="left")
        ttk.Button(acoes_falas, text="Atualizar", command=atualizar).pack(side="left")

        def apagar(tabela_db=None, arvore=None):
            if not self.administrador:
                return
            linhas = arvore.selection() if arvore is not None else ()
            if arvore is not None and not linhas:
                messagebox.showinfo("Histórico", "Selecione uma ou mais linhas.")
                return
            descricao = f"{len(linhas)} linha(s) selecionada(s)" if linhas else "todo o histórico de visitas e interações"
            if not messagebox.askyesno("Apagar histórico", f"Apagar {descricao}? Esta ação é permanente."):
                return
            try:
                with banco_desktop() as db:
                    if tabela_db is None:
                        for tabela_alvo in ("encontros", "historico_interacoes"):
                            if existe_tabela(db, tabela_alvo):
                                db.execute(f"DELETE FROM {tabela_alvo}")
                    else:
                        db.executemany(f"DELETE FROM {tabela_db} WHERE id=?", [(int(i),) for i in linhas])
            except sqlite3.Error as erro:
                messagebox.showerror("Histórico", str(erro))
                return
            atualizar_visitas()
            atualizar()

        if self.administrador:
            for acoes, tabela_db, arvore in ((acoes_visitas, "encontros", tabela),
                                             (acoes_falas, "historico_interacoes", falas)):
                ttk.Button(acoes, text="Apagar selecionadas",
                           command=lambda db=tabela_db, t=arvore: apagar(db, t)).pack(side="left", padx=6)
                ttk.Button(acoes, text="Apagar todo o histórico", command=apagar).pack(side="left")
        atualizar_visitas()
        atualizar()
        acompanhar_interacoes()


def janela_captura(fonte, nome):
    total = 20
    intervalo = 0.5
    raiz = tk.Tk()
    raiz.title(f"Capturar rosto · {nome}")
    raiz.state("zoomed")
    raiz.iconbitmap(default=str(PASTA / "porteiro.ico"))
    aplicar_tema(raiz)
    painel = ttk.Frame(raiz, padding=16)
    painel.pack(fill="both", expand=True)
    imagem = ttk.Label(painel, text="Conectando à câmera…", anchor="center")
    imagem.pack(fill="both", expand=True)
    status = tk.StringVar(value="Aguardando imagem da câmera.")
    ttk.Label(painel, textvariable=status).pack(pady=8)
    modelo = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    detector = cv2.CascadeClassifier(str(modelo))
    if detector.empty():
        messagebox.showerror("Captura facial", "Não foi possível carregar o detector de rostos.", parent=raiz)
        raiz.destroy()
        return

    captura = Captura(fonte)
    salvas = 0
    ultimo_quadro = None
    proxima_foto = monotonic() + intervalo
    raiz.protocol("WM_DELETE_WINDOW", raiz.destroy)

    def atualizar():
        nonlocal ultimo_quadro, salvas, proxima_foto
        quadro = captura.quadro
        if quadro is None and captura.erro:
            imagem.configure(image="", text=captura.erro)
            imagem.foto = None
            status.set(f"Sem vídeo. Fotos salvas: {salvas}/{total}.")
            return
        if quadro is not None and quadro is not ultimo_quadro:
            ultimo_quadro = quadro
            cinza = cv2.cvtColor(quadro, cv2.COLOR_BGR2GRAY)
            rostos = detector.detectMultiScale(cinza, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
            exibicao = quadro.copy()
            for x, y, largura, altura in rostos:
                cv2.rectangle(exibicao, (x, y), (x + largura, y + altura), (0, 255, 0), 2)
            largura = imagem.winfo_width() - 2
            altura = imagem.winfo_height() - 2
            if min(largura, altura) > 0:
                imagem.foto = ImageTk.PhotoImage(miniatura(exibicao, largura, altura), master=raiz)
                imagem.configure(image=imagem.foto, text="")
            if len(rostos) != 1:
                status.set(f"Deixe apenas um rosto visível. Fotos salvas: {salvas}/{total}.")
            elif monotonic() >= proxima_foto:
                try:
                    gravada = salvar_amostra(nome, quadro, rostos[0])
                except (sqlite3.Error, cv2.error):
                    gravada = False
                proxima_foto = monotonic() + intervalo
                if gravada:
                    salvas += 1
                    if salvas == total:
                        raiz.destroy()
                        return
                    status.set(f"Capturando automaticamente… Fotos salvas: {salvas}/{total}.")
                else:
                    status.set(f"Falha ao salvar. Tentando novamente… Fotos salvas: {salvas}/{total}.")
        raiz.after(60, atualizar)

    raiz.after(60, atualizar)
    try:
        raiz.mainloop()
    finally:
        captura.parar.set()
        captura.thread.join(timeout=4.5)


def cadastrar_senha(raiz, nickname):
    senha = simpledialog.askstring("Configurar senha", f"Nova senha para {nickname} (8 a 128 caracteres)",
                                   show="*", parent=raiz)
    if senha is None:
        return False
    if senha != simpledialog.askstring("Configurar senha", "Repita a senha", show="*", parent=raiz):
        messagebox.showerror("Configurar senha", "As senhas precisam ser iguais.", parent=raiz)
        return False
    try:
        criar_conta(nickname, "admin", senha)
    except (ValueError, sqlite3.Error) as erro:
        messagebox.showerror("Configurar senha", str(erro), parent=raiz)
        return False
    return True


def entrar(raiz):
    if not preparar_usuarios():
        nickname = simpledialog.askstring("Primeiro acesso", "Nickname do administrador", initialvalue="admin", parent=raiz)
        if nickname is None or not cadastrar_senha(raiz, nickname):
            return None
        return nickname.strip().casefold(), "admin"
    login = tk.Toplevel(raiz)
    login.title("Entrar no Porteiro Inteligente")
    login.resizable(False, False)
    login.configure(bg=FUNDO)
    quadro = ttk.Frame(login, padding=30)
    quadro.pack()
    ttk.Label(quadro, text="PORTEIRO // LOGIN", style="Titulo.TLabel").pack(anchor="w", pady=(0, 16))
    ttk.Label(quadro, text="Nickname").pack(anchor="w")
    nickname = ttk.Entry(quadro)
    nickname.pack(fill="x", pady=(4, 12))
    ttk.Label(quadro, text="Senha").pack(anchor="w")
    senha = ttk.Entry(quadro, show="*")
    senha.pack(fill="x", pady=(4, 12))
    erro = ttk.Label(quadro, foreground=VERMELHO)
    erro.pack(anchor="w")
    conta = None

    def confirmar():
        nonlocal conta
        conta = autenticar(nickname.get(), senha.get())
        if conta:
            login.destroy()
        else:
            erro.configure(text="Conta ou senha inválida.")
            senha.delete(0, "end")
            senha.focus_set()

    ttk.Button(quadro, text="Entrar", command=confirmar).pack(fill="x", pady=(8, 0))
    login.bind("<Return>", lambda _: confirmar())
    login.wait_visibility()
    login.grab_set()
    nickname.focus_set()
    raiz.wait_window(login)
    return conta


def main():
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PorteiroLegal.Desktop")
    preparar_banco()
    if sys.argv[1:] == ["--operar"]:
        parar = threading.Event()

        def aguardar_stop():
            os.read(sys.stdin.fileno(), 1)
            parar.set()
        threading.Thread(target=aguardar_stop, daemon=True).start()
        try:
            config = ler_painel()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            config = None
        operar(parar, config)
        return
    if len(sys.argv) == 4 and sys.argv[1] == "--capturar-rosto":
        camera_id = int(sys.argv[2])
        fonte = 0
        if camera_id:
            with banco_desktop() as db:
                camera = db.execute("SELECT fonte FROM cameras WHERE id = ?", (camera_id,)).fetchone()
            if camera is None:
                raise SystemExit("Câmera não encontrada.")
            fonte = fonte_camera(camera["fonte"])
        janela_captura(fonte, sys.argv[3])
        return
    raiz = tk.Tk()
    aplicar_tema(raiz)
    raiz.withdraw()
    conta = entrar(raiz)
    if conta is None:
        raiz.destroy()
        return
    Aplicativo(raiz, administrador=conta[1] == "admin", nickname=conta[0])
    raiz.deiconify()
    raiz.state("zoomed")
    raiz.mainloop()


if __name__ == "__main__":
    main()
