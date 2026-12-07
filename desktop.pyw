import ctypes
import io
import json
import math
import os
import queue
import sqlite3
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
from tkinter import messagebox, ttk

import cv2
from PIL import Image, ImageTk

from desktop_dados import (banco_desktop, excluir_ambiente, excluir_fotos_pessoa, excluir_momento,
                           excluir_pendente, excluir_pessoa, existe_tabela, fotos_pessoa,
                           listar_ambientes, momento_atual, preparar_banco, salvar_ambiente,
                           validar_pendente)
from dispositivos import gravar_voz, microfones_windows, mover_onvif, saidas_windows
from interacoes import ARQUIVO, atribuir_modulos, ler_modulos, ler_perfis
from operacao_cameras import Captura, fonte_camera, miniatura, operar
from porteiro import falar, salvar_amostra


PASTA = Path(__file__).resolve().parent
FUNCOES = ("Entrada", "Saída", "Permanência")
FUNDO = "#edf2f5"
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
    def __init__(self, raiz):
        self.raiz = raiz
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
        raiz.minsize(790, 590)
        raiz.state("zoomed")
        raiz.configure(bg=FUNDO)
        raiz.iconbitmap(default=str(PASTA / "porteiro.ico"))
        raiz.protocol("WM_DELETE_WINDOW", self.fechar)
        estilo = ttk.Style()
        estilo.theme_use("clam")
        estilo.configure("TFrame", background=FUNDO)
        estilo.configure("TLabel", background=FUNDO, foreground="#172c3c")
        estilo.configure("TCheckbutton", background=FUNDO)
        estilo.configure("Titulo.TLabel", font=("Segoe UI", 23, "bold"))
        estilo.configure("TButton", padding=(12, 7), font=("Segoe UI", 10))
        estilo.configure("Treeview", rowheight=28)

        self.menu = tk.Menu(raiz)
        self.menu.add_command(label="Início", command=self.home)
        self.menu.add_command(label="Pessoas", command=self.pessoas)
        self.menu.add_command(label="Câmeras", command=self.cameras)
        self.menu.add_command(label="Áudio", command=self.audio)
        self.menu.add_command(label="Ambientes", command=self.ambientes)
        self.menu.add_command(label="Perfil", command=self.perfis)
        self.menu.add_command(label="Modos e Frases", command=self.modulos)
        self.menu.add_command(label="Histórico", command=self.historico)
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
        esquerda = ttk.Frame(painel, width=225)
        esquerda.pack(side="left", fill="y", padx=(0, 22))
        direita = ttk.Frame(painel)
        direita.pack(side="left", fill="both", expand=True)
        return esquerda, direita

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
                            bg="#2687c4" if i in selecionadas else FUNDO)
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
                botao = tk.Button(galeria, bg="#2687c4" if i in selecionadas else FUNDO,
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
            perfis = [linha[0] for linha in db.execute("SELECT nome FROM momentos ORDER BY nome")]
            cameras = [(r["id"], r["nome"]) for r in db.execute("SELECT id, nome FROM cameras ORDER BY nome")]
            ambientes = [r[0] for r in db.execute("SELECT nome FROM ambientes ORDER BY nome")]
            atual = momento_atual(db)
        bloco = ttk.LabelFrame(self.corpo, text="Perfil atual da casa", padding=16)
        bloco.pack(fill="x")
        perfil = self.campo(bloco, "Perfil", atual, perfis)
        ttk.Label(bloco, textvariable=self.estado_operacao).pack(anchor="w", pady=(8, 0))

        def salvar():
            if not perfil.get():
                messagebox.showerror("Perfil", "Cadastre e selecione um perfil.")
                return False
            with banco_desktop() as db:
                db.execute("INSERT OR REPLACE INTO preferencias_desktop VALUES ('momento', ?)", (perfil.get(),))
            return True

        def reconhecer():
            if self.servico_ativo():
                return
            if self.processo and self.processo.poll() is None:
                messagebox.showinfo("Câmera em uso", "Feche a captura facial com Q.")
                return
            if not salvar():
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
        acoes.pack(anchor="w", pady=(12, 0))
        ttk.Button(acoes, text="Salvar perfil", command=salvar).pack(side="left", padx=(0, 8))
        ttk.Button(acoes, text="Play", command=reconhecer).pack(side="left", padx=(0, 8))
        ttk.Button(acoes, text="Stop", command=self.parar_operacao).pack(side="left")
        quadro_atividade = ttk.LabelFrame(bloco, text="Atividade por ambiente", padding=8)
        quadro_atividade.pack(fill="x", pady=(12, 0))
        atividade = self.tabela_interacoes(quadro_atividade, ao_vivo=True)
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
        ttk.Label(monitor, text="Câmera").grid(row=0, column=0, sticky="w")
        ttk.Label(monitor, text="Vídeo").grid(row=0, column=1, padx=16)
        ttk.Label(monitor, text="Reconhecimento").grid(row=0, column=2, padx=16)
        ttk.Label(monitor, text="Pessoas reconhecidas").grid(row=0, column=3, sticky="w", padx=(8, 0))
        monitor.columnconfigure(3, weight=1)
        marcadores = {}
        for linha, (i, nome) in enumerate(cameras or [(0, "Webcam local")], 1):
            ttk.Label(monitor, text=nome).grid(row=linha, column=0, sticky="w", pady=4)
            quadrados = []
            for coluna in (1, 2):
                marcador = tk.Frame(monitor, width=15, height=15, bg="#9daab4")
                marcador.grid(row=linha, column=coluna)
                quadrados.append(marcador)
            pessoas = ttk.Label(monitor, text="—")
            pessoas.grid(row=linha, column=3, sticky="w", padx=(8, 0))
            marcadores[i] = (*quadrados, pessoas)

        def atualizar_indicadores():
            if not monitor.winfo_exists():
                return
            atualizar_atividades()
            for i, (video, reconhecimento, pessoas) in marcadores.items():
                conectado, nomes = self.estados.get(i, (False, ()))
                video.configure(bg="#2b9460" if conectado else "#bf4b4b" if i in self.estados else "#9daab4")
                reconhecimento.configure(bg="#2b9460" if nomes else "#9daab4")
                pessoas.configure(text=", ".join(nomes) if nomes else "—")
            self.raiz.after(250, atualizar_indicadores)

        atualizar_indicadores()
        atalhos = ttk.Frame(self.corpo)
        atalhos.pack(side="bottom", anchor="w", pady=(22, 0))
        for texto, abrir in (("Pessoas", self.pessoas), ("Câmeras", self.cameras),
                             ("Áudio", self.audio), ("Ambientes", self.ambientes),
                             ("Perfil", self.perfis), ("Modos e Frases", self.modulos),
                             ("Histórico", self.historico)):
            ttk.Button(atalhos, text=texto, command=abrir).pack(side="left", padx=(0, 7))

    def pessoas(self, selecionada="", pendente=None):
        self.tela("Cadastro de pessoas")
        lateral, form = self.colunas()
        with banco_desktop() as db:
            nomes = {linha[0] for linha in db.execute("SELECT nome FROM detalhes_pessoa")}
            if existe_tabela(db, "amostras"):
                nomes.update(linha[0] for linha in db.execute("SELECT DISTINCT nome FROM amostras"))
            pessoa = db.execute("SELECT * FROM detalhes_pessoa WHERE nome = ?", (selecionada,)).fetchone()
            perfil = ler_perfis(db).get(selecionada, [])
            total = db.execute("SELECT COUNT(*) FROM amostras WHERE nome = ?", (selecionada,)).fetchone()[0] if existe_tabela(db, "amostras") else 0
            pendencias = db.execute("SELECT id FROM cadastros_pendentes ORDER BY id").fetchall()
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
            pendente_escolhido = self.campo(lateral, "Cadastro pendente", str(pendente or ""),
                                          [str(r[0]) for r in pendencias])
            ttk.Button(lateral, text="Revisar", command=lambda: self.pessoas(
                pendente=int(pendente_escolhido.get())) if pendente_escolhido.get() else None).pack(fill="x", pady=6)
        nome = self.campo(form, "Nome", registro["nome_informado"] if registro else selecionada,
                          somente_leitura=bool(selecionada))
        apelido = self.campo(form, "Apelido", pessoa["apelido"] if pessoa else "")
        relacao = self.campo(form, "Relação com os moradores", pessoa["relacao"] if pessoa else "",
                            ("Morador", "Parente", "Amigo", "Outro"))
        ttk.Label(form, text="Observações").pack(anchor="w", pady=(8, 3))
        observacoes = tk.Text(form, height=3, wrap="word", font=("Segoe UI", 10))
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

        botoes = ttk.Frame(form)
        botoes.pack(anchor="w", pady=12)

        def atualizar_total(quantidade):
            if form.winfo_exists():
                contador_fotos.set(f"Amostras faciais: {quantidade}")
                ver_botao.configure(state="normal" if quantidade else "disabled")

        if registro:
            ver_botao = ttk.Button(botoes, text="Ver rostos", command=lambda: self.ver_fotos(
                "Amostras para revisão", "", pendente, atualizar_total),
                state="normal" if total else "disabled")
            ver_botao.pack(side="left")
            ttk.Button(botoes, text="Validar e salvar", command=lambda: self.pessoas(n) if (n := salvar()) else None).pack(side="left")
            ttk.Button(botoes, text="Excluir", command=excluir).pack(side="left", padx=6)
            return
        ttk.Button(botoes, text="Capturar rosto", command=capturar).pack(side="left", padx=6)
        ttk.Button(botoes, text="Salvar", command=lambda: self.pessoas(n) if (n := salvar()) else None).pack(side="left")
        if selecionada:
            ver_botao = ttk.Button(botoes, text="Ver fotos", command=lambda: self.ver_fotos(
                f"Fotos de {selecionada}", selecionada, atualizada=atualizar_total),
                state="normal" if total else "disabled")
            ver_botao.pack(side="left", padx=6)
            ttk.Button(botoes, text="Excluir", command=excluir).pack(side="left", padx=6)

    def audio(self, dispositivo_id=None):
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
                with banco_desktop() as db:
                    if atual:
                        db.execute("UPDATE dispositivos_audio SET nome = ?, dispositivo = ? WHERE id = ?",
                                   (alias, hardware, dispositivo_id))
                        db.execute(f"UPDATE cameras SET {chave} = ? WHERE {chave} = ?",
                                   (hardware, atual["dispositivo"]))
                        identificador = dispositivo_id
                    else:
                        identificador = db.execute(
                            "INSERT INTO dispositivos_audio (nome, tipo, dispositivo) VALUES (?, ?, ?)",
                            (alias, chave, hardware),
                        ).lastrowid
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

    def ambientes(self, ambiente_id=None):
        self.tela("Cadastro de ambientes")
        lateral, form = self.colunas()
        with banco_desktop() as db:
            ambientes = listar_ambientes(db)
            cameras = db.execute("SELECT id, nome, ambiente_id FROM cameras ORDER BY nome").fetchall()
            dispositivos = db.execute("SELECT id, nome, tipo FROM dispositivos_audio ORDER BY nome").fetchall()
        atual = next((a for a in ambientes if a["id"] == ambiente_id), None)
        ttk.Button(lateral, text="Novo ambiente", command=self.ambientes).pack(fill="x")
        for ambiente in ambientes:
            ttk.Button(lateral, text=ambiente["nome"], command=lambda i=ambiente["id"]: self.ambientes(i)).pack(
                fill="x", pady=(5, 0)
            )
        nome = self.campo(form, "Nome do ambiente", atual["nome"] if atual else "")

        def dispositivo(rotulo, tipo):
            opcoes = {"Sem vínculo": None}
            opcoes.update({f'{r["nome"]} · {r["id"]}': r["id"] for r in dispositivos if r["tipo"] == tipo})
            atual_id = atual[f"{tipo}_id"] if atual else None
            selecionado = next((nome for nome, i in opcoes.items() if i == atual_id), "Sem vínculo")
            escolha = self.campo(form, rotulo, selecionado, list(opcoes))
            return lambda: opcoes[escolha.get()]

        microfone = dispositivo("Microfone do ambiente", "microfone")
        alto = dispositivo("Alto-falante do ambiente", "alto_falante")
        recebe = tk.BooleanVar(value=not atual or bool(atual["recebe_avisos"]))
        ttk.Checkbutton(form, text="Receber avisos da entrada neste alto-falante", variable=recebe).pack(
            anchor="w", pady=8
        )
        ttk.Label(form, text="Câmeras do ambiente").pack(anchor="w")
        rotulos_camera = {f'{c["nome"]} · {c["id"]}': c for c in cameras}
        vinculadas = [rotulo for rotulo, c in rotulos_camera.items() if atual and c["ambiente_id"] == ambiente_id]
        escolhidas = self.lista(form, list(rotulos_camera), vinculadas)
        _, catalogo = ler_modulos()
        ttk.Label(form, text="Modos que podem falar neste ambiente").pack(anchor="w")
        modos = self.lista(form, list(catalogo), json.loads(atual["modulos_json"]) if atual else [])

        def salvar():
            if not nome.get().strip():
                messagebox.showerror("Ambientes", "Informe o nome do ambiente.")
                return
            if recebe.get() and alto() is None:
                messagebox.showerror("Ambientes", "Vincule um alto-falante ou desmarque Receber avisos.")
                return
            selecionadas = [rotulos_camera[r] for r in escolhidas()]
            if any(c["ambiente_id"] not in (None, ambiente_id) for c in selecionadas):
                if not messagebox.askyesno("Ambientes", "Mover as câmeras selecionadas dos ambientes anteriores?"):
                    return
            try:
                with banco_desktop() as db:
                    novo = salvar_ambiente(db, ambiente_id, nome.get().strip(), microfone(), alto(),
                                           recebe.get(), modos(), [c["id"] for c in selecionadas])
            except sqlite3.IntegrityError:
                messagebox.showerror("Ambientes", "Já existe um ambiente com esse nome.")
                return
            self.ambientes(novo)

        def excluir():
            if messagebox.askyesno("Ambientes", f'Excluir {atual["nome"]} e desvincular suas câmeras?'):
                with banco_desktop() as db:
                    excluir_ambiente(db, ambiente_id)
                self.ambientes()

        botoes = ttk.Frame(form)
        botoes.pack(anchor="w", pady=10)
        ttk.Button(botoes, text="Salvar", command=salvar).pack(side="left")
        ttk.Button(botoes, text="Excluir", command=excluir,
                   state="normal" if atual else "disabled").pack(side="left", padx=6)

    def cameras(self, camera_id=None):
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
        abas = ttk.Notebook(form)
        abas.pack(fill="both", expand=True)
        video, audio, motores = (ttk.Frame(abas, padding=10) for _ in range(3))
        for aba, titulo in ((video, "Vídeo"), (audio, "Áudio"), (motores, "Motores ONVIF")):
            abas.add(aba, text=titulo)
        nome = self.campo(video, "Nome", atual["nome"] if atual else "")
        fonte = self.campo(video, "Endereço RTSP ou índice da webcam", atual["fonte"] if atual else "0")
        funcao = self.campo(video, "Função", atual["funcao"] if atual else FUNCOES[0], FUNCOES)
        automatico = tk.BooleanVar(value=bool(atual and atual["cadastro_automatico"]))
        ttk.Checkbutton(video, text="Permitir cadastro automático na entrada",
                        variable=automatico).pack(anchor="w", pady=8)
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
                imagem.configure(text="Não foi possível obter vídeo dessa câmera.", image="")
                return
            quadro = previa.quadro
            if quadro is not None:
                rgb = Image.fromarray(cv2.cvtColor(quadro, cv2.COLOR_BGR2RGB))
                rgb.thumbnail((480, 280))
                imagem.foto = ImageTk.PhotoImage(rgb)
                imagem.configure(image=imagem.foto, text="")
            self.raiz.after(45, atualizar, previa)

        def testar():
            if self.servico_ativo() or (self.processo and self.processo.poll() is None):
                messagebox.showinfo("Câmera em uso", "Use Stop na Home ou feche a captura com Q.")
                return
            if not fonte.get().strip():
                messagebox.showerror("Câmera", "Informe a fonte de vídeo.")
                return
            self.parar_previa()
            imagem.configure(text="Conectando à câmera…", image="")
            self.previa = Captura(fonte_camera(fonte.get().strip()))
            atualizar(self.previa)

        def salvar():
            if not porta.get().isdecimal() or not 1 <= int(porta.get()) <= 65535:
                messagebox.showerror("Câmera", "Informe uma porta ONVIF de 1 a 65535.")
                return
            dados = (nome.get().strip(), fonte.get().strip(), funcao.get(), int(automatico.get()),
                     microfone(), alto(), int(mic_interno.get()), int(alto_interno.get()),
                     int(ptz.get()), host.get().strip(), int(porta.get()), usuario.get(), senha.get())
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
                               "ptz=?, onvif_host=?, onvif_porta=?, onvif_usuario=?, onvif_senha=? WHERE id=?",
                               (*dados, camera_id))
                    novo_id = camera_id
                else:
                    novo_id = db.execute("INSERT INTO cameras (nome, fonte, funcao, cadastro_automatico, "
                                         "microfone, alto_falante, microfone_interno, alto_falante_interno, "
                                         "ptz, onvif_host, onvif_porta, onvif_usuario, onvif_senha) "
                                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", dados).lastrowid
            self.cameras(novo_id)

        def excluir():
            if messagebox.askyesno("Excluir câmera", f'Excluir {atual["nome"]}?'):
                with banco_desktop() as db:
                    db.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))
                self.cameras()

        acoes = ttk.Frame(form)
        acoes.pack(anchor="w")
        ttk.Button(video, text="Testar vídeo", command=testar).pack(anchor="w")
        ttk.Button(acoes, text="Salvar", command=salvar).pack(side="left")
        if atual:
            ttk.Button(acoes, text="Excluir", command=excluir).pack(side="left", padx=8)

    def perfis(self, selecionado=""):
        self.tela("Perfis da casa")
        lateral, form = self.colunas()
        with banco_desktop() as db:
            momentos = db.execute("SELECT * FROM momentos ORDER BY nome").fetchall()
        atual = next((r for r in momentos if r["nome"] == selecionado), None)
        ttk.Button(lateral, text="Novo perfil", command=self.perfis).pack(fill="x")
        for registro in momentos:
            ttk.Button(lateral, text=registro["nome"],
                       command=lambda r=registro: self.perfis(r["nome"])).pack(fill="x", pady=(5, 0))
        nome = self.campo(form, "Nome do perfil", selecionado, somente_leitura=bool(selecionado))
        descricao = self.campo(form, "Descrição", atual["descricao"] if atual else "")
        intervalo_padrao, catalogo = ler_modulos()
        segundos_atuais = atual["intervalo_segundos"] if atual and atual["intervalo_segundos"] is not None else intervalo_padrao
        ativos = set(json.loads(atual["modulos_json"])) if atual else set()
        definidos = json.loads(atual["intervalos_json"]) if atual else {}
        ttk.Label(form, text="Modos e intervalos deste perfil").pack(anchor="w", pady=(12, 0))
        area = ttk.Frame(form)
        area.pack(fill="both", expand=True, pady=8)
        canvas = tk.Canvas(area, bg=FUNDO, highlightthickness=0)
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
        ttk.Label(grade, text="Intervalo (minutos)").grid(row=0, column=1, sticky="w", padx=8)
        campos = {}
        for linha, modo in enumerate(catalogo, 1):
            marcado = tk.BooleanVar(value=modo in ativos)
            minutos = tk.StringVar(value=f"{definidos.get(modo, segundos_atuais) / 60:.12g}".replace(".", ","))
            ttk.Checkbutton(grade, text=modo, variable=marcado).grid(row=linha, column=0, sticky="w", pady=3)
            entrada = ttk.Entry(grade, textvariable=minutos, width=14)
            entrada.grid(row=linha, column=1, sticky="w", padx=8, pady=3)
            entrada.configure(state="normal" if marcado.get() else "disabled")
            marcado.trace_add("write", lambda *_, e=entrada, var=marcado:
                             e.configure(state="normal" if var.get() else "disabled"))
            campos[modo] = (marcado, minutos)

        def salvar():
            chave = nome.get().strip()
            if not chave:
                messagebox.showerror("Perfil", "Informe o nome do perfil.")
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
                db.execute("""INSERT INTO momentos (nome, descricao, modulos_json, intervalos_json)
                           VALUES (?, ?, ?, ?) ON CONFLICT(nome) DO UPDATE SET descricao=excluded.descricao,
                           modulos_json=excluded.modulos_json, intervalos_json=excluded.intervalos_json""",
                           (chave, descricao.get().strip(), json.dumps(list(intervalos), ensure_ascii=False),
                            json.dumps(intervalos, ensure_ascii=False)))
            self.perfis(chave)

        def excluir():
            if messagebox.askyesno("Excluir perfil", f"Excluir {selecionado}?"):
                with banco_desktop() as db:
                    excluir_momento(db, selecionado)
                self.perfis()
        acoes = ttk.Frame(form)
        acoes.pack(anchor="w", pady=10)
        ttk.Button(acoes, text="Salvar", command=salvar).pack(side="left")
        if atual:
            ttk.Button(acoes, text="Excluir", command=excluir).pack(side="left", padx=8)

    def modulos(self, selecionado=""):
        self.tela("Modos e frases")
        lateral, form = self.colunas()
        dados = json.loads(ARQUIVO.read_text(encoding="utf-8-sig"))
        catalogo = dados["modulos"]
        atual = catalogo.get(selecionado, {})
        _, frases_por_modo = ler_modulos()
        ttk.Button(lateral, text="Novo modo", command=self.modulos).pack(fill="x")
        escolhas = tk.Listbox(lateral, exportselection=False, width=24)
        escolhas.pack(fill="both", expand=True, pady=(6, 0))
        for modulo in catalogo:
            escolhas.insert("end", modulo)
        escolhas.bind("<<ListboxSelect>>", lambda _: self.modulos(escolhas.get(escolhas.curselection()[0])) if escolhas.curselection() else None)
        nome = self.campo(form, "Nome do modo", selecionado, somente_leitura=bool(selecionado))
        ttk.Label(form, text="Frases").pack(anchor="w", pady=(8, 2))
        ttk.Label(form, text="Uma frase por linha. Use {nome}, {observação}, {histórico última data} "
                             "ou {histórico interação frase} para personalizar.",
                  wraplength=650).pack(anchor="w", pady=(0, 8))
        editor = tk.Text(form, height=12, wrap="word", font=("Segoe UI", 11))
        editor.insert("1.0", "\n".join(frases_por_modo.get(selecionado, [])))
        editor.pack(fill="both", expand=True)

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
        acoes = ttk.Frame(form)
        acoes.pack(anchor="w")
        ttk.Button(acoes, text="Salvar", command=salvar).pack(side="left")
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
                                     "falhou": "Falha no áudio", "cancelada": "Cancelada"}.get(evento["estado"], ""),)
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
        larguras = (72, 210, 115, 110, 115, 305) if ao_vivo else (85, 75, 105, 110, 115, 115, 100, 310)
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
        with banco_desktop() as db:
            if existe_tabela(db, "encontros"):
                colunas = {r["name"] for r in db.execute("PRAGMA table_info(encontros)")}
                campos = "evento, camera" if {"evento", "camera"} <= colunas else "'entrada', ''"
                for nome, quando, evento, camera in db.execute(
                    f"SELECT nome, momento_utc, {campos} FROM encontros ORDER BY momento_utc DESC, id DESC"
                ):
                    local = datetime.fromisoformat(quando).astimezone()
                    tabela.insert("", "end", values=(local.strftime("%d/%m/%Y %H:%M:%S"), nome,
                                                     "Saída" if evento == "saida" else "Entrada", camera))
        falas = self.tabela_interacoes(interacoes)
        for estado, cor in (("aguardando", "#15733e"), ("falando", "#15733e"),
                            ("falada", "#000000"), ("cancelada", "#647380"), ("falhou", "#a12622")):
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

        ttk.Button(interacoes, text="Atualizar", command=atualizar).pack(anchor="w", pady=6)
        atualizar()
        acompanhar_interacoes()


def janela_captura(fonte, nome):
    total = 20
    intervalo = 0.5
    raiz = tk.Tk()
    raiz.title(f"Capturar rosto · {nome}")
    raiz.state("zoomed")
    raiz.iconbitmap(default=str(PASTA / "porteiro.ico"))
    raiz.configure(bg=FUNDO)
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
            imagem.configure(image="", text="Não foi possível obter vídeo da câmera escolhida.")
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


def main():
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PorteiroLegal.Desktop")
    preparar_banco()
    if sys.argv[1:] == ["--operar"]:
        parar = threading.Event()

        def aguardar_stop():
            os.read(sys.stdin.fileno(), 1)
            parar.set()
        threading.Thread(target=aguardar_stop, daemon=True).start()
        operar(parar)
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
    Aplicativo(raiz)
    raiz.mainloop()


if __name__ == "__main__":
    main()
