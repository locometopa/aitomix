# AITOMIX

Réplica de AtomixMP3 v2.3 (mesa de DJ de dos platos) en Python + Qt, con la skin, los
idiomas, los samples y los atajos originales.

## Estructura

```
app/            código
  main.py         ventana principal (skin, platos, ratón, atajos, AutoMix, ajustes)
  panels.py       panel inferior (ficheros, búsqueda, samples, efectos, grabación, opciones)
  audio_engine.py motor de audio (decodificación, BPM, EQ, efectos, Master Tempo, salidas)
  shortcuts.py    atajos de teclado y sus diálogos
  updater.py      actualizaciones desde GitHub Releases
  version.py      versión y repositorio de actualizaciones
  paths.py        rutas (recursos / datos de usuario)
assets/         skins, idiomas, samples, canciones de demo, imágenes de la UI original
installer/      build.ps1, aitomix.spec (PyInstaller), aitomix.iss (Inno Setup), icono
tests/          pruebas (python tests/run_all.py)
```

Datos del usuario: ajustes en el registro (`HKCU\Software\AtomixMP3Replica`), caché de BPM
y descargas en `%APPDATA%\AITOMIX`. Ni las actualizaciones ni la desinstalación los borran.

## Ejecutar desde el código

```powershell
python -m pip install -r requirements.txt
python app\main.py
```

## Pruebas

```powershell
python tests\run_all.py
```

Usan un `%APPDATA%` temporal y una clave de registro aparte; abren la tarjeta de sonido real
pero sin sonar.

## Generar el instalador

Requisitos: Python 3.12 e [Inno Setup 6](https://jrsoftware.org/isinfo.php)
(`winget install JRSoftware.InnoSetup`).

```powershell
powershell -ExecutionPolicy Bypass -File installer\build.ps1
```

Crea un entorno virtual limpio (`.venv-build`), empaqueta con PyInstaller, ejecuta
`AITOMIX.exe --selftest` sobre el resultado y genera:

```
dist\installer\AITOMIX-Setup-<versión>.exe
dist\installer\AITOMIX-Setup-<versión>.exe.sha256
```

El instalador es por usuario (no pide administrador). Opciones útiles en línea de comandos:
`/VERYSILENT` (sin ventanas), `/NOLAUNCH` (no abrir la app al terminar una instalación
silenciosa), `/DIR="C:\ruta"`.

## Publicar una actualización

Un solo comando sube la versión (1.0.0 → 1.0.1), hace commit de todo y lo sube a GitHub:

```powershell
powershell -ExecutionPolicy Bypass -File installer\release.ps1 "Qué cambia"
```

(`-Part minor` o `-Part major` para 1.1.0 / 2.0.0.) GitHub Actions
(`.github/workflows/release.yml`) detecta el cambio de versión, compila el instalador en
Windows, pasa el autotest y las pruebas, y publica la release con las notas generadas a
partir de los commits. Tarda unos 10 minutos.

Desde la pestaña *Actions → Release → Run workflow* se puede compilar y probar sin
publicar; el instalador queda como artefacto descargable.

Publicar a mano desde este PC sigue siendo posible:
`installer\build.ps1 -Publish -Notes "Qué cambia"`.

Las copias instaladas comprueban la última release al arrancar (y desde
*Opciones → Buscar actualizaciones...*). Si hay una versión nueva, la descargan, verifican su
SHA-256 y la instalan encima en silencio; AITOMIX se cierra y vuelve a abrirse conservando
los ajustes. Una release sin el fichero `.sha256` se ignora.
