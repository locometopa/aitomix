# Manual de AITOMIX

AITOMIX es una mesa de DJ de dos platos (A a la izquierda, B a la derecha) basada en AtomixMP3,
con muchas cosas nuevas: ondas para mezclar, stems con IA, efectos, tonalidad, música online,
controlador MIDI, grabación, emisión en directo, visuales y peticiones desde el móvil.

Este manual se abre dentro del programa en **Opciones → Manual...** y se amplía con cada versión.
Al final está la lista de **novedades por versión**.

## Índice

1. Lo básico: cargar, reproducir y mezclar
2. Las ondas
3. Cue, hot cues, loops y quantize
4. Rejilla de beats (beatgrid) y BPM
5. Tonalidad, mezcla armónica y cambio de tono
6. Ecualizador, filtro y modo EQ por stems
7. Stems (voz, batería, bajo, melodía)
8. Efectos
9. Samples, sirenas y FX (bocina, láser, riser)
10. AutoMix
11. Biblioteca, listas y búsqueda
12. Música online: YouTube y SoundCloud
13. Memoria de cada canción
14. Grabar y emitir en directo
15. Visuales a pantalla completa
16. Peticiones desde el móvil
17. Controlador MIDI (Numark Party Mix)
18. Skins
19. Copia de seguridad
20. Opciones
21. Atajos de teclado
22. Novedades por versión

---

## 1. Lo básico: cargar, reproducir y mezclar

- **Cargar una canción**: arrástrala desde la lista a un plato, haz doble clic, o selecciónala
  y pulsa **Enter** (va al plato activo; **Ctrl+1** = plato A, **Ctrl+2** = plato B).
  El plato activo se cambia con **Tab**.
- **Reproducir**: botón ▶ o **Espacio** / **P**. **S** = stop (vuelve al cue).
- **Pitch** (velocidad): la barra del plato, **RePág / AvPág**, y **Retroceso** lo pone a 0.
  Con **Master Tempo** (Opciones) cambiar la velocidad no cambia el tono.
- **Crossfader**: la barra del centro; con el teclado **Mayús+← / Mayús+→**, **↓** = al centro.
- **Varita (Beatmix, tecla M)**: clic izquierdo = iguala el BPM, alinea el beat y, si el plato
  está parado y el otro suena, arranca justo en el beat. Clic derecho = solo iguala el BPM.
- **Ajuste fino con las flechas ← →**: la onda se mueve hacia donde apunta la flecha. Sonando,
  acelera o frena un 2 % mientras se mantiene; parado, 10 ms por pulsación.
- **Auriculares (pre-escucha)**: botón de auriculares del plato; el volumen y la mezcla de
  auriculares están en la skin y en *Configuración del Sonido...* se elige cómo lo usas
  (solo altavoces, o altavoces + auriculares; la mesa de mezclas externa está en *Opciones avanzadas*).

## 2. Las ondas

Las dos canciones se ven en una sola fila, a la misma escala de tiempo: **A en azul, B en
naranja**; donde coinciden (bombos a la vez) se ve blanco.

- La rejilla de beats de A va en la mitad de arriba y la de B en la de abajo. Si están
  sincronizadas, forman una sola línea. Debajo hay una barra de fase: verde = en fase,
  amarillo/rojo = desfasado.
- Cue en amarillo, loop en verde, hot cues marcados con su número.
- **Rueda del ratón** = zoom.
- **Arrastrar la onda** (mitad de arriba = A, de abajo = B) agarra la canción como un disco:
  sigue al ratón, incluso antes del principio (para empezar justo en el primer beat), y al
  soltar continúa.
- **Ctrl + arrastrar** mueve la rejilla de beats (ver apartado 4).
- **Clic derecho** en la onda abre el menú de rejilla y tono de ese plato.
- Opciones → *Ondas* (Modernas / Clásicas), *Tamaño de la onda* (Pequeña / Mediana / Grande) y
  *Forma de la onda* (Relleno / Barras / Contorno / Mitades: A arriba y B abajo sin superponerse).

## 3. Cue, hot cues, loops y quantize

