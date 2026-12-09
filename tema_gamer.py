"""Tema visual gamer (neon escuro) para o Porteiro Inteligente."""
import tkinter as tk
from tkinter import ttk

FUNDO = "#0d0b1a"
PAINEL = "#171430"
CAMPO = "#1f1b3d"
BORDA = "#3a2f7a"
TEXTO = "#e8e6ff"
TEXTO_SUAVE = "#9c97c9"
NEON = "#00f0ff"
ROXO = "#a855f7"
ROSA = "#ff2e88"
VERDE = "#39ff88"
VERMELHO = "#ff4d6d"
CINZA = "#5b5880"
FONTE = "Segoe UI"
FONTE_TITULO = "Bahnschrift"


def aplicar_tema(raiz):
    raiz.configure(bg=FUNDO)
    for chave, valor in (("*Background", FUNDO), ("*Foreground", TEXTO),
                         ("*Listbox.background", CAMPO), ("*Listbox.foreground", TEXTO),
                         ("*Listbox.selectBackground", ROXO), ("*Listbox.selectForeground", FUNDO),
                         ("*Listbox.highlightColor", NEON), ("*Listbox.highlightBackground", BORDA),
                         ("*Listbox.relief", "flat"), ("*Listbox.font", (FONTE, 10)),
                         ("*Text.background", CAMPO), ("*Text.foreground", TEXTO),
                         ("*Text.insertBackground", NEON), ("*Text.selectBackground", ROXO),
                         ("*Text.highlightColor", NEON), ("*Text.highlightBackground", BORDA),
                         ("*Text.relief", "flat"),
                         ("*Button.background", PAINEL), ("*Button.foreground", TEXTO),
                         ("*Button.activeBackground", ROXO), ("*Button.activeForeground", FUNDO),
                         ("*Button.relief", "flat"),
                         ("*Menu.background", PAINEL), ("*Menu.foreground", TEXTO),
                         ("*Menu.activeBackground", ROXO), ("*Menu.activeForeground", FUNDO),
                         ("*TCombobox*Listbox.background", CAMPO), ("*TCombobox*Listbox.foreground", TEXTO),
                         ("*TCombobox*Listbox.selectBackground", ROXO),
                         ("*Toplevel.background", FUNDO), ("*Canvas.background", FUNDO)):
        raiz.option_add(chave, valor)

    e = ttk.Style(raiz)
    e.theme_use("clam")
    e.configure(".", background=FUNDO, foreground=TEXTO, fieldbackground=CAMPO, bordercolor=BORDA,
                lightcolor=BORDA, darkcolor=BORDA, troughcolor=PAINEL, focuscolor=NEON,
                selectbackground=ROXO, selectforeground=FUNDO, insertcolor=NEON, font=(FONTE, 10))
    e.configure("TFrame", background=FUNDO)
    e.configure("TLabel", background=FUNDO, foreground=TEXTO)
    e.configure("TLabelframe", background=FUNDO, bordercolor=BORDA)
    e.configure("TLabelframe.Label", background=FUNDO, foreground=NEON, font=(FONTE, 10, "bold"))
    e.configure("Titulo.TLabel", font=(FONTE_TITULO, 26, "bold"), foreground=NEON)
    e.configure("TButton", padding=(14, 8), font=(FONTE, 10, "bold"), background=PAINEL,
                foreground=TEXTO, bordercolor=ROXO, lightcolor=PAINEL, darkcolor=PAINEL, relief="flat")
    e.map("TButton",
          background=[("disabled", FUNDO), ("pressed", ROSA), ("active", ROXO)],
          foreground=[("disabled", CINZA), ("pressed", FUNDO), ("active", FUNDO)],
          bordercolor=[("active", NEON), ("focus", NEON)])
    for w in ("TCheckbutton", "TRadiobutton"):
        e.configure(w, background=FUNDO, foreground=TEXTO, indicatorbackground=CAMPO,
                    indicatorforeground=NEON, upperbordercolor=BORDA, lowerbordercolor=BORDA)
        e.map(w, background=[("active", FUNDO)], foreground=[("active", NEON)],
              indicatorbackground=[("selected", ROXO), ("active", CAMPO)])
    for w in ("TEntry", "TCombobox", "TSpinbox"):
        e.configure(w, fieldbackground=CAMPO, foreground=TEXTO, bordercolor=BORDA,
                    lightcolor=BORDA, darkcolor=BORDA, arrowcolor=NEON, padding=5)
        e.map(w, bordercolor=[("focus", NEON)], lightcolor=[("focus", NEON)],
              fieldbackground=[("readonly", CAMPO), ("disabled", PAINEL)],
              foreground=[("disabled", CINZA)], background=[("readonly", PAINEL), ("active", PAINEL)])
    e.configure("TNotebook", background=FUNDO, bordercolor=BORDA, tabmargins=(0, 4, 0, 0))
    e.configure("TNotebook.Tab", background=PAINEL, foreground=TEXTO_SUAVE, padding=(16, 7),
                bordercolor=BORDA, font=(FONTE, 10, "bold"))
    e.map("TNotebook.Tab", background=[("selected", ROXO), ("active", CAMPO)],
          foreground=[("selected", FUNDO), ("active", NEON)])
    e.configure("Treeview", background=PAINEL, fieldbackground=PAINEL, foreground=TEXTO,
                rowheight=30, bordercolor=BORDA)
    e.map("Treeview", background=[("selected", ROXO)], foreground=[("selected", FUNDO)])
    e.configure("Treeview.Heading", background=CAMPO, foreground=NEON, relief="flat",
                font=(FONTE, 10, "bold"), bordercolor=BORDA)
    e.map("Treeview.Heading", background=[("active", BORDA)])
    for w in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        e.configure(w, background=CAMPO, troughcolor=FUNDO, bordercolor=FUNDO, arrowcolor=NEON,
                    lightcolor=CAMPO, darkcolor=CAMPO)
        e.map(w, background=[("active", ROXO)])
    e.configure("Horizontal.TScale", background=ROXO, troughcolor=CAMPO)
    e.configure("Horizontal.TProgressbar", background=NEON, troughcolor=CAMPO, bordercolor=BORDA)
    e.configure("TSeparator", background=BORDA)
    return e
