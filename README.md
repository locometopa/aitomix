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
  youtube.py      música online (YouTube, SoundCloud): búsqueda y carga en memoria (yt-dlp), autoactualización
  keydetect.py    tonalidad (código Camelot) y reglas de mezcla armónica
  trackdb.py      memoria de cada canción: hot cues, cue, último loop, BPM/rejilla, tonalidad
  fxdsp.py        efectos Gate, Roll, Bitcrusher, Phaser, Reverb
  crates.py       "Mis listas" (M3U en %APPDATA%\AITOMIX\lists)
  broadcast.py    emisión en directo a un servidor Icecast (MP3)
  siren.py        sirenas y FX sintetizados en tiempo real (dub, antiaérea, bocina, láser, riser)
  visuals.py      visuales a pantalla completa para un proyector
  requests_server.py peticiones de canciones desde el móvil (página web en la red local)
  backup.py       copia de seguridad (exportar / importar en un .zip)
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
docs/MANUAL.md  manual de usuario (Opciones → Manual...)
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
  debajo una barra de fase: verde = en fase, amarillo/rojo = desfasado. Ocupan todo el ancho.
  La rueda del ratón hace zoom. Arrastrar la onda (mitad de arriba = A, de abajo = B) agarra
  la canción: sigue al ratón sin límite, del principio al final, y al soltar continúa.
  Opciones → *Tamaño de la onda* (Pequeña / Mediana / Grande) y *Forma de la onda* (Relleno /
  Barras / Contorno / Mitades: A arriba y B abajo sin superponerse).
- **Stems** (un efecto más: en la pestaña Efectos se elige *Stems* en cualquier hueco de un plato;
  VOZ / BATERÍA / BAJO / MELODÍA (melodía = el resto: teclados, guitarras, sintes...): clic quita/pone, clic derecho mantenido = solo esa parte mientras se
  pulsa; o atajos de teclado *Stems*): al cargar una canción hay stems rápidos por EQ en un par de segundos; después
  Demucs separa los reales en segundo plano (el porcentaje sale junto al BPM) y cambian solos
  a **IA**. Quedan en caché en `%APPDATA%\AITOMIX\stems` (máx. 3 GB). Opciones → *Stems IA*:
  Activo (GPU con DirectML, o CPU si no hay) / Solo CPU / Inactivo. Con varias GPU (portátiles con
  gráfica integrada + dedicada) usa la de alto rendimiento; tras la primera canción la opción
  muestra «· GPU» o «· CPU» y el nombre de la GPU en su ayuda. Demucs corre en un
  proceso aparte para no cortar nunca el audio.

## Manual

`docs/MANUAL.md` explica todas las funciones y cómo se usan, con las novedades de cada versión.
Se abre dentro del programa en **Opciones → Manual...** (va incluido en el instalador).
**Cada función nueva se documenta ahí en el mismo cambio**; las pruebas comprueban que cada
opción esté explicada y que haya una entrada para la versión actual.

## Novedades de la 1.0.20

- **Buscar en YouTube sin avisos** cuando hay canciones sonando, y barra y botones de búsqueda
  arreglados.
- **Índice de análisis en un solo archivo** (`analysis.db`): las canciones analizadas cargan más rápido.
- **Menos repintado** con todo parado.

## Novedades de la 1.0.15

- **Arranque sin canciones**: los platos empiezan vacíos; se quitó la precarga de las dos
  canciones de ejemplo (la app real ya no las carga; las pruebas y el self-test sí, en offscreen).
- **Caché de YouTube/SoundCloud en disco**: lo descargado se guarda en `%APPDATA%\AITOMIX\online-cache`
  (hasta 2 GB, LRU), así que recargar una canción es instantáneo y no la vuelve a bajar.
- **Compilación más flexible**: `build.ps1 -Portable` (ZIP sin Inno Setup) y `-Fast` (incremental);
  para iterar, `run_aitomix.bat` ejecuta sin compilar. Ver *Generar el instalador*.

## Novedades de la 1.0.14

- **Sugerir la siguiente canción**: el botón *Sugerir* en Buscar propone, de la biblioteca,
  las canciones que mejor combinan con la que suena (tono compatible y BPM cercano, contando
  la mitad y el doble). Aprovecha el análisis de tono y BPM ya existente.
- **Beat Jump** (`,` `.` y `Ctrl+,` `Ctrl+.`): salta 1 o 4 beats sin perder el compás; mueve el
  loop si hay uno puesto.
- **Modo Slip** (tecla **Y**): haz un loop o un scratch y, al soltar, la canción vuelve a donde iría.
- **Micrófono con talkover** (Opciones → *Micrófono*, tecla **G**): baja la música mientras hablas
  (*Talkover*) o suma la voz sin bajarla (*Mezcla*); la tarjeta se elige en Configuración del Sonido.
  La voz se graba y se emite igual que la música.
- **La ventana se ajusta a pantallas pequeñas** y las Opciones van en tres columnas compactas (1.0.13).

## Novedades de la 1.0.12

