# PyInstaller spec Ã¢â‚¬â€ one-folder build (fast start; the installer ships the folder).
# Built by installer/build.ps1:  pyinstaller --noconfirm --clean installer/aitomix.spec
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
APP = os.path.join(ROOT, "app")

# Qt modules the app never uses (keeps the install ~100 MB smaller)
QT_EXCLUDES = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQuickWidgets", "PySide6.Qt3DCore",
    "PySide6.Qt3DRender", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtPdf",
    "PySide6.QtPdfWidgets", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtSql",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtLocation", "PySide6.QtSensors",
    "PySide6.QtSerialPort", "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg", "PySide6.QtSvgWidgets", "PySide6.QtTextToSpeech", "PySide6.QtRemoteObjects", "PySide6.QtScxml",
    "PySide6.QtSpatialAudio", "PySide6.QtHttpServer", "PySide6.QtWebSockets", "PySide6.QtXml", "PySide6.QtConcurrent",
    "PySide6.QtDBus", "PySide6.QtStateMachine", "PySide6.QtUiTools",
]

a = Analysis(
    [os.path.join(APP, "main.py")],
    pathex=[APP],
    datas=[(os.path.join(ROOT, "assets"), "assets")],
    # stems_demucs / onnxruntime are imported lazily (only when AI stems run)
    hiddenimports=["pylibrb.pylibrb_ext", "stems_demucs", "onnxruntime"],
    excludes=QT_EXCLUDES + ["tkinter", "matplotlib", "pandas", "IPython", "pytest"],
    noarchive=False,
    # scipy.stats fails when PyInstaller pre-compiles it (NameError 'obj' in _distn_infrastructure);
    # shipping scipy as .py lets Python compile it at runtime exactly as when run from source.
    module_collection_mode={'scipy': 'py'},
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AITOMIX",
    icon=os.path.join(SPECPATH, "aitomix.ico"),
    version=os.path.join(SPECPATH, "build", "version_info.txt"),
    console=os.environ.get("AITOMIX_CONSOLE") == "1",  # console build for debugging
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="AITOMIX", upx=False)