- **Cue (C)**: parado, fija el cue; sonando, vuelve al cue. **Mayús+C** = fijar el cue aquí.
- **Hot cues 1-4**: el primer toque guarda el punto, los siguientes saltan a él. Se borran con
  las acciones *Borrar hot cue* (atajos) o con el controlador. Se guardan con la canción.
- **Loops**: teclas **1 / 2 / 3 / 4** = loop de 1 / 2 / 4 / 8 beats; **0** = quitar.
  **Reloop** (atajo) vuelve a poner el último loop que usaste en esa canción.
- **Beat Jump**: salta un número de beats sin perder el compás. Teclas **,** y **.** = 1 beat
  atrás/adelante; **Ctrl+,** y **Ctrl+.** = 4 beats. Si hay un loop puesto, el loop salta contigo.
- **Modo Slip** (tecla **Y**): mientras está activo, puedes hacer un loop o un scratch y, al
  quitarlo, la canción sigue **donde iría** si no hubieras tocado nada (por debajo nunca se para).
  Ideal para meter un loop o un scratch rápido y volver al sitio sin descuadrar la mezcla.
- **Quantize** (Opciones → *Quantize*, activo por defecto; también atajo *Quantize sí/no*):
  - los hot cues y el cue se guardan **justo en el beat** más cercano;
  - los loops empiezan en el beat (nunca a destiempo);
  - al saltar a un hot cue con la canción sonando, el salto **conserva la fase**: no se pierde
    el compás.

  Desactívalo si quieres marcar un punto exacto que no cae en un beat (una voz suelta, un efecto).

## 4. Rejilla de beats (beatgrid) y BPM

AITOMIX detecta el BPM y el primer beat de cada canción. Si la rejilla no cae bien (canciones
con intro sin ritmo, música en directo, BPM a la mitad o al doble), se corrige a mano:

- **Clic derecho en la onda** → menú del plato:
  - *Fijar un beat aquí*: el beat que suena ahora pasa a ser un beat de la rejilla.
  - *Mover la rejilla 5 ms a la izquierda / derecha*.
  - *BPM +0,05 / -0,05*, *BPM ×2*, *BPM ÷2* (se mantiene el beat que suena).
  - *Volver a la detectada*.
- **Ctrl + arrastrar la onda**: mueve la rejilla con el ratón hasta que las líneas caigan en los bombos.
- Todo esto también son atajos de teclado (categoría *Rejilla y tono*).
- La rejilla corregida se guarda con la canción (apartado 13) y la usan la varita, el sync,
  los loops, el quantize y el AutoMix.

## 5. Tonalidad, mezcla armónica y cambio de tono

- Cada canción tiene su **código Camelot** (8A, 9B...), visible en el plato y en la columna
  *Tono* de las listas. La columna se pone **verde** en las canciones que combinan con la que
  suena (negrita = mismo tono). Ordena la lista pinchando en la cabecera.
- **Cambio de tono** (key shift): clic derecho en la onda → *Tono +1 / -1 semitono*,
  *Igualar tono con el otro plato* (key match: busca el desplazamiento más pequeño, hasta ±6
  semitonos, que deja las dos canciones en tonos compatibles) o *Tono original*.
  El plato muestra la tonalidad resultante y el desplazamiento (por ejemplo «9A +2»).
  La velocidad no cambia: solo el tono.

## 6. Ecualizador, filtro y modo EQ por stems

- **EQ de 3 bandas** por plato (graves, medios, agudos). Clic derecho en un potenciómetro = corte
  (kill). Atajos: **Ctrl+B / Ctrl+M / Ctrl+H** = kill de graves / medios / agudos.
- **Filtro**: un solo potenciómetro por plato. Al centro está apagado; a la izquierda = paso bajo
  (quita agudos), a la derecha = paso alto (quita graves). Está en la skin **Moderna** (debajo de
  los faders) y en **Party**, y también como efecto *Filter*. Atajos: *Filtro: hacia paso bajo /
  hacia paso alto / quitar*.
- **Modo EQ** (Opciones): *Frecuencias* (ecualizador normal) o *Stems*: los potenciómetros
  manejan partes de la canción (graves = batería + bajo, medios = melodía, agudos = voz); a la
  izquierda baja hasta silenciar, al centro queda igual, a la derecha sube; el corte la quita.

