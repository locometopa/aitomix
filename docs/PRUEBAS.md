# Lista de pruebas antes de subir una versión

Hazlas en este orden. Si algo falla, anota en qué paso y qué hacías.

## 1. Automáticas
Desde `C:\Proyectos\aitomix`:

    .venv-build\Scripts\python.exe tests\run_all.py

Todo debe salir PASS. Abre la tarjeta de sonido pero la deja silenciada.

## 2. Arranque y fluidez (con medición)
En PowerShell, en la misma ventana:

    Remove-Item $env:TEMP\aitomix_perf.txt -ErrorAction SilentlyContinue
    $env:AITOMIX_PROFILE = "1"
    .venv-build\Scripts\python.exe app\main.py

Cambia de menú, carga dos canciones, ponlas a sonar, ciérrala y mira:

    Get-Content $env:TEMP\aitomix_perf.txt

Referencia (PC de sobremesa): ventana visible a ~2,6 s; cambio de menú < 30 ms; `paintEvent`
con música ~7 ms. Reposo: ~8 fps (el reloj sigue avanzando).

## 3. Búsqueda
- [ ] Con una canción sonando en cada plato, busca algo en YouTube y pulsa Enter: **no** sale
      "Una canción está sonando en este plato…".
- [ ] La fila de Buscar cabe entera (también con la ventana pequeña); el contador de la derecha se ve.
- [ ] Mi música / YouTube / SoundCloud / Favoritas se ven como un único interruptor unido.
- [ ] La x del cuadro de búsqueda borra el texto.
- [ ] Doble clic en un resultado de YouTube sigue cargándolo (con Seguridad: Preguntar sí debe preguntar
      si el plato está sonando).
- [ ] Enter con un resultado de YouTube seleccionado lo carga.

## 3b. Ajustes
- [ ] No aparece "Página Web...".
- [ ] Las tres columnas caben en el panel, también en Party (1000x732) y en pantallas pequeñas.
- [ ] La ventana entera cabe en la pantalla (el ajuste automático la reduce si hace falta).

## 4. Índice de análisis (`%APPDATA%\AITOMIX\analysis.db`)
- [ ] Antes de empezar, anota si existe `analysis.db`.
- [ ] Pulsa **Analizar todo** en una biblioteca pequeña (5–10 canciones): el botón muestra el contador
      "Analizando… N" y llega a 0.
- [ ] Existe **un solo** `analysis.db` (y ningún `.npz` suelto).
- [ ] Carga una de esas canciones: aparece más rápido que una que no esté analizada. Ciérrala,
      abre la app y vuelve a cargarla: sigue siendo rápida (el índice sobrevive).
- [ ] Cambia el archivo de una canción (renómbrala y vuelve a poner el nombre no cuenta; edítala o
      sustitúyela): se vuelve a analizar.
- [ ] Mientras "Analizar todo" trabaja, el audio no corta ni se entrecorta.

## 5. Instalador
    compilar.bat

- [ ] Compila sin errores con Python 3.13.
- [ ] El self-test del final dice OK (puede indicar "still separating" si la IA va lenta en tu gráfica).
- [ ] Instala y abre; repite 3 y 4 rápidamente en la versión instalada.

## 6. Antes de commit
    git status
    git diff --stat

Commits sugeridos, uno por tema (ver el mensaje de la sesión): rendimiento, búsqueda, índice de análisis,
build/instalador y utilidades (`.gitattributes`, pruebas).