- **Quantize** (Opciones): hot cues, cue y loops caen en el beat; saltar a un hot cue sonando conserva la fase.
- **Rejilla editable**: clic derecho en la onda (fijar beat, mover ±5 ms, BPM ±0,05 / ×2 / ÷2) o Ctrl + arrastrar.
- **Cambio de tono** ±semitonos y **key match** con el otro plato, sin cambiar la velocidad.
- **Filtro** en la skin Moderna y atajos de filtro; **bocina, láser y riser** junto a la sirena.
- **Visuales** a pantalla completa (segunda pantalla), **peticiones desde el móvil** (Opciones →
  *Peticiones por móvil*, `app/requests_server.py`) y **copia de seguridad** (`app/backup.py`).
- Arranque más rápido (demos en segundo plano, análisis en paralelo).

## Novedades de la 1.0.7

- **SoundCloud** junto a YouTube en Buscar (Opciones → *Música online*). Se descartan los avances de
  30 s de las canciones de pago (Go+); las demás se cargan enteras en memoria.
- **Memoria de cada canción**: hot cues, punto de cue, último loop (acción *Reloop*), BPM y rejilla,
  y tonalidad se guardan solos y vuelven al cargar la canción otra vez.
- **Tonalidad y mezcla armónica**: cada canción tiene su código Camelot (8A, 9B...), en el plato
  (`%key` en las skins) y en la columna *Tono* de las listas, que se pone verde con las que
  combinan con la que suena (negrita = mismo tono). Las listas se ordenan pinchando la cabecera.
- **Grabar en MP3** (Grabar → *Formato*): graba en WAV y al parar lo convierte a MP3 de 320 kbps.
- **Efectos nuevos**: Gate (corta a ritmo), Roll (repite un trocito mientras está puesto),
  Bitcrusher, Phaser y Reverb.
- **AutoMix con stems** (Opciones): la transición va por partes: entra la batería, se cambian los
  bajos, luego la melodía y al final la voz, sin que choquen dos voces ni dos bajos.
- **Biblioteca**: *Analizar todo* (BPM y tono de todas las canciones en segundo plano) y
  **Mis listas** en el árbol de carpetas (clic derecho en una canción → *Añadir a lista*).
- **Modos de pad en pantalla** (skin Party): CUE / LOOP / SMPL / FX, compartidos con el controlador.
- **Emitir en directo** (Grabar): a un servidor Icecast (radio por internet) en MP3 128/192/320 kbps.
- Icono de AITOMIX en la barra de tareas de Windows.
- **Sirena dub** (1.0.9, pestaña Samples): suena mientras se mantiene el botón SIRENA y el eco sigue
  al soltar. Onda cuadrada / sierra / seno; modo sube / baja / ola / dos tonos; ruletas de velocidad,
  tono, profundidad, eco, tiempo de eco y volumen. También con un atajo de teclado (*Sirena dub*).
- **Sirena antiaérea** (1.0.10, modo *ANTIAÉREA* de la sirena): como las de la Segunda Guerra Mundial.
  Mientras se pulsa, el motor arranca y el tono sube hasta su nota y se mantiene (con el vaivén de la
  bocina girando); al soltar, se frena despacio. Ruletas propias: *Arranque* (0,5 a 12 s), *Tono*
  (nota de arriba) y *Giro*. Por defecto, como la grabación de referencia: 645 Hz y 4 s.

## YouTube

Desactivado por defecto: Opciones → *YouTube: Activo*. En la pestaña Buscar aparecen los
botones *Mi música / YouTube*; en YouTube se escribe y se pulsa Enter. Doble clic, clic
derecho → plato A/B, o arrastrar un resultado a un plato lo carga: el audio se baja una vez
(unos segundos) y queda en una **caché en disco** (`%APPDATA%\AITOMIX\online-cache`, hasta 2 GB
LRU; `youtube.clear_cache()` la vacía), así que volver a pedir esa canción carga al instante y sin
volver a descargar, incluso tras reiniciar o sin conexión. Las últimas canciones también quedan en
memoria (hasta 250 MB) mientras la app está abierta. Los stems de canciones online no se cachean.