## 7. Stems (voz, batería, bajo, melodía)

Los stems separan la canción en **VOZ / BATERÍA / BAJO / MELODÍA** (melodía = el resto:
teclados, guitarras, sintes...).

- En la pestaña **Efectos**, elige *Stems* en cualquier hueco de un plato. Clic = quitar/poner
  esa parte; **clic derecho mantenido** = solo esa parte mientras lo mantienes.
- Al cargar una canción hay stems rápidos (por EQ) en un par de segundos; después la **IA
  (Demucs)** separa los de verdad en segundo plano (el porcentaje sale junto al BPM) y cambian
  solos a «IA». Quedan en caché (máx. 3 GB) para la próxima vez.
- El modelo de IA (174 MB) se descarga solo la primera vez que hace falta («IA ↓ 40%»).
- Opciones → *Stems IA*: Activo (usa la GPU si hay, o la CPU) / Solo CPU / Inactivo.
- Atajos: voz, batería, bajo, resto, *Solo voz (acapella)*, *Sin voz (instrumental)*, *Todos*.

## 8. Efectos

Pestaña **Efectos**: un rack por plato (A a la izquierda, B a la derecha) con 3 huecos.
En cada hueco: el nombre del efecto (clic = elegir otro), el botón ON/OFF y sus potenciómetros
con el valor real (Hz, beats, %). Arrastrar arriba/abajo (Mayús = fino), rueda del ratón,
doble clic = valor inicial. Teclas **Q / W / E** = encender/apagar los efectos 1 / 2 / 3.

| Efecto | Qué hace |
|---|---|
| Filter | Filtro paso bajo / paso alto con resonancia |
| Flanger | Barrido metálico clásico |
| Echo | Eco a ritmo (en beats) |
| Over-Loop | Repite un trozo encima de la canción que sigue sonando |
| Brake | Frenazo de plato de vinilo; su duración es ajustable |
| Gate | Corta el sonido a ritmo |
| Phaser | Barrido de fase suave |
| Bitcrusher | Sonido «roto», de baja resolución |
| Reverb | Reverberación (sala) |
| Roll | Repite un trocito mientras está puesto; al quitarlo, la canción sigue donde iba |
| Stems | Quitar / poner voz, batería, bajo y melodía (apartado 7) |

## 9. Samples, sirenas y FX (bocina, láser, riser)

- **Samples**: pestaña *Samples*, 12 sonidos; teclas **F1 a F12**.
- **Bloque SIRENAS Y FX** (pestaña Samples). Todos suenan **mientras mantienes el botón**:
  - **SIRENA** (dub): onda cuadrada / sierra / seno y modo *SUBE / BAJA / OLA / 2 TONOS*.
    Ruletas: velocidad, tono, profundidad, eco, tiempo de eco y volumen. Al soltar, el eco
    sigue rebotando.
  - **ANTIAÉREA** (modo de la sirena): como las de la Segunda Guerra Mundial: arranca, sube
    hasta su nota y se mantiene; al soltar, se frena despacio. Ruletas *Arranque*, *Tono*, *Giro*.
  - **BOCINA** (air horn): el típico «poo-poo-poo» de reggae/dancehall. Ruletas *Ráfagas*
    (largo de cada toque), *Nota* y *Caída*.
  - **LÁSER**: disparos que caen en picado. Ruletas *Repetir* (cada cuánto) y *Largo*.
  - **RISER**: subida de tensión (sierra + ruido que sube) para antes de un drop. Ruletas
    *Duración*, *Final* y *Ruido*. Al soltar se apaga en 0,3 s.
- Ruletas: arrastrar, doble clic = valor inicial. Cada modo guarda sus propias ruletas.
- Atajos: *Sirena / FX*, *Bocina de aire*, *Láser*, *Riser*, *Sirena antiaérea* (todos mientras
  se pulsa la tecla).

## 10. AutoMix

- **A** = mezclar ahora al otro plato. *AutoMix de la Playlist* mezcla la lista sola.
- Opciones: *Inicio del AutoMix* (cue, primer beat, principio), *Fin del AutoMix* (último beat,
  final, hot cue 1) y *Duración del Mix*.
