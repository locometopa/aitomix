"""Sustituto minimo de PySide6.QtCore para el Linux de las pruebas de Claude.

audio_engine solo usa QObject y Signal. Aqui Signal entrega las llamadas al momento
(sincrono), que basta para las pruebas de logica. NO se usa en Windows.
"""


class _SenalLigada:
    def __init__(self):
        self._subs = []

    def connect(self, fn):
        self._subs.append(fn)

    def disconnect(self, fn=None):
        if fn is None:
            self._subs.clear()
        elif fn in self._subs:
            self._subs.remove(fn)

    def emit(self, *a):
        for fn in list(self._subs):
            fn(*a)


class Signal:
    def __init__(self, *a, **k):
        pass

    def __set_name__(self, owner, name):
        self._name = "_senal_" + name

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        s = obj.__dict__.get(self._name)
        if s is None:
            s = _SenalLigada()
            obj.__dict__[self._name] = s
        return s


class QObject:
    def __init__(self, *a, **k):
        pass