Usa [yt-dlp](https://github.com/yt-dlp/yt-dlp). YouTube cambia a menudo; cuando una búsqueda
falla, la app baja la última versión de yt-dlp de PyPI (comprobando su SHA-256) a
`%APPDATA%\AITOMIX\yt-dlp` y la usa al volver a abrirse (también lo mira en segundo plano cada
3 días). Sacar el audio de YouTube va contra sus condiciones de uso: es para uso personal.

## Controles

- **Varita (Beatmix)**: clic izquierdo = iguala el BPM, alinea el beat y, si el plato está
  parado y el otro suena, arranca justo en el beat; clic derecho = solo iguala el BPM.
- **Flechas ← →**: ajuste fino del plato activo; la onda se mueve hacia donde apunta la flecha
  (sonando: acelera/frena un 2 % mientras se mantiene; parado: 10 ms por pulsación). El
  crossfader pasa a Mayús+← →.
- **Modo EQ** (Opciones): *Frecuencias* (ecualizador normal) o *Stems*: los potenciómetros manejan
  partes de la canción (graves = batería + bajo, medios = melodía, agudos = voz); a la izquierda
  baja hasta silenciar, al centro queda igual, a la derecha sube; el corte (clic derecho) la quita.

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
La skin **Party** (`tools/make_party_skin.py`, 1000 × 732) tiene su propia disposición, la del
controlador: onda grande arriba; en cada plato pantalla (artista, título, tiempo, BPM), barra de
progreso (clic = ir ahí), jog (soltar una canción para cargarla; girarlo mueve la canción como un
disco), 4 pads = hot cues, loops 1/2/4/8, SYNC / CUE / ▶II y pitch vertical; en el centro LEVEL /
TREBLE / BASS / FILTER por canal, LOAD 1/2, HEADPHONE, MAIN, botones de auriculares, AUTO MIX,
faders y crossfader; pestañas con nombre encima del panel de abajo.

### Formato de skin: extensiones de AITOMIX
- `<AtomixSkin width=".." height="..">`: cualquier tamaño de ventana; `<browser>` donde se quiera.
- `<button action="...">` admite cualquier acción de los atajos (p. ej. `hotcue1`..`hotcue4`, `pfl`,
  `sync`, `load_selected`, `effect1`, `stem_vocals`); con `chan` va al plato 1 o 2.
- `<slider>`: acciones nuevas `filter` (centro = apagado), `master`, `head_gain`, `cue_mix`, y
  `orientation="bar"` = barra de progreso (se pinta la imagen `<selected>` hasta el valor).
- `<dropzone jog="true">` con `<mousecircle>`: jog que se gira con el ratón.

Datos del usuario: ajustes en el registro (`HKCU\Software\AtomixMP3Replica`), caché de BPM
y descargas en `%APPDATA%\AITOMIX`. Ni las actualizaciones ni la desinstalación los borran.

## Ejecutar desde el código

```powershell
python -m pip install -r requirements.txt
python app\main.py
```

## Pruebas

```powershell
python tests\run_all.py              :: todas
python tests\run_all.py --rapidas    :: solo las rapidas y deterministas
python tests\run_all.py --lentas     :: solo las lentas o sensibles al reloj/red
```

Usan un `%APPDATA%` temporal y una clave de registro aparte; abren la tarjeta de sonido real
pero sin sonar.

Las suites estan repartidas en dos grupos (ver `LENTAS` en `tests/run_all.py`): las **rapidas**
tardan segundos y son deterministas; las **lentas** (`async_load`, `youtube`, `model_download`,
`stems_wave_skins`) dependen del reloj o de internet, asi que se **reintentan una vez** antes de
darse por falladas. El vigilante (`vigilar_tests.bat`) pasa primero las rapidas y, solo si van en
verde, las lentas, de modo que un fallo real se ve enseguida en `resultado.txt`.

`tests/vm/` son sustitutos (de la tarjeta de sonido y de Qt) que **solo** se usan en Linux para
poder pasar las pruebas de logica sin interfaz; en Windows no intervienen.

## Generar el instalador

Doble clic en **`compilar.bat`**: pregunta la versión (Enter = la misma; escribe otra, p. ej.
`1.0.1`, para subirla), la guarda en `app/version.py` y genera:

```
dist\installer\AITOMIX-Setup-<versión>.exe
```

Por dentro crea un entorno virtual limpio (`.venv-build`), empaqueta con PyInstaller,
ejecuta `AITOMIX.exe --selftest` y construye el instalador con
[Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`).

Para instalar o actualizar, ejecuta el `.exe` generado: una versión nueva se instala encima
de la anterior y conserva los ajustes. Es por usuario (no pide administrador). Opciones en
línea de comandos: `/VERYSILENT` (sin ventanas), `/NOLAUNCH` (no abrir la app tras una
instalación silenciosa), `/DIR="C:\ruta"`.

### Compilar más rápido / alternativas

La compilación tarda porque *congela* todo Python con PyInstaller y luego construye el instalador.
Para el día a día no hace falta compilar:

- **Probar un cambio**: ejecuta la app desde el código con **`run_aitomix.bat`** (o
  `python app\main.py`). No compila nada: es instantáneo. Compila el instalador solo para publicar.
- **ZIP portable** (sin Inno Setup): `build.ps1 -Portable` genera
  `dist\installer\AITOMIX-<versión>-portable.zip`. Se descomprime y se ejecuta `AITOMIX.exe`
  directamente (sin instalar, sin administrador). Es más rápido de generar que el instalador.
- **Compilación incremental**: `build.ps1 -Fast` reutiliza la compilación anterior en vez de
  rehacerla desde cero (mucho más rápido al compilar a menudo). Usa una compilación completa (sin
  `-Fast`) para una publicación.

Ejemplo: `powershell -ExecutionPolicy Bypass -File installer\build.ps1 -Portable -Fast`

## Control de versiones

El código está en GitHub: https://github.com/locometopa/aitomix (`git commit` / `git push`
como cualquier proyecto). `dist/` y `.venv-build/` no se suben.

La app incluye un comprobador de actualizaciones por GitHub Releases (`app/updater.py`)
que está **desactivado** (`UPDATE_REPO = ""` en `app/version.py`).