- **AutoMix con stems** (Opciones): la transición va por partes: entra la batería, se cambian
  los bajos, luego la melodía y al final la voz, sin que choquen dos voces ni dos bajos.
- *Auto BPM*, *Auto Sincronización*, *Auto Ganancia* y *Auto Pitch-Reset* ayudan en las mezclas.

## 11. Biblioteca, listas y búsqueda

- **Árbol de carpetas** a la izquierda: Favoritos, Escritorio, Mi PC y **Mis listas**.
  Para crear una lista: clic derecho en una canción → *Añadir a lista*.
- **Analizar todo**: calcula BPM y tono de todas las canciones en segundo plano.
- **Playlist** a la derecha (Mayús+Enter añade la canción seleccionada).
- **Buscar**: escribe parte del nombre o del artista.
- Las listas se ordenan pinchando la cabecera (BPM, Tono...).
- **Sugerir**: el botón *Sugerir* (arriba, en Buscar) propone, de tu biblioteca, las canciones
  que mejor enganchan con la que está sonando: **tono compatible** (mismo tono o armónico) y
  **BPM cercano** (cuenta también la mitad y el doble). Doble clic o los botones la cargan en un
  plato. Para que salgan bien, analiza antes la biblioteca (*Analizar todo*).

## 12. Música online: YouTube y SoundCloud

- Opciones → *YouTube: Activo*. En **Buscar** aparecen *Mi música / YouTube / SoundCloud*.
- Escribe y pulsa **Enter**. Doble clic, clic derecho → plato A/B, o arrastra el resultado a un plato.
- El audio se baja una vez (unos segundos) y **se guarda en una caché en disco**
  (`%APPDATA%\AITOMIX\online-cache`, hasta 2 GB, las más antiguas se van borrando solas): la
  próxima vez que pidas esa canción, incluso tras reiniciar o sin conexión, **carga al instante**
  y sin volver a descargar.
- En SoundCloud se descartan los avances de 30 s de las canciones de pago.
- **Favoritas online** (solo un marcador): clic derecho sobre un resultado → *Añadir a Favoritas
  online* (★). El botón **★ Favoritas** de Buscar las lista todas juntas, así las tienes a mano sin
  volver a buscar; doble clic o **arrástralas** a un plato. Marcar como favorita **no** descarga
  nada: la canción se sigue trayendo de internet (o de la caché) al cargarla.
- **Descargar al disco** (guarda el archivo): clic derecho sobre una favorita (o cualquier
  resultado) → *Descargar al disco*. Guarda la canción como un archivo real en la carpeta de
  descargas (por defecto `Documentos\AITOMIX\Descargas`, que se crea sola y se añade a
  *Favoritos*), así la tienes para siempre, sin conexión y con carga instantánea. Eliges tú cuáles
  descargar. En la lista de **★ Favoritas** las descargadas salen en **verde con ✓** (y se cargan ya
  desde el archivo) y las que solo están marcadas salen con ★.
- **Cambiar la carpeta de descargas**: *Opciones → Carpeta de Descargas...* y elige la carpeta.
  (También funciona la variable de entorno `AITOMIX_DOWNLOADS`.)
- Si una búsqueda falla, AITOMIX se actualiza solo la herramienta de descarga (yt-dlp).
- Es para uso personal: sacar el audio de YouTube va contra sus condiciones.

## 13. Memoria de cada canción

Sin hacer nada, cada canción recuerda: **hot cues, punto de cue, último loop, BPM y rejilla
(también la corregida a mano) y tonalidad**. Al volver a cargarla, todo vuelve.
Si el archivo cambia (otra versión con el mismo nombre), no hereda los datos viejos.
Puedes tener la misma canción en los dos platos: cada plato guarda solo lo que cambias en él.

## 14. Grabar y emitir en directo

- **Grabar** (pestaña Grabar, tecla **R**): graba la mezcla. *Formato*: WAV o **MP3 de 320 kbps**
  (graba en WAV y al parar lo convierte). *Partir a otra pista* empieza un archivo nuevo sin cortar.
