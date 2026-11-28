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

Doble clic en **`compilar.bat`**: pregunta la versión (Enter = la misma; escribe otra, p. ej.
`1.0.1`, para subirla), la guarda en `app/version.py` y genera:

```
dist\installer\AITOMIX-Setup-<versión>.exe
```

**`vigilar.bat`** lo hace solo: déjalo abierto y, cada vez que guardes cambios en `app\` o
`assets\`, espera a que termines de guardar (8 s sin cambios), genera el instalador de la
versión actual y avisa con un pitido (un pitido grave si falla). Si cambias algo mientras
compila, vuelve a compilar al terminar. Tarda unos 3 minutos por compilación.

Por dentro crea un entorno virtual limpio (`.venv-build`), empaqueta con PyInstaller,
ejecuta `AITOMIX.exe --selftest` y construye el instalador con
[Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`).

Para instalar o actualizar, ejecuta el `.exe` generado: una versión nueva se instala encima
de la anterior y conserva los ajustes. Es por usuario (no pide administrador). Opciones en
línea de comandos: `/VERYSILENT` (sin ventanas), `/NOLAUNCH` (no abrir la app tras una
instalación silenciosa), `/DIR="C:\ruta"`.

## Control de versiones

El código está en GitHub: https://github.com/locometopa/aitomix (`git commit` / `git push`
como cualquier proyecto). `dist/` y `.venv-build/` no se suben.

La app incluye un comprobador de actualizaciones por GitHub Releases (`app/updater.py`)
que está **desactivado** (`UPDATE_REPO = ""` en `app/version.py`).
