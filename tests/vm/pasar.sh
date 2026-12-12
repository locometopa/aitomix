#!/usr/bin/env bash
# Claude pasa en Linux las pruebas de logica (sin interfaz ni tarjeta de sonido),
# usando los sustitutos de tests/vm. No tocar en Windows.
cd "$(dirname "$0")/../.." || exit 1
export PYTHONPATH="$PWD/tests/vm" PYTHONUTF8=1
export AITOMIX_TEST_APPDATA="$(mktemp -d)" SP=/tmp
exec python3 tests/run_all.py test_analysis_cache test_bpm_decode test_no_soundcard test_progressive_load "$@"