- **Emitir en directo**: en Grabar, configura un servidor **Icecast** (radio por internet) y
  emite en MP3 a 128 / 192 / 320 kbps.
- **Micrófono (talkover)**: Opciones → *Micrófono* lo enciende: *Talkover* baja la música sola
  mientras hablas y la vuelve a subir al callar; *Mezcla* suma tu voz sin bajar la música.
  La tarjeta del micrófono y su volumen se eligen en *Configuración del Sonido...* → *Opciones avanzadas*. La tecla **G**
  lo enciende y apaga al momento. La voz se graba y se emite igual que la música.

## 15. Visuales a pantalla completa

Opciones → *Seleccionar Plugin Visual...* abre los visuales: imágenes que se mueven con la música
para un proyector o una tele. Si hay una segunda pantalla se abren en ella; si no, en la misma.

- Efectos: **Espectro** (barras de frecuencias), **Túnel** (anillos que laten con el beat),
  **Osciloscopio** (la onda) y **Estrellas** (más rápidas con los graves).
- Teclas en la ventana de visuales: **Espacio** o **→** = siguiente efecto, **A** = cambio
  automático cada 30 s, **T** = mostrar/ocultar el título de la canción, **F** o doble clic =
  pantalla completa / ventana, **Esc** = cerrar.

## 16. Peticiones desde el móvil

1. Opciones → *Peticiones por móvil: Activo*. Sale una dirección como `http://192.168.1.20:8765`.
2. La gente conectada a **tu misma red Wi‑Fi** la abre en el móvil, busca en tu música y pulsa *Pedir*.
   Solo ven título y artista (nunca tus carpetas). Máximo 5 peticiones por móvil cada 10 minutos.
3. En la pestaña **Buscar** aparece el botón **Peticiones (n)**: abre la lista ordenada por
   número de votos, con quién la pidió. Desde ahí: *A la playlist*, cargar en un plato o *Quitar*.

Si Windows pregunta por el firewall la primera vez, permite el acceso en redes **privadas**.

## 17. Controlador MIDI (Numark Party Mix)

Se conecta solo al enchufarlo. Funcionan PLAY / CUE / SYNC, faders, LEVEL / TREBLE / BASS,
crossfader, MAIN, auriculares, BROWSE (girar = mover la lista, pulsar = cargar), LOAD 1 / 2 y
el plato (sonando: acelerar / frenar; parado: buscar; modo scratch: scratch).

**PAD MODE**: *Hot Cue* (4 por plato), *Loop* (1 / 2 / 4 / 8 beats), *Sample* (1-4 en A,
5-8 en B), *Effect* (pads 1-3 = efectos del plato, pad 4 = quitar/poner la voz). Los LEDs
siguen el estado. Los modos de pad también están en pantalla en la skin Party.

**Aprender** un control (por ejemplo el knob FILTER): Opciones → *Controlador MIDI...* →
selecciona la acción → *Aprender* → mueve el control. Se guarda.

## 18. Skins

Opciones → *Cambiar Skin...*:

- **Default**: la original de AtomixMP3.
- **Negro**: la misma en oscuro.
- **Moderna**: estilo actual, con potenciómetros de **filtro** debajo de los faders.
- **Party**: con la disposición del controlador Numark Party Mix (onda grande, jogs, pads,
  filtro, barra de progreso: clic = ir ahí).

## 19. Copia de seguridad

Opciones → *Copia de seguridad...*:

- **Exportar copia...**: guarda en un `.zip` tus ajustes, atajos, skin, listas, biblioteca,
  BPM, la memoria de cada canción (hot cues, rejilla, tono) y los controles MIDI aprendidos.
- **Importar copia...**: los recupera (por ejemplo en otro PC). Después cierra y vuelve a abrir AITOMIX.

No guarda las canciones, ni los stems, ni el modelo de IA (se rehacen solos).

## 20. Opciones

Las opciones están repartidas en tres columnas agrupadas por temas, con un título encima de
cada grupo:

- **Mezcla** y **AutoMix** (columna 1): scratch, tempo, pitch, crossfader, quantize y las ayudas
  automáticas; debajo, el inicio, el fin, la duración y los stems del AutoMix.
