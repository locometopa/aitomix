"""Sustituto de sounddevice SOLO para el Linux donde Claude pasa las pruebas.

En Linux no hay PortAudio, asi que el sounddevice de verdad no se puede importar.
Este modulo finge lo justo para que AITOMIX arranque y se puedan pasar las pruebas
de logica (BPM, decodificacion, carga, indice), que no usan la tarjeta de sonido.

NO se usa nunca en Windows: alli esta el sounddevice real. Solo se carga cuando
tests/vm esta en el PYTHONPATH, cosa que unicamente hace el lanzador de Claude.
"""


class PortAudioError(Exception):
    pass


class _SinTarjeta:
    def __init__(self, *a, **k):
        raise PortAudioError("sin tarjeta de sonido (sustituto de sounddevice)")


OutputStream = _SinTarjeta
InputStream = _SinTarjeta


class WasapiSettings:
    def __init__(self, *a, **k):
        pass


def query_devices(*a, **k):
    return []


def query_hostapis(*a, **k):
    return []
