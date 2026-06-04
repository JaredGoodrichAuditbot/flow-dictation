# PyInstaller spec for Flow dictation.
# Build on Windows:  pyinstaller flow.spec --noconfirm
#
# Uses onedir (not onefile): onefile re-extracts everything to a temp folder on
# every launch, which is slower. onedir starts fast and is what the Inno Setup
# installer packages.

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas, binaries, hiddenimports = [], [], []

# Packages with native libs / data files PyInstaller can't infer on its own.
# Moonshine ships a compiled core + onnxruntime; numpy 2.x has C-extension
# submodules the stock hook misses (numpy._core._exceptions etc). Collect all.
for pkg in ("numpy", "moonshine_voice", "onnx_asr", "onnxruntime",
            "llama_cpp", "huggingface_hub", "sounddevice", "_sounddevice_data",
            "PySide6"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass  # _sounddevice_data may not exist as a top-level name

a = Analysis(
    ["flow.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports + ["keyboard", "mouse", "pyperclip"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="flow",
    console=False,       # windowed: no terminal. Logs go to %LOCALAPPDATA%\Flow\flow.log
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="flow",
)