- **Audio** y **Ondas y Visual** (columna 2): ecualizador, modo EQ, stems IA y micrófono; debajo,
  las ondas, los charts, las info-burbujas, el plugin visual y el skin.
- **Online** y **Sistema** (columna 3): peticiones por móvil y música online; debajo, el sonido,
  los atajos, el MIDI, la copia de seguridad, el historial, el manual, la **carpeta de descargas**, la
  seguridad, la multi instancia y el idioma.

| Opción | Para qué sirve |
|---|---|
| Scratch | Cómo responde el plato al ratón (activo, mantener, inactivo) |
| Master Tempo | Cambiar la velocidad sin cambiar el tono |
| Rango del Pitch | Cuánto puede cambiar la velocidad |
| Crossfader | Curva del crossfader |
| Ecualizador | Activar / desactivar el EQ |
| Seguridad | Preguntar antes de parar o cambiar la canción de un plato que suena |
| Charts | Recoger estadísticas de las canciones que suenan |
| Info-Burbujas | Mostrar las ayudas al pasar el ratón |
| Multi Instancia | Permitir abrir AITOMIX dos veces |
| Peticiones por móvil | Página para que el público pida canciones (apartado 16) |
| Micrófono | Micrófono con talkover: Talkover / Mezcla / apagado (apartado 14) |
| Quantize | Hot cues, cue y loops en el beat (apartado 3) |
| Modo EQ | Frecuencias o Stems (apartado 6) |
| YouTube / Música online | Buscar, marcar favoritas (★) y descargar de YouTube y SoundCloud (apartado 12) |
| Auto BPM / Sincronización / Ganancia / Pitch-Reset | Ayudas automáticas al cargar y mezclar |
| Inicio / Fin / Duración del AutoMix, AutoMix con stems | Apartado 10 |
| Ondas, Tamaño y Forma de la onda | Apartado 2 |
| Stems IA | GPU / Solo CPU / Inactivo (apartado 7) |
| Configuración del Sonido... | Tarjeta de sonido y salidas (altavoces, auriculares) |
| Cambiar Skin... | Apartado 18 |
| Seleccionar Plugin Visual... | Visuales (apartado 15) |
| Atajos de Teclado... | Cambiar cualquier atajo (apartado 21) |
| Controlador MIDI... | Apartado 17 |
| Copia de seguridad... | Apartado 19 |
| Carpeta de Descargas... | Dónde se guardan las canciones online descargadas (apartado 12) |
| Historial... | Guarda la lista de canciones que han sonado |
| Manual... | Este manual |
| Language | Idioma (Español, English, Français, German) |

## 21. Atajos de teclado

Se cambian en Opciones → *Atajos de Teclado...* (cualquier acción, para el plato activo, el
que suena, el izquierdo o el derecho). Los de serie:

| Tecla | Acción |
|---|---|
| Tab | Cambiar plato activo |
| Espacio / P | Play / Pause |
| S | Stop (vuelve al cue) |
| C / Mayús+C | Cue / Fijar cue aquí |
| M | Beatmix (varita) |
| ← / → | Mover la onda (ajuste fino) |
| Ctrl+← / Ctrl+→ | Frenar / acelerar mientras se pulsa |
| RePág / AvPág | Pitch + / - |
| Retroceso | Pitch a 0 |
| Mayús+← / Mayús+→ / ↓ | Crossfader izquierda / derecha / centro |
| A | AutoMix ahora |
| 1 / 2 / 3 / 4 | Loop de 1 / 2 / 4 / 8 beats |
| 0 | Quitar loop |
| , / . | Beat Jump 1 beat atrás / adelante |
| Ctrl+, / Ctrl+. | Beat Jump 4 beats atrás / adelante |
| Y | Modo Slip sí/no |
| G | Micrófono sí/no (talkover) |
| Q / W / E | Efecto 1 / 2 / 3 |
| Ctrl+B / Ctrl+M / Ctrl+H | Kill graves / medios / agudos |
| + / - (teclado numérico) | Volumen del plato |
| Enter / Ctrl+1 / Ctrl+2 | Cargar la canción seleccionada (plato activo / A / B) |
| Mayús+Enter | Añadir a la Playlist |
| R | Grabar |
| F1 … F12 | Samples |
| Esc | Cerrar AITOMIX |

