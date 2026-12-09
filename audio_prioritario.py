from concurrent.futures import Future
from heapq import heappop, heappush
from itertools import count
from threading import Condition, Event, Thread


class Cancelamento:
    def __init__(self, *sinais, permitido=None):
        self.sinais = sinais
        self.permitido = permitido

    def is_set(self):
        return (self.permitido is not None and not self.permitido()) or any(
            sinal.is_set() for sinal in self.sinais if sinal is not None
        )


class AudioPrioritario:
    """Uma fila por saída física. Prioridades iguais mantêm a ordem de chegada."""

    def __init__(self):
        self.condicao = Condition()
        self.filas = {}
        self.ativas = {}
        self.threads = []
        self.sequencia = count()
        self.fechado = False

    def enviar(self, saida, prioridade, executar):
        futuro = Future()
        with self.condicao:
            if self.fechado:
                futuro.cancel()
                return futuro
            if saida not in self.filas:
                self.filas[saida] = []
                thread = Thread(target=self.reproduzir, args=(saida,), daemon=True)
                thread.start()
                self.threads.append(thread)
            heappush(self.filas[saida], (-prioridade, next(self.sequencia), executar, futuro))
            ativa = self.ativas.get(saida)
            if ativa and prioridade > ativa[0]:
                ativa[1].set()
            self.condicao.notify_all()
        return futuro

    def reproduzir(self, saida):
        while True:
            with self.condicao:
                self.condicao.wait_for(lambda: self.fechado or self.filas[saida])
                if self.fechado:
                    return
                prioridade, _, executar, futuro = heappop(self.filas[saida])
                if not futuro.set_running_or_notify_cancel():
                    continue
                cancelar = Event()
                self.ativas[saida] = (-prioridade, cancelar)
            try:
                resultado = executar(cancelar)
            except Exception as erro:
                futuro.set_exception(erro)
            else:
                futuro.set_result(resultado)
            finally:
                with self.condicao:
                    self.ativas.pop(saida, None)

    def fechar(self):
        with self.condicao:
            self.fechado = True
            for fila in self.filas.values():
                for _, _, _, futuro in fila:
                    futuro.cancel()
                fila.clear()
            for _, cancelar in self.ativas.values():
                cancelar.set()
            self.condicao.notify_all()
        for thread in self.threads:
            thread.join()
