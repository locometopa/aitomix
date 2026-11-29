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
  waveview.py     ondas para mezclar (A y B superpuestas, rejilla de beats, fase)
  effects.py      catálogo de efectos (nombre, categoría, parámetros) para el panel Efectos
  fxrack.py       panel Efectos: rack por plato (selector, ON, potenciómetros) + columna de stems
  youtube.py      YouTube como fuente: búsqueda y carga en memoria (yt-dlp), autoactualización de yt-dlp
  midi.py         controladores MIDI (WinMM, sin paquetes extra): perfiles, pads, jog, LEDs, aprender
  stems.py        stems: rápidos por EQ al cargar, luego IA (Demucs) en segundo plano + caché
  stems_demucs.py separación con Demucs (htdemucs) en ONNX Runtime (GPU DirectML o CPU)
  updater.py      actualizaciones desde GitHub Releases
  version.py      versión y repositorio de actualizaciones
  paths.py        rutas (recursos / datos de usuario)
assets/         skins (Default, Negro, Moderna, Party), idiomas, samples, canciones de demo, UI original
  Controllers/    perfiles de controladores MIDI (numark_party_mix.json)
  models/         htdemucs.onnx (no está en git: 174 MB; ver abajo)
installer/      build.ps1, aitomix.spec (PyInstaller), aitomix.iss (Inno Setup), icono
tools/          generadores de las skins Negro/Moderna/Party y exportación/comprobación de Demucs
tests/          pruebas (python tests/run_all.py)
```

### Modelo de stems IA

`assets/models/htdemucs.onnx` pesa 174 MB: no está en git ni dentro del instalador. La app lo
descarga sola la primera vez que hacen falta los stems IA (de la release `models-v1` de GitHub,
comprobando tamaño y SHA-256, y continuando si se corta) a `%APPDATA%\AITOMIX\models`;
mientras tanto hay stems rápidos y el porcentaje sale como «IA ↓ 40%». Desde el código, si
existe `assets/models/htdemucs.onnx` se usa ese. Para regenerarlo (crea `.venv-export` con
PyTorch solo para exportar; la app no usa PyTorch):

```powershell
py -3.12 -m venv .venv-export
.venv-export\Scripts\python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv-export\Scripts\python -m pip install demucs --no-deps
.venv-export\Scripts\python -m pip install einops julius openunmix omegaconf pyyaml dora-search tqdm onnx onnxscript onnxruntime-directml av numpy scipy
.venv-export\Scripts\python tools\export_demucs_onnx.py
```

## Ondas, efectos y stems

- **Efectos** (pestaña Efectos): un rack por plato (A a la izquierda, B a la derecha) con 3
  huecos iguales. En cada uno: el nombre del efecto (clic = menú por categorías), el botón
  ON/OFF y sus potenciómetros con el valor real (Hz, beats, %): arrastrar arriba/abajo (Mayús
  = fino), rueda del ratón, doble clic = valor inicial. Para añadir un efecto nuevo: su DSP en
  `audio_engine.Deck` (atributo `fx_<nombre>` y parámetros 0..1) y una entrada en
  `app/effects.py`; el panel lo muestra solo.
- **Ondas** (Opciones → *Ondas: Modernas/Clásicas*): una sola fila con los dos platos
  superpuestos a la misma escala de tiempo real: A en azul, B en naranja, y donde coinciden
  (bombos a la vez) se ve blanco. La rejilla de beats de A va en la mitad de arriba y la de B
  en la de abajo; sincronizados, forman una sola línea. Cue en amarillo, loop en verde, y
  debajo una barra de fase: verde = en fase, amarillo/rojo = desfasado. La rueda del ratón
  hace zoom; arrastrar en la mitad de arriba hace scratch en A, en la de abajo en B.
- **Stems** (un efecto más: en la pestaña Efectos se elige *Stems* en cualquier hueco de un plato;
  VOZ / BAT / BAJ / RES: clic quita/pone, clic derecho mantenido = solo esa parte mientras se
  pulsa; o atajos de teclado *Stems*): al cargar una canción hay stems rápidos por EQ en un par de segundos; después
  Demucs separa los reales en segundo plano (el porcentaje sale junto al BPM) y cambian solos
  a **IA**. Quedan en caché en `%APPDATA%\AITOMIX\stems` (máx. 3 GB). Opciones → *Stems IA*:
  Activo (GPU con DirectML, o CPU si no hay) / Solo CPU / Inactivo. Con varias GPU (portátiles con
  gráfica integrada + dedicada) usa la de alto rendimiento; tras la primera canción la opción
  muestra «· GPU» o «· CPU» y el nombre de la GPU en su ayuda. Demucs corre en un
  proceso aparte para no cortar nunca el audio.

## YouTube

Desactivado por defecto: Opciones → *YouTube: Activo*. En la pestaña Buscar aparecen los
botones *Mi música / YouTube*; en YouTube se escribe y se pulsa Enter. Doble clic, clic
derecho → plato A/B, o arrastrar un resultado a un plato lo carga: el audio se baja a la
memoria (unos segundos) y no se escribe ningún archivo; los stems de esas canciones tampoco
se guardan en la caché. Las últimas canciones (hasta 250 MB) quedan en memoria mientras la
app está abierta.

Usa [yt-dlp](https://github.com/yt-dlp/yt-dlp). YouTube cambia a menudo; cuando una búsqueda
falla, la app baja la última versión de yt-dlp de PyPI (comprobando su SHA-256) a
`%APPDATA%\AITOMIX\yt-dlp` y la usa al volver a abrirse (también lo mira en segundo plano cada
3 días). Sacar el audio de YouTube va contra sus condiciones de uso: es para uso personal.

## Controles

- **Varita (Beatmix)**: clic izquierdo = iguala el BPM, alinea el beat y, si el plato está
  parado y el otro suena, arranca justo en el beat; clic derecho = solo iguala el BPM.
- **Flechas ← →**: ajuste fino de la onda del plato activo (sonando: frena/acelera un 2 %
  mientras se mantiene; parado: mueve 10 ms por pulsación). El crossfader pasa a Mayús+← →.

## Controlador MIDI (Numark Party Mix)

Se conecta solo al enchufarlo (perfil `assets/Controllers/numark_party_mix.json`, números MIDI
tomados del mapeo público de Mixxx). PLAY / CUE / SYNC, faders, LEVEL / TREBLE / BASS,
crossfader, MAIN, auriculares (botones de pre-escucha, volumen y mezcla), BROWSE (girar =
mover la lista, pulsar = cargar en el plato libre), LOAD 1 / 2, plato (sonando: acelerar /
frenar; parado: buscar; modo scratch: scratch). PAD MODE: *Hot Cue* (4 hot cues por plato,
marcados en la onda), *Loop* (1 / 2 / 4 / 8 beats), *Sample* (samples 1-4 en A, 5-8 en B),
*Effect* (pads 1-3 = huecos de efectos del plato, pad 4 = quitar/poner la voz). Los LEDs
siguen el estado. El knob FILTER no está en el mapeo público: Opciones → *Controlador MIDI...*
→ seleccionarlo → *Aprender* y girarlo. Lo aprendido se guarda en `%APPDATA%\AITOMIX\controllers`.
La skin **Party** imita el aspecto del controlador (`tools/make_party_skin.py`).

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