Sin tecla de serie pero disponibles para asignar: hot cues 1-4 (y borrarlos), Reloop,
Quantize, toda la rejilla y el tono, pads y modos de pad, filtro, stems, sirenas y FX,
partir grabación, paneles y más.

## 22. Novedades por versión

### 1.0.28
- **Ventana de sonido nueva, más clara**: cada tarjeta aparece una sola vez con su nombre (el programa
  elige por dentro la mejor vía de Windows), un desplegable *Cómo lo usas* sustituye a los seis dibujos,
  el *Retardo del sonido* tiene nombres claros (si oyes cortes, sube un escalón) y un contador en vivo
  muestra los cortes de audio. Avisa si eliges unos auriculares Bluetooth, que añaden retardo y pueden
  cortar. Lo menos habitual (mesa de mezclas externa, WASAPI exclusivo, micrófono) está en *Opciones avanzadas*.
- **Icono nuevo del programa**: la "A" con órbitas de átomo en amarillo vivo, más limpia y reconocible.
- **Nueva skin «Blanco»**: el mismo diseño del skin clásico pero en claro (plata/blanco), con el texto de las listas en oscuro para que se lea bien. Está en Opciones → Cambiar Skin.

### 1.0.27
- **Arranque más rápido**: los filtros de sonido se preparan en segundo plano y la lista de canciones y
  la biblioteca se rellenan justo después de mostrar la ventana, así el programa aparece casi un segundo
  antes. El ecualizador, los efectos y las listas funcionan igual en cuanto están.
- **La separación de IA ya no entrecorta la música**: el proceso que separa las pistas trabaja con
  prioridad más baja, así la reproducción va fina aunque esté separando.
- **Índice de análisis por disco**: cada disco guarda su propio índice (en una carpeta oculta `.aitomix`);
  el disco del sistema sigue con el índice de siempre. Si llevas un disco de música a otro PC, sus
  canciones ya salen analizadas sin rehacer el trabajo.

### 1.0.26
- **Las canciones se cargan sin congelar el programa**: al cargar, el plato sigue con lo que sonaba y la
  nueva aparece en cuanto está lista. Las que ya están en el índice de análisis (apartado de
  *Analizar todo*) pueden sonar tras los primeros segundos, mientras el resto termina de leerse.
- **Carga más rápida**: los MP3 y AAC se decodifican sin pasos de más (mismo sonido, menos espera).

### 1.0.20
- **Buscar sin avisos**: al buscar en YouTube con canciones cargadas ya no pregunta si quieres
  pararlas; solo pregunta al cargar una canción de verdad.
- **Búsqueda más clara**: la barra ya no se corta y los botones de fuente y de acción tienen
  un aspecto más cuidado.
- **Índice de análisis**: un único archivo (`analysis.db`) guarda el análisis de las canciones,
  así que cargar una ya analizada es mucho más rápido. Se rellena solo en segundo plano al
  analizar la biblioteca.
- **Menos carga**: la pantalla se repinta menos cuando todo está parado.
- **Sin análisis por tu espalda**: abrir una carpeta ya no analiza sus canciones; solo se analiza
  la que cargas o, si lo pides, todo con *Analizar todo*.

### 1.0.19
- **Arrastrar favoritas descargadas**: ya puedes arrastrar a un plato una canción descargada desde
  la lista de ★ Favoritas (antes solo con doble clic).
- **Se ve cuál está descargada**: en ★ Favoritas las descargadas aparecen en verde con ✓ y las que
  solo están marcadas con ★.
- **Carpeta de descargas en el menú**: *Opciones → Carpeta de Descargas...* para elegir dónde se
  guardan, sin tocar variables de entorno (apartado 12).

### 1.0.18
- **Favoritas online y descargas**: marca canciones de YouTube/SoundCloud como favoritas (★) y
  tenlas todas juntas en el nuevo botón **★ Favoritas** de Buscar. Puedes **descargar** las que
  quieras a `Documentos\AITOMIX\Descargas` (se añade a Favoritos): quedan como archivos reales,
  offline, con carga instantánea y marcadas con ✓ (apartado 12).

### 1.0.17
- **Icono nuevo**: el programa estrena un icono más moderno (vinilo con botón de play sobre
  azulejo oscuro), que se ve igual en la ventana, la barra de tareas y el menú inicio.
- **Acceso directo en el menú inicio**: al instalar, AITOMIX aparece directamente en el menú
  inicio de Windows (y se puede anclar), además del acceso opcional en el escritorio.
- **Sirena con final más suave**: al soltar la sirena, el eco se apaga durante algo más de
  tiempo y se desvanece poco a poco en vez de cortarse de golpe (apartado 9).

### 1.0.16
- **Menú de opciones reorganizado**: las opciones se agrupan por temas bajo títulos de sección
  (Mezcla, AutoMix, Audio, Ondas y Visual, Online, Sistema), así cada ajuste está donde lo
  esperas y es más fácil de encontrar (apartado 20).

### 1.0.15
- **Arranque sin canciones**: los platos empiezan vacíos (se quitaron las dos canciones de
  ejemplo que se cargaban solas).
- **YouTube/SoundCloud más rápido**: lo descargado se guarda en una caché en disco, así que
  volver a cargar una canción es instantáneo y no la vuelve a bajar.

### 1.0.14
- **Sugerir la siguiente canción**: el botón *Sugerir* en Buscar propone canciones de tu
  biblioteca que combinan con la que suena (tono compatible y BPM cercano).
- **Beat Jump** (`,` `.` y `Ctrl+,` `Ctrl+.`): salta 1 o 4 beats sin perder el compás; arrastra
  el loop si hay uno puesto.
- **Modo Slip** (tecla **Y**): haz un loop o un scratch y, al soltar, la canción vuelve a donde iría.
- **Micrófono con talkover** (Opciones → *Micrófono*, tecla **G**): baja la música mientras hablas;
  la tarjeta del micro se elige en Configuración del Sonido.

### 1.0.13
- **La ventana se ajusta a la pantalla**: en pantallas pequeñas o de poca resolución la skin
  más grande ya no se sale por abajo; AITOMIX reduce toda la interfaz para que quepa.
- **Opciones reordenadas** en tres columnas más compactas, que caben sin recortarse.

### 1.0.12
- **Quantize**: hot cues, cue y loops caen en el beat; los saltos conservan la fase.
- **Rejilla editable**: clic derecho en la onda o Ctrl + arrastrar; BPM ±0,05, ×2, ÷2.
- **Cambio de tono y key match** (igualar tono con el otro plato) sin cambiar la velocidad.
- **Filtro** en la skin Moderna y como atajos de teclado.
- **Bocina, láser y riser** junto a la sirena.
- **Visuales a pantalla completa** para un proyector.
- **Peticiones desde el móvil**.
- **Arranque más rápido** y canciones que cargan antes.
- **Copia de seguridad** (exportar / importar).
- Arreglo: con la misma canción en los dos platos, el plato parado ya no borra los hot cues del otro.
- Este **manual**, dentro del programa.

### 1.0.11
- Sirenas más fuertes, al nivel de las canciones.

### 1.0.10
- Sirena **antiaérea**.

### 1.0.9
- **Sirena dub** en la pestaña Samples.

### 1.0.8
- Arrastrar la onda antes del principio, duración del Brake ajustable, más resonancia en el filtro.

### 1.0.7
- SoundCloud, memoria de cada canción, tonalidad y mezcla armónica, grabar en MP3,
  efectos Gate / Roll / Bitcrusher / Phaser / Reverb, AutoMix con stems, Analizar todo,
  Mis listas, modos de pad en pantalla, emisión Icecast.

### 1.0.6
- Modo EQ por stems, nombres de stems más claros, forma de onda de contorno.

### 1.0.5
- Onda a todo el ancho, se puede agarrar; tamaños y formas; skin Party con su disposición.

### 1.0.4
- Controlador Numark Party Mix y skin Party, stems como efecto, varita y flechas.

### 1.0.2
- YouTube, descarga del modelo de IA la primera vez.

### 1.0.0 - 1.0.1
- Réplica de AtomixMP3 con skins Default / Negro / Moderna, ondas para mezclar y stems.
